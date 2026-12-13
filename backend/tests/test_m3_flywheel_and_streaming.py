"""M3 准确率飞轮（Golden SQL + 反馈校准闭环）与 LangGraph 节点级真流式 SSE 测试。"""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from app.agent.graph import stream_pipeline
from app.config import settings
from app.control_plane import InMemoryControlPlaneRepository, configure_control_plane_repo
from app.main import app
from app.retrieval.hybrid import retrieve
from app.session.store import SessionStore


def _sse_events(text: str) -> list[dict]:
    return [json.loads(line[5:]) for line in text.splitlines() if line.startswith("data:")]


async def test_feedback_to_golden_sql_flywheel_injects_few_shot(monkeypatch) -> None:
    repo = InMemoryControlPlaneRepository(bootstrap_default=True)
    configure_control_plane_repo(repo)
    monkeypatch.setattr(settings, "admin_api_key", "adm-m3")
    monkeypatch.setattr(settings, "auth_enabled", False)

    try:
        with TestClient(app) as client:
            # 1. 业务用户点踩反馈
            fb_resp = client.post(
                "/api/chat/feedback",
                json={
                    "question": "上个月各个渠道的营业额分别是多少",
                    "rating": "down",
                    "sql_text": "SELECT status FROM orders",
                    "comment": "未排除已取消订单",
                },
            )
            assert fb_resp.status_code == 200
            fb_id = fb_resp.json()["id"]
            assert fb_resp.json()["status"] == "pending"

            headers = {"X-Admin-Key": "adm-m3"}
            queue = client.get("/api/admin/feedback?status=pending", headers=headers).json()
            assert any(item["id"] == fb_id for item in queue)

            # 2. 校准 SQL 必须通过 sql_guard（写操作被拒绝）
            bad_approve = client.post(
                f"/api/admin/feedback/{fb_id}/approve",
                headers=headers,
                json={"corrected_sql": "DROP TABLE orders"},
            )
            assert bad_approve.status_code == 400

            # 3. 提交合法校准 SQL，一键发布为 Golden SQL
            good_sql = (
                "SELECT c.name, SUM(o.total_amount) AS revenue "
                "FROM orders o JOIN channels c ON o.channel_id = c.id "
                "WHERE o.status <> 'cancelled' GROUP BY c.name"
            )
            ok_approve = client.post(
                f"/api/admin/feedback/{fb_id}/approve",
                headers=headers,
                json={
                    "corrected_sql": good_sql,
                    "verified_by": "analyst_li",
                    "tables": ["orders", "channels"],
                    "metrics": ["GMV"],
                },
            )
            assert ok_approve.status_code == 200
            golden_id = ok_approve.json()["golden_sql"]["id"]
            assert ok_approve.json()["feedback"]["status"] == "approved"

        # 4. 后续相似问题检索时，Golden SQL 自动作为 Few-shot 注入 Prompt 上下文
        retrieval = await retrieve("上月各渠道营业额是多少", mode="hybrid")
        assert golden_id in retrieval.golden_sql_ids
        assert "参考已验证 SQL" in retrieval.context
        assert "o.status <> 'cancelled'" in retrieval.context
    finally:
        configure_control_plane_repo(None)


async def test_stream_pipeline_yields_realtime_node_status_and_final(monkeypatch) -> None:
    monkeypatch.setattr(settings, "llm_api_key", "test-key")
    fake_retrieval = SimpleNamespace(
        tables=["orders", "regions"],
        metrics=["GMV"],
        context="表 orders",
        scores={"orders": 1.0},
    )
    events: list[tuple[str, dict]] = []
    with (
        patch("app.agent.nodes.schema_retrieve.retrieve", new=AsyncMock(return_value=fake_retrieval)),
        patch(
            "app.agent.nodes.generate_sql.generate_sql",
            new=AsyncMock(return_value="SELECT SUM(total_amount) FROM orders"),
        ),
        patch("app.agent.nodes.execute_sql.execute_query", new=AsyncMock(return_value=(["gmv"], [[888.0]]))),
        patch("app.agent.nodes.answer.summarize_answer", new=AsyncMock(return_value="总金额 888 元。")),
    ):
        async for item in stream_pipeline("查总金额", enable_trace=True):
            events.append(item)

    status_nodes = [payload["node"] for kind, payload in events if kind == "status"]
    assert status_nodes == [
        "intent",
        "schema_retrieve",
        "generate_sql",
        "validate_sql",
        "execute_sql",
        "answer",
    ]
    final_kind, final_state = events[-1]
    assert final_kind == "final"
    assert final_state["answer"] == "总金额 888 元。"
    assert len(final_state["trace"]) == 6


def test_chat_api_stream_progress_emits_status_and_clarification(monkeypatch) -> None:
    async def fake_stream(question: str, **kwargs):
        yield ("status", {"node": "intent", "message": "已识别问数意图…"})
        yield ("status", {"node": "execute_sql", "message": "查询完成…"})
        yield (
            "final",
            {
                "intent": "attribution",
                "answer": "请明确待分析的时间范围。",
                "clarification": {
                    "message": "请明确待分析的时间范围。",
                    "options": ["2026年10月环比归因", "2026年10月同比归因"],
                },
            },
        )

    monkeypatch.setattr("app.api.chat.stream_pipeline", fake_stream)
    monkeypatch.setattr("app.api.chat.get_session_store", lambda: SessionStore())

    with TestClient(app) as client:
        resp = client.post(
            "/api/chat",
            json={"message": "华东 GMV 为什么下降", "stream_progress": True},
        )

    assert resp.status_code == 200
    events = _sse_events(resp.text)
    types = [e["type"] for e in events]
    assert types.count("status") == 3  # 入口 1 条 + 2 个节点实时推送
    assert "clarification" in types
    clar = next(e for e in events if e["type"] == "clarification")
    assert len(clar["options"]) == 2
    assert types[-1] == "done"
