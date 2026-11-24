"""DataPilot 数据库连接器 MCP Server。

独立于 backend/ 单独打包，方便在 Claude Code / Claude Desktop 里直接挂载，
用来临时探索样例库结构、手工跑一条只读 SQL，而不用启动整个后端服务。
只读校验是这里单独写的简化版（只允许单条 SELECT），没有依赖 backend 包。
"""

from __future__ import annotations

import datetime
import json
import os
from decimal import Decimal
from pathlib import Path

import asyncpg
import sqlglot
from dotenv import load_dotenv
from mcp.server.fastmcp import FastMCP
from sqlglot import exp
from sqlglot.errors import ParseError

# 本文件路径：mcp_servers/db_connector/server.py -> parents[0]=db_connector, [1]=mcp_servers, [2]=项目根目录
ROOT_DIR = Path(__file__).resolve().parents[2]
DATA_DIR = ROOT_DIR / "data"
SCHEMA_DESCRIPTION_PATH = DATA_DIR / "schema_description.json"

load_dotenv(ROOT_DIR / ".env")
DATABASE_URL = os.environ.get(
    "DATABASE_URL", "postgresql://dp_user:dp_pass@localhost:5432/datapilot"
)

mcp = FastMCP("datapilot-db-connector")

_pool: asyncpg.Pool | None = None


def _load_table_whitelist() -> set[str]:
    try:
        raw = json.loads(SCHEMA_DESCRIPTION_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return set()
    return {entry["table"] for entry in raw}


def _check_readonly_select(sql: str) -> tuple[bool, str]:
    """简化版只读校验：只允许单条 SELECT，且表名必须在白名单内。"""
    whitelist = _load_table_whitelist()
    try:
        statements = [s for s in sqlglot.parse(sql, dialect="postgres") if s is not None]
    except ParseError as exc:
        return False, f"SQL 解析失败：{exc}"

    if len(statements) != 1:
        return False, "只允许提交单条 SQL 语句"

    statement = statements[0]
    if not isinstance(statement, exp.Select):
        return False, "只允许 SELECT 查询，禁止 DDL/DML 等写操作"

    tables = {table.name for table in statement.find_all(exp.Table)}
    unknown = tables - whitelist
    if unknown:
        return False, f"引用了未知或不允许访问的表：{', '.join(sorted(unknown))}"

    return True, ""


def _to_jsonable(value: object) -> object:
    """数据库查询结果里常见的 Decimal/date/datetime 不能直接被 MCP 响应序列化，这里转成基础类型。"""
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (datetime.date, datetime.datetime)):
        return value.isoformat()
    return value


async def _get_pool() -> asyncpg.Pool:
    global _pool
    if _pool is None:
        _pool = await asyncpg.create_pool(DATABASE_URL, min_size=1, max_size=3)
    return _pool


@mcp.tool()
async def query_database(sql: str) -> dict:
    """只读执行一条 SELECT 语句，返回列名和行数据（最多 200 行）。拒绝任何写操作或未知表。"""
    ok, error = _check_readonly_select(sql)
    if not ok:
        return {"error": error}

    pool = await _get_pool()
    async with pool.acquire() as conn:
        async with conn.transaction(readonly=True):
            await conn.execute("SET LOCAL statement_timeout = 5000")
            stmt = await conn.prepare(sql)
            columns = [attr.name for attr in stmt.get_attributes()]
            records = await stmt.fetch()

    rows = [[_to_jsonable(v) for v in record.values()] for record in records[:200]]
    return {"columns": columns, "rows": rows, "row_count": len(records)}


@mcp.tool()
async def list_tables() -> list[dict]:
    """列出样例业务库里所有可查询的表及其中文说明，取自 data/schema_description.json。"""
    try:
        raw = json.loads(SCHEMA_DESCRIPTION_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    return [
        {"table": entry["table"], "description": entry.get("description", "")} for entry in raw
    ]


if __name__ == "__main__":
    mcp.run()
