"""OpenAI 兼容的模型客户端（目标模型 DeepSeek）。配置了 LLM_API_KEY 时调用真实大模型，否则用规则桩兜底演示。"""

from __future__ import annotations

import ipaddress
import json
import logging
import re
from datetime import date, timedelta
from functools import lru_cache
from urllib.parse import urlparse

import httpx
from openai import AsyncOpenAI

from app.config import settings

logger = logging.getLogger(__name__)

# 样例数据的业务时间基准；可用 BUSINESS_DATE 覆盖，未配置时保持历史行为。
TODAY = date(2026, 11, 24)

DEFAULT_MODEL = "deepseek-flash"
LLM_TIMEOUT_SECONDS = 60.0
SUMMARY_MAX_ROWS = 20
PRIVATE_INFERENCE_PROVIDERS = frozenset({"vllm", "sglang", "ollama"})
PRIVATE_HOST_SUFFIXES = (".local", ".internal", ".corp", ".lan", ".svc", ".cluster.local")


def is_private_llm_endpoint(base_url: str) -> bool:
    """判断推理服务地址是否属于内网/本机/容器私有网络地址。"""
    raw = (base_url or "").strip()
    if not raw:
        return False
    parsed = urlparse(raw)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return False
    host = parsed.hostname.strip().lower().rstrip(".")
    if host in {"localhost", "host.docker.internal"}:
        return True
    try:
        ip = ipaddress.ip_address(host)
        return bool(ip.is_private or ip.is_loopback or ip.is_link_local)
    except ValueError:
        pass
    # Docker Compose / Kubernetes 同命名空间短服务名（无点号，如 http://vllm:8000/v1）
    if "." not in host:
        return True
    return any(host.endswith(suffix) for suffix in PRIVATE_HOST_SUFFIXES)


def llm_is_configured() -> bool:
    """判断是否已启用真实大模型调用（公有云 API Key 或私有 vLLM/SGLang/Ollama 内网地址）。"""
    if settings.llm_api_key:
        return True
    provider = (settings.llm_provider or "openai").strip().lower()
    return provider in PRIVATE_INFERENCE_PROVIDERS and bool((settings.llm_base_url or "").strip())


def resolve_llm_api_key() -> str:
    """vLLM / SGLang 等内网推理服务未配鉴权密钥时使用 EMPTY 占位，满足 OpenAI SDK 校验。"""
    if settings.llm_api_key:
        return settings.llm_api_key
    return "EMPTY"


def validate_llm_endpoint_privacy(base_url: str | None = None) -> None:
    """开启 LLM_REQUIRE_PRIVATE_ENDPOINT 时硬拦截发往公网的推理请求。"""
    if not settings.llm_require_private_endpoint:
        return
    target = base_url if base_url is not None else settings.llm_base_url
    if not is_private_llm_endpoint(target):
        raise ValueError(
            f"私有化安全策略已拦截公网模型地址：{target or '<empty>'}（仅允许内网/本机 vLLM/SGLang/Ollama 服务）"
        )


async def probe_llm_backend(timeout: float = 3.0) -> dict:
    """探测配置的模型推理服务端（如内网 vLLM / SGLang）是否就绪及已加载模型列表。"""
    provider = (settings.llm_provider or "openai").strip().lower()
    base_url = (settings.llm_base_url or "").strip().rstrip("/")
    configured = llm_is_configured()
    private_ep = is_private_llm_endpoint(base_url) if base_url else False
    info: dict = {
        "provider": provider,
        "configured": configured,
        "model": settings.llm_model or DEFAULT_MODEL,
        "endpoint": base_url,
        "private_endpoint": private_ep,
        "privacy_guard": bool(settings.llm_require_private_endpoint),
        "reachable": False,
        "models": [],
    }
    if not configured or not base_url:
        info["status"] = "stub"
        return info
    if settings.llm_require_private_endpoint and not private_ep:
        info["status"] = "blocked_public_endpoint"
        info["error"] = "LLM_REQUIRE_PRIVATE_ENDPOINT 已开启，拒绝探测公网模型地址"
        return info

    models_url = f"{base_url}/models" if base_url.endswith("/v1") else f"{base_url}/v1/models"
    headers = {"Authorization": f"Bearer {resolve_llm_api_key()}"}
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.get(models_url, headers=headers)
            resp.raise_for_status()
            payload = resp.json()
            data = payload.get("data") if isinstance(payload, dict) else []
            info["models"] = [item.get("id") for item in data if isinstance(item, dict) and item.get("id")]
            info["reachable"] = True
            info["status"] = "ok"
    except Exception as exc:  # noqa: BLE001
        info["status"] = "unreachable"
        info["error"] = str(exc)
    return info

# 由 FastAPI lifespan 注入的复用客户端：避免每次调用都重新握手。
# 单元测试未走 lifespan 时会自动回退到临时客户端，保持既有测试行为不变。
_shared_client: AsyncOpenAI | None = None


def configure_llm_client(client: AsyncOpenAI | None) -> None:
    """生命周期钩子：设置/释放进程级复用的模型客户端。"""
    global _shared_client
    _shared_client = client


def business_today() -> date:
    if settings.business_date:
        try:
            return date.fromisoformat(settings.business_date)
        except ValueError:
            logger.warning("BUSINESS_DATE 格式无效：%s", settings.business_date)
    return TODAY

# 规则桩：未配置大模型时，用关键词组合匹配几条固定问题，保证全链路能联调起来。
_GMV_BY_REGION_SQL = (
    "SELECT r.name AS region_name, "
    "SUM(o.total_amount) FILTER (WHERE o.status <> 'cancelled') AS gmv "
    "FROM orders o JOIN regions r ON o.region_id = r.id "
    "GROUP BY r.name ORDER BY gmv DESC"
)
_STUB_RULES: list[tuple[tuple[str, ...], str]] = [
    (
        ("地区", "订单总额"),
        "SELECT r.name AS region_name, SUM(o.total_amount) AS total_amount "
        "FROM orders o JOIN regions r ON o.region_id = r.id "
        "GROUP BY r.name ORDER BY total_amount DESC",
    ),
    (("地区", "gmv"), _GMV_BY_REGION_SQL),
    (("地区", "销售额"), _GMV_BY_REGION_SQL),
    (
        ("商品", "销量"),
        "SELECT p.name AS product_name, "
        "SUM(oi.quantity) FILTER (WHERE o.status <> 'cancelled') AS total_quantity "
        "FROM order_items oi JOIN orders o ON oi.order_id = o.id "
        "JOIN products p ON oi.product_id = p.id "
        "GROUP BY p.name ORDER BY total_quantity DESC NULLS LAST",
    ),
    (
        ("用户", "数量"),
        "SELECT r.name AS region_name, COUNT(*) AS user_count "
        "FROM users u JOIN regions r ON u.region_id = r.id "
        "GROUP BY r.name ORDER BY user_count DESC",
    ),
]

_SQL_FENCE_RE = re.compile(r"```[ \t]*([A-Za-z]*)[ \t]*\r?\n?(.*?)```", re.DOTALL)
_SQL_LINE_START_RE = re.compile(r"^[ \t]*(WITH|SELECT)\b", re.IGNORECASE | re.MULTILINE)
_SQL_ANY_START_RE = re.compile(r"\b(WITH|SELECT)\b", re.IGNORECASE)
# 以中文或全角标点开头的行视为 SQL 之后的说明文字
_PROSE_LINE_RE = re.compile(r"^\s*([\u3000-\u303f\u4e00-\u9fff\uff00-\uffef]|(note|explanation)\b)", re.IGNORECASE)


def _month_start(day: date) -> date:
    return day.replace(day=1)


def _next_month_start(day: date) -> date:
    return (day.replace(day=28) + timedelta(days=4)).replace(day=1)


def build_time_context(today: date | None = None) -> str:
    today = today or business_today()
    """把常见相对时间换算成具体日期区间（左闭右开），写进 prompt。"""
    this_month = _month_start(today)
    last_month = _month_start(this_month - timedelta(days=1))
    week_start = today - timedelta(days=today.weekday())
    lines = [
        f"- 今天：{today.isoformat()}（数据截至昨天 {(today - timedelta(days=1)).isoformat()}）",
        f"- 昨天：[{(today - timedelta(days=1)).isoformat()}, {today.isoformat()})",
        f"- 本月：[{this_month.isoformat()}, {_next_month_start(today).isoformat()})，实际数据截至今天之前",
        f"- 上月：[{last_month.isoformat()}, {this_month.isoformat()})",
        f"- 本周（周一开始）：[{week_start.isoformat()}, {(week_start + timedelta(days=7)).isoformat()})",
        f"- 上周：[{(week_start - timedelta(days=7)).isoformat()}, {week_start.isoformat()})",
        f"- 近 7 天：[{(today - timedelta(days=7)).isoformat()}, {today.isoformat()})",
        f"- 近 30 天：[{(today - timedelta(days=30)).isoformat()}, {today.isoformat()})",
        f"- 今年：[{today.replace(month=1, day=1).isoformat()}, {today.replace(year=today.year + 1, month=1, day=1).isoformat()})",
    ]
    return "\n".join(lines)


def build_sql_system_prompt(today: date | None = None) -> str:
    today = today or business_today()
    return f"""你是资深数据分析师，负责把业务问题翻译成一条 PostgreSQL 查询。

规则：
1. 只输出一条 PostgreSQL 只读查询（SELECT 或 WITH ... SELECT），不要解释，不要输出 SQL 以外的文字。
2. 只能使用「Schema 上下文」中出现的表和列，不要臆造表名或列名；多表关联按上下文给出的 JOIN 条件。
3. 问题涉及 GMV、销售额、订单量、客单价、退款率等指标时，严格按「指标口径」里给出的 SQL 片段计算，不要自行改写口径。
4. 时间语义：相对时间要换算成具体日期，日期范围一律写成左闭右开，例如 order_date >= '2026-10-01' AND order_date < '2026-11-01'。参考：
{build_time_context(today)}
5. 环比、同比等对比类问题，用 CTE 分别计算各期再关联，或用 FILTER 子句在一次聚合里算出各期。
6. 结果列使用有意义的英文别名（如 region_name、gmv、order_count），比率类结果用 ROUND(...::numeric, 4) 保留 4 位小数，金额不要取整。
7. 维度展示用名称而不是 ID（例如通过 regions 表取地区名）；只输出回答问题所需的维度列和指标列，不要额外输出 ID 列或问题没问到的中间计数。
8. 指标口径里引用了其他指标时（例如转化率的分子是订单量），被引用的指标也要按它自己的口径计算，例如订单量要排除已取消订单。
9. 统计粒度：订单表的金额（total_amount）是订单级的，和订单明细 JOIN 后会按明细行重复。按商品、类目拆分金额时用明细金额 quantity * unit_price；同时需要订单级和明细级指标，或要合并订单、流量、库存等不同事实表的数据时，先在各自的子查询里按相同维度聚合，再 JOIN 子查询。
10. 「Schema 上下文」给出了问题中提到的具体取值（如商品名、活动名）对应的表和列时，用这些精确取值过滤，不要遗漏这个条件；标为"可能对应"的取值要结合问题判断是否采用。
11. 取前 N 名、最高、最多这类问题，按指标降序排序后用 FETCH FIRST N ROWS WITH TIES，保留与第 N 名并列的记录；问"最多的是哪些"时返回所有并列第一的记录。"""


def _build_sql_messages(
    question: str,
    schema_context: str,
    *,
    previous_sql: str | None = None,
    error: str | None = None,
    context_block: str = "",
    policy_context: str = "",
) -> list[dict[str, str]]:
    blocks = [f"## Schema 上下文\n{schema_context or '（未召回到相关表）'}"]
    if context_block:
        blocks.append(context_block)
    if policy_context:
        blocks.append(policy_context)
    blocks.append(f"## 问题\n{question}")
    user_content = "\n\n".join(blocks)
    messages = [
        {"role": "system", "content": build_sql_system_prompt()},
        {"role": "user", "content": user_content},
    ]
    if error:
        if previous_sql:
            messages.append({"role": "assistant", "content": previous_sql})
        messages.append(
            {
                "role": "user",
                "content": (
                    f"上面的 SQL 没有通过校验或执行失败，报错信息：\n{error}\n\n"
                    "请根据报错修正，只使用 Schema 上下文里的表和列，重新输出一条完整的 SQL。"
                ),
            }
        )
    return messages


def extract_sql(text: str) -> str:
    """从模型输出里取出 SQL：兼容 ```sql 代码块、前后带说明文字的情况，去掉结尾分号。"""
    text = (text or "").strip()
    if not text:
        return ""

    fences = _SQL_FENCE_RE.findall(text)
    if fences:
        preferred = [body for lang, body in fences if lang.lower() in {"sql", "postgresql", "postgres", "pgsql"}]
        candidate = (preferred or [body for _, body in fences])[0]
    else:
        candidate = text.replace("```", "")

    match = _SQL_LINE_START_RE.search(candidate) or _SQL_ANY_START_RE.search(candidate)
    if match is None:
        return candidate.strip().rstrip(";").strip()
    candidate = candidate[match.start():].lstrip()

    kept: list[str] = []
    for line in candidate.splitlines():
        if kept and _PROSE_LINE_RE.match(line):
            break
        kept.append(line)
    sql = "\n".join(kept).strip()

    semicolon = re.search(r";\s*(\n|$)", sql)
    if semicolon:
        sql = sql[: semicolon.start()]
    return sql.strip()


def _match_stub_rule(question: str) -> str | None:
    lowered = question.lower()
    for keywords, sql in _STUB_RULES:
        if all(kw in lowered for kw in keywords):
            return sql
    return None


async def _chat(messages: list[dict[str, str]], *, temperature: float) -> str:
    validate_llm_endpoint_privacy()
    kwargs: dict = {
        "model": settings.llm_model or DEFAULT_MODEL,
        "temperature": temperature,
        "messages": messages,
    }
    if settings.llm_extra_body:
        kwargs["extra_body"] = dict(settings.llm_extra_body)
    if _shared_client is not None:
        response = await _shared_client.chat.completions.create(**kwargs)
        return response.choices[0].message.content or ""

    client = AsyncOpenAI(
        base_url=settings.llm_base_url or None,
        api_key=resolve_llm_api_key(),
        timeout=LLM_TIMEOUT_SECONDS,
    )
    try:
        response = await client.chat.completions.create(**kwargs)
    finally:
        await client.close()
    return response.choices[0].message.content or ""


async def generate_sql(
    question: str,
    schema_context: str,
    *,
    previous_sql: str | None = None,
    error: str | None = None,
    context_block: str = "",
    policy_context: str = "",
    stub_query: str | None = None,
) -> str | None:
    """生成 SQL。

    配置了大模型时返回模型输出中解析出的 SQL（解析不到时返回空串，交给校验节点报错重试）；
    未配置时走规则桩，匹配不到返回 None。有 previous_sql / error 时让模型据此修正。
    context_block / policy_context 分别注入多轮上下文与租户策略，单轮请求时为空。
    """
    if llm_is_configured():
        messages = _build_sql_messages(
            question,
            schema_context,
            previous_sql=previous_sql,
            error=error,
            context_block=context_block,
            policy_context=policy_context,
        )
        content = await _chat(messages, temperature=0)
        return extract_sql(content)
    sql = _match_stub_rule(question)
    if sql is None and stub_query:
        # 规则桩的追问回退：复用最近一次成功问题的 SQL
        sql = _match_stub_rule(stub_query)
    return sql


@lru_cache(maxsize=1)
def _metric_descriptions() -> dict[str, str]:
    try:
        raw = json.loads(settings.metrics_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        logger.warning("读取指标口径文件失败：%s", settings.metrics_path)
        return {}
    return {m["name"]: m.get("description", "") for m in raw}


def _format_rows(columns: list[str], rows: list[list], max_rows: int = SUMMARY_MAX_ROWS) -> str:
    lines = [" | ".join(columns)]
    lines.extend(" | ".join("NULL" if v is None else str(v) for v in row) for row in rows[:max_rows])
    if len(rows) > max_rows:
        lines.append(f"（共 {len(rows)} 行，以上仅为前 {max_rows} 行）")
    return "\n".join(lines)


def _build_summary_messages(
    question: str,
    columns: list[str],
    rows: list[list],
    *,
    sql: str | None = None,
    metrics: list[str] | None = None,
) -> list[dict[str, str]]:
    descriptions = _metric_descriptions()
    metric_lines = [f"- {name}：{descriptions.get(name, '')}" for name in metrics or []]
    parts = [f"问题：{question}"]
    if sql:
        parts.append(f"执行的 SQL：\n{sql}")
    if metric_lines:
        parts.append("指标口径：\n" + "\n".join(metric_lines))
    parts.append(f"查询结果（共 {len(rows)} 行）：\n{_format_rows(columns, rows)}")
    system = (
        "你是数据分析助手，根据查询结果用简洁的中文回答用户问题。要求：\n"
        "1. 直接给结论，引用结果中的具体数字（金额保留两位小数）。\n"
        "2. 用一句话说明统计口径（例如时间范围、GMV 不含已取消订单）。\n"
        "3. 只能使用查询结果里的数据，不要编造或推算结果中没有的数字；结果为空时如实说明。\n"
        f"4. 结果超过 {SUMMARY_MAX_ROWS} 行时只看到了前 {SUMMARY_MAX_ROWS} 行，需要说明总行数，不要对未展示的行下结论。"
    )
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": "\n\n".join(parts)},
    ]


def _template_answer(columns: list[str], rows: list[list]) -> str:
    if not rows:
        return "没有查到符合条件的数据。"
    preview = "；".join(
        ", ".join(f"{col}={val}" for col, val in zip(columns, row)) for row in rows[:3]
    )
    suffix = "" if len(rows) <= 3 else f"（共 {len(rows)} 条，仅展示前 3 条）"
    return f"查询到 {len(rows)} 条结果：{preview}{suffix}"


async def summarize_answer(
    question: str,
    columns: list[str],
    rows: list[list],
    *,
    sql: str | None = None,
    metrics: list[str] | None = None,
) -> str:
    """把查询结果总结成面向用户的自然语言回答；大模型调用失败时退回模板回答。"""
    if not llm_is_configured():
        return _template_answer(columns, rows)
    messages = _build_summary_messages(question, columns, rows, sql=sql, metrics=metrics)
    try:
        content = await _chat(messages, temperature=0.3)
    except Exception:  # noqa: BLE001 - 总结失败不影响已经查到的结果
        logger.warning("调用大模型总结结果失败，退回模板回答", exc_info=True)
        return _template_answer(columns, rows)
    return content.strip() or _template_answer(columns, rows)
