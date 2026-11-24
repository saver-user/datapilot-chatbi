"""测试规则桩能跑通 schema_retrieve -> generate_sql -> validate_sql -> execute_sql -> answer 的骨架。

强制不配置 LLM_API_KEY，mock 掉检索与数据库执行层，保证不依赖 Ollama / pgvector / Postgres。
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.agent.graph import run_pipeline
from app.config import settings


@pytest.fixture(autouse=True)
def stub_env(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "llm_api_key", "")
    fake_result = SimpleNamespace(
        tables=["orders", "regions"], metrics=["订单总额"], context="表 orders", scores={}
    )
    with patch(
        "app.agent.nodes.schema_retrieve.retrieve", new=AsyncMock(return_value=fake_result)
    ) as fake_retrieve:
        yield fake_retrieve


async def test_stub_rule_runs_full_pipeline(stub_env: AsyncMock) -> None:
    """命中规则桩的问题应该一路跑到 execute_sql -> answer，并带回结果。"""
    fake_columns = ["region_name", "total_amount"]
    fake_rows = [["华东", 1000], ["华南", 800]]

    with patch(
        "app.agent.nodes.execute_sql.execute_query",
        new=AsyncMock(return_value=(fake_columns, fake_rows)),
    ):
        result = await run_pipeline("每个地区的订单总额是多少")

    stub_env.assert_awaited_once_with("每个地区的订单总额是多少")
    assert result["retrieved_tables"] == ["orders", "regions"]
    assert result["retrieved_metrics"] == ["订单总额"]
    assert result["schema_context"] == "表 orders"
    assert result["sql"] is not None
    assert result["sql_valid"] is True
    assert result["columns"] == fake_columns
    assert result["rows"] == fake_rows
    assert result.get("error") is None
    assert result["attempts"] == [{"sql": result["sql"], "stage": "execute", "error": None}]
    assert "answer" in result and result["answer"]


async def test_unmatched_question_short_circuits_with_friendly_error() -> None:
    """规则桩匹配不到的问题应该直接给出"未配置大模型"的友好提示，不应该尝试执行 SQL。"""
    with patch(
        "app.agent.nodes.execute_sql.execute_query",
        new=AsyncMock(side_effect=AssertionError("不应该执行 SQL")),
    ):
        result = await run_pipeline("今天天气怎么样")

    assert result.get("sql") is None
    assert result.get("error")
    assert "answer" in result and "无法回答" in result["answer"]


async def test_retrieval_failure_does_not_break_pipeline(stub_env: AsyncMock) -> None:
    stub_env.side_effect = RuntimeError("检索挂了")
    with patch(
        "app.agent.nodes.execute_sql.execute_query",
        new=AsyncMock(return_value=(["a"], [[1]])),
    ):
        result = await run_pipeline("每个地区的订单总额是多少")

    assert result["retrieved_tables"] == []
    assert result["schema_context"] == ""
    assert result["rows"] == [[1]]
