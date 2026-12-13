"""LangGraph：普通查询走带自修正的 Text-to-SQL，归因问题走有预算的证据分析分支。

节点顺序：intent -> schema_retrieve -> generate_sql -> validate_sql -> execute_sql -> answer -> END
  - generate_sql 调用大模型失败 -> answer
  - validate_sql 校验失败、execute_sql 数据库报错 -> 回到 generate_sql（带上旧 SQL 和报错），最多重试 2 次
  - 超过重试上限、未配置大模型或遇到终止错误 -> answer 输出友好错误
"""

from __future__ import annotations

from collections.abc import AsyncIterator

from langgraph.graph import END, StateGraph

from app.agent.nodes.answer import answer_node
from app.agent.nodes.execute_sql import execute_sql_node
from app.agent.nodes.generate_sql import generate_sql_node
from app.agent.nodes.intent import intent_node
from app.agent.nodes.routing import route_after_execute, route_after_generate, route_after_validate
from app.agent.nodes.schema_retrieve import schema_retrieve_node
from app.agent.nodes.validate_sql import validate_sql_node
from app.agent.state import AgentState
from app.attribution.service import attribution_node
from app.observability.tracing import reset_trace, set_trace, traced


def build_graph():
    """构建并编译 LangGraph 状态图。节点统一包一层追踪装饰器。"""
    builder = StateGraph(AgentState)

    builder.add_node("intent", traced("intent")(intent_node))
    builder.add_node("attribution", traced("attribution")(attribution_node))
    builder.add_node("schema_retrieve", traced("schema_retrieve")(schema_retrieve_node))
    builder.add_node("generate_sql", traced("generate_sql")(generate_sql_node))
    builder.add_node("validate_sql", traced("validate_sql")(validate_sql_node))
    builder.add_node("execute_sql", traced("execute_sql")(execute_sql_node))
    builder.add_node("answer", traced("answer")(answer_node))

    builder.set_entry_point("intent")
    builder.add_conditional_edges(
        "intent",
        lambda state: state["intent"],
        {"data_query": "schema_retrieve", "attribution": "attribution"},
    )
    builder.add_edge("attribution", END)
    builder.add_edge("schema_retrieve", "generate_sql")
    builder.add_conditional_edges(
        "generate_sql",
        route_after_generate,
        {"validate_sql": "validate_sql", "answer": "answer"},
    )
    builder.add_conditional_edges(
        "validate_sql",
        route_after_validate,
        {"generate_sql": "generate_sql", "execute_sql": "execute_sql", "answer": "answer"},
    )
    builder.add_conditional_edges(
        "execute_sql",
        route_after_execute,
        {"generate_sql": "generate_sql", "answer": "answer"},
    )
    builder.add_edge("answer", END)

    return builder.compile()


# 进程内单例，避免每次请求都重新构建图
graph = build_graph()


async def run_pipeline(
    question: str,
    *,
    context_block: str = "",
    policy_context: str = "",
    stub_query: str | None = None,
    enable_trace: bool = False,
    workspace_id: str | None = None,
    access_policy: object | None = None,
    dialect: str | None = None,
    datasource_id: str | None = None,
    strict_privacy_mode: bool | None = None,
    use_generic_attribution: bool | None = None,
) -> dict:
    """对外暴露的唯一入口：跑完整条链路，返回最终状态字典。

    返回值里包含 retrieved_tables / retrieved_metrics / sql / columns / rows / answer / error /
    sql_error / attempts 等字段（具体取决于链路在哪一步结束）。
    enable_trace 为 True 时额外返回 trace（节点耗时列表），默认关闭以保持既有调用契约。
    """
    initial_state: AgentState = {
        "question": question,
        "retries": 0,
        "attempts": [],
        "context_block": context_block,
        "policy_context": policy_context,
        "stub_query": stub_query,
    }
    if workspace_id:
        initial_state["workspace_id"] = workspace_id
    if access_policy is not None:
        initial_state["access_policy"] = access_policy
    if dialect:
        initial_state["dialect"] = dialect
    if datasource_id:
        initial_state["datasource_id"] = datasource_id
    if strict_privacy_mode is not None:
        initial_state["strict_privacy_mode"] = strict_privacy_mode
    if use_generic_attribution is not None:
        initial_state["use_generic_attribution"] = use_generic_attribution
    steps: list = []
    token = set_trace(steps if enable_trace else None)
    try:
        final_state = await graph.ainvoke(initial_state)
    finally:
        reset_trace(token)
    result = dict(final_state)
    if enable_trace:
        result["trace"] = [step.__dict__ for step in steps]
    return result


def _status_message_for_node(node: str, output: dict) -> str:
    if node == "intent":
        return "正在执行多维归因与证据对平…" if output.get("intent") == "attribution" else "已识别问数意图，正在检索业务表与指标口径…"
    if node == "schema_retrieve":
        count = len(output.get("retrieved_tables") or ())
        return f"已匹配 {count} 张相关业务表，正在生成 SQL…"
    if node == "generate_sql":
        return "已生成候选 SQL，正在进行 AST 安全与权限校验…"
    if node == "validate_sql":
        if output.get("sql_valid"):
            if output.get("policy_applied"):
                return "已注入强行级权限过滤，正在只读执行查询…"
            return "SQL 安全校验通过，正在只读执行查询…"
        return "SQL 未通过安全校验，正在自动修正…"
    if node == "execute_sql":
        if output.get("sql_error"):
            return "查询执行报错，正在根据错误信息自动修正 SQL…"
        rows = len(output.get("rows") or ())
        return f"查询完成（{rows} 行），正在整理分析结论…"
    if node == "attribution":
        return "归因证据链与金额对平完成，正在渲染报告…"
    if node == "answer":
        return "分析结论已生成。"
    return f"已完成步骤 {node}…"


async def stream_pipeline(
    question: str,
    *,
    context_block: str = "",
    policy_context: str = "",
    stub_query: str | None = None,
    enable_trace: bool = False,
    workspace_id: str | None = None,
    access_policy: object | None = None,
    dialect: str | None = None,
    datasource_id: str | None = None,
    strict_privacy_mode: bool | None = None,
    use_generic_attribution: bool | None = None,
) -> AsyncIterator[tuple[str, dict]]:
    """真流式执行 LangGraph：每个节点完成即推送 ("status", {...})，全部完成后推送 ("final", state)。"""
    initial_state: AgentState = {
        "question": question,
        "retries": 0,
        "attempts": [],
        "context_block": context_block,
        "policy_context": policy_context,
        "stub_query": stub_query,
    }
    if workspace_id:
        initial_state["workspace_id"] = workspace_id
    if access_policy is not None:
        initial_state["access_policy"] = access_policy
    if dialect:
        initial_state["dialect"] = dialect
    if datasource_id:
        initial_state["datasource_id"] = datasource_id
    if strict_privacy_mode is not None:
        initial_state["strict_privacy_mode"] = strict_privacy_mode
    if use_generic_attribution is not None:
        initial_state["use_generic_attribution"] = use_generic_attribution

    steps: list = []
    merged: dict = dict(initial_state)
    token = set_trace(steps if enable_trace else None)
    try:
        async for chunk in graph.astream(initial_state, stream_mode="updates"):
            if not isinstance(chunk, dict):
                continue
            for node_name, node_output in chunk.items():
                if isinstance(node_output, dict):
                    merged.update(node_output)
                    yield (
                        "status",
                        {
                            "node": node_name,
                            "message": _status_message_for_node(node_name, node_output),
                        },
                    )
    finally:
        reset_trace(token)

    if enable_trace:
        merged["trace"] = [step.__dict__ for step in steps]
    yield ("final", merged)
