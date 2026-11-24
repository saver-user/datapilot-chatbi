"""基于 sqlglot 的 SQL AST 安全校验。

规则：只允许单条查询（SELECT / WITH / UNION / INTERSECT / EXCEPT）；真实表必须在白名单内且只能在 public schema；
禁止 SELECT INTO、行锁和危险函数；最外层没有 LIMIT 时补 LIMIT 200，超过 1000 时压到 1000。
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError, SqlglotError
from sqlglot.optimizer.scope import traverse_scope

logger = logging.getLogger(__name__)

DEFAULT_LIMIT = 200
MAX_LIMIT = 1000
DIALECT = "postgres"
ALLOWED_SCHEMAS = {"", "public"}

_FORBIDDEN_FUNCTIONS = {
    "pg_read_file",
    "pg_read_binary_file",
    "pg_ls_dir",
    "pg_stat_file",
    "lo_import",
    "lo_export",
    "lo_get",
    "lo_put",
    "lo_from_bytea",
    "set_config",
    "current_setting",
    "pg_terminate_backend",
    "pg_cancel_backend",
    "pg_reload_conf",
    "pg_rotate_logfile",
    "pg_promote",
    "version",
    "query_to_xml",
    "query_to_xml_and_xmlschema",
    "table_to_xml",
    "database_to_xml",
    "pg_advisory_lock",
    "pg_advisory_xact_lock",
}
_FORBIDDEN_FUNCTION_PREFIXES = ("pg_sleep", "dblink", "pg_ls_", "pg_read_", "lo_", "pg_file")

_FORBIDDEN_NODE_NAMES = (
    "Insert",
    "Update",
    "Delete",
    "Merge",
    "Create",
    "Drop",
    "Alter",
    "Command",
    "Copy",
    "Grant",
    "TruncateTable",
    "Into",
    "Lock",
)
_FORBIDDEN_NODES = tuple(
    getattr(exp, name) for name in _FORBIDDEN_NODE_NAMES if hasattr(exp, name)
)

_FUNC_NAME_RE = re.compile(r"^\s*([A-Za-z_][\w$]*)\s*\(")


@dataclass
class ValidationResult:
    valid: bool
    sql: str | None = None
    error: str | None = None


def _load_table_whitelist(schema_path: Path) -> set[str] | None:
    try:
        raw = json.loads(schema_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return {entry["table"].lower() for entry in raw}


def _function_name(node: exp.Func) -> str:
    if isinstance(node, exp.Anonymous):
        return str(node.name).lower()
    # 非 Anonymous 的函数类名不一定等于 SQL 函数名（如 version() 解析为 CurrentVersion），按生成的 SQL 取名
    match = _FUNC_NAME_RE.match(node.sql(dialect=DIALECT))
    return match.group(1).lower() if match else ""


def _is_forbidden_function(name: str) -> bool:
    return name in _FORBIDDEN_FUNCTIONS or name.startswith(_FORBIDDEN_FUNCTION_PREFIXES)


def _cte_reference_ids(statement: exp.Expression) -> set[int]:
    """返回所有指向 CTE（而非真实表）的 Table 节点 id，按作用域判断，避免同名 CTE 在作用域外被误放行。"""
    refs: set[int] = set()
    try:
        scopes = traverse_scope(statement)
    except SqlglotError:
        logger.warning("SQL 作用域分析失败，退化为按 CTE 名全局排除", exc_info=True)
        cte_names = {cte.alias_or_name.lower() for cte in statement.find_all(exp.CTE)}
        return {
            id(t)
            for t in statement.find_all(exp.Table)
            if not t.db and not t.catalog and t.name.lower() in cte_names
        }
    for scope in scopes:
        cte_names = {name.lower() for name in scope.cte_sources}
        for table in scope.tables:
            if not table.db and not table.catalog and table.name.lower() in cte_names:
                refs.add(id(table))
    return refs


def _check_tables(statement: exp.Expression, whitelist: set[str]) -> str | None:
    cte_refs = _cte_reference_ids(statement)
    disallowed: set[str] = set()
    for table in statement.find_all(exp.Table):
        # FROM generate_series(...) 这类表函数的 this 不是标识符，交给函数黑名单处理
        if not isinstance(table.this, exp.Identifier):
            continue
        if id(table) in cte_refs:
            continue
        schema = (table.db or "").lower()
        qualified = ".".join(p for p in (table.catalog, table.db, table.name) if p)
        if table.catalog or schema not in ALLOWED_SCHEMAS or table.name.lower() not in whitelist:
            disallowed.add(qualified)
    if disallowed:
        return f"引用了未知或不允许访问的表：{', '.join(sorted(disallowed))}"
    return None


def _check_functions(statement: exp.Expression) -> str | None:
    forbidden = {
        name
        for node in statement.find_all(exp.Func)
        if (name := _function_name(node)) and _is_forbidden_function(name)
    }
    if forbidden:
        return f"禁止调用的函数：{', '.join(sorted(forbidden))}"
    return None


def _int_literal(node: exp.Expression | None) -> int | None:
    if isinstance(node, exp.Literal) and not node.is_string:
        try:
            return int(node.this)
        except ValueError:
            return None
    return None


def _enforce_limit(statement: exp.Query) -> None:
    limit = statement.args.get("limit")
    if limit is None:
        statement.set("limit", exp.Limit(expression=exp.Literal.number(DEFAULT_LIMIT)))
        return

    if isinstance(limit, exp.Fetch):
        options = limit.args.get("limit_options")
        percent = bool(options and options.args.get("percent"))
        count_node = limit.args.get("count")
        count = 1 if count_node is None else _int_literal(count_node)
        if not percent and count is not None and 0 <= count <= MAX_LIMIT:
            return
    else:
        count = _int_literal(limit.args.get("expression"))
        if count is not None and 0 <= count <= MAX_LIMIT:
            return

    # LIMIT ALL、表达式、超大值、百分比等一律压到上限
    statement.set("limit", exp.Limit(expression=exp.Literal.number(MAX_LIMIT)))


def validate_sql(sql: str, *, schema_path: Path) -> ValidationResult:
    """校验一条 SQL，通过时返回补全/压缩 LIMIT 之后的规范化 SQL。"""
    whitelist = _load_table_whitelist(schema_path)
    if whitelist is None:
        return ValidationResult(valid=False, error=f"无法读取 schema 描述文件：{schema_path}")

    try:
        statements = [s for s in sqlglot.parse(sql, dialect=DIALECT) if s is not None]
    except ParseError as exc:
        return ValidationResult(valid=False, error=f"SQL 解析失败：{exc}")

    if len(statements) != 1:
        return ValidationResult(valid=False, error="只允许提交单条 SQL 语句")

    statement = statements[0]
    while isinstance(statement, exp.Subquery) and isinstance(statement.this, exp.Query):
        statement = statement.this

    if not isinstance(statement, (exp.Select, exp.SetOperation)):
        return ValidationResult(valid=False, error="只允许 SELECT 查询，禁止 DDL/DML 等写操作")

    for node in statement.walk():
        if isinstance(node, exp.Into):
            return ValidationResult(valid=False, error="禁止使用 SELECT ... INTO")
        if isinstance(node, exp.Lock):
            return ValidationResult(valid=False, error="禁止使用 FOR UPDATE / FOR SHARE 等行锁")
        if isinstance(node, _FORBIDDEN_NODES):
            return ValidationResult(valid=False, error="只允许 SELECT 查询，禁止 DDL/DML 等写操作")

    error = _check_tables(statement, whitelist) or _check_functions(statement)
    if error:
        return ValidationResult(valid=False, error=error)

    _enforce_limit(statement)

    return ValidationResult(valid=True, sql=statement.sql(dialect=DIALECT))
