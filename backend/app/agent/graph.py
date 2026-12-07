"""LangGraph：普通查询走带自修正的 Text-to-SQL，归因问题走有预算的证据分析分支。

节点顺序：intent -> schema_retrieve -> generate_sql -> validate_sql -> execute_sql -> answer -> END
  - generate_sql 调用大模型失败 -> answer
  - validate_sql 校验失败、execute_sql 数据库报错 -> 回到 generate_sql（带上旧 SQL 和报错），最多重试 2 次
  - 超过重试上限、未配置大模型或遇到终止错误 -> answer 输出友好错误
"""

from __future__ import annotations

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
