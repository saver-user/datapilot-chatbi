"""用 LangGraph 把各节点连成单轮 Text-to-SQL 链路。

节点顺序：intent -> schema_retrieve -> generate_sql -> validate_sql
  -> (校验失败且未超过重试上限 -> 回到 generate_sql；否则 -> execute_sql 或 answer)
  -> execute_sql -> answer -> END
"""

from __future__ import annotations

from langgraph.graph import END, StateGraph

from app.agent.nodes.answer import answer_node
from app.agent.nodes.execute_sql import execute_sql_node
from app.agent.nodes.generate_sql import generate_sql_node
from app.agent.nodes.intent import intent_node
from app.agent.nodes.schema_retrieve import schema_retrieve_node
from app.agent.nodes.validate_sql import should_retry, validate_sql_node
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
    builder.add_edge("generate_sql", "validate_sql")
    builder.add_conditional_edges(
        "validate_sql",
        should_retry,
        {
            "generate_sql": "generate_sql",
            "execute_sql": "execute_sql",
            "answer": "answer",
        },
    )
    builder.add_edge("execute_sql", "answer")
    builder.add_edge("answer", END)

    return builder.compile()


# 进程内单例，避免每次请求都重新构建图
graph = build_graph()


async def run_pipeline(question: str) -> dict:
    """对外暴露的唯一入口：跑完整条链路，返回最终状态字典。

    供 app.api.chat 调用；返回值里至少包含 sql / columns / rows / answer / error 等字段
    （具体取决于链路在哪一步结束）。
    """
    initial_state: AgentState = {"question": question, "retries": 0}
    final_state = await graph.ainvoke(initial_state)
    return dict(final_state)
