"""检索用的元数据目录：读取 schema_description.json / metrics.json，生成检索文档、外键图和 prompt 上下文。"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from collections import deque
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from app.config import settings

logger = logging.getLogger(__name__)

# metrics.json 的 SQL 片段里使用的表别名
METRIC_SQL_ALIASES = {"o": "orders", "oi": "order_items", "rf": "refunds", "inv": "inventory", "dt": "daily_traffic"}


@dataclass(frozen=True)
class Document:
    doc_id: str
    doc_type: str  # table | metric
    name: str
    content: str

    def content_hash(self, model: str) -> str:
        return hashlib.sha256(f"{model}\n{self.content}".encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class JoinEdge:
    table: str
    column: str
    ref_table: str
    ref_column: str

    def condition(self) -> str:
        return f"{self.table}.{self.column} = {self.ref_table}.{self.ref_column}"


@dataclass
class Catalog:
    tables: dict[str, dict]
    metrics: dict[str, dict]
    edges: list[JoinEdge] = field(default_factory=list)

    @property
    def table_names(self) -> list[str]:
        return list(self.tables)

    def documents(self) -> list[Document]:
        docs = [
            Document(f"table:{name}", "table", name, _table_doc_text(entry))
            for name, entry in self.tables.items()
        ]
        docs.extend(
            Document(f"metric:{name}", "metric", name, _metric_doc_text(entry))
            for name, entry in self.metrics.items()
        )
        return docs

    def neighbors(self, table: str) -> list[str]:
        result = []
        for edge in self.edges:
            if edge.table == table:
                result.append(edge.ref_table)
            elif edge.ref_table == table:
                result.append(edge.table)
        return result

    def edges_within(self, tables: list[str]) -> list[JoinEdge]:
        selected = set(tables)
        return [e for e in self.edges if e.table in selected and e.ref_table in selected]

    def shortest_paths(self, source: str, targets: set[str]) -> list[list[str]]:
        """无向外键图上从 source 到 targets 中任意一张表的所有最短路径（含两端）。"""
        if source in targets:
            return [[source]]
        paths: list[list[str]] = []
        queue: deque[list[str]] = deque([[source]])
        best: int | None = None
        visited_depth = {source: 0}
        while queue:
            path = queue.popleft()
            if best is not None and len(path) >= best:
                break
            for nxt in self.neighbors(path[-1]):
                depth = len(path)
                if visited_depth.get(nxt, depth) < depth:
                    continue
                visited_depth[nxt] = depth
                new_path = [*path, nxt]
                if nxt in targets:
                    best = len(new_path)
                    paths.append(new_path)
                elif best is None:
                    queue.append(new_path)
        return paths


def _table_doc_text(entry: dict) -> str:
    lines = [f"表 {entry['table']}：{entry.get('description', '')}"]
    for col in entry.get("columns", []):
        line = f"字段 {col['name']}：{col.get('description', '')}"
        if col.get("values"):
            line += "，取值：" + "、".join(col["values"])
        if col.get("foreign_key"):
            line += f"，关联 {col['foreign_key']}"
        lines.append(line)
    if entry.get("keywords"):
        lines.append("相关词：" + "、".join(entry["keywords"]))
    return "\n".join(lines)


def _metric_doc_text(entry: dict) -> str:
    aliases = "、".join(entry.get("aliases", []))
    tables = "、".join(entry.get("tables", []))
    return (
        f"指标 {entry['name']}（别名：{aliases}）：{entry.get('description', '')}\n"
        f"涉及表：{tables}"
    )


def _parse_edges(tables: dict[str, dict]) -> list[JoinEdge]:
    edges: list[JoinEdge] = []
    seen: set[tuple[str, str, str, str]] = set()
    for name, entry in tables.items():
        for col in entry.get("columns", []):
            fk = col.get("foreign_key")
            if not fk or "." not in fk:
                continue
            ref_table, ref_column = fk.split(".", 1)
            if ref_table in tables:
                key = (name, col["name"], ref_table, ref_column)
                if key not in seen:
                    seen.add(key)
                    edges.append(JoinEdge(*key))
        # M2：支持控制面人工声明的逻辑外键（企业数仓常见无物理 FK 场景）
        for rel in entry.get("relationships", []):
            col_name = rel.get("column") or rel.get("from_column")
            ref_table = rel.get("ref_table") or rel.get("to_table")
            ref_col = rel.get("ref_column") or rel.get("to_column")
            if col_name and ref_table and ref_col and ref_table in tables:
                key = (name, str(col_name), str(ref_table), str(ref_col))
                if key not in seen:
                    seen.add(key)
                    edges.append(JoinEdge(*key))
    return edges


def _load_json_list(path: Path) -> list[dict]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        logger.warning("读取元数据文件失败：%s", path)
        return []
    return data if isinstance(data, list) else []


def build_catalog(schema_path: Path, metrics_path: Path) -> Catalog:
    tables = {entry["table"]: entry for entry in _load_json_list(schema_path)}
    metrics = {entry["name"]: entry for entry in _load_json_list(metrics_path)}
    return Catalog(tables=tables, metrics=metrics, edges=_parse_edges(tables))


def build_catalog_from_models(models: list, metrics: list) -> Catalog:
    """将控制面 SemanticModel 与 MetricDef 编译为统一检索 Catalog。"""
    tables: dict[str, dict] = {}
    for m in models:
        tname = str(m.table_name).lower()
        tables[tname] = {
            "table": tname,
            "display_name": m.display_name or tname,
            "description": m.description or "",
            "time_column": m.time_column,
            "is_fact_table": bool(m.is_fact_table),
            "columns": list(m.columns or []),
            "sensitive_columns": list(m.sensitive_columns or ()),
            "relationships": list(m.relationships or []),
            "keywords": list(m.keywords or ()),
        }
    metric_map: dict[str, dict] = {}
    for mt in metrics:
        metric_map[mt.name] = {
            "name": mt.name,
            "aliases": list(mt.aliases or ()),
            "description": mt.description or "",
            "sql": mt.sql_expr,
            "breakdown_sql": mt.breakdown_sql,
            "tables": list(mt.tables or ()),
            "allowed_dimensions": list(mt.allowed_dimensions or ()),
        }
    return Catalog(tables=tables, metrics=metric_map, edges=_parse_edges(tables))


_workspace_catalog_cache: dict[str, Catalog] = {}


def invalidate_workspace_catalog(workspace_id: str | None = None) -> None:
    """语义层变更后清理缓存，使新表、逻辑外键与指标立即生效。"""
    if workspace_id is None:
        _workspace_catalog_cache.clear()
    else:
        _workspace_catalog_cache.pop(workspace_id, None)


async def get_workspace_catalog(workspace_id: str | None = None) -> Catalog:
    """按工作空间获取语义 Catalog：优先读取控制面，空时回退默认本地文件。"""
    ws_id = (workspace_id or "").strip()
    if not ws_id:
        return get_catalog()
    cached = _workspace_catalog_cache.get(ws_id)
    if cached is not None:
        return cached
    from app.control_plane.repository import get_control_plane_repo

    repo = get_control_plane_repo()
    models = await repo.list_semantic_models(ws_id)
    metrics = await repo.list_metrics(ws_id)
    if not models and not metrics:
        return get_catalog()
    catalog = build_catalog_from_models(models, metrics)
    _workspace_catalog_cache[ws_id] = catalog
    return catalog


@lru_cache(maxsize=1)
def get_catalog() -> Catalog:
    return build_catalog(settings.schema_description_path, settings.metrics_path)


def extract_protected_phrases(catalog: Catalog) -> frozenset[str]:
    """从任意 Catalog 的 schema 描述/关键词/枚举值/指标别名里提取业务词组，用于值链接去重。"""
    phrases: set[str] = set()
    for entry in catalog.tables.values():
        candidates = [entry.get("description", ""), *entry.get("keywords", [])]
        for col in entry.get("columns", []):
            candidates.append(col.get("description", ""))
            candidates.extend(str(v) for v in col.get("values", []))
        for text in candidates:
            for part in re.split(r"[，。、；：（）()\s/,]+", str(text)):
                part = part.strip().lower()
                if len(part) >= 2 and re.search(r"[\u4e00-\u9fff]", part):
                    phrases.add(part)
    for entry in catalog.metrics.values():
        candidates = [entry.get("name", ""), entry.get("description", ""), *entry.get("aliases", [])]
        for text in candidates:
            for part in re.split(r"[，。、；：（）()\s/,]+", str(text)):
                part = part.strip().lower()
                if len(part) >= 2 and re.search(r"[\u4e00-\u9fff]", part):
                    phrases.add(part)
    return frozenset(phrases)


@lru_cache(maxsize=1)
def protected_phrases() -> frozenset[str]:
    """默认工作空间的业务保护词组。"""
    return extract_protected_phrases(get_catalog())


def _format_table(entry: dict, *, blocked_columns: frozenset[str] | None = None) -> str:
    blocked = blocked_columns or frozenset()
    lines = [f"### 表 {entry['table']}：{entry.get('description', '')}"]
    for col in entry.get("columns", []):
        cname = str(col["name"]).lower()
        if cname in blocked:
            continue
        line = f"- {col['name']} {col.get('type', '')}：{col.get('description', '')}"
        if col.get("values"):
            line += "；可选值：" + "、".join(f"'{v}'" for v in col["values"])
        if col.get("foreign_key"):
            line += f"；外键 -> {col['foreign_key']}"
        lines.append(line)
    return "\n".join(lines)


def _format_metric(entry: dict) -> str:
    aliases = "、".join(entry.get("aliases", []))
    lines = [
        f"- {entry['name']}（别名：{aliases}）：{entry.get('description', '')}",
        f"  SQL：{entry.get('sql', '')}",
    ]
    if entry.get("breakdown_sql"):
        lines.append(f"  按商品/类目拆分时的 SQL：{entry['breakdown_sql']}")
    lines.append(f"  涉及表：{'、'.join(entry.get('tables', []))}")
    return "\n".join(lines)


def build_context(
    catalog: Catalog,
    tables: list[str],
    metrics: list[str],
    value_lines: list[str] | None = None,
    *,
    blocked_columns_by_table: dict[str, frozenset[str]] | None = None,
    golden_examples: list | None = None,
) -> str:
    """拼出直接放进 SQL 生成 prompt 的 schema 上下文（自动隐藏策略阻断的敏感列并注入 Golden SQL Few-shot）。"""
    blocked_map = blocked_columns_by_table or {}
    parts = []
    if value_lines:
        parts.append("## 问题中提到的取值（过滤时使用这些精确取值）\n" + "\n".join(value_lines))
    parts.append("## 相关表")
    parts.extend(
        _format_table(catalog.tables[t], blocked_columns=blocked_map.get(t.lower()))
        for t in tables
        if t in catalog.tables
    )

    edges = catalog.edges_within(tables)
    if edges:
        parts.append("## 可用的 JOIN 条件")
        parts.extend(f"- {e.condition()}" for e in edges)

    metric_entries = [catalog.metrics[m] for m in metrics if m in catalog.metrics]
    if metric_entries:
        alias_note = "，".join(f"{a} = {t}" for a, t in METRIC_SQL_ALIASES.items())
        parts.append(f"## 指标口径（SQL 片段中的表别名：{alias_note}）")
        parts.extend(_format_metric(m) for m in metric_entries)

    if golden_examples:
        ex_lines = ["## 参考已验证 SQL（历史口径校准样例，优先保持一致）"]
        for ex in golden_examples:
            ex_lines.append(f"- 问题：{ex.question}\n  已验证 SQL：{ex.sql_text}")
        parts.append("\n".join(ex_lines))
    return "\n\n".join(parts)
