"""测试自修正链路与 /api/chat 的 SSE 事件顺序。检索、大模型、数据库全部 mock。"""

from __future__ import annotations

import datetime
import json
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import asyncpg
import pytest
from fastapi.testclient import TestClient

from app.agent.graph import run_pipeline
from app.agent.nodes.routing import MAX_RETRIES
from app.config import settings
from app.llm import client as llm_client
from app.main import app

BAD_SQL = "SELECT r.name AS region_name, SUM(o.amount) AS gmv FROM orders o JOIN regions r ON o.region_id = r.id GROUP BY r.name"
GOOD_SQL = (
    "SELECT r.name AS region_name, SUM(o.total_amount) FILTER (WHERE o.status <> 'cancelled') AS gmv "
    "FROM orders o JOIN regions r ON o.region_id = r.id GROUP BY r.name"
)
FAKE_RETRIEVAL = SimpleNamespace(
    tables=["orders", "regions"],
    metrics=["GMV"],
    context="表 orders：订单表 CTX_MARKER",
    scores={"orders": 0.9, "regions": 0.5},
)


def _undefined_column() -> asyncpg.PostgresError:
    return asyncpg.exceptions.UndefinedColumnError("column o.amount does not exist")


@pytest.fixture()
def fake_retrieve():
    with patch(
        "app.agent.nodes.schema_retrieve.retrieve", new=AsyncMock(return_value=FAKE_RETRIEVAL)
    ) as mock:
        yield mock


@pytest.fixture()
def with_llm_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "llm_api_key", "test-key")


@pytest.fixture()
def without_llm_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "llm_api_key", "")


async def test_execute_error_is_corrected_on_second_attempt(fake_retrieve, with_llm_key) -> None:
    generate = AsyncMock(side_effect=[BAD_SQL, GOOD_SQL])
    execute = AsyncMock(side_effect=[_undefined_column(), (["region_name", "gmv"], [["华东", 100]])])
    summarize = AsyncMock(return_value="华东 GMV 为 100 元。")

    with (
        patch("app.agent.nodes.generate_sql.generate_sql", new=generate),
        patch("app.agent.nodes.execute_sql.execute_query", new=execute),
        patch("app.agent.nodes.answer.summarize_answer", new=summarize),
    ):
        result = await run_pipeline("各地区 GMV")

    assert generate.await_count == 2
    first_call, second_call = generate.await_args_list
    assert first_call.args == ("各地区 GMV", FAKE_RETRIEVAL.context)
    assert first_call.kwargs == {"previous_sql": None, "error": None}
    assert "o.amount" in second_call.kwargs["previous_sql"]
    assert "column o.amount does not exist" in second_call.kwargs["error"]
    assert second_call.args[1] == FAKE_RETRIEVAL.context

    attempts = result["attempts"]
    assert len(attempts) == 2
    assert attempts[0]["stage"] == "execute" and "o.amount" in attempts[0]["error"]
    assert attempts[1]["error"] is None
    assert result["retries"] == 1
    assert result["rows"] == [["华东", 100]]
    assert result.get("error") is None and result.get("sql_error") is None
    assert result["answer"] == "华东 GMV 为 100 元。"
    assert "total_amount" in result["sql"]

    summarize.assert_awaited_once()
    assert summarize.await_args.kwargs["metrics"] == ["GMV"]
    assert summarize.await_args.kwargs["sql"] == result["sql"]


async def test_validation_error_is_corrected(fake_retrieve, with_llm_key) -> None:
    generate = AsyncMock(side_effect=["SELECT * FROM meta.schema_embeddings", GOOD_SQL])
    execute = AsyncMock(return_value=(["region_name", "gmv"], [["华东", 100]]))

    with (
        patch("app.agent.nodes.generate_sql.generate_sql", new=generate),
        patch("app.agent.nodes.execute_sql.execute_query", new=execute),
        patch("app.agent.nodes.answer.summarize_answer", new=AsyncMock(return_value="ok")),
    ):
        result = await run_pipeline("各地区 GMV")

    assert generate.await_count == 2
    assert execute.await_count == 1
    assert result["attempts"][0]["stage"] == "validate"
    assert "meta.schema_embeddings" in generate.await_args_list[1].kwargs["error"]
    assert generate.await_args_list[1].kwargs["previous_sql"] == "SELECT * FROM meta.schema_embeddings"
    assert result["answer"] == "ok"


async def test_empty_llm_output_is_retried(fake_retrieve, with_llm_key) -> None:
    generate = AsyncMock(side_effect=["", GOOD_SQL])
    with (
        patch("app.agent.nodes.generate_sql.generate_sql", new=generate),
        patch("app.agent.nodes.execute_sql.execute_query", new=AsyncMock(return_value=(["a"], [[1]]))),
        patch("app.agent.nodes.answer.summarize_answer", new=AsyncMock(return_value="ok")),
    ):
        result = await run_pipeline("各地区 GMV")

    assert generate.await_count == 2
    assert result["answer"] == "ok"


async def test_gives_friendly_error_after_retry_limit(fake_retrieve, with_llm_key) -> None:
    generate = AsyncMock(return_value=BAD_SQL)
    execute = AsyncMock(side_effect=_undefined_column())
    summarize = AsyncMock(side_effect=AssertionError("失败时不应总结结果"))

    with (
        patch("app.agent.nodes.generate_sql.generate_sql", new=generate),
        patch("app.agent.nodes.execute_sql.execute_query", new=execute),
        patch("app.agent.nodes.answer.summarize_answer", new=summarize),
    ):
        result = await run_pipeline("各地区 GMV")

    assert generate.await_count == MAX_RETRIES + 1 == 3
    assert execute.await_count == 3
    assert len(result["attempts"]) == 3
    assert all(a["error"] for a in result["attempts"])
    assert result["retries"] == MAX_RETRIES
    assert "column o.amount does not exist" in result["sql_error"]
    assert "无法回答" in result["answer"]
    assert f"已自动修正 {MAX_RETRIES} 次" in result["answer"]


async def test_no_key_and_stub_miss_does_not_retry(fake_retrieve, without_llm_key) -> None:
    generate = AsyncMock(wraps=llm_client.generate_sql)
    execute = AsyncMock(side_effect=AssertionError("不应该执行 SQL"))

    with (
        patch("app.agent.nodes.generate_sql.generate_sql", new=generate),
        patch("app.agent.nodes.execute_sql.execute_query", new=execute),
    ):
        result = await run_pipeline("今天天气怎么样")

    assert generate.await_count == 1
    assert result.get("sql") is None
    assert "未配置大模型" in result["error"]
    assert "无法回答" in result["answer"]
    assert result["attempts"] == []


async def test_no_key_stub_hit_db_error_does_not_retry(fake_retrieve, without_llm_key) -> None:
    generate = AsyncMock(wraps=llm_client.generate_sql)
    execute = AsyncMock(side_effect=_undefined_column())

    with (
        patch("app.agent.nodes.generate_sql.generate_sql", new=generate),
        patch("app.agent.nodes.execute_sql.execute_query", new=execute),
    ):
        result = await run_pipeline("每个地区的订单总额是多少")

    assert generate.await_count == 1
    assert execute.await_count == 1
    assert "无法回答" in result["answer"]
    assert "o.amount" in result["answer"]


async def test_llm_call_failure_ends_with_friendly_error(fake_retrieve, with_llm_key) -> None:
    generate = AsyncMock(side_effect=TimeoutError("request timed out"))
    execute = AsyncMock(side_effect=AssertionError("不应该执行 SQL"))

    with (
        patch("app.agent.nodes.generate_sql.generate_sql", new=generate),
        patch("app.agent.nodes.execute_sql.execute_query", new=execute),
    ):
        result = await run_pipeline("各地区 GMV")

    assert generate.await_count == 1
    assert "调用大模型生成 SQL 失败" in result["error"]
    assert "无法回答" in result["answer"]


async def test_db_connection_failure_is_not_retried(fake_retrieve, with_llm_key) -> None:
    generate = AsyncMock(return_value=GOOD_SQL)
    execute = AsyncMock(side_effect=ConnectionRefusedError("connection refused"))

    with (
        patch("app.agent.nodes.generate_sql.generate_sql", new=generate),
        patch("app.agent.nodes.execute_sql.execute_query", new=execute),
    ):
        result = await run_pipeline("各地区 GMV")

    assert generate.await_count == 1
    assert "connection refused" in result["error"]
    assert "无法回答" in result["answer"]


# ===== /api/chat SSE =====


def _post_chat(message: str) -> list[dict]:
    with TestClient(app) as client:
        response = client.post("/api/chat", json={"message": message})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    events = []
    for block in response.text.split("\n\n"):
        block = block.strip()
        if block:
            assert block.startswith("data: ")
            events.append(json.loads(block[len("data: "):]))
    return events


def test_chat_sse_event_order_on_success(fake_retrieve, with_llm_key) -> None:
    rows = [["华东", Decimal("1234.50"), datetime.date(2026, 10, 1)]]
    with (
        patch("app.agent.nodes.generate_sql.generate_sql", new=AsyncMock(return_value=GOOD_SQL)),
        patch(
            "app.agent.nodes.execute_sql.execute_query",
            new=AsyncMock(return_value=(["region_name", "gmv", "month"], rows)),
        ),
        patch("app.agent.nodes.answer.summarize_answer", new=AsyncMock(return_value="华东 GMV 1234.50 元")),
    ):
        events = _post_chat("上月各地区 GMV")

    assert [e["type"] for e in events] == ["retrieval", "sql", "result", "answer", "done"]
    assert events[0] == {"type": "retrieval", "tables": ["orders", "regions"], "metrics": ["GMV"]}
    assert "LIMIT 200" in events[1]["sql"]
    assert events[2]["rows"] == [["华东", 1234.5, "2026-10-01"]]
    assert events[3]["content"] == "华东 GMV 1234.50 元"


def test_chat_sse_event_order_on_failure(fake_retrieve, with_llm_key) -> None:
    with (
        patch("app.agent.nodes.generate_sql.generate_sql", new=AsyncMock(return_value=BAD_SQL)),
        patch("app.agent.nodes.execute_sql.execute_query", new=AsyncMock(side_effect=_undefined_column())),
    ):
        events = _post_chat("各地区 GMV")

    assert [e["type"] for e in events] == ["retrieval", "sql", "error", "answer", "done"]
    assert "o.amount" in events[2]["message"]


def test_chat_sse_without_llm_unmatched(fake_retrieve, without_llm_key) -> None:
    events = _post_chat("今天天气怎么样")
    assert [e["type"] for e in events] == ["retrieval", "error", "answer", "done"]
