"""值链接（value linking）：从数据库加载各表低/中基数文本列的取值（商品名、活动名、地区名、类目等），
问题里提到这些取值时把对应表加入召回，并在 schema 上下文里写明精确取值。

取值在进程内缓存；数据库不可用时返回 None，调用方静默跳过，隔一段时间再重试加载。
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass

import asyncpg

from app.config import settings
from app.retrieval.catalog import Catalog

logger = logging.getLogger(__name__)

MAX_DISTINCT_VALUES = 200
MAX_PARTIAL_CANDIDATES = 5
MIN_VALUE_LENGTH = 2
_CONNECT_TIMEOUT_SECONDS = 3.0
_QUERY_TIMEOUT_SECONDS = 5.0
_RETRY_AFTER_SECONDS = 60.0
_TEXT_TYPE_PREFIXES = ("VARCHAR", "CHARACTER VARYING", "TEXT", "CHAR")
_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_HAS_WORD_CHAR_RE = re.compile(r"[A-Za-z一-鿿]")


@dataclass(frozen=True)
class ValueRef:
    table: str
    column: str
    value: str


@dataclass(frozen=True)
class ValueLink:
    mention: str
    refs: tuple[ValueRef, ...]
    exact: bool

    def describe(self) -> str:
        if self.exact:
            targets = "；".join(f"{r.table}.{r.column} = '{r.value}'" for r in self.refs)
            return f"- 问题中的「{self.mention}」对应 {targets}"
        targets = "、".join(f"{r.table}.{r.column} = '{r.value}'" for r in self.refs)
        return f"- 问题中的「{self.mention}」可能对应：{targets}"


class ValueIndex:
    def __init__(self, refs: list[ValueRef]) -> None:
        self.refs = [r for r in refs if len(r.value.strip()) >= MIN_VALUE_LENGTH]

    def link(
        self,
        question: str,
        tokens: list[str] | None = None,
        *,
        skip_words: set[str] | None = None,
        protected_phrases: frozenset[str] | None = None,
    ) -> list[ValueLink]:
        """先找问题里原样出现的取值（较短的取值被更长的取值或业务词组覆盖时丢弃），
        再用剩余的分词结果去做"包含于取值"的模糊匹配（如「耳机」可能对应「降噪蓝牙耳机」）。"""
        lowered = question.lower()
        phrase_spans: list[tuple[int, int]] = []
        for phrase in protected_phrases or ():
            if not phrase:
                continue
            start = lowered.find(phrase)
            while start != -1:
                phrase_spans.append((start, start + len(phrase)))
                start = lowered.find(phrase, start + 1)

        def shadowed(start: int, end: int) -> bool:
            length = end - start
            return any(s <= start and end <= e and (e - s) > length for s, e in phrase_spans)

        spans: list[tuple[int, int, ValueRef]] = []
        for ref in self.refs:
            needle = ref.value.lower()
            start = lowered.find(needle)
            while start != -1:
                if not shadowed(start, start + len(needle)):
                    spans.append((start, start + len(needle), ref))
                start = lowered.find(needle, start + 1)
        kept = [
            s for s in spans
            if not any(o[0] <= s[0] and s[1] <= o[1] and (o[1] - o[0]) > (s[1] - s[0]) for o in spans)
        ]

        grouped: dict[str, list[ValueRef]] = {}
        order: list[tuple[int, str]] = []
        for start, end, ref in sorted(kept, key=lambda s: (s[0], s[2].table, s[2].column)):
            mention = question[start:end]
            if mention not in grouped:
                grouped[mention] = []
                order.append((start, mention))
            if ref not in grouped[mention]:
                grouped[mention].append(ref)
        links = [ValueLink(m, tuple(grouped[m]), True) for _, m in order]

        covered = [(s, e) for s, e, _ in kept]
        skip = {w.lower() for w in (skip_words or set())}
        seen: set[str] = set()
        for token in sorted(tokens or [], key=len, reverse=True):
            word = token.strip().lower()
            if len(word) < MIN_VALUE_LENGTH or word in seen or word in skip or not _HAS_WORD_CHAR_RE.search(word):
                continue
            seen.add(word)
            pos = lowered.find(word)
            if pos != -1 and any(s <= pos and pos + len(word) <= e for s, e in covered):
                continue
            candidates = [r for r in self.refs if word in r.value.lower() and word != r.value.lower()]
            if 0 < len(candidates) <= MAX_PARTIAL_CANDIDATES:
                links.append(ValueLink(token.strip(), tuple(candidates), False))
                if pos != -1:
                    covered.append((pos, pos + len(word)))
        return links


def text_columns(catalog: Catalog) -> list[tuple[str, str]]:
    """候选列：文本类型、非主键、非外键。"""
    result = []
    for table, entry in catalog.tables.items():
        for col in entry.get("columns", []):
            col_type = str(col.get("type", "")).upper()
            if col.get("foreign_key") or col["name"].lower() == "id":
                continue
            if col_type.startswith(_TEXT_TYPE_PREFIXES):
                result.append((table, col["name"]))
    return result


async def load_values(catalog: Catalog) -> list[ValueRef]:
    """逐列取 DISTINCT 值，取值数超过 MAX_DISTINCT_VALUES 的列（如用户姓名）跳过。"""
    refs: list[ValueRef] = []
    conn = await asyncpg.connect(settings.database_url, timeout=_CONNECT_TIMEOUT_SECONDS)
    try:
        async with conn.transaction(readonly=True):
            for table, column in text_columns(catalog):
                if not (_IDENTIFIER_RE.match(table) and _IDENTIFIER_RE.match(column)):
                    continue
                rows = await conn.fetch(
                    f'SELECT DISTINCT "{column}" AS v FROM "{table}" WHERE "{column}" IS NOT NULL LIMIT {MAX_DISTINCT_VALUES + 1}',
                    timeout=_QUERY_TIMEOUT_SECONDS,
                )
                if len(rows) > MAX_DISTINCT_VALUES:
                    continue
                refs.extend(ValueRef(table, column, str(r["v"])) for r in rows)
    finally:
        await conn.close()
    return refs


_index: ValueIndex | None = None
_failed_at: float | None = None


async def get_value_index(catalog: Catalog) -> ValueIndex | None:
    global _index, _failed_at
    if not settings.value_linking_enabled:
        return None
    if _index is not None:
        return _index
    if _failed_at is not None and time.monotonic() - _failed_at < _RETRY_AFTER_SECONDS:
        return None
    try:
        refs = await load_values(catalog)
    except Exception as exc:  # noqa: BLE001 - 数据库任何故障都只跳过值链接
        _failed_at = time.monotonic()
        logger.warning("加载维度取值失败，本次跳过值链接：%r", exc)
        return None
    _index = ValueIndex(refs)
    _failed_at = None
    logger.info("值链接已加载 %d 个取值", len(_index.refs))
    return _index


def reset_cache() -> None:
    global _index, _failed_at
    _index = None
    _failed_at = None


def merge_value_links(base: list[ValueLink], extra: list[ValueLink]) -> list[ValueLink]:
    """合并低基数内存值链接与高基数模糊实体链接，按 mention 去重。"""
    seen = {item.mention.lower() for item in base}
    merged = list(base)
    for item in extra:
        key = item.mention.lower()
        if key not in seen:
            seen.add(key)
            merged.append(item)
    return merged


class PgTrigramValueResolver:
    """高基数实体列模糊值链接器：基于 PostgreSQL pg_trgm 相似度检索 Top-K 实体。

    适用于商品名、客户名、门店名等超过 MAX_DISTINCT_VALUES（>200）无法全量缓存在内存的维度列。
    """

    def __init__(
        self,
        dsn: str | None = None,
        *,
        threshold: float = 0.3,
        top_k: int = MAX_PARTIAL_CANDIDATES,
    ) -> None:
        self._dsn = dsn or settings.database_url
        self._threshold = threshold
        self._top_k = top_k

    async def resolve(
        self,
        terms: list[str],
        targets: list[tuple[str, str]],
    ) -> list[ValueLink]:
        """对给定候选词在指定 (table, column) 上用 pg_trgm 查回最相似的实体取值。"""
        valid_targets = [
            (t, c) for t, c in targets if _IDENTIFIER_RE.match(t) and _IDENTIFIER_RE.match(c)
        ]
        clean_terms = [t.strip() for t in terms if len(t.strip()) >= MIN_VALUE_LENGTH]
        if not valid_targets or not clean_terms:
            return []

        conn = await asyncpg.connect(self._dsn, timeout=_CONNECT_TIMEOUT_SECONDS)
        links: list[ValueLink] = []
        try:
            async with conn.transaction(readonly=True):
                for term in clean_terms:
                    refs: list[ValueRef] = []
                    for table, col in valid_targets:
                        sql = (
                            f'SELECT DISTINCT "{col}" AS v, similarity("{col}"::text, $1) AS sim '
                            f'FROM "{table}" '
                            f'WHERE "{col}" IS NOT NULL AND similarity("{col}"::text, $1) >= $2 '
                            f"ORDER BY sim DESC LIMIT {int(self._top_k)}"
                        )
                        rows = await conn.fetch(sql, term, self._threshold, timeout=_QUERY_TIMEOUT_SECONDS)
                        for r in rows:
                            refs.append(ValueRef(table, col, str(r["v"])))
                    if refs:
                        exact = any(r.value.lower() == term.lower() for r in refs)
                        links.append(ValueLink(term, tuple(refs[: self._top_k]), exact))
        except Exception as exc:  # noqa: BLE001 - 高基数实体链接失败不阻断主链路
            logger.warning("pg_trgm 高基数实体链接失败，已跳过：%r", exc)
            return []
        finally:
            await conn.close()
        return links
