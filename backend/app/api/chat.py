"""对话路由：POST /api/chat，以 SSE 形式依次推送 retrieval / sql / result / answer / done 事件。

v1 不要求真正的逐 token 流式生成：后端把整条链路跑完后，依次把各事件发出去即可。
"""

from __future__ import annotations

import datetime
import json
from collections.abc import AsyncIterator
from decimal import Decimal

from fastapi import APIRouter
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app.agent.graph import run_pipeline

router = APIRouter()


class ChatRequest(BaseModel):
    """POST /api/chat 的请求体。"""

    message: str
    session_id: str | None = None


def _json_default(value: object) -> object:
    """数据库查询结果里常见的 Decimal/date/datetime 不能直接被 json 序列化，这里转成基础类型。"""
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (datetime.date, datetime.datetime)):
        return value.isoformat()
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


def _sse_event(payload: dict) -> str:
    """把一个事件 payload 序列化成约定的 SSE 格式："data: <JSON>\n\n"。"""
    return f"data: {json.dumps(payload, ensure_ascii=False, default=_json_default)}\n\n"


async def _event_stream(message: str) -> AsyncIterator[str]:
    """跑完整条 Agent 链路后，依次产出 retrieval / sql / result / answer / error / done 事件。"""
    try:
        state = await run_pipeline(message)
    except Exception as exc:  # noqa: BLE001 - 兜底捕获，避免链路外异常导致流中断无提示
        yield _sse_event({"type": "error", "message": f"处理问题时发生意外错误：{exc}"})
        yield _sse_event({"type": "done"})
        return

    tables = state.get("retrieved_tables")
    if tables is not None:
        yield _sse_event(
            {
                "type": "retrieval",
                "tables": list(tables),
                "metrics": list(state.get("retrieved_metrics") or []),
            }
        )

    sql = state.get("sql")
    if sql:
        yield _sse_event({"type": "sql", "sql": sql})

    error = state.get("error") or state.get("sql_error")
    if error:
        yield _sse_event({"type": "error", "message": error})
    else:
        columns = state.get("columns") or []
        rows = state.get("rows") or []
        if columns or rows:
            yield _sse_event({"type": "result", "columns": columns, "rows": rows})

    answer = state.get("answer")
    if answer:
        yield _sse_event({"type": "answer", "content": answer})

    yield _sse_event({"type": "done"})


@router.post("/api/chat")
async def chat(request: ChatRequest) -> StreamingResponse:
    """接收一条用户消息，返回 SSE 流式响应。"""
    return StreamingResponse(
        _event_stream(request.message),
        media_type="text/event-stream",
    )
