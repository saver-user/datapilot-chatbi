"""对话路由：POST /api/chat，以 SSE 形式推送 trace / retrieval / sql / result / attribution / answer / done。

v1 不要求真正的逐 token 流式生成：后端把整条链路跑完后，依次把各事件发出去即可。
本层负责横切关注点：鉴权、注入检测、会话记忆、租户策略与审计；Agent 链路保持纯粹。
"""

from __future__ import annotations

import datetime
import json
import time
from collections.abc import AsyncIterator
from decimal import Decimal

from fastapi import APIRouter, Header, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.agent.graph import run_pipeline, stream_pipeline
from app.config import settings
from app.observability.tracing import trace_payload
from app.security.audit import AuditRecord, get_audit_logger
from app.security.auth import AuthContext, resolve_access_policy, resolve_auth, tenant_policy_prompt
from app.security.injection import detect_injection
from app.session.context import resolve_question
from app.session.store import SessionStore, SessionTurn, get_session_store

router = APIRouter()


class ChatRequest(BaseModel):
    """POST /api/chat 的请求体。"""

    message: str = Field(min_length=1, max_length=4000, pattern=r"\S")
    session_id: str | None = Field(default=None, max_length=128)
    # 仅在未启用鉴权时作为租户上下文来源；启用鉴权时以 API Key 绑定为准。
    tenant_id: str | None = Field(default=None, max_length=64)
    # 按需开启节点追踪事件；默认关闭以保持既有 SSE 事件序列不变。
    include_trace: bool = False
    # M1 商业化扩展字段：可选工作空间与数据源 ID，默认兼容既有单库行为。
    workspace_id: str = Field(default="default", max_length=64)
    datasource_id: str | None = Field(default=None, max_length=64)
    # M3：按需开启 LangGraph 节点级真流式进度推送（默认关闭以保持既有 SSE 契约不变）。
    stream_progress: bool = False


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


def _blocked_stream(reason: str) -> AsyncIterator[str]:
    async def stream() -> AsyncIterator[str]:
        # 对终端用户只给通用提示，不回显命中的规则细节。
        yield _sse_event({"type": "error", "message": "该问题未通过安全校验，请换一种表述。"})
        yield _sse_event({"type": "done"})

    return stream()


async def _event_stream(
    message: str,
    *,
    session_id: str | None,
    auth: AuthContext,
    store: SessionStore,
    include_trace: bool = False,
    workspace_id: str = "default",
    datasource_id: str | None = None,
    stream_progress: bool = False,
) -> AsyncIterator[str]:
    """跑完整条 Agent 链路（支持节点级真流式进度推送），依次产出各事件，并落会话与审计。"""
    started = time.perf_counter()
    state: dict = {}
    history: list[SessionTurn] = []
    resolved = None
    strict_privacy = settings.strict_privacy_mode
    dialect = settings.default_dialect
    try:
        if session_id:
            history = await store.history(session_id)
        resolved = resolve_question(message, history)
        access_policy = await resolve_access_policy(
            auth, workspace_id=workspace_id, role=auth.role
        )
        if datasource_id:
            from app.control_plane.repository import get_control_plane_repo

            ds = await get_control_plane_repo().get_datasource(datasource_id)
            if ds is not None:
                dialect = ds.dialect
        pipeline_kwargs: dict[str, object] = {
            "context_block": resolved.prompt_block(),
            "policy_context": tenant_policy_prompt(auth.tenant_id),
            "stub_query": resolved.stub_query,
            "enable_trace": include_trace,
        }
        if workspace_id and workspace_id != "default":
            pipeline_kwargs["workspace_id"] = workspace_id
        if access_policy is not None:
            pipeline_kwargs["access_policy"] = access_policy
        if dialect != settings.default_dialect:
            pipeline_kwargs["dialect"] = dialect
        if datasource_id:
            pipeline_kwargs["datasource_id"] = datasource_id
        if strict_privacy:
            pipeline_kwargs["strict_privacy_mode"] = True

        if stream_progress:
            yield _sse_event({"type": "status", "message": "正在理解业务问题并调度分析链路…"})
            async for kind, payload in stream_pipeline(message, **pipeline_kwargs):
                if kind == "status":
                    yield _sse_event({"type": "status", "message": payload["message"]})
                elif kind == "final":
                    state = payload
        else:
            state = await run_pipeline(message, **pipeline_kwargs)
    except Exception as exc:  # noqa: BLE001 - 兜底捕获，避免链路外异常导致流中断无提示
        yield _sse_event({"type": "error", "message": f"处理问题时发生意外错误：{exc}"})
        yield _sse_event({"type": "done"})
        await get_audit_logger().log(
            AuditRecord(
                question=message,
                session_id=session_id,
                tenant_id=auth.tenant_id,
                user_id=auth.user_id,
                workspace_id=workspace_id,
                datasource_id=datasource_id,
                intent="error",
                privacy_mode=strict_privacy,
                duration_ms=round((time.perf_counter() - started) * 1000, 2),
                status="error",
                error=type(exc).__name__,
            )
        )
        return

    if include_trace and state.get("trace"):
        yield _sse_event(trace_payload(state["trace"]))

    tables = state.get("retrieved_tables")
    if tables is not None:
        yield _sse_event(
            {
                "type": "retrieval",
                "tables": list(tables),
                "metrics": list(state.get("retrieved_metrics") or []),
            }
        )

    if state.get("attribution"):
        yield _sse_event({"type": "attribution", "report": state["attribution"]})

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

    if state.get("clarification"):
        yield _sse_event({"type": "clarification", **state["clarification"]})

    answer = state.get("answer")
    if answer:
        yield _sse_event({"type": "answer", "content": answer})

    yield _sse_event({"type": "done"})

    # 会话与审计放在 done 之后，不阻塞用户看到结果。
    if session_id:
        try:
            await store.append(
                session_id,
                SessionTurn(
                    question=message,
                    answer=state.get("answer") or "",
                    sql=state.get("sql"),
                    tables=list(state.get("retrieved_tables") or []),
                    intent=state.get("intent") or "data_query",
                ),
            )
        except ValueError:
            pass  # session_id 已在入口校验，这里只做兜底
    await get_audit_logger().log(
        AuditRecord(
            question=message,
            session_id=session_id,
            tenant_id=auth.tenant_id,
            user_id=auth.user_id,
            workspace_id=workspace_id,
            datasource_id=datasource_id,
            intent=state.get("intent"),
            sql=state.get("sql"),
            original_sql=state.get("original_sql"),
            policy_applied=bool(state.get("policy_applied")),
            privacy_mode=strict_privacy,
            tables=list(state.get("retrieved_tables") or []),
            row_count=len(state.get("rows") or []),
            duration_ms=round((time.perf_counter() - started) * 1000, 2),
            status="error" if error else "ok",
            error=error,
        )
    )


@router.post("/api/chat")
async def chat(
    request: ChatRequest,
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> StreamingResponse:
    """接收一条用户消息，返回 SSE 流式响应。"""
    try:
        auth = resolve_auth(
            x_api_key,
            x_tenant_id or request.tenant_id,
            authorization=authorization,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc

    verdict = detect_injection(request.message)
    if verdict.blocked:
        return StreamingResponse(
            _blocked_stream(verdict.reason),
            media_type="text/event-stream",
        )

    store = get_session_store()
    if request.session_id:
        try:
            store.validate_id(request.session_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    return StreamingResponse(
        _event_stream(
            request.message,
            session_id=request.session_id,
            auth=auth,
            store=store,
            include_trace=request.include_trace,
            workspace_id=request.workspace_id,
            datasource_id=request.datasource_id,
            stream_progress=request.stream_progress,
        ),
        media_type="text/event-stream",
    )
