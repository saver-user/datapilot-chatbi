"""测试规则桩能跑通 generate_sql -> validate_sql -> answer 的骨架。

不配置 LLM_API_KEY（默认即为空），mock 掉数据库执行层，保证不依赖真实运行中的 Postgres。
"""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from app.agent.graph import run_pipeline


@pytest.mark.asyncio
async def test_stub_rule_runs_full_pipeline() -> None:
    """命中规则桩的问题应该一路跑到 execute_sql -> answer，并带回结果。"""
    fake_columns = ["region_name", "total_amount"]
    fake_rows = [["华东", 1000], ["华南", 800]]

    with patch(
        "app.agent.nodes.execute_sql.execute_query",
        new=AsyncMock(return_value=(fake_columns, fake_rows)),
    ):
        result = await run_pipeline("每个地区的订单总额是多少")

    assert result["sql"] is not None
    assert result["sql_valid"] is True
    assert result["columns"] == fake_columns
    assert result["rows"] == fake_rows
    assert result.get("error") is None
    assert "answer" in result and result["answer"]


@pytest.mark.asyncio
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
