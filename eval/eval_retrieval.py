"""Schema 召回评测：对比 keyword / bm25 / vector / hybrid 四种模式的表召回效果。

用法（在项目根目录或任意目录）：
    backend\\.venv\\Scripts\\python.exe eval\\eval_retrieval.py [--modes hybrid bm25] [--top-k 4] [--verbose] [--no-save]

指标（按 eval_set.jsonl 里的 gold_tables 计算）：
- Recall：每题 |召回 ∩ 标注| / |标注| 的平均值
- 完全召回率：标注表全部被召回的题目占比（SQL 能写对的前提）
- 精确率：每题 |召回 ∩ 标注| / |召回| 的平均值
- 平均表数：每题召回的表数量，越少 prompt 越短
- 平均耗时：单题检索耗时（毫秒），向量模式每个模式开始前都会清空查询向量缓存
结果默认另存一份 JSON 到 eval/results/。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from datetime import datetime
from pathlib import Path

EVAL_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = EVAL_DIR.parent
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

from app.retrieval import MODES, retrieve  # noqa: E402
from app.retrieval.embedding import clear_query_cache, embed_query  # noqa: E402
from app.retrieval.vector_store import close_pool  # noqa: E402

EVAL_SET_PATH = EVAL_DIR / "eval_set.jsonl"
RESULTS_DIR = EVAL_DIR / "results"


def load_cases(path: Path = EVAL_SET_PATH) -> list[dict]:
    cases = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            obj = json.loads(line)
            if obj.get("gold_tables"):
                cases.append(obj)
    return cases


async def evaluate_mode(mode: str, cases: list[dict], top_k: int | None) -> dict:
    clear_query_cache()
    rows = []
    for case in cases:
        start = time.perf_counter()
        result = await retrieve(case["question"], mode=mode, top_k=top_k)
        elapsed_ms = (time.perf_counter() - start) * 1000
        gold = set(case["gold_tables"])
        pred = set(result.tables)
        hit = len(gold & pred)
        rows.append(
            {
                "id": case["id"],
                "question": case["question"],
                "difficulty": case.get("difficulty", ""),
                "gold": sorted(gold),
                "pred": result.tables,
                "metrics": result.metrics,
                "effective_mode": result.mode,
                "missing": sorted(gold - pred),
                "extra": sorted(pred - gold),
                "recall": hit / len(gold),
                "precision": hit / len(pred) if pred else 0.0,
                "full_recall": gold <= pred,
                "latency_ms": elapsed_ms,
            }
        )
    n = len(rows)
    return {
        "mode": mode,
        "effective_modes": sorted({r["effective_mode"] for r in rows}),
        "recall": sum(r["recall"] for r in rows) / n,
        "full_recall_rate": sum(r["full_recall"] for r in rows) / n,
        "precision": sum(r["precision"] for r in rows) / n,
        "avg_tables": sum(len(r["pred"]) for r in rows) / n,
        "avg_latency_ms": sum(r["latency_ms"] for r in rows) / n,
        "cases": rows,
    }


def print_summary(summaries: list[dict], n_cases: int, top_k: int | None) -> None:
    print(f"\n评测题数：{n_cases}，top_k：{top_k or '默认(settings.retrieval_top_k)'}")
    header = f"{'模式':<14}{'Recall':>8}{'完全召回率':>10}{'精确率':>8}{'平均表数':>8}{'平均耗时ms':>12}"
    print(header)
    print("-" * 64)
    for s in summaries:
        label = s["mode"] if s["effective_modes"] == [s["mode"]] else f"{s['mode']}*"
        print(
            f"{label:<14}{s['recall']:>8.3f}{s['full_recall_rate']:>13.1%}{s['precision']:>10.3f}"
            f"{s['avg_tables']:>10.2f}{s['avg_latency_ms']:>13.1f}"
        )
    if any(s["effective_modes"] != [s["mode"]] for s in summaries):
        print("* 有题目因向量服务不可用发生了退化，实际模式：")
        for s in summaries:
            print(f"  {s['mode']}: {', '.join(s['effective_modes'])}")


def print_misses(summary: dict) -> None:
    misses = [r for r in summary["cases"] if not r["full_recall"]]
    print(f"\n[{summary['mode']}] 未完全召回 {len(misses)} 题：")
    for r in misses:
        print(f"  {r['id']} {r['question']}\n     缺：{r['missing']}  召回：{r['pred']}")


async def main_async(args: argparse.Namespace) -> int:
    cases = load_cases()
    if not cases:
        print(f"{EVAL_SET_PATH} 里没有带 gold_tables 的题目")
        return 1
    if any(m in ("vector", "hybrid") for m in args.modes):
        try:
            await embed_query("预热向量模型")
        except Exception as exc:  # noqa: BLE001 - 预热失败不影响评测，检索内部会退化
            print(f"警告：向量服务预热失败（{exc!r}），vector/hybrid 会退化为 BM25")

    summaries = []
    try:
        for mode in args.modes:
            summaries.append(await evaluate_mode(mode, cases, args.top_k))
    finally:
        await close_pool()

    print_summary(summaries, len(cases), args.top_k)
    if args.verbose:
        for s in summaries:
            print_misses(s)

    if not args.no_save:
        RESULTS_DIR.mkdir(exist_ok=True)
        out = RESULTS_DIR / f"retrieval_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
        out.write_text(
            json.dumps({"top_k": args.top_k, "summaries": summaries}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"\n明细已保存到 {out}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="DataPilot Schema 召回评测")
    parser.add_argument("--modes", nargs="+", default=list(MODES), choices=MODES)
    parser.add_argument("--top-k", type=int, default=None)
    parser.add_argument("--verbose", "-v", action="store_true", help="打印每个模式未完全召回的题目")
    parser.add_argument("--no-save", action="store_true", help="不写 eval/results/ 下的明细 JSON")
    return asyncio.run(main_async(parser.parse_args()))


if __name__ == "__main__":
    sys.exit(main())
