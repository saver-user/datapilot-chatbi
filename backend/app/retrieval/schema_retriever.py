"""基于关键词匹配的 Schema 召回：从 schema_description.json 里找出和问题相关的表，拼成供 Prompt 使用的描述文本。"""

from __future__ import annotations

import json
from pathlib import Path


def _load_schema(schema_path: Path) -> list[dict]:
    try:
        return json.loads(schema_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []


def list_table_names(*, schema_path: Path) -> list[str]:
    """按 schema_description.json 里的原始顺序返回所有表名。"""
    return [entry["table"] for entry in _load_schema(schema_path)]


def _format_table(entry: dict) -> str:
    columns = "、".join(f"{c['name']}({c.get('description', '')})" for c in entry.get("columns", []))
    return f"表 {entry['table']}：{entry.get('description', '')}\n  字段：{columns}"


def retrieve_schema(question: str, *, schema_path: Path) -> str:
    """按问题文本里出现的关键词匹配相关表；一个都没匹配到时退化为返回全部表。"""
    tables = _load_schema(schema_path)
    if not tables:
        return ""

    matched = [t for t in tables if any(kw in question for kw in t.get("keywords", []))]
    if not matched:
        matched = tables

    return "\n\n".join(_format_table(t) for t in matched)
