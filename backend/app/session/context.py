"""指代消解与对话上下文构造（规则驱动，零模型调用）。

原则：不改写用户原问题，避免误替换造成口径偏移；把压缩后的历史摘要作为额外上下文
注入到 SQL 生成与 Schema 召回的 prompt，由模型完成真正的指代消解。
无模型（规则桩）模式下，追问会回退到最近一次可执行的历史问题。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from functools import lru_cache

from app.config import settings
from app.session.store import SessionTurn

# 追问/指代信号词。命中即认为当前问题依赖历史上下文。
_FOLLOWUP_WORDS = (
    "它", "他们", "它们", "这个", "那个", "这些", "那些", "此", "其",
    "刚才", "上面", "前面", "刚才", "前者", "后者", "同样", "同上",
    "继续", "接着", "再", "还", "另外", "那么", "具体", "分别",
    "拆开", "细分", "按地区", "按类目", "按渠道", "按商品", "对比一下",
    "那",
)
# 单字"那"容易误伤（如"那个商品"本身就是完整问题），仅在无实体时作为弱信号。
_WEAK_FOLLOWUP_WORDS = ("那", "再", "还", "此", "其")

_REGION_WORDS = ("华东", "华南", "华北", "华中", "西南", "西北", "东北", "全国")
_NUM_RE = re.compile(r"\d{4}[-/年]\d{1,2}|\d{1,2}月|上周|上月|本月|今年|昨天|近\d+天")


@dataclass
class ResolvedContext:
    question: str
    summary: str = ""
    entities: dict[str, list[str]] = field(default_factory=dict)
    is_followup: bool = False
    stub_query: str | None = None

    def prompt_block(self) -> str:
        """拼进 prompt 的文本块；无历史时返回空串，保持与单轮行为一致。"""
        if not self.summary:
            return ""
        parts = ["## 对话历史（按时间顺序，用于消解'它/这个/继续'等指代）", self.summary]
        if self.entities:
            parts.append("已确认的上下文实体：" + json.dumps(self.entities, ensure_ascii=False))
        parts.append("当前问题中的指代请以历史为准；若当前问题已给出完整条件，以当前问题为准。")
        return "\n".join(parts)


def _extract_entities(text: str) -> dict[str, list[str]]:
    entities: dict[str, list[str]] = {}
    regions = [r for r in _REGION_WORDS if r in text]
    if regions:
        entities["地区"] = regions
    times = _NUM_RE.findall(text)
    if times:
        entities["时间"] = list(dict.fromkeys(times))
    return entities


@lru_cache(maxsize=1)
def _metric_aliases() -> tuple[str, ...]:
    """从指标口径文件读取别名，用于识别用户确认过的指标。"""
    try:
        raw = json.loads(settings.metrics_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return ()
    aliases: set[str] = set()
    for entry in raw:
        for name in {entry.get("name", ""), *entry.get("aliases", [])}:
            if name:
                aliases.add(str(name).lower())
    return tuple(sorted(aliases, key=len, reverse=True))


def _metric_hits(text: str) -> list[str]:
    lowered = text.lower()
    hits = [alias for alias in _metric_aliases() if alias in lowered]
    # 长别名优先，去掉被更长命中包含的短别名（如"销售额"被"净销售额"包含）
    kept = [h for h in hits if not any(other != h and h in other for other in hits)]
    return kept[:5]


def build_context_summary(turns: list[SessionTurn], *, max_turns: int = 4, max_chars: int = 3000) -> str:
    """把最近若干轮压缩成有界的文本摘要。"""
    selected = turns[-max_turns:]
    lines: list[str] = []
    for turn in selected:
        question = turn.question[:200]
        answer = turn.answer[:300]
        sql = turn.sql[:400] if turn.sql else ""
        line = f"- 用户：{question}"
        if answer:
            line += f"\n  助手：{answer}"
        if sql:
            line += f"\n  SQL：{sql}"
        lines.append(line)
    summary = "\n".join(lines)
    return summary[:max_chars]


def resolve_question(question: str, history: list[SessionTurn]) -> ResolvedContext:
    """解析当前问题与历史的关系，产出可注入 prompt 的上下文。"""
    summary = build_context_summary(history) if history else ""
    entities: dict[str, list[str]] = {}
    for turn in history[-3:]:
        for key, values in _extract_entities(turn.question).items():
            entities.setdefault(key, [])
            for value in values:
                if value not in entities[key]:
                    entities[key].append(value)
        for metric in _metric_hits(turn.question):
            entities.setdefault("指标", [])
            if metric not in entities["指标"]:
                entities["指标"].append(metric)

    current_entities = _extract_entities(question)
    is_followup = False
    if history:
        lowered = question.lower()
        strong = any(word in lowered for word in _FOLLOWUP_WORDS if word not in _WEAK_FOLLOWUP_WORDS)
        weak = any(word in lowered for word in _WEAK_FOLLOWUP_WORDS)
        is_followup = strong or (weak and not current_entities)

    # 规则桩回退：追问时复用最近一条成功执行过的历史问题
    stub_query: str | None = None
    if is_followup:
        for turn in reversed(history):
            if turn.sql:
                stub_query = turn.question
                break

    return ResolvedContext(
        question=question,
        summary=summary,
        entities=entities,
        is_followup=is_followup,
        stub_query=stub_query,
    )
