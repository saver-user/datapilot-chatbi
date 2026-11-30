"""测试 app.retrieval 混合检索：指标匹配、BM25 分词、RRF 融合、外键补全、向量不可用时的退化。不依赖 Ollama / Postgres。"""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from app.retrieval import RetrievalResult, list_table_names, retrieve
from app.retrieval.catalog import Catalog, Document, build_context, get_catalog
from app.retrieval.hybrid import _bm25_index, complete_join_paths, match_metrics, rrf_fuse


def _fk_catalog() -> Catalog:
    def table(name: str, fks: dict[str, str] | None = None) -> dict:
        cols = [{"name": "id", "type": "SERIAL", "description": "主键"}]
        cols += [{"name": c, "type": "INTEGER", "description": "", "foreign_key": ref} for c, ref in (fks or {}).items()]
        return {"table": name, "description": "", "columns": cols}

    tables = {
        "regions": table("regions"),
        "products": table("products"),
        "orders": table("orders", {"region_id": "regions.id"}),
        "order_items": table("order_items", {"order_id": "orders.id", "product_id": "products.id"}),
        "inventory": table("inventory", {"product_id": "products.id", "region_id": "regions.id"}),
    }
    from app.retrieval.catalog import _parse_edges

    return Catalog(tables=tables, metrics={}, edges=_parse_edges(tables))


def test_list_table_names_reads_schema_description() -> None:
    names = list_table_names()
    assert len(names) == 10
    assert {"orders", "order_items", "refunds", "inventory", "daily_traffic"} <= set(names)


def test_match_metrics_prefers_longer_alias() -> None:
    catalog = get_catalog()
    assert match_metrics("按月统计净销售额", catalog) == ["净销售额"]
    assert match_metrics("上月华东 gmv 和客单价", catalog) == ["GMV", "客单价"]
    assert match_metrics("一共有多少个用户", catalog) == []


def test_match_metrics_colloquial_sales_volume() -> None:
    catalog = get_catalog()
    assert match_metrics("本周最畅销的商品", catalog) == ["销量"]
    assert match_metrics("哪个类目卖得最多", catalog) == ["销量"]


def test_match_metrics_colloquial_gmv() -> None:
    catalog = get_catalog()
    assert match_metrics("这个月一共卖了多少钱", catalog) == ["GMV"]
    assert match_metrics("上个月各个渠道的营业额", catalog) == ["GMV"]
    assert match_metrics("今年累计交易金额", catalog) == ["GMV"]
    assert match_metrics("卖了多少件", catalog) == ["销量"]


def test_match_metrics_colloquial_order_count() -> None:
    catalog = get_catalog()
    assert match_metrics("上个月一共成交了几单", catalog) == ["订单量"]
    assert match_metrics("本月成交单数", catalog) == ["订单量"]


def test_build_context_shows_breakdown_sql_and_metric_aliases() -> None:
    catalog = get_catalog()
    context = build_context(catalog, ["orders", "order_items", "daily_traffic"], ["GMV", "转化率"])
    assert "按商品/类目拆分时的 SQL：SUM(oi.quantity * oi.unit_price)" in context
    assert "dt = daily_traffic" in context
    assert "COUNT(*) FILTER (WHERE o.status <> 'cancelled')::numeric" in context


def test_tokenizer_recovers_domain_words_split_by_jieba() -> None:
    tokens = _bm25_index().tokenizer.tokenize("10月各地区的退款率")
    assert "地区" in tokens
    assert "退款率" in tokens


def test_rrf_fuse_rewards_agreement() -> None:
    scores = rrf_fuse([["a", "b"], ["b", "c"]], k=60)
    assert scores["b"] > scores["a"] > scores["c"]


def test_complete_join_paths_adds_bridge_table() -> None:
    catalog = _fk_catalog()
    assert complete_join_paths(catalog, ["products", "orders"], {}) == ["products", "orders", "order_items"]


def test_complete_join_paths_prefers_lookup_chain_over_other_fact_table() -> None:
    catalog = _fk_catalog()
    # products+order_items 到 regions 有两条等长路径：经 orders（n:1 查找）或经 inventory（另一张事实表）
    result = complete_join_paths(catalog, ["regions", "products", "order_items"], {})
    assert "orders" in result
    assert "inventory" not in result


def test_complete_join_paths_trusts_already_connected_bridge() -> None:
    # 已知局限：误召回的 inventory 已经把 products 和 regions 连通，补全不会再加 order_items（见评测 q32）
    catalog = _fk_catalog()
    result = complete_join_paths(catalog, ["orders", "regions", "products", "inventory"], {})
    assert result == ["orders", "regions", "products", "inventory"]


def test_complete_join_paths_keeps_connected_set() -> None:
    catalog = _fk_catalog()
    assert complete_join_paths(catalog, ["orders", "regions"], {}) == ["orders", "regions"]


def test_build_context_contains_columns_joins_and_metric_sql() -> None:
    catalog = get_catalog()
    context = build_context(catalog, ["orders", "regions"], ["GMV"])
    assert "status VARCHAR(16)" in context
    assert "'cancelled'" in context
    assert "外键 -> regions.id" in context
    assert "orders.region_id = regions.id" in context
    assert "SUM(o.total_amount) FILTER (WHERE o.status <> 'cancelled')" in context


def test_document_hash_depends_on_model() -> None:
    doc = Document("table:x", "table", "x", "内容")
    assert doc.content_hash("bge-m3") == doc.content_hash("bge-m3")
    assert doc.content_hash("bge-m3") != doc.content_hash("other")


async def test_keyword_mode_falls_back_to_all_tables() -> None:
    result = await retrieve("今天天气怎么样", mode="keyword")
    assert result.tables == list_table_names()


async def test_unknown_mode_raises() -> None:
    with pytest.raises(ValueError):
        await retrieve("随便", mode="magic")


async def test_hybrid_degrades_to_bm25_when_embedding_down(caplog: pytest.LogCaptureFixture) -> None:
    with patch("app.retrieval.hybrid.embed_query", new=AsyncMock(side_effect=OSError("connection refused"))):
        result = await retrieve("上月各渠道的转化率", mode="hybrid")
    assert isinstance(result, RetrievalResult)
    assert result.mode == "hybrid(bm25)"
    assert {"orders", "daily_traffic", "channels"} <= set(result.tables)
    assert result.metrics == ["转化率"]
    assert "退化" in caplog.text


async def test_vector_mode_degrades_to_bm25_when_pgvector_down() -> None:
    with (
        patch("app.retrieval.hybrid.embed_query", new=AsyncMock(return_value=[0.0] * 1024)),
        patch("app.retrieval.hybrid.vector_store.search", new=AsyncMock(side_effect=OSError("db down"))),
    ):
        result = await retrieve("一共有多少个用户", mode="vector")
    assert result.mode == "bm25"
    assert result.tables[0] == "users"


async def test_hybrid_forces_metric_tables_and_completes_joins() -> None:
    fake_vector = [("table:products", 0.6), ("table:regions", 0.55), ("table:users", 0.5), ("table:channels", 0.4)]
    with (
        patch("app.retrieval.hybrid.embed_query", new=AsyncMock(return_value=[0.0] * 1024)),
        patch("app.retrieval.hybrid.vector_store.search", new=AsyncMock(return_value=fake_vector)),
    ):
        result = await retrieve("上月华东各类目的净销售额", mode="hybrid", top_k=3)
    assert result.mode == "hybrid"
    assert result.metrics == ["净销售额"]
    # 指标口径要求 orders + refunds；products 与 orders 之间要补 order_items
    assert {"orders", "refunds", "products", "regions", "order_items"} <= set(result.tables)
    assert set(result.scores) == set(result.tables)
    assert "order_items.order_id = orders.id" in result.context
