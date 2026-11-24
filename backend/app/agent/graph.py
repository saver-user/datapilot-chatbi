"""用 LangGraph 把各节点连成带自修正的单轮 Text-to-SQL 链路。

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


def build_graph():
    """构建并编译 LangGraph 状态图。"""
    builder = StateGraph(AgentState)

    builder.add_node("intent", intent_node)
    builder.add_node("schema_retrieve", schema_retrieve_node)
    builder.add_node("generate_sql", generate_sql_node)
    builder.add_node("validate_sql", validate_sql_node)
    builder.add_node("execute_sql", execute_sql_node)
    builder.add_node("answer", answer_node)

    builder.set_entry_point("intent")
    builder.add_edge("intent", "schema_retrieve")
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


async def run_pipeline(question: str) -> dict:
    """对外暴露的唯一入口：跑完整条链路，返回最终状态字典。

    返回值里包含 retrieved_tables / retrieved_metrics / sql / columns / rows / answer / error /
    sql_error / attempts 等字段（具体取决于链路在哪一步结束）。
    """
    initial_state: AgentState = {"question": question, "retries": 0, "attempts": []}
    final_state = await graph.ainvoke(initial_state)
    return dict(final_state)
