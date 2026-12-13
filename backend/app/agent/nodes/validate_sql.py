"""SQL 校验节点：用 sql_guard 做 AST 安全校验，失败时记录本次尝试，由路由决定是否回到 generate_sql。"""

from __future__ import annotations

from app.agent.state import AgentState
from app.config import settings
from app.sql_guard.validator import validate_sql as validate_sql_ast

NO_SQL_ERROR = (
    "未配置大模型，或问题超出了演示规则桩的覆盖范围，暂时无法回答。"
    "可以在 .env 中配置 LLM_BASE_URL / LLM_API_KEY 接入真实大模型，或换一个示例问题试试。"
)
EMPTY_SQL_ERROR = "模型没有返回可识别的 SQL，请只输出一条 SELECT 查询。"


async def validate_sql_node(state: AgentState) -> dict:
    sql = state.get("sql")
    if sql is None:
        return {"sql_valid": False, "sql_error": NO_SQL_ERROR, "error": NO_SQL_ERROR}

    if not sql.strip():
        error = EMPTY_SQL_ERROR
    else:
        dialect = state.get("dialect") or settings.default_dialect
        policy = state.get("access_policy")
        workspace_id = state.get("workspace_id")
        table_whitelist = None
        if workspace_id and workspace_id != "default":
            from app.retrieval.catalog import get_workspace_catalog

            ws_catalog = await get_workspace_catalog(workspace_id)
            if ws_catalog.tables:
                table_whitelist = set(ws_catalog.table_names)
        result = validate_sql_ast(
            sql,
            schema_path=None if table_whitelist is not None else settings.schema_description_path,
            table_whitelist=table_whitelist,
            dialect=dialect,
            policy=policy,
        )
        if result.valid:
            return {
                "sql": result.sql,
                "original_sql": result.original_sql,
                "policy_applied": result.policy_applied,
                "enforced_tables": list(result.enforced_tables),
                "sql_valid": True,
                "sql_error": None,
            }
        error = result.error

    attempts = [*(state.get("attempts") or []), {"sql": sql, "stage": "validate", "error": error}]
    return {"sql_valid": False, "sql_error": error, "attempts": attempts}
