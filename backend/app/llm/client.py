"""OpenAI 兼容的模型客户端。配置了 LLM_API_KEY 时调用真实大模型，否则用规则桩兜底演示。"""

from __future__ import annotations

import re

from app.config import settings

_FENCE_RE = re.compile(r"^```[a-zA-Z]*\n|```$", re.MULTILINE)

_SQL_SYSTEM_PROMPT = (
    "你是一个 Text-to-SQL 助手，只输出一条 PostgreSQL SELECT 语句，"
    "不要解释，不要用 Markdown 代码块包裹，不要输出除 SQL 之外的任何文字。"
)

# 规则桩：未配置大模型时，用关键词组合匹配几条固定问题，保证全链路能联调起来。
_STUB_RULES: list[tuple[tuple[str, ...], str]] = [
    (
        ("地区", "订单总额"),
        "SELECT r.name AS region_name, SUM(o.total_amount) AS total_amount "
        "FROM orders o JOIN regions r ON o.region_id = r.id "
        "GROUP BY r.name ORDER BY total_amount DESC",
    ),
    (
        ("地区", "GMV"),
        "SELECT r.name AS region_name, SUM(o.total_amount) AS total_amount "
        "FROM orders o JOIN regions r ON o.region_id = r.id "
        "GROUP BY r.name ORDER BY total_amount DESC",
    ),
    (
        ("商品", "销量"),
        "SELECT p.name AS product_name, SUM(oi.quantity) AS total_quantity "
        "FROM order_items oi JOIN products p ON oi.product_id = p.id "
        "GROUP BY p.name ORDER BY total_quantity DESC",
    ),
    (
        ("用户", "数量"),
        "SELECT r.name AS region_name, COUNT(*) AS user_count "
        "FROM users u JOIN regions r ON u.region_id = r.id "
        "GROUP BY r.name",
    ),
]


def _strip_markdown_fence(text: str) -> str:
    return _FENCE_RE.sub("", text).strip()


def _match_stub_rule(question: str) -> str | None:
    for keywords, sql in _STUB_RULES:
        if all(kw in question for kw in keywords):
            return sql
    return None


async def _call_llm_sql(question: str, schema_context: str) -> str:
    from openai import AsyncOpenAI

    client = AsyncOpenAI(base_url=settings.llm_base_url or None, api_key=settings.llm_api_key)
    response = await client.chat.completions.create(
        model=settings.llm_model,
        temperature=0,
        messages=[
            {"role": "system", "content": _SQL_SYSTEM_PROMPT},
            {
                "role": "user",
                "content": f"数据库 schema：\n{schema_context}\n\n问题：{question}",
            },
        ],
    )
    content = response.choices[0].message.content or ""
    return _strip_markdown_fence(content)


async def generate_sql(question: str, schema_context: str) -> str | None:
    """生成 SQL：配置了大模型就调用大模型，否则走规则桩，匹配不到则返回 None。"""
    if settings.llm_api_key:
        return await _call_llm_sql(question, schema_context)
    return _match_stub_rule(question)


def _template_answer(columns: list[str], rows: list[list]) -> str:
    if not rows:
        return "没有查到符合条件的数据。"
    preview = "；".join(
        ", ".join(f"{col}={val}" for col, val in zip(columns, row)) for row in rows[:3]
    )
    suffix = "" if len(rows) <= 3 else f"（共 {len(rows)} 条，仅展示前 3 条）"
    return f"查询到 {len(rows)} 条结果：{preview}{suffix}"


async def _call_llm_summary(question: str, columns: list[str], rows: list[list]) -> str:
    from openai import AsyncOpenAI

    client = AsyncOpenAI(base_url=settings.llm_base_url or None, api_key=settings.llm_api_key)
    response = await client.chat.completions.create(
        model=settings.llm_model,
        temperature=0.3,
        messages=[
            {"role": "system", "content": "你是数据分析助手，用一两句中文总结查询结果，引用具体数字。"},
            {
                "role": "user",
                "content": f"问题：{question}\n列：{columns}\n数据：{rows[:20]}",
            },
        ],
    )
    return (response.choices[0].message.content or "").strip()


async def summarize_answer(question: str, columns: list[str], rows: list[list]) -> str:
    """把查询结果总结成一句面向用户的自然语言回答。"""
    if settings.llm_api_key:
        return await _call_llm_summary(question, columns, rows)
    return _template_answer(columns, rows)
