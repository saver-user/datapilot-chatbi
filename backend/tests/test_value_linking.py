"""测试值链接：取值匹配规则、候选列选择、混合检索中的补表与上下文、数据库不可用时静默跳过。"""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from app.config import settings
from app.retrieval import retrieve, value_linking
from app.retrieval.catalog import get_catalog, protected_phrases
from app.retrieval.value_linking import ValueIndex, ValueRef, get_value_index, text_columns

_REFS = [
    ValueRef("regions", "name", "华东"),
    ValueRef("regions", "name", "华南"),
    ValueRef("products", "name", "智能手表"),
    ValueRef("products", "name", "智能手环"),
    ValueRef("products", "name", "降噪蓝牙耳机"),
    ValueRef("products", "category", "数码"),
    ValueRef("promotions", "name", "华南夏日会员日"),
    ValueRef("promotions", "name", "国庆秒杀"),
    ValueRef("promotions", "promo_type", "秒杀"),
    ValueRef("promotions", "promo_type", "折扣"),
    ValueRef("channels", "name", "APP"),
    ValueRef("orders", "status", "x"),
]


@pytest.fixture()
def enable_linking(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "value_linking_enabled", True)


def test_exact_values_link_to_table_and_column() -> None:
    links = ValueIndex(_REFS).link("智能手表在华东仓10月每天还剩多少库存")
    assert [(l.mention, l.exact) for l in links] == [("智能手表", True), ("华东", True)]
    assert links[0].refs == (ValueRef("products", "name", "智能手表"),)
    assert "products.name = '智能手表'" in links[0].describe()


def test_shorter_value_inside_longer_value_is_dropped() -> None:
    links = ValueIndex(_REFS).link("华南夏日会员日带来了多少订单，参加国庆秒杀的呢")
    mentions = [l.mention for l in links]
    assert mentions == ["华南夏日会员日", "国庆秒杀"]


def test_case_insensitive_and_single_char_values_ignored() -> None:
    links = ValueIndex(_REFS).link("app 渠道的 x 订单")
    assert [l.mention for l in links] == ["app"]


def test_enum_value_inside_domain_phrase_is_not_linked() -> None:
    question = "国庆秒杀活动是从哪天开始、哪天结束的，折扣力度是多少？"
    links = ValueIndex(_REFS).link(
        question,
        ["国庆", "秒杀", "折扣", "力度"],
        skip_words=set(),
        protected_phrases=protected_phrases(),
    )
    assert "折扣" not in [l.mention for l in links]
    assert any(l.mention == "国庆秒杀" for l in links)


def test_domain_phrase_does_not_hide_standalone_value() -> None:
    links = ValueIndex(_REFS).link(
        "折扣活动有哪些", ["折扣"], skip_words=set(), protected_phrases=protected_phrases()
    )
    assert [l.mention for l in links] == ["折扣"]


def test_partial_match_from_tokens() -> None:
    links = ValueIndex(_REFS).link("耳机上个月卖了多少", ["耳机", "上个月", "11"], skip_words=set())
    assert len(links) == 1
    assert not links[0].exact
    assert links[0].refs == (ValueRef("products", "name", "降噪蓝牙耳机"),)
    assert "可能对应" in links[0].describe()


def test_partial_match_skips_domain_words_numbers_and_covered_tokens() -> None:
    index = ValueIndex(_REFS)
    assert index.link("会员等级分布", ["会员"], skip_words={"会员"}) == []
    assert index.link("11月的订单", ["11"], skip_words=set()) == []
    links = index.link("智能手表库存", ["智能", "手表"], skip_words=set())
    assert [l.mention for l in links] == ["智能手表"]


def test_partial_match_keeps_longest_overlapping_token() -> None:
    links = ValueIndex([ValueRef("products", "name", "阳澄湖大闸蟹券")]).link(
        "大闸蟹卖了多少", ["大闸", "大闸蟹"], skip_words=set()
    )
    assert [l.mention for l in links] == ["大闸蟹"]


def test_partial_match_with_too_many_candidates_is_ignored() -> None:
    refs = [ValueRef("products", "name", f"礼盒{i}") for i in range(10)]
    assert ValueIndex(refs).link("礼盒卖得怎么样", ["礼盒"], skip_words=set()) == []


def test_text_columns_skip_keys_and_numeric_columns() -> None:
    cols = set(text_columns(get_catalog()))
    assert {("products", "name"), ("products", "category"), ("promotions", "name"), ("regions", "name")} <= cols
    assert ("orders", "region_id") not in cols
    assert ("products", "price") not in cols
    assert ("users", "id") not in cols


async def test_disabled_by_setting_returns_none() -> None:
    assert await get_value_index(get_catalog()) is None


async def test_database_down_is_skipped_and_not_retried_immediately(enable_linking: None) -> None:
    loader = AsyncMock(side_effect=OSError("db down"))
    with patch.object(value_linking, "load_values", loader):
        assert await get_value_index(get_catalog()) is None
        assert await get_value_index(get_catalog()) is None
    assert loader.await_count == 1


async def test_index_is_cached(enable_linking: None) -> None:
    loader = AsyncMock(return_value=_REFS)
    with patch.object(value_linking, "load_values", loader):
        first = await get_value_index(get_catalog())
        second = await get_value_index(get_catalog())
    assert first is second
    assert loader.await_count == 1


async def test_hybrid_adds_linked_table_and_context(enable_linking: None) -> None:
    fake_vector = [("table:inventory", 0.7), ("table:regions", 0.6), ("table:orders", 0.5), ("table:order_items", 0.4)]
    with (
        patch.object(value_linking, "load_values", AsyncMock(return_value=_REFS)),
        patch("app.retrieval.hybrid.embed_query", new=AsyncMock(return_value=[0.0] * 1024)),
        patch("app.retrieval.hybrid.vector_store.search", new=AsyncMock(return_value=fake_vector)),
    ):
        result = await retrieve("智能手表在华东仓10月每天还剩多少库存", mode="hybrid")
    assert {"inventory", "products", "regions"} <= set(result.tables)
    assert "问题中提到的取值" in result.context
    assert "products.name = '智能手表'" in result.context
    assert result.values and "智能手表" in result.values[0]


async def test_hybrid_without_value_index_has_no_value_section() -> None:
    with patch("app.retrieval.hybrid.embed_query", new=AsyncMock(side_effect=OSError("down"))):
        result = await retrieve("智能手表在华东仓10月每天还剩多少库存", mode="hybrid")
    assert "问题中提到的取值" not in result.context
    assert result.values == []
