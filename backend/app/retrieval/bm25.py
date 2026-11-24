"""BM25 关键词检索：jieba 分词（用 schema 关键词、枚举值、指标别名做自定义词典）+ Okapi BM25 打分。"""

from __future__ import annotations

import math
import re
from collections import Counter

import jieba

from app.retrieval.catalog import Catalog, Document

jieba.setLogLevel(60)

_STOPWORDS = {
    "的", "了", "是", "有", "和", "与", "及", "或", "在", "按", "把", "被", "给", "看", "下", "里",
    "吗", "呢", "吧", "啊", "呀", "多少", "什么", "哪些", "哪个", "怎么", "怎样", "为什么", "如何",
    "每个", "各个", "一共", "总共", "分别", "一下", "一个", "这个", "那个", "请", "帮", "我", "我们",
    "查询", "统计", "数据", "情况", "字段", "表", "取值", "关联", "相关", "相关词", "id", "主键",
}
_TOKEN_RE = re.compile(r"[\w一-鿿]+")


class Tokenizer:
    def __init__(self, vocabulary: set[str]) -> None:
        self._jieba = jieba.Tokenizer()
        self._vocabulary = sorted(w for w in vocabulary if len(w) >= 2)
        for word in self._vocabulary:
            self._jieba.add_word(word, freq=2000)

    def tokenize(self, text: str) -> list[str]:
        text = text.lower()
        tokens = []
        for piece in self._jieba.cut_for_search(text):
            piece = piece.strip()
            if not piece or not _TOKEN_RE.fullmatch(piece) or piece in _STOPWORDS:
                continue
            tokens.append(piece)
        # jieba 会把"各地区"切成"各地/区"、"各类目"切成"各类/目的"，领域词典里的词只要出现就补上
        seen = set(tokens)
        tokens.extend(w for w in self._vocabulary if w not in seen and w not in _STOPWORDS and w in text)
        return tokens


def build_vocabulary(catalog: Catalog) -> set[str]:
    words: set[str] = set()
    for name, entry in catalog.tables.items():
        words.add(name.lower())
        words.update(k.lower() for k in entry.get("keywords", []))
        for col in entry.get("columns", []):
            words.add(col["name"].lower())
            words.update(str(v).lower() for v in col.get("values", []))
    for name, entry in catalog.metrics.items():
        words.add(name.lower())
        words.update(a.lower() for a in entry.get("aliases", []))
    return words


class BM25Index:
    def __init__(self, documents: list[Document], tokenizer: Tokenizer, *, k1: float = 1.5, b: float = 0.75) -> None:
        self.documents = documents
        self.tokenizer = tokenizer
        self.k1 = k1
        self.b = b
        self._tfs = [Counter(tokenizer.tokenize(d.content)) for d in documents]
        self._lengths = [sum(tf.values()) for tf in self._tfs]
        self._avg_len = (sum(self._lengths) / len(self._lengths)) if self._lengths else 0.0
        df: Counter[str] = Counter()
        for tf in self._tfs:
            df.update(tf.keys())
        n = len(documents)
        self._idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    def search(self, query: str, *, doc_type: str | None = None) -> list[tuple[Document, float]]:
        """返回得分大于 0 的文档，按得分降序。"""
        terms = set(self.tokenizer.tokenize(query))
        scored = []
        for doc, tf, length in zip(self.documents, self._tfs, self._lengths):
            if doc_type and doc.doc_type != doc_type:
                continue
            score = 0.0
            for term in terms:
                freq = tf.get(term)
                if not freq:
                    continue
                norm = self.k1 * (1 - self.b + self.b * length / self._avg_len)
                score += self._idf[term] * freq * (self.k1 + 1) / (freq + norm)
            if score > 0:
                scored.append((doc, score))
        scored.sort(key=lambda item: item[1], reverse=True)
        return scored
