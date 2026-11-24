"""DataPilot 评测脚本：计算 Text-to-SQL 执行准确率（Execution Accuracy, EX）。

用法：
    python run_eval.py                    # 只验证 eval_set.jsonl 里的 expected_sql 能否在数据库中正确执行
    python run_eval.py --with-backend     # 额外请求本地 backend /api/chat，比较执行结果是否一致

详见同目录下的 README.md。
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.request
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

try:
    import psycopg
except ImportError:  # pragma: no cover - 允许本文件在未安装依赖的环境里也能被语法检查
    psycopg = None

EVAL_SET_PATH = Path(__file__).resolve().parent / "eval_set.jsonl"
PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_BACKEND_URL = "http://localhost:8000"


def load_env_file(env_path: Path) -> dict[str, str]:
    """极简 .env 解析（不引入额外依赖），仅用于本评测脚本独立运行的场景。"""
    values: dict[str, str] = {}
    if not env_path.exists():
        return values
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        values[key.strip()] = value.strip()
    return values


def get_database_url() -> str:
    """优先读取环境变量 DATABASE_URL，否则回退到项目根目录 .env，再否则使用默认值。"""
    if os.environ.get("DATABASE_URL"):
        return os.environ["DATABASE_URL"]
    env_values = load_env_file(PROJECT_ROOT / ".env")
    return env_values.get(
        "DATABASE_URL", "postgresql://dp_user:dp_pass@localhost:5432/datapilot"
    )


@dataclass
class EvalCase:
    """一条评测样例：自然语言问题 + 期望的 SQL（alt_expected_sqls 为同样正确的其他结果形态）。"""

    id: str
    question: str
    expected_sql: str | None
    requires_llm: bool
    difficulty: str = ""
    category: str = ""
    alt_expected_sqls: list[str] = field(default_factory=list)

    @property
    def reference_sqls(self) -> list[str]:
        return [s for s in [self.expected_sql, *self.alt_expected_sqls] if s]


def load_eval_set(path: Path = EVAL_SET_PATH) -> list[EvalCase]:
    """逐行读取 eval_set.jsonl。"""
    cases: list[EvalCase] = []
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            obj = json.loads(line)
            cases.append(
                EvalCase(
                    id=obj["id"],
                    question=obj["question"],
                    expected_sql=obj.get("expected_sql"),
                    requires_llm=bool(obj.get("requires_llm", False)),
                    difficulty=obj.get("difficulty", ""),
                    category=obj.get("category", ""),
                    alt_expected_sqls=list(obj.get("alt_expected_sqls") or []),
                )
            )
    return cases


def _normalize_value(value: Any) -> Any:
    # 数值统一成保留 4 位小数的 float，避免 Decimal/float、ROUND 精度不同导致误判
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, (int, float, Decimal)):
        return round(float(value), 4)
    return value


def fetch_rows(conn: "psycopg.Connection", sql: str) -> list[tuple]:
    with conn.cursor() as cur:
        cur.execute(sql)
        return [tuple(row) for row in cur.fetchall()]


def strict_rows(rows: list[tuple]) -> list[tuple]:
    """严格口径：列数、列顺序、取值类型都要一致，数值保留 4 位小数，忽略行序。"""
    normalized = [tuple(_normalize_value(v) for v in row) for row in rows]
    return sorted(normalized, key=lambda row: tuple(str(v) for v in row))


def run_sql(conn: "psycopg.Connection", sql: str) -> list[tuple]:
    """执行只读 SQL，返回严格口径归一化并排序后的结果行。"""
    return strict_rows(fetch_rows(conn, sql))


_ISO_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_ISO_MONTH_RE = re.compile(r"^(\d{4})-(\d{2})$")
REL_TOL = 1e-4
ABS_TOL = 1e-4


def canonical_value(value: Any) -> Any:
    """宽松口径的取值归一化：数值转 float；零点的时间戳转日期；'YYYY-MM-DD' 字符串转日期，'YYYY-MM' 转当月 1 日。"""
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, (int, float, Decimal)):
        return float(value)
    if isinstance(value, datetime):
        if (value.hour, value.minute, value.second, value.microsecond) == (0, 0, 0, 0):
            return value.date()
        return value.replace(tzinfo=None)
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        text = value.strip()
        m = _ISO_DATE_RE.match(text)
        if m:
            try:
                return date(int(m[1]), int(m[2]), int(m[3]))
            except ValueError:
                return text
        m = _ISO_MONTH_RE.match(text)
        if m and 1 <= int(m[2]) <= 12:
            return date(int(m[1]), int(m[2]), 1)
        return text
    return value


def values_equal(a: Any, b: Any) -> bool:
    if isinstance(a, float) and isinstance(b, float):
        return math.isclose(a, b, rel_tol=REL_TOL, abs_tol=ABS_TOL)
    return type(a) is type(b) and a == b


def _rows_multiset_equal(expected: list[tuple], actual: list[tuple]) -> bool:
    if len(expected) != len(actual):
        return False
    unused = list(range(len(actual)))
    for row in expected:
        for pos, idx in enumerate(unused):
            other = actual[idx]
            if all(values_equal(x, y) for x, y in zip(row, other)):
                del unused[pos]
                break
        else:
            return False
    return True


def results_match(expected_rows: list[tuple], actual_rows: list[tuple]) -> bool:
    """宽松口径：行数相同，且期望结果的每一列都能一一对应到实际结果中不同的某一列，
    按这个对应关系投影后两边的行（多重集合，忽略行序）逐值相等。

    实际结果允许多出列（例如多带了 ID 或名称列），不允许多出或缺少行；
    数值按相对/绝对误差 1e-4 比较（兼容 ROUND 到 2 位与不取整），日期与 'YYYY-MM-DD' / 'YYYY-MM' 字符串视为同一取值。
    """
    if len(expected_rows) != len(actual_rows):
        return False
    if not expected_rows:
        return True
    exp = [tuple(canonical_value(v) for v in row) for row in expected_rows]
    act = [tuple(canonical_value(v) for v in row) for row in actual_rows]
    n_exp, n_act = len(exp[0]), len(act[0])
    if n_exp > n_act:
        return False

    exp_cols = [[row[j] for row in exp] for j in range(n_exp)]
    act_cols = [[row[c] for row in act] for c in range(n_act)]
    candidates = [
        [c for c in range(n_act) if _rows_multiset_equal([(v,) for v in exp_cols[j]], [(v,) for v in act_cols[c]])]
        for j in range(n_exp)
    ]
    if any(not cands for cands in candidates):
        return False

    def assign(j: int, used: tuple[int, ...]) -> bool:
        if j == n_exp:
            projected = [tuple(row[c] for c in used) for row in act]
            return _rows_multiset_equal(exp, projected)
        return any(assign(j + 1, (*used, c)) for c in candidates[j] if c not in used)

    return assign(0, ())


def compare_to_references(references: list[list[tuple]], actual: list[tuple]) -> tuple[bool, bool]:
    """返回 (严格口径是否一致, 宽松口径是否一致)，与任意一个参考答案一致即算一致。"""
    actual_strict = strict_rows(actual)
    strict = any(strict_rows(ref) == actual_strict for ref in references)
    lenient = strict or any(results_match(ref, actual) for ref in references)
    return strict, lenient


def call_backend(backend_url: str, question: str, timeout: float = 180.0) -> dict[str, Any]:
    """调用后端 POST /api/chat，解析 SSE 事件流。

    v1 后端会把整条链路跑完后一次性依次发出 sql / result / answer / done 事件，
    所以这里直接读取完整响应体再按 "\\n\\n" 切分即可，不需要真正的流式读取。
    """
    url = f"{backend_url.rstrip('/')}/api/chat"
    payload = json.dumps({"message": question}).encode("utf-8")
    req = urllib.request.Request(
        url, data=payload, headers={"Content-Type": "application/json"}, method="POST"
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = resp.read().decode("utf-8")

    result: dict[str, Any] = {}
    for block in body.split("\n\n"):
        block = block.strip()
        if not block.startswith("data:"):
            continue
        data_str = block[len("data:"):].strip()
        if not data_str:
            continue
        event = json.loads(data_str)
        event_type = event.get("type")
        if event_type == "retrieval":
            result["tables"] = event.get("tables")
            result["metrics"] = event.get("metrics")
        elif event_type == "sql":
            result["sql"] = event.get("sql")
        elif event_type == "result":
            result["columns"] = event.get("columns")
            result["rows"] = event.get("rows")
        elif event_type == "answer":
            result["answer"] = event.get("content")
        elif event_type == "error":
            result["error"] = event.get("message")
    return result


def check_backend_alive(backend_url: str, timeout: float = 3.0) -> bool:
    """探测 backend 的 /health 是否可访问。"""
    try:
        req = urllib.request.Request(f"{backend_url.rstrip('/')}/health", method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status == 200
    except (urllib.error.URLError, OSError):
        return False


def main() -> int:
    parser = argparse.ArgumentParser(description="DataPilot 执行准确率（EX）评测脚本")
    parser.add_argument(
        "--with-backend",
        action="store_true",
        help="同时请求本地 backend /api/chat，比较其返回的 SQL 执行结果与 expected_sql 是否一致",
    )
    parser.add_argument(
        "--backend-url",
        default=os.environ.get("NEXT_PUBLIC_BACKEND_URL", DEFAULT_BACKEND_URL),
        help="后端服务地址，默认读取环境变量 NEXT_PUBLIC_BACKEND_URL，否则为 http://localhost:8000",
    )
    parser.add_argument("--timeout", type=float, default=300.0, help="单题请求后端的超时秒数")
    parser.add_argument("--output", type=Path, default=None, help="把每题明细（SQL、耗时、比较结果）写成 JSON")
    parser.add_argument("--eval-set", type=Path, default=EVAL_SET_PATH, help="评测集 jsonl 路径，默认 eval/eval_set.jsonl")
    args = parser.parse_args()

    if psycopg is None:
        print('未安装 psycopg，请先执行：pip install "psycopg[binary,pool]"')
        return 1

    cases = load_eval_set(args.eval_set)
    database_url = get_database_url()

    backend_available = False
    if args.with_backend:
        backend_available = check_backend_alive(args.backend_url)
        if not backend_available:
            print(
                f"警告：无法连接后端 {args.backend_url}/health，"
                "请先启动 backend 服务（例如在 backend/ 目录下运行："
                "uvicorn app.main:app --port 8000）。\n"
                "本次将只验证 expected_sql 是否能在数据库里正确执行，不计算与后端结果的一致性。"
            )

    try:
        # autocommit：某条 SQL 报错时不会让后续题目都卡在已中止的事务里
        conn = psycopg.connect(database_url, autocommit=True)
    except Exception as exc:  # noqa: BLE001 - 对任意连接失败都给出友好提示
        print(f"无法连接数据库 {database_url}：{exc}")
        print('请先执行 docker compose up -d postgres 启动数据库，并确认 .env 中的 DATABASE_URL 正确。')
        return 1

    sql_cases = [c for c in cases if c.expected_sql]
    sql_ok = 0
    ex_strict = 0
    ex_match = 0
    ex_total = 0
    # (维度, 取值) -> [宽松口径命中数, 严格口径命中数, 参与比较数]
    groups: dict[tuple[str, str], list[int]] = defaultdict(lambda: [0, 0, 0])
    records: list[dict[str, Any]] = []

    with conn:
        for case in sql_cases:
            print(f"\n[{case.id}] ({case.difficulty}/{case.category}) {case.question}")
            try:
                references = [fetch_rows(conn, sql) for sql in case.reference_sqls]
                sql_ok += 1
                shapes = "、".join(str(len(r)) for r in references)
                print(f"  期望 SQL 执行成功，返回 {shapes} 行（共 {len(references)} 个参考答案）")
            except Exception as exc:  # noqa: BLE001
                print(f"  期望 SQL 执行失败：{exc}")
                continue

            if not backend_available:
                continue

            ex_total += 1
            keys = [("难度", case.difficulty or "-"), ("类别", case.category or "-")]
            for key in keys:
                groups[key][2] += 1
            record: dict[str, Any] = {"id": case.id, "question": case.question, "strict": False, "match": False}
            records.append(record)
            start = time.perf_counter()
            try:
                backend_result = call_backend(args.backend_url, case.question, timeout=args.timeout)
            except Exception as exc:  # noqa: BLE001
                print(f"  调用 backend 失败：{exc}")
                record["error"] = f"调用 backend 失败：{exc}"
                continue
            finally:
                record["elapsed_s"] = round(time.perf_counter() - start, 2)
            record.update(
                {
                    "tables": backend_result.get("tables"),
                    "metrics": backend_result.get("metrics"),
                    "sql": backend_result.get("sql"),
                    "answer": backend_result.get("answer"),
                }
            )

            if backend_result.get("error"):
                print(f"  backend 返回错误：{backend_result['error']}")
                record["error"] = backend_result["error"]
                continue

            backend_sql = backend_result.get("sql")
            if not backend_sql:
                print("  backend 未返回 sql 事件，跳过比较")
                continue

            try:
                actual_rows = fetch_rows(conn, backend_sql)
            except Exception as exc:  # noqa: BLE001
                print(f"  backend 返回的 SQL 执行失败：{exc}")
                record["error"] = f"SQL 执行失败：{exc}"
                continue

            strict, lenient = compare_to_references(references, actual_rows)
            record.update({"strict": strict, "match": lenient, "actual_rows": [list(r) for r in actual_rows[:10]]})
            ex_strict += strict
            ex_match += lenient
            for key in keys:
                groups[key][0] += lenient
                groups[key][1] += strict
            if lenient:
                print("  执行结果一致" + ("" if strict else "（宽松口径）"))
            else:
                print("  执行结果不一致")
                print(f"    SQL：{backend_sql}")
                print(f"    期望：{strict_rows(references[0])[:10]}")
                print(f"    实际：{strict_rows(actual_rows)[:10]}")

    print("\n" + "=" * 40)
    print(f"expected_sql 有效性：{sql_ok}/{len(sql_cases)}（另有 {len(cases) - len(sql_cases)} 题只用于检索评测）")
    if args.with_backend:
        if backend_available:
            if ex_total:
                print(f"执行准确率 EX：{ex_match}/{ex_total} = {ex_match / ex_total:.1%}")
                print(f"严格口径 EX（列完全一致）：{ex_strict}/{ex_total} = {ex_strict / ex_total:.1%}")
                for (dim, value), (hit, strict_hit, n) in sorted(groups.items()):
                    print(f"  {dim} {value}：{hit}/{n} = {hit / n:.1%}（严格 {strict_hit}/{n}）")
            else:
                print("没有可比较的题目")
        else:
            print("backend 未启动，未计算执行准确率 EX")

    if args.output and records:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        summary = {"backend_url": args.backend_url, "ex": ex_match, "ex_strict": ex_strict, "n": ex_total, "records": records}
        args.output.write_text(json.dumps(summary, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        print(f"\n明细已保存到 {args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

