"""测试 app.retrieval.schema_retriever 的关键词匹配逻辑，不需要数据库。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.retrieval.schema_retriever import list_table_names, retrieve_schema

FAKE_SCHEMA = [
    {
        "table": "orders",
        "description": "订单表",
        "columns": [{"name": "total_amount", "type": "NUMERIC", "description": "订单总额"}],
        "keywords": ["订单", "GMV", "订单总额"],
    },
    {
        "table": "products",
        "description": "商品表",
        "columns": [{"name": "name", "type": "VARCHAR", "description": "商品名称"}],
        "keywords": ["商品", "产品"],
    },
]


@pytest.fixture()
def schema_path(tmp_path: Path) -> Path:
    path = tmp_path / "schema_description.json"
    path.write_text(json.dumps(FAKE_SCHEMA, ensure_ascii=False), encoding="utf-8")
    return path


def test_retrieve_matches_keyword(schema_path: Path) -> None:
    text = retrieve_schema("每个地区的订单总额是多少", schema_path=schema_path)
    assert "orders" in text
    assert "products" not in text


def test_retrieve_falls_back_to_all_tables_when_no_match(schema_path: Path) -> None:
    text = retrieve_schema("今天天气怎么样", schema_path=schema_path)
    assert "orders" in text
    assert "products" in text


def test_list_table_names(schema_path: Path) -> None:
    assert list_table_names(schema_path=schema_path) == ["orders", "products"]


def test_missing_schema_file_returns_empty(tmp_path: Path) -> None:
    missing_path = tmp_path / "missing.json"
    assert retrieve_schema("随便问点什么", schema_path=missing_path) == ""
    assert list_table_names(schema_path=missing_path) == []
