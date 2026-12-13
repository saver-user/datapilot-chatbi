"""基于 sqlglot 的跨方言 SQL AST 安全校验与强数据权限改写引擎（M1）。

安全规则：
1. 只允许单条只读查询（SELECT / WITH / UNION / INTERSECT / EXCEPT），禁止所有 DDL/DML/写节点、
   SELECT INTO、行锁与跨库危险系统函数；
2. 真实表必须在白名单内（按作用域识别 CTE，防止同名 CTE 绕过白名单）且禁止访问系统 schema；
3. 敏感列阻断：当策略配置了 blocked_columns 时，禁止在 SELECT / WHERE / GROUP BY / ORDER BY 等任意位置
   引用敏感列，并禁止通过 SELECT * / t.* 绕过（聚合 COUNT(*) 除外）；
4. 强行级隔离（Row-Level Enforcement）：对命中 row_filters 的真实表节点（含子查询、JOIN、CTE 内部、
   UNION 分支），通过派生表包装为 `(SELECT * FROM <table> WHERE (<predicate>)) AS <alias>`，
   彻底抵御 OR 1=1、LEFT JOIN 语义泄漏或子查询穿透；
5. 最外层无 LIMIT 时补 LIMIT 200，超过上限时压到上限（默认 1000）。
"""

from __future__ import annotations

import copy
import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError, SqlglotError
from sqlglot.optimizer.scope import traverse_scope

from app.connectors.base import normalize_sqlglot_dialect
from app.sql_guard.policy import DataAccessPolicy

logger = logging.getLogger(__name__)

DEFAULT_LIMIT = 200
MAX_LIMIT = 1000
DIALECT = "postgres"

_ALLOWED_SCHEMAS_BY_DIALECT: dict[str, set[str]] = {
    "postgres": {"", "public"},
    "duckdb": {"", "main"},
    "mysql": {""},
    "clickhouse": {""},
}

_FORBIDDEN_FUNCTIONS = {
    # PostgreSQL 危险/信息泄露函数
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
    # MySQL / MariaDB 危险函数
    "load_file",
    "sleep",
    "benchmark",
    "sys_exec",
    "sys_eval",
    # DuckDB 文件与系统读取函数
    "read_csv",
    "read_csv_auto",
    "read_parquet",
    "read_json",
    "read_json_auto",
    "read_text",
    "read_blob",
    "glob",
    "getenv",
    "current_setting",
    "duckdb_secrets",
}
_FORBIDDEN_FUNCTION_PREFIXES = (
    "pg_sleep",
    "dblink",
    "pg_ls_",
    "pg_read_",
    "lo_",
    "pg_file",
    "read_parquet",
    "read_csv",
    "duckdb_secret",
)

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
    "Attach",
    "Detach",
    "Pragma",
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
    original_sql: str | None = None
    policy_applied: bool = False
    enforced_tables: tuple[str, ...] = ()


def _load_table_whitelist(schema_path: Path) -> set[str] | None:
    try:
        raw = json.loads(schema_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return {entry["table"].lower() for entry in raw}


def _function_name(node: exp.Func, dialect: str) -> str:
    if isinstance(node, exp.Anonymous):
        return str(node.name).lower()
    # 非 Anonymous 的函数类名不一定等于 SQL 函数名（如 version() 解析为 CurrentVersion），按生成的 SQL 取名
    match = _FUNC_NAME_RE.match(node.sql(dialect=dialect))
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


def _real_table_nodes(statement: exp.Expression) -> list[exp.Table]:
    cte_refs = _cte_reference_ids(statement)
    nodes: list[exp.Table] = []
    for table in statement.find_all(exp.Table):
        # FROM generate_series(...) 这类表函数的 this 不是标识符，交给函数黑名单处理
        if not isinstance(table.this, exp.Identifier):
            continue
        if id(table) in cte_refs:
            continue
        nodes.append(table)
    return nodes


def _check_tables(statement: exp.Expression, whitelist: set[str], *, dialect: str) -> str | None:
    allowed_schemas = _ALLOWED_SCHEMAS_BY_DIALECT.get(dialect, {"", "public"})
    disallowed: set[str] = set()
    for table in _real_table_nodes(statement):
        schema = (table.db or "").lower()
        qualified = ".".join(p for p in (table.catalog, table.db, table.name) if p)
        if table.catalog or schema not in allowed_schemas or table.name.lower() not in whitelist:
            disallowed.add(qualified)
    if disallowed:
        return f"引用了未知或不允许访问的表：{', '.join(sorted(disallowed))}"
    return None


def _check_functions(statement: exp.Expression, *, dialect: str) -> str | None:
    forbidden = {
        name
        for node in statement.find_all(exp.Func)
        if (name := _function_name(node, dialect)) and _is_forbidden_function(name)
    }
    if forbidden:
        return f"禁止调用的函数：{', '.join(sorted(forbidden))}"
    return None


def _check_blocked_columns(statement: exp.Expression, policy: DataAccessPolicy) -> str | None:
    """按作用域检查敏感列引用与 SELECT * 绕过，覆盖 SELECT / WHERE / GROUP BY / ORDER BY / HAVING。"""
    if not policy.blocked_columns:
        return None

    try:
        scopes = traverse_scope(statement)
    except SqlglotError:
        return "SQL 结构过于复杂，无法完成敏感列安全校验"

    cte_refs = _cte_reference_ids(statement)
    for scope in scopes:
        # 收集当前作用域内真实表的 alias -> table_name 映射
        alias_to_table: dict[str, str] = {}
        scope_real_tables: set[str] = set()
        for table in scope.tables:
            if not isinstance(table.this, exp.Identifier) or id(table) in cte_refs:
                continue
            tname = table.name.lower()
            scope_real_tables.add(tname)
            alias = (table.alias or table.name).lower()
            alias_to_table[alias] = tname
            alias_to_table[tname] = tname

        restricted_tables = [t for t in scope_real_tables if t in policy.blocked_columns]
        if not restricted_tables:
            continue

        # 1. 禁止对含敏感列的表使用 SELECT * / t.*（允许聚合函数 COUNT(*)）
        if not policy.allow_select_star_with_blocked:
            for star in scope.expression.find_all(exp.Star):
                if isinstance(star.parent, exp.Count):
                    continue
                if isinstance(star.parent, exp.Column) and star.parent.table:
                    qualifier = star.parent.table.lower()
                    target = alias_to_table.get(qualifier)
                    if target in policy.blocked_columns:
                        return f"表 {target} 包含受限敏感列，禁止使用 {qualifier}.* 查询，请显式指定允许的列名"
                else:
                    tables_str = ", ".join(sorted(restricted_tables))
                    return f"表 {tables_str} 包含受限敏感列，禁止使用 SELECT *，请显式指定允许的列名"

        # 2. 检查所有显式列引用（无论出现在投影还是 WHERE/ORDER BY，防盲注）
        for col in scope.columns:
            col_name = col.name.lower()
            if not col_name:
                continue
            qualifier = col.table.lower() if col.table else ""
            if qualifier:
                target = alias_to_table.get(qualifier)
                if target and col_name in policy.blocked_columns.get(target, frozenset()):
                    return f"禁止访问受限敏感列：{target}.{col_name}"
            else:
                for tname in sorted(restricted_tables):
                    if col_name in policy.blocked_columns.get(tname, frozenset()):
                        return f"禁止访问受限敏感列：{tname}.{col_name}"

    return None


def _parse_policy_predicate(predicate_sql: str, *, dialect: str) -> exp.Expression:
    """解析管理员配置的行级谓词，确保其本身不含写操作或危险函数。"""
    try:
        parsed = sqlglot.parse_one(
            f"SELECT 1 FROM _dp_policy_target WHERE {predicate_sql}",
            read=dialect,
        )
    except ParseError as exc:
        raise ValueError(f"行级权限谓词语法无效：{exc}") from exc
    if not isinstance(parsed, exp.Select):
        raise ValueError("行级权限谓词必须是合法的条件表达式")
    for node in parsed.walk():
        if isinstance(node, _FORBIDDEN_NODES):
            raise ValueError("行级权限谓词不允许包含写操作")
    fn_err = _check_functions(parsed, dialect=dialect)
    if fn_err:
        raise ValueError(f"行级权限谓词包含禁止函数：{fn_err}")
    where = parsed.args.get("where")
    if where is None or where.this is None:
        raise ValueError("行级权限谓词不能为空")
    return where.this


def _enforce_row_filters(
    statement: exp.Expression,
    policy: DataAccessPolicy,
    *,
    dialect: str,
) -> tuple[bool, tuple[str, ...]]:
    """对命中的真实表节点做派生表包装：(SELECT * FROM <table> WHERE (<predicate>)) AS <alias>。

    先快照所有待改写节点，再逐一原地替换，绝不递归改写刚刚注入的策略子查询。
    """
    if not policy.row_filters:
        return False, ()

    # 先预解析全部命中的谓词，避免改写到一半失败
    target_nodes: list[tuple[exp.Table, str, exp.Expression]] = []
    parsed_cache: dict[str, exp.Expression] = {}
    for table in _real_table_nodes(statement):
        tname = table.name.lower()
        pred_sql = policy.row_filters.get(tname)
        if not pred_sql:
            continue
        if tname not in parsed_cache:
            parsed_cache[tname] = _parse_policy_predicate(pred_sql, dialect=dialect)
        target_nodes.append((table, tname, parsed_cache[tname]))

    if not target_nodes:
        return False, ()

    enforced: list[str] = []
    for table, tname, predicate_expr in target_nodes:
        # 迁移原表别名到派生表外层；若无别名，使用原表名作为外层别名，保证外层 table.col 引用有效
        orig_alias = table.args.get("alias")
        if orig_alias is not None:
            outer_alias = orig_alias.copy()
        else:
            outer_alias = exp.TableAlias(this=exp.to_identifier(table.name))

        inner_table = table.copy()
        inner_table.set("alias", None)

        wrapped_select = (
            exp.select(exp.Star())
            .from_(inner_table)
            .where(exp.Paren(this=copy.deepcopy(predicate_expr)))
        )
        subquery = exp.Subquery(this=wrapped_select, alias=outer_alias)
        table.replace(subquery)
        if tname not in enforced:
            enforced.append(tname)

    return True, tuple(enforced)


def _int_literal(node: exp.Expression | None) -> int | None:
    if isinstance(node, exp.Literal) and not node.is_string:
        try:
            return int(node.this)
        except ValueError:
            return None
    return None


def _enforce_limit(statement: exp.Query, *, max_limit: int = MAX_LIMIT) -> None:
    effective_default = min(DEFAULT_LIMIT, max_limit)
    limit = statement.args.get("limit")
    if limit is None:
        statement.set("limit", exp.Limit(expression=exp.Literal.number(effective_default)))
        return

    if isinstance(limit, exp.Fetch):
        options = limit.args.get("limit_options")
        percent = bool(options and options.args.get("percent"))
        count_node = limit.args.get("count")
        count = 1 if count_node is None else _int_literal(count_node)
        if not percent and count is not None and 0 <= count <= max_limit:
            return
    else:
        count = _int_literal(limit.args.get("expression"))
        if count is not None and 0 <= count <= max_limit:
            return

    # LIMIT ALL、表达式、超大值、百分比等一律压到上限
    statement.set("limit", exp.Limit(expression=exp.Literal.number(max_limit)))


def validate_sql(
    sql: str,
    *,
    schema_path: Path | None = None,
    table_whitelist: set[str] | frozenset[str] | None = None,
    dialect: str = DIALECT,
    policy: DataAccessPolicy | None = None,
) -> ValidationResult:
    """校验一条 SQL，并在配置了 DataAccessPolicy 时执行强敏感列阻断与 AST 行级过滤改写。"""
    norm_dialect = normalize_sqlglot_dialect(dialect)

    if table_whitelist is not None:
        whitelist = {t.lower() for t in table_whitelist}
    elif schema_path is not None:
        loaded = _load_table_whitelist(schema_path)
        if loaded is None:
            return ValidationResult(valid=False, error=f"无法读取 schema 描述文件：{schema_path}")
        whitelist = loaded
    else:
        return ValidationResult(valid=False, error="未提供表白名单或 schema 描述文件")

    if policy is not None and policy.allowed_tables is not None:
        whitelist = whitelist & set(policy.allowed_tables)

    try:
        statements = [s for s in sqlglot.parse(sql, dialect=norm_dialect) if s is not None]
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

    error = _check_tables(statement, whitelist, dialect=norm_dialect) or _check_functions(
        statement, dialect=norm_dialect
    )
    if error:
        return ValidationResult(valid=False, error=error)

    if policy is not None:
        col_error = _check_blocked_columns(statement, policy)
        if col_error:
            return ValidationResult(valid=False, error=col_error)

    original_normalized = statement.sql(dialect=norm_dialect)

    policy_applied = False
    enforced_tables: tuple[str, ...] = ()
    if policy is not None and policy.row_filters:
        try:
            policy_applied, enforced_tables = _enforce_row_filters(
                statement, policy, dialect=norm_dialect
            )
        except ValueError as exc:
            return ValidationResult(valid=False, error=str(exc))

    max_limit = policy.max_limit if (policy and policy.max_limit is not None) else MAX_LIMIT
    _enforce_limit(statement, max_limit=max_limit)

    return ValidationResult(
        valid=True,
        sql=statement.sql(dialect=norm_dialect),
        original_sql=original_normalized,
        policy_applied=policy_applied,
        enforced_tables=enforced_tables,
    )
