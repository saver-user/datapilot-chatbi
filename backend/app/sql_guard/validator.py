"""基于 sqlglot 的 SQL AST 安全校验：只允许单条 SELECT，表名必须在白名单内，没有 LIMIT 时自动补上。"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError

DEFAULT_LIMIT = 200
DIALECT = "postgres"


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
    return {entry["table"] for entry in raw}


def validate_sql(sql: str, *, schema_path: Path) -> ValidationResult:
    """校验一条 SQL：只允许单条 SELECT 语句，且引用的表必须在 schema_path 描述的白名单内。"""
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
    if not isinstance(statement, exp.Select):
        return ValidationResult(valid=False, error="只允许 SELECT 查询，禁止 DDL/DML 等写操作")

    tables = {table.name for table in statement.find_all(exp.Table)}
    unknown = tables - whitelist
    if unknown:
        return ValidationResult(
            valid=False, error=f"引用了未知或不允许访问的表：{', '.join(sorted(unknown))}"
        )

    if statement.args.get("limit") is None:
        statement = statement.limit(DEFAULT_LIMIT)

    return ValidationResult(valid=True, sql=statement.sql(dialect=DIALECT))
