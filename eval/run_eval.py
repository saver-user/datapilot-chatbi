"""DataPilot 评测脚本：计算 Text-to-SQL 执行准确率（Execution Accuracy, EX）。

用法：
    python run_eval.py                    # 只验证 eval_set.jsonl 里的 expected_sql 能否在数据库中正确执行
    python run_eval.py --with-backend     # 额外请求本地 backend /api/chat，比较执行结果是否一致

详见同目录下的 README.md。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from collections import defaultdict
from dataclasses import dataclass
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
    """一条评测样例：自然语言问题 + 期望的 SQL。"""

    id: str
    question: str
    expected_sql: str | None
    requires_llm: bool
    difficulty: str = ""
    category: str = ""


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


def run_sql(conn: "psycopg.Connection", sql: str) -> list[tuple]:
    """执行只读 SQL，返回结果行；排序后返回，避免数据库行序差异影响比较结果。"""
    with conn.cursor() as cur:
        cur.execute(sql)
        rows = cur.fetchall()
    normalized = [tuple(_normalize_value(v) for v in row) for row in rows]
    return sorted(normalized, key=lambda row: tuple(str(v) for v in row))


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
        if event_type == "sql":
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
    args = parser.parse_args()

    if psycopg is None:
        print('未安装 psycopg，请先执行：pip install "psycopg[binary,pool]"')
        return 1

    cases = load_eval_set()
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
    ex_match = 0
    ex_total = 0
    # (维度, 取值) -> [命中数, 参与比较数]
    groups: dict[tuple[str, str], list[int]] = defaultdict(lambda: [0, 0])

    with conn:
        for case in sql_cases:
            print(f"\n[{case.id}] ({case.difficulty}/{case.category}) {case.question}")
            try:
                expected_rows = run_sql(conn, case.expected_sql)
                sql_ok += 1
                print(f"  期望 SQL 执行成功，返回 {len(expected_rows)} 行")
            except Exception as exc:  # noqa: BLE001
                print(f"  期望 SQL 执行失败：{exc}")
                continue

            if not backend_available:
                continue

            ex_total += 1
            keys = [("难度", case.difficulty or "-"), ("类别", case.category or "-")]
            for key in keys:
                groups[key][1] += 1
            try:
                backend_result = call_backend(args.backend_url, case.question)
            except Exception as exc:  # noqa: BLE001
                print(f"  调用 backend 失败：{exc}")
                continue

            if backend_result.get("error"):
                print(f"  backend 返回错误：{backend_result['error']}")
                continue

            backend_sql = backend_result.get("sql")
            if not backend_sql:
                print("  backend 未返回 sql 事件，跳过比较")
                continue

            try:
                actual_rows = run_sql(conn, backend_sql)
            except Exception as exc:  # noqa: BLE001
                print(f"  backend 返回的 SQL 执行失败：{exc}")
                continue

            if actual_rows == expected_rows:
                ex_match += 1
                for key in keys:
                    groups[key][0] += 1
                print("  执行结果一致")
            else:
                print("  执行结果不一致")
                print(f"    SQL：{backend_sql}")
                print(f"    期望：{expected_rows[:10]}")
                print(f"    实际：{actual_rows[:10]}")

    print("\n" + "=" * 40)
    print(f"expected_sql 有效性：{sql_ok}/{len(sql_cases)}（另有 {len(cases) - len(sql_cases)} 题只用于检索评测）")
    if args.with_backend:
        if backend_available:
            if ex_total:
                print(f"执行准确率 EX：{ex_match}/{ex_total} = {ex_match / ex_total:.1%}")
                for (dim, value), (hit, n) in sorted(groups.items()):
                    print(f"  {dim} {value}：{hit}/{n} = {hit / n:.1%}")
            else:
                print("没有可比较的题目")
        else:
            print("backend 未启动，未计算执行准确率 EX")
    return 0


if __name__ == "__main__":
    sys.exit(main())
