"""SQL 校验节点：用 sql_guard 做 AST 安全校验，校验失败时按规则决定重试还是直接报错。"""

from __future__ import annotations

from app.agent.state import AgentState
from app.config import settings
from app.sql_guard.validator import validate_sql as validate_sql_ast

MAX_RETRIES = 2
NO_SQL_ERROR = (
    "未配置大模型，或问题超出了演示规则桩的覆盖范围，暂时无法回答。"
    "可以在 .env 中配置 LLM_BASE_URL / LLM_API_KEY 接入真实大模型，或换一个示例问题试试。"
)


async def validate_sql_node(state: AgentState) -> dict:
    sql = state.get("sql")
    if not sql:
        return {"sql_valid": False, "sql_error": NO_SQL_ERROR, "error": NO_SQL_ERROR}

    result = validate_sql_ast(sql, schema_path=settings.schema_description_path)
    if result.valid:
        return {"sql": result.sql, "sql_valid": True, "sql_error": None}

    return {
        "sql_valid": False,
        "sql_error": result.error,
        "retries": state.get("retries", 0) + 1,
    }


def should_retry(state: AgentState) -> str:
    if state.get("sql_valid"):
        return "execute_sql"
    if not state.get("sql") or state.get("retries", 0) >= MAX_RETRIES:
        return "answer"
    return "generate_sql"
