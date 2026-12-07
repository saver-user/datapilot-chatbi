"""Agent 节点追踪：用 ContextVar 收集每步耗时，不侵入状态图的数据契约。

每个请求独立收集，追踪失败不会影响主链路；事件通过 SSE 的 trace 类型推送给前端。
"""

from __future__ import annotations

import contextvars
import time
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, is_dataclass
from functools import wraps
from typing import Any, TypeVar

from app.agent.state import AgentState

F = TypeVar("F", bound=Callable[[AgentState], Awaitable[dict]])

_trace_var: contextvars.ContextVar[list[StepTrace] | None] = contextvars.ContextVar(
    "datapilot_steps", default=None
)


@dataclass
class StepTrace:
    node: str
    duration_ms: float
    status: str = "ok"
    detail: str = ""


def current_trace() -> list[StepTrace] | None:
    return _trace_var.get()


def set_trace(value: list[StepTrace] | None) -> contextvars.Token:
    return _trace_var.set(value)


def reset_trace(token: contextvars.Token) -> None:
    _trace_var.reset(token)


def trace_payload(steps: list) -> dict:
    """兼容 StepTrace 实例与已序列化的字典（run_pipeline 返回后者）。"""
    return {
        "type": "trace",
        "steps": [asdict(step) if is_dataclass(step) else dict(step) for step in steps],
    }


def traced(name: str) -> Callable[[F], F]:
    """装饰 LangGraph 节点函数，记录耗时与成功/失败状态。"""

    def decorator(fn: F) -> F:
        @wraps(fn)
        async def wrapper(state: AgentState) -> dict:
            steps = current_trace()
            start = time.perf_counter()
            status, detail = "ok", ""
            try:
                result = await fn(state)
                return result
            except Exception as exc:  # noqa: BLE001 - 追踪层不吞异常，只记录
                status, detail = "error", type(exc).__name__
                raise
            finally:
                if steps is not None:
                    steps.append(
                        StepTrace(
                            node=name,
                            duration_ms=round((time.perf_counter() - start) * 1000, 2),
                            status=status,
                            detail=detail,
                        )
                    )

        return wrapper  # type: ignore[return-value]

    return decorator
