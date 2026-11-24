"""DataPilot 数据库连接器 MCP Server。

独立于 backend/ 单独打包，方便在 Claude Code / Claude Desktop 里直接挂载，
用来临时探索样例库结构、查看指标口径、手工跑一条只读 SQL，而不用启动整个后端服务。
只读校验是这里单独写的（没有依赖 backend 包），规则与 backend 的 sql_guard 保持同一方向但更严格一些。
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
METRICS_PATH = DATA_DIR / "metrics.json"

MAX_ROWS = 200
DIALECT = "postgres"
ALLOWED_SCHEMAS = {"", "public"}
ALLOWED_TABLE_FUNCTIONS = (exp.ExplodingGenerateSeries, exp.GenerateSeries)
BLOCKED_FUNCTION_PREFIXES = ("pg_", "lo_", "dblink")
BLOCKED_FUNCTIONS = {
    "set_config",
    "current_setting",
    "query_to_xml",
    "query_to_xml_and_xmlschema",
    "table_to_xml",
    "cursor_to_xml",
}
WRITE_NODES = (
    exp.Insert,
    exp.Update,
    exp.Delete,
    exp.Merge,
    exp.Create,
    exp.Drop,
    exp.Alter,
    exp.TruncateTable,
    exp.Command,
)

load_dotenv(ROOT_DIR / ".env")
DATABASE_URL = os.environ.get(
    "DATABASE_URL", "postgresql://dp_user:dp_pass@localhost:5432/datapilot"
)

mcp = FastMCP("datapilot-db-connector")

_pool: asyncpg.Pool | None = None


def _load_json_list(path: Path) -> list[dict]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    return raw if isinstance(raw, list) else []


def _load_schema_description() -> list[dict]:
    return _load_json_list(SCHEMA_DESCRIPTION_PATH)


def _load_table_whitelist() -> set[str]:
    return {entry["table"] for entry in _load_schema_description()}


def _identifier_name(node: exp.Expression | None) -> str:
    """按 PostgreSQL 规则取标识符：未加引号的折叠成小写，加了引号的保持原样。"""
    if isinstance(node, exp.Identifier):
        return node.this if node.quoted else node.this.lower()
    if node is None:
        return ""
    return node.name.lower()


def _function_name(func: exp.Func) -> str:
    if isinstance(func, exp.Anonymous):
        return str(func.this).lower()
    return func.sql_name().lower()


def _check_readonly_select(sql: str) -> tuple[bool, str]:
    """只读校验，通过时第二个返回值是补好 LIMIT 后要实际执行的 SQL，失败时是错误原因。

    规则：只允许单条 SELECT（可含 WITH / UNION / 子查询）；不允许任何写操作节点、SELECT INTO、
    行锁；只能访问 public schema 下白名单里的业务表；禁止调用 pg_* 等系统函数；
    没有 LIMIT 或 LIMIT 超过 200 时改成 LIMIT 200。
    """
    whitelist = _load_table_whitelist()
    if not whitelist:
        return False, f"无法读取表白名单：{SCHEMA_DESCRIPTION_PATH}"

    try:
        statements = [s for s in sqlglot.parse(sql, dialect=DIALECT) if s is not None]
    except ParseError as exc:
        return False, f"SQL 解析失败：{exc}"

    if len(statements) != 1:
        return False, "只允许提交单条 SQL 语句"

    statement = statements[0]
    if not isinstance(statement, (exp.Select, exp.SetOperation)):
        return False, "只允许 SELECT 查询，禁止 DDL/DML 等写操作"

    write_node = next(statement.find_all(*WRITE_NODES), None)
    if write_node is not None:
        return False, f"查询中包含写操作（{write_node.key.upper()}），只允许只读查询"

    for select in statement.find_all(exp.Select):
        if select.args.get("into") is not None:
            return False, "不允许 SELECT INTO（会创建新表）"
        if select.args.get("locks"):
            return False, "不允许 FOR UPDATE / FOR SHARE 等行锁"

    cte_names = {
        _identifier_name(cte.args["alias"].this)
        for cte in statement.find_all(exp.CTE)
        if cte.args.get("alias") is not None
    }

    for table in statement.find_all(exp.Table):
        if not isinstance(table.this, exp.Identifier):
            if isinstance(table.this, ALLOWED_TABLE_FUNCTIONS):
                continue
            return False, "FROM 中只允许出现业务表或 generate_series"
        schema = _identifier_name(table.args.get("db"))
        catalog = _identifier_name(table.args.get("catalog"))
        name = _identifier_name(table.this)
        if catalog or schema not in ALLOWED_SCHEMAS:
            qualified = ".".join(part for part in (catalog, schema, name) if part)
            return False, f"不允许访问非业务 schema 下的表：{qualified}"
        if not schema and name in cte_names:
            continue
        if name not in whitelist:
            return False, f"引用了未知或不允许访问的表：{name}"

    for func in statement.find_all(exp.Func):
        name = _function_name(func)
        if name in BLOCKED_FUNCTIONS or name.startswith(BLOCKED_FUNCTION_PREFIXES):
            return False, f"不允许调用系统函数：{name}"

    limit = statement.args.get("limit")
    limit_value = limit.expression if isinstance(limit, exp.Limit) else None
    if not (
        isinstance(limit_value, exp.Literal)
        and limit_value.is_int
        and int(limit_value.this) <= MAX_ROWS
    ):
        statement = statement.limit(MAX_ROWS)

    return True, statement.sql(dialect=DIALECT)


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
    """只读执行一条 SELECT 语句，返回列名和行数据（最多 200 行，没写 LIMIT 会自动补上）。
    只能访问 list_tables 列出的业务表，拒绝写操作、多条语句、meta/pg_catalog 等非业务 schema。"""
    ok, checked = _check_readonly_select(sql)
    if not ok:
        return {"error": checked}

    try:
        pool = await _get_pool()
        async with pool.acquire() as conn:
            async with conn.transaction(readonly=True):
                await conn.execute("SET LOCAL statement_timeout = 5000")
                await conn.execute("SET LOCAL search_path = public")
                stmt = await conn.prepare(checked)
                columns = [attr.name for attr in stmt.get_attributes()]
                records = await stmt.fetch()
    except (OSError, asyncpg.PostgresError) as exc:
        return {"error": f"数据库执行失败：{exc}", "sql": checked}

    rows = [[_to_jsonable(v) for v in record.values()] for record in records[:MAX_ROWS]]
    return {"sql": checked, "columns": columns, "rows": rows, "row_count": len(rows)}


@mcp.tool()
async def list_tables() -> list[dict]:
    """列出样例业务库里所有可查询的表及其中文说明，取自 data/schema_description.json。"""
    return [
        {"table": entry["table"], "description": entry.get("description", "")}
        for entry in _load_schema_description()
    ]


@mcp.tool()
async def describe_table(table_name: str) -> dict:
    """返回一张业务表的说明和全部字段：字段名、类型、中文描述、枚举值（values）、外键（foreign_key，格式 表.列）。"""
    entries = _load_schema_description()
    target = table_name.strip().lower()
    for entry in entries:
        if entry["table"] == target:
            columns = []
            for column in entry.get("columns", []):
                item = {
                    "name": column["name"],
                    "type": column.get("type", ""),
                    "description": column.get("description", ""),
                }
                if column.get("values"):
                    item["values"] = column["values"]
                if column.get("foreign_key"):
                    item["foreign_key"] = column["foreign_key"]
                columns.append(item)
            return {
                "table": entry["table"],
                "description": entry.get("description", ""),
                "columns": columns,
            }
    return {
        "error": f"未知的表：{table_name}",
        "available_tables": [entry["table"] for entry in entries],
    }


@mcp.tool()
async def list_metrics() -> list[dict]:
    """列出业务指标口径（GMV、订单量、客单价、退款率、转化率等），每条含 name/aliases/description/sql/tables，取自 data/metrics.json。"""
    return [
        {
            "name": metric["name"],
            "aliases": metric.get("aliases", []),
            "description": metric.get("description", ""),
            "sql": metric.get("sql", ""),
            "tables": metric.get("tables", []),
        }
        for metric in _load_json_list(METRICS_PATH)
    ]


if __name__ == "__main__":
    mcp.run()
