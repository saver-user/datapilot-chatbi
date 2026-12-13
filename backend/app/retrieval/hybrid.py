"""Schema 召回主流程。

mode：
- keyword：第 1 周的关键词子串匹配（评测基线），一个都没命中时返回全部表；
- bm25：jieba 分词 + BM25，取前 top_k 张表；
- vector：bge-m3 向量 + pgvector 余弦相似度，取前 top_k 张表；
- hybrid：BM25 与向量两路结果做 RRF 融合取前 top_k，再并入命中指标口径要求的表，最后沿外键图补全 JOIN 路径。
向量服务或 pgvector 不可用时，vector 退化为 bm25，hybrid 退化为去掉向量一路的 hybrid，均只记 warning。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from functools import lru_cache

from app.config import settings
from app.retrieval import vector_store
from app.retrieval.bm25 import BM25Index, Tokenizer, build_vocabulary
from app.retrieval.catalog import (
    Catalog,
    build_context,
    extract_protected_phrases,
    get_catalog,
    get_workspace_catalog,
    protected_phrases,
)
from app.retrieval.embedding import embed_query
from app.retrieval.value_linking import ValueLink, get_value_index, merge_value_links

logger = logging.getLogger(__name__)

MODES = ("keyword", "bm25", "vector", "hybrid")
RRF_K = 60


@dataclass
class RetrievalResult:
    tables: list[str]
    metrics: list[str]
    context: str
    scores: dict[str, float] = field(default_factory=dict)
    # 实际生效的模式（向量不可用时 hybrid/vector 会退化），评测与调试用
    mode: str = "hybrid"
    # 值链接命中的取值说明（只在 hybrid 模式下计算）
    values: list[str] = field(default_factory=list)
    # M3：命中的历史已验证 Golden SQL 条目 ID
    golden_sql_ids: list[str] = field(default_factory=list)


class VectorUnavailable(RuntimeError):
    pass


@lru_cache(maxsize=1)
def _bm25_index() -> BM25Index:
    catalog = get_catalog()
    return BM25Index(catalog.documents(), Tokenizer(build_vocabulary(catalog)))


_workspace_bm25_cache: dict[int, BM25Index] = {}


def _bm25_index_for(catalog: Catalog) -> BM25Index:
    if catalog is get_catalog():
        return _bm25_index()
    key = id(catalog)
    cached = _workspace_bm25_cache.get(key)
    if cached is None:
        if len(_workspace_bm25_cache) > 64:
            _workspace_bm25_cache.clear()
        cached = BM25Index(catalog.documents(), Tokenizer(build_vocabulary(catalog)))
        _workspace_bm25_cache[key] = cached
    return cached


def match_metrics(question: str, catalog: Catalog) -> list[str]:
    """按指标名/别名子串匹配；被另一个指标更长的别名完全覆盖的命中丢弃（如"净销售额"里的"销售额"）。"""
    lowered = question.lower()
    hits: list[tuple[int, int, str]] = []
    for name, entry in catalog.metrics.items():
        for alias in {name, *entry.get("aliases", [])}:
            needle = alias.lower()
            start = lowered.find(needle)
            while start != -1:
                hits.append((start, start + len(needle), name))
                start = lowered.find(needle, start + 1)
    kept = [
        h for h in hits
        if not any(o[2] != h[2] and o[0] <= h[0] and h[1] <= o[1] and (o[1] - o[0]) > (h[1] - h[0]) for o in hits)
    ]
    ordered: list[str] = []
    for _, _, name in sorted(kept):
        if name not in ordered:
            ordered.append(name)
    return ordered


def _keyword_tables(question: str, catalog: Catalog) -> list[str]:
    matched = [t for t, e in catalog.tables.items() if any(kw in question for kw in e.get("keywords", []))]
    return matched or catalog.table_names


def _bm25_tables(question: str, catalog: Catalog | None = None) -> list[tuple[str, float]]:
    index = _bm25_index_for(catalog) if catalog is not None else _bm25_index()
    return [(doc.name, score) for doc, score in index.search(question, doc_type="table")]


async def _vector_tables(question: str, catalog: Catalog) -> list[tuple[str, float]]:
    try:
        vector = await embed_query(question)
        rows = await vector_store.search(vector, model=settings.embedding_model)
    except Exception as exc:  # noqa: BLE001 - Ollama / pgvector 任何故障都退化为 BM25
        raise VectorUnavailable(repr(exc)) from exc
    tables = [
        (doc_id.split(":", 1)[1], sim)
        for doc_id, sim in rows
        if doc_id.startswith("table:") and doc_id.split(":", 1)[1] in catalog.tables
    ]
    if not tables:
        raise VectorUnavailable("meta.schema_embeddings 中没有当前向量模型的表向量，请先运行 python -m app.retrieval.index_cli")
    return tables


def rrf_fuse(rankings: list[list[str]], *, k: int = RRF_K) -> dict[str, float]:
    scores: dict[str, float] = {}
    for ranking in rankings:
        for rank, name in enumerate(ranking, start=1):
            scores[name] = scores.get(name, 0.0) + 1.0 / (k + rank)
    return scores


def _components(catalog: Catalog, tables: list[str]) -> list[set[str]]:
    parent = {t: t for t in tables}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for edge in catalog.edges_within(tables):
        parent[find(edge.table)] = find(edge.ref_table)
    groups: dict[str, set[str]] = {}
    for t in tables:
        groups.setdefault(find(t), set()).add(t)
    return list(groups.values())


def _bridge_count(catalog: Catalog, path: list[str]) -> int:
    """路径上"同时外键引用两侧邻居"的中间表个数，例如 products - inventory - regions 里的 inventory。

    这类表是另一张事实表，经过它会改变统计粒度；沿外键 n:1 查找的链路（order_items -> orders -> regions）不算。
    """
    count = 0
    for prev, mid, nxt in zip(path, path[1:], path[2:]):
        refs = {e.ref_table for e in catalog.edges if e.table == mid}
        if prev in refs and nxt in refs:
            count += 1
    return count


def complete_join_paths(catalog: Catalog, tables: list[str], scores: dict[str, float]) -> list[str]:
    """把互不相连的表沿外键最短路径连起来（贪心 Steiner 树）。

    多条最短路径并列时，依次优先：不经过桥接事实表、中间表召回分数高、连到分数高的已选表。
    """
    selected = [t for t in tables if t in catalog.tables]
    while True:
        comps = _components(catalog, selected)
        if len(comps) <= 1:
            return selected
        best: tuple[tuple, list[str]] | None = None
        for i, comp in enumerate(comps):
            others = set().union(*(c for j, c in enumerate(comps) if j != i))
            for src in comp:
                for path in catalog.shortest_paths(src, others):
                    middle = path[1:-1]
                    key = (
                        len(path),
                        _bridge_count(catalog, path),
                        -sum(scores.get(x, 0.0) for x in middle),
                        -(scores.get(path[0], 0.0) + scores.get(path[-1], 0.0)),
                        path,
                    )
                    if best is None or key < best[0]:
                        best = (key, path)
        if best is None:
            return selected
        added = [x for x in best[1][1:-1] if x not in selected]
        if not added:
            return selected
        selected.extend(added)


async def retrieve(
    question: str,
    *,
    mode: str = "hybrid",
    top_k: int | None = None,
    workspace_id: str | None = None,
    access_policy: object | None = None,
    extra_value_links: list[ValueLink] | None = None,
) -> RetrievalResult:
    if mode not in MODES:
        raise ValueError(f"未知检索模式：{mode}，可选 {', '.join(MODES)}")
    top_k = top_k or settings.retrieval_top_k
    catalog = await get_workspace_catalog(workspace_id) if workspace_id else get_catalog()
    metrics = match_metrics(question, catalog)
    effective_mode = mode

    allowed_tables = getattr(access_policy, "allowed_tables", None)
    blocked_columns = getattr(access_policy, "blocked_columns", None)

    def _filter_allowed(tables: list[str]) -> list[str]:
        if allowed_tables is None:
            return tables
        return [t for t in tables if t.lower() in allowed_tables]

    if mode == "keyword":
        tables = _filter_allowed(_keyword_tables(question, catalog))
        scores = {t: 1.0 for t in tables}
        return _result(catalog, tables, metrics, scores, effective_mode, blocked_columns=blocked_columns)

    vector_ranked: list[tuple[str, float]] = []
    if mode in ("vector", "hybrid"):
        try:
            vector_ranked = await _vector_tables(question, catalog)
        except VectorUnavailable as exc:
            logger.warning("向量检索不可用，%s 模式退化为 BM25：%s", mode, exc)
            effective_mode = "bm25" if mode == "vector" else "hybrid(bm25)"

    if effective_mode == "vector":
        picked = [(t, s) for t, s in vector_ranked if allowed_tables is None or t.lower() in allowed_tables][:top_k]
        return _result(catalog, [t for t, _ in picked], metrics, dict(picked), effective_mode, blocked_columns=blocked_columns)

    bm25_ranked = _bm25_tables(question, catalog)
    if effective_mode == "bm25":
        picked = [(t, s) for t, s in bm25_ranked if allowed_tables is None or t.lower() in allowed_tables][:top_k]
        if not picked:
            return _result(catalog, _filter_allowed(catalog.table_names), metrics, {}, effective_mode, blocked_columns=blocked_columns)
        return _result(catalog, [t for t, _ in picked], metrics, dict(picked), effective_mode, blocked_columns=blocked_columns)

    metric_tables: list[str] = []
    for name in metrics:
        for t in catalog.metrics[name].get("tables", []):
            if t in catalog.tables and t not in metric_tables:
                metric_tables.append(t)

    links = await _value_links(question, catalog, workspace_id=workspace_id)
    if extra_value_links:
        links = merge_value_links(links, extra_value_links)
    value_tables: list[str] = []
    for link in links:
        for ref in link.refs:
            if ref.table in catalog.tables and ref.table not in value_tables:
                value_tables.append(ref.table)

    # 值链接命中的表只补进结果，不参与 RRF 排名，避免挤掉其他召回的表
    rankings = [[t for t, _ in bm25_ranked[:top_k]], [t for t, _ in vector_ranked[:top_k]], metric_tables]
    fused = rrf_fuse([r for r in rankings if r])
    if not fused:
        return _result(catalog, _filter_allowed(catalog.table_names), metrics, {}, effective_mode, blocked_columns=blocked_columns)

    ordered = sorted(fused, key=lambda t: fused[t], reverse=True)
    tables = ordered[:top_k]
    tables.extend(t for t in [*metric_tables, *value_tables] if t not in tables)
    tables = complete_join_paths(catalog, tables, fused)
    tables = _filter_allowed(tables)
    scores = {t: round(fused.get(t, 0.0), 6) for t in tables}
    golden_examples = await _golden_sql_examples(question, workspace_id=workspace_id)
    return _result(
        catalog,
        tables,
        metrics,
        scores,
        effective_mode,
        links,
        blocked_columns=blocked_columns,
        golden_examples=golden_examples,
    )


async def _golden_sql_examples(question: str, *, workspace_id: str | None = None) -> list:
    from app.control_plane.repository import DEFAULT_WORKSPACE_ID, get_control_plane_repo

    try:
        repo = get_control_plane_repo()
        return await repo.search_golden_sql(workspace_id or DEFAULT_WORKSPACE_ID, question, top_k=3)
    except Exception:  # noqa: BLE001 - 飞轮查询失败不影响主检索
        logger.warning("检索 Golden SQL 失败，已跳过", exc_info=True)
        return []


async def _value_links(question: str, catalog: Catalog, *, workspace_id: str | None = None) -> list[ValueLink]:
    if workspace_id and catalog is not get_catalog():
        # 非默认自定义工作空间先使用元数据里的静态枚举，避免误查默认电商样例库
        from app.retrieval.value_linking import ValueIndex, ValueRef

        refs: list[ValueRef] = []
        for tname, entry in catalog.tables.items():
            for col in entry.get("columns", []):
                for val in col.get("values") or ():
                    refs.append(ValueRef(tname, str(col["name"]), str(val)))
        if not refs:
            return []
        tokenizer = _bm25_index_for(catalog).tokenizer
        return ValueIndex(refs).link(
            question,
            tokenizer.tokenize(question),
            skip_words=build_vocabulary(catalog),
            protected_phrases=extract_protected_phrases(catalog),
        )
    index = await get_value_index(catalog)
    if index is None:
        return []
    tokenizer = _bm25_index().tokenizer
    return index.link(
        question,
        tokenizer.tokenize(question),
        skip_words=build_vocabulary(catalog),
        protected_phrases=protected_phrases(),
    )


def _result(
    catalog: Catalog,
    tables: list[str],
    metrics: list[str],
    scores: dict[str, float],
    mode: str,
    links: list[ValueLink] | None = None,
    *,
    blocked_columns: dict[str, frozenset[str]] | None = None,
    golden_examples: list | None = None,
) -> RetrievalResult:
    value_lines = [link.describe() for link in links or []]
    return RetrievalResult(
        tables=tables,
        metrics=metrics,
        context=build_context(
            catalog,
            tables,
            metrics,
            value_lines,
            blocked_columns_by_table=blocked_columns,
            golden_examples=golden_examples,
        ),
        scores=scores,
        mode=mode,
        values=value_lines,
        golden_sql_ids=[g.id for g in (golden_examples or ())],
    )


def list_table_names() -> list[str]:
    return get_catalog().table_names
