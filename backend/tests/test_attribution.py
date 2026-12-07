"""Regression tests for attribution correctness and safe failure paths."""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from app.agent.graph import run_pipeline
from app.attribution.service import Plan, attribution_node, breakdown, build_queries, make_report, parse_plan
from app.config import settings
from app.main import app
from app.sql_guard.validator import validate_sql


@pytest.mark.parametrize("month", ["2026年10月", "2026-10", "2026/10"])
def test_explicit_month(month):
    plan = parse_plan(f"{month}华东 GMV 为什么下降？按类目和渠道拆开看", today=date(2026, 11, 30))
    assert plan == Plan(date(2026, 10, 1), date(2026, 11, 1), date(2026, 9, 1), "华东")


@pytest.mark.parametrize("word", ["上月", "上个月"])
def test_relative_month_at_year_boundary(word):
    plan = parse_plan(f"{word}全国销售额为什么下降", today=date(2026, 1, 2))
    assert plan.start == date(2025, 12, 1)
    assert plan.baseline == date(2025, 11, 1)


@pytest.mark.parametrize("question", [
    "华东 GMV 为什么下降", "2026年11月 GMV 为什么下降", "2026年10月 GMV 同比为什么下降",
    "2026年10月净销售额为什么下降", "2026年10月华东华南 GMV 为什么下降",
    "2026年10月华东 APP GMV 为什么下降", "2026年10月华东数码 GMV 为什么下降",
    "2026年10月金卡会员 GMV 为什么下降", "2026年10月 GMV 和订单量为什么下降",
    "2026年10月和2026年9月 GMV 为什么下降", "2026年10月8日 GMV 为什么下降",
    "2026-10-08 GMV 为什么下降", "去年10月 GMV 为什么下降",
    "2026年10月华中 GMV 为什么下降", "2026年10月 exclude cancelled GMV 归因",
])
def test_unsupported_scope_requires_clarification(question):
    with pytest.raises(ValueError):
        parse_plan(question, today=date(2026, 11, 30))


def test_all_queries_pass_ast_guard_and_preserve_scope():
    queries = build_queries(Plan(date(2026, 10, 1), date(2026, 11, 1), date(2026, 9, 1), "华东"))
    assert len(queries) == 6
    for stage, sql in queries:
        assert "r.name = '华东'" in sql
        result = validate_sql(sql, schema_path=settings.schema_description_path)
        assert result.valid, (stage, result.error)
    category_sql = dict(queries)["category"]
    assert "oi.quantity * oi.unit_price" in category_sql
    assert "SUM(o.total_amount)" not in category_sql


def test_arithmetic_handles_offsets_new_segments_and_zero_denominators():
    rows = [
        {"period": "baseline", "dimension": "A", "gmv": Decimal("100")},
        {"period": "current", "dimension": "A", "gmv": Decimal("40")},
        {"period": "current", "dimension": "B", "gmv": Decimal("10")},
    ]
    result = breakdown(rows, Decimal("-50"))
    assert result[0]["contribution_pct"] == 120
    assert result[1]["contribution_pct"] == -20
    assert result[1]["change_pct"] is None
    assert sum(row["contribution_pct"] for row in result) == 100
    assert all(row["contribution_pct"] is None for row in breakdown(rows, Decimal(0)))


@pytest.fixture
def results():
    return [
        (["period", "gmv", "orders"], [["baseline", Decimal("100"), 2], ["current", Decimal("50"), 1]]),
        (["period", "dimension", "gmv"], [["baseline", "数码", Decimal("100")], ["current", "数码", Decimal("50")]]),
        (["period", "dimension", "gmv"], [["baseline", "APP", Decimal("100")], ["current", "APP", Decimal("50")]]),
        (["period", "dimension", "stockout_days", "snapshots"], [["baseline", "数码", 0, 30], ["current", "数码", 10, 31]]),
        (["period", "dimension", "visitors"], [["baseline", "APP", 1000], ["current", "APP", 600]]),
        (["source", "first_date", "last_date", "observed_days"], [["orders", date(2026, 9, 1), date(2026, 10, 31), 61], ["inventory", date(2026, 9, 1), date(2026, 10, 31), 61], ["traffic", date(2026, 9, 1), date(2026, 10, 31), 61]]),
    ]


async def test_graph_uses_guarded_snapshot_queries_and_returns_evidence(results):
    with patch("app.attribution.service.execute_queries", new=AsyncMock(return_value=results)) as execute:
        state = await run_pipeline("2026年10月华东 GMV 为什么下降？")
    assert state["intent"] == "attribution"
    execute.assert_awaited_once()
    assert len(execute.call_args.args[0]) == 6
    report = state["attribution"]
    assert report["delta"] == -50
    assert report["change_pct"] == -50
    assert {signal["kind"] for signal in report["signals"]} == {"inventory", "traffic"}
    assert len(report["evidence"]) == 6
    assert "不能证明因果" in state["answer"]
    assert "非跨日去重" in state["answer"]


async def test_ambiguous_question_does_not_query_database():
    with patch("app.attribution.service.execute_queries", new=AsyncMock()) as execute:
        result = await attribution_node({"question": "华东 GMV 为什么下降"})
    execute.assert_not_awaited()
    assert "明确待分析月份" in result["answer"]
    assert "attribution" not in result


@pytest.mark.parametrize("failure", [RuntimeError("secret-internal-host"), TimeoutError()])
async def test_query_failure_does_not_publish_conclusions_or_internals(failure):
    with patch("app.attribution.service.execute_queries", new=AsyncMock(side_effect=failure)):
        result = await attribution_node({"question": "2026年10月华东 GMV 为什么下降"})
    assert "attribution" not in result
    assert result["error"]
    assert "secret-internal-host" not in result["answer"]


async def test_blocked_sql_is_never_executed():
    from app.sql_guard.validator import ValidationResult
    with patch("app.attribution.service.validate_sql", return_value=ValidationResult(valid=False)), patch("app.attribution.service.execute_queries", new=AsyncMock()) as execute:
        result = await attribution_node({"question": "2026年10月华东 GMV 为什么下降"})
    execute.assert_not_awaited()
    assert "安全校验" in result["error"]


@pytest.mark.parametrize("issue", ["missing_period", "unbalanced", "truncated", "coverage_gap"])
async def test_incomplete_evidence_is_flagged(results, issue):
    if issue == "missing_period":
        results[0][1].pop()
    elif issue == "unbalanced":
        results[1][1][0][2] = Decimal("101")
    elif issue == "truncated":
        results[1][1][:] = results[1][1] * 100
    else:
        results[-1][1][0][-1] = 40
    with patch("app.attribution.service.execute_queries", new=AsyncMock(return_value=results)):
        state = await run_pipeline("2026年10月华东 GMV 为什么下降")
    if issue == "coverage_gap":
        assert any("观测日期未覆盖" in w for w in state["attribution"]["warnings"])
    else:
        assert state["error"]
        assert "attribution" not in state


async def test_snapshot_executor_bounds():
    from app.db.connection import execute_queries
    for queries in ([], ["SELECT 1"] * 7):
        with pytest.raises(ValueError):
            await execute_queries(queries)


def test_chat_sse_exposes_evidence_before_answer(results):
    with patch("app.attribution.service.execute_queries", new=AsyncMock(return_value=results)):
        with TestClient(app) as client:
            response = client.post("/api/chat", json={"message": "2026年10月华东 GMV 为什么下降"})
    assert response.status_code == 200
    assert response.text.index('"type": "attribution"') < response.text.index('"type": "answer"')
    assert '"type": "done"' in response.text
    assert '"stage": "coverage"' in response.text


@pytest.mark.parametrize("message", ["", "  ", "x" * 4001])
def test_request_size_and_empty_input_are_rejected(message):
    with TestClient(app) as client:
        response = client.post("/api/chat", json={"message": message})
    assert response.status_code == 422


async def test_snapshot_is_readonly_repeatable_read_and_sets_timeout():
    from types import SimpleNamespace
    from unittest.mock import MagicMock, call
    from app.db.connection import execute_queries
    stmt = MagicMock()
    stmt.get_attributes.return_value = [SimpleNamespace(name="value")]
    stmt.fetch = AsyncMock(return_value=[{"value": 1}])
    conn = MagicMock()
    conn.prepare = AsyncMock(return_value=stmt)
    conn.execute = AsyncMock()
    pool = MagicMock()
    pool.acquire.return_value.__aenter__.return_value = conn
    with patch("app.db.connection._get_pool", new=AsyncMock(return_value=pool)):
        result = await execute_queries(["SELECT 1", "SELECT 2"])
    conn.transaction.assert_called_once_with(isolation="repeatable_read", readonly=True)
    conn.execute.assert_awaited_once_with("SET LOCAL statement_timeout = 5000")
    assert conn.prepare.await_args_list == [call("SELECT 1"), call("SELECT 2")]
    assert result == [(["value"], [[1]]), (["value"], [[1]])]


def test_growth_question_does_not_invent_a_decline_premise(results):
    from app.attribution.service import render_report
    evidence = [{"stage": stage, "columns": cols, "rows": rows} for (stage, _), (cols, rows) in zip(build_queries(Plan(date(2026, 10, 1), date(2026, 11, 1), date(2026, 9, 1))), results)]
    for step in evidence:
        for row in step["rows"]:
            if row[0] in ("baseline", "current"):
                row[0] = "current" if row[0] == "baseline" else "baseline"
    report = make_report(Plan(date(2026, 10, 1), date(2026, 11, 1), date(2026, 9, 1)), evidence)
    assert report["delta"] == 50
    assert "下降前提不成立" not in render_report(report, question="GMV 为什么上涨")
    assert "下降前提不成立" in render_report(report, question="GMV 为什么下降")
