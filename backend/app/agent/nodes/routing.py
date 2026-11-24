"""条件边路由：校验或执行失败时决定回到 generate_sql 自修正，还是直接进入 answer。"""

from __future__ import annotations

from app.agent.state import AgentState
from app.config import settings

# 首次生成之外最多再修正 2 次，即最多 3 次尝试
MAX_RETRIES = 2


def can_retry(state: AgentState) -> bool:
    # 规则桩的输出是确定的，重试没有意义，只有接入大模型时才自修正
    return bool(settings.llm_api_key) and state.get("retries", 0) < MAX_RETRIES


def route_after_generate(state: AgentState) -> str:
    return "answer" if state.get("error") else "validate_sql"


def route_after_validate(state: AgentState) -> str:
    if state.get("sql_valid"):
        return "execute_sql"
    if state.get("error") or not can_retry(state):
        return "answer"
    return "generate_sql"


def route_after_execute(state: AgentState) -> str:
    if state.get("error") or not state.get("sql_error"):
        return "answer"
    return "generate_sql" if can_retry(state) else "answer"
