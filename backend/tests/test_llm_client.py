"""测试 app.llm.client：输出解析、prompt 拼装、自修正对话、结果总结与规则桩。全部 mock，不调用真实大模型。"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.config import settings
from app.llm import client as llm_client
from app.llm.client import TODAY, build_time_context, extract_sql, generate_sql, summarize_answer
from app.sql_guard.validator import validate_sql


def _fake_openai(content: str | Exception) -> MagicMock:
    """返回一个可替换 AsyncOpenAI 类的 mock，create() 返回给定内容或抛出给定异常。"""
    instance = MagicMock()
    if isinstance(content, Exception):
        instance.chat.completions.create = AsyncMock(side_effect=content)
    else:
        response = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))])
        instance.chat.completions.create = AsyncMock(return_value=response)
    instance.close = AsyncMock()
    return MagicMock(return_value=instance)


def _sent_messages(fake_cls: MagicMock) -> list[dict]:
    return fake_cls.return_value.chat.completions.create.await_args.kwargs["messages"]


@pytest.fixture()
def with_llm_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "llm_api_key", "test-key")
    monkeypatch.setattr(settings, "llm_base_url", "https://llm.example.com/v1")
    monkeypatch.setattr(settings, "llm_model", "")


@pytest.fixture()
def without_llm_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "llm_api_key", "")


# ===== 输出解析 =====


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("SELECT 1", "SELECT 1"),
        ("SELECT 1;", "SELECT 1"),
        ("```sql\nSELECT id FROM orders;\n```", "SELECT id FROM orders"),
        ("```SQL\nSELECT id FROM orders\n```", "SELECT id FROM orders"),
        ("```\nSELECT id FROM orders\n```", "SELECT id FROM orders"),
        ("```postgresql\nSELECT id FROM orders\n```", "SELECT id FROM orders"),
        (
            "好的，查询如下：\n```sql\nSELECT id\nFROM orders\n```\n这条 SQL 统计了订单。",
            "SELECT id\nFROM orders",
        ),
        ("以下是查询：\nSELECT id FROM orders;\n说明：按订单统计。", "SELECT id FROM orders"),
        ("SELECT id FROM orders\n\n这条查询返回全部订单。", "SELECT id FROM orders"),
        (
            "WITH a AS (SELECT 1 AS x)\nSELECT x FROM a;",
            "WITH a AS (SELECT 1 AS x)\nSELECT x FROM a",
        ),
        (
            "SELECT COUNT(*) AS cnt\nFROM users u JOIN regions r ON u.region_id = r.id\nWHERE r.name = '华东'",
            "SELECT COUNT(*) AS cnt\nFROM users u JOIN regions r ON u.region_id = r.id\nWHERE r.name = '华东'",
        ),
    ],
)
def test_extract_sql(raw: str, expected: str) -> None:
    assert extract_sql(raw) == expected


def test_extract_sql_prefers_sql_fence_over_other_blocks() -> None:
    raw = "思路：\n```text\n先按地区汇总\n```\n```sql\nSELECT 2\n```"
    assert extract_sql(raw) == "SELECT 2"


def test_extract_sql_empty() -> None:
    assert extract_sql("") == ""
    assert extract_sql("   ") == ""


# ===== 时间语义 =====


def test_time_context_uses_half_open_ranges() -> None:
    assert TODAY.isoformat() == "2026-11-24"
    context = build_time_context()
    assert "上月：[2026-10-01, 2026-11-01)" in context
    assert "本月：[2026-11-01, 2026-12-01)" in context
    assert "近 7 天：[2026-11-17, 2026-11-24)" in context
    assert "昨天：[2026-11-23, 2026-11-24)" in context


def test_time_context_follows_given_today() -> None:
    from datetime import date

    context = build_time_context(date(2027, 1, 15))
    assert "上月：[2026-12-01, 2027-01-01)" in context


# ===== 有 key 时调用大模型 =====


async def test_generate_sql_prompt_contains_schema_and_rules(with_llm_key: None) -> None:
    fake_cls = _fake_openai("```sql\nSELECT 1;\n```")
    with patch.object(llm_client, "AsyncOpenAI", fake_cls):
        sql = await generate_sql("上月各地区 GMV", "表 orders：订单表 CTX_MARKER")

    assert sql == "SELECT 1"
    init_kwargs = fake_cls.call_args.kwargs
    assert init_kwargs["timeout"] == 60
    assert init_kwargs["base_url"] == "https://llm.example.com/v1"
    assert init_kwargs["api_key"] == "test-key"

    create_kwargs = fake_cls.return_value.chat.completions.create.await_args.kwargs
    assert create_kwargs["model"] == "deepseek-flash"
    assert create_kwargs["temperature"] == 0

    messages = _sent_messages(fake_cls)
    assert [m["role"] for m in messages] == ["system", "user"]
    system = messages[0]["content"]
    assert "PostgreSQL" in system
    assert "2026-11-24" in system
    assert "左闭右开" in system
    assert "[2026-10-01, 2026-11-01)" in system
    assert "指标口径" in system
    assert "quantity * unit_price" in system
    assert "WITH TIES" in system
    assert "CTX_MARKER" in messages[1]["content"]
    assert "上月各地区 GMV" in messages[1]["content"]
    fake_cls.return_value.close.assert_awaited_once()


async def test_generate_sql_uses_configured_model(with_llm_key: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "llm_model", "deepseek-reasoner")
    fake_cls = _fake_openai("SELECT 1")
    with patch.object(llm_client, "AsyncOpenAI", fake_cls):
        await generate_sql("问题", "上下文")
    assert fake_cls.return_value.chat.completions.create.await_args.kwargs["model"] == "deepseek-reasoner"


async def test_generate_sql_correction_includes_previous_sql_and_error(with_llm_key: None) -> None:
    fake_cls = _fake_openai("SELECT SUM(o.total_amount) AS gmv FROM orders o")
    with patch.object(llm_client, "AsyncOpenAI", fake_cls):
        sql = await generate_sql(
            "GMV 是多少",
            "CTX_MARKER",
            previous_sql="SELECT SUM(o.amount) FROM orders o",
            error='column o.amount does not exist',
        )

    assert sql == "SELECT SUM(o.total_amount) AS gmv FROM orders o"
    messages = _sent_messages(fake_cls)
    assert [m["role"] for m in messages] == ["system", "user", "assistant", "user"]
    assert "CTX_MARKER" in messages[1]["content"]
    assert messages[2]["content"] == "SELECT SUM(o.amount) FROM orders o"
    assert "column o.amount does not exist" in messages[3]["content"]
    assert "修正" in messages[3]["content"]


async def test_generate_sql_error_without_previous_sql(with_llm_key: None) -> None:
    fake_cls = _fake_openai("SELECT 1")
    with patch.object(llm_client, "AsyncOpenAI", fake_cls):
        await generate_sql("问题", "上下文", previous_sql="", error="模型没有返回可识别的 SQL")
    messages = _sent_messages(fake_cls)
    assert [m["role"] for m in messages] == ["system", "user", "user"]


async def test_generate_sql_closes_client_on_error(with_llm_key: None) -> None:
    fake_cls = _fake_openai(TimeoutError("timeout"))
    with patch.object(llm_client, "AsyncOpenAI", fake_cls), pytest.raises(TimeoutError):
        await generate_sql("问题", "上下文")
    fake_cls.return_value.close.assert_awaited_once()


# ===== 结果总结 =====


async def test_summarize_answer_prompt_truncates_to_20_rows(with_llm_key: None) -> None:
    fake_cls = _fake_openai("华东 GMV 最高。")
    columns = ["region_name", "gmv"]
    rows = [[f"地区{i:02d}", i * 100] for i in range(25)]
    with patch.object(llm_client, "AsyncOpenAI", fake_cls):
        answer = await summarize_answer(
            "各地区 GMV", columns, rows, sql="SELECT 1", metrics=["GMV"]
        )

    assert answer == "华东 GMV 最高。"
    messages = _sent_messages(fake_cls)
    system, user = messages[0]["content"], messages[1]["content"]
    assert "具体数字" in system
    assert "编造" in system
    assert "共 25 行" in user
    assert "地区19" in user
    assert "地区20" not in user
    assert "未取消订单" in user
    assert "SELECT 1" in user


async def test_summarize_answer_falls_back_to_template_on_llm_error(with_llm_key: None) -> None:
    fake_cls = _fake_openai(RuntimeError("boom"))
    with patch.object(llm_client, "AsyncOpenAI", fake_cls):
        answer = await summarize_answer("问题", ["a"], [[1]])
    assert "查询到 1 条结果" in answer


async def test_summarize_answer_without_key_uses_template(without_llm_key: None) -> None:
    answer = await summarize_answer("问题", ["region_name", "gmv"], [["华东", 100]])
    assert answer == "查询到 1 条结果：region_name=华东, gmv=100"
    assert await summarize_answer("问题", ["a"], []) == "没有查到符合条件的数据。"


# ===== 规则桩 =====


async def test_stub_gmv_excludes_cancelled(without_llm_key: None) -> None:
    sql = await generate_sql("每个地区的 GMV 是多少", "")
    assert sql is not None
    assert "cancelled" in sql


async def test_stub_order_total_counts_all_orders(without_llm_key: None) -> None:
    sql = await generate_sql("每个地区的订单总额是多少", "")
    assert sql is not None
    assert "cancelled" not in sql


async def test_stub_unmatched_returns_none(without_llm_key: None) -> None:
    assert await generate_sql("今天天气怎么样", "") is None


@pytest.mark.parametrize(
    "question",
    ["每个地区的订单总额是多少", "每个地区的GMV", "各地区销售额", "商品销量排行", "各地区用户数量"],
)
async def test_stub_sql_passes_guard_on_real_schema(without_llm_key: None, question: str) -> None:
    sql = await generate_sql(question, "")
    assert sql is not None
    result = validate_sql(sql, schema_path=settings.schema_description_path)
    assert result.valid, result.error
