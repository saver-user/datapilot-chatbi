"""测试 app.sql_guard.validator，纯逻辑，不依赖数据库。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.sql_guard.validator import validate_sql

FAKE_SCHEMA = [
    {"table": "orders", "columns": []},
    {"table": "regions", "columns": []},
    {"table": "users", "columns": []},
]


@pytest.fixture()
def schema_path(tmp_path: Path) -> Path:
    path = tmp_path / "schema_description.json"
    path.write_text(json.dumps(FAKE_SCHEMA, ensure_ascii=False), encoding="utf-8")
    return path


def test_valid_select_passes(schema_path: Path) -> None:
    result = validate_sql("SELECT id, name FROM orders", schema_path=schema_path)
    assert result.valid
    assert "LIMIT" in result.sql.upper()


def test_select_without_limit_gets_limit_appended(schema_path: Path) -> None:
    result = validate_sql("SELECT * FROM orders", schema_path=schema_path)
    assert result.valid
    assert "LIMIT 200" in result.sql.upper()


def test_select_with_existing_limit_not_overridden(schema_path: Path) -> None:
    result = validate_sql("SELECT * FROM orders LIMIT 10", schema_path=schema_path)
    assert result.valid
    assert "LIMIT 10" in result.sql.upper()
    assert "LIMIT 200" not in result.sql.upper()


@pytest.mark.parametrize(
    "sql",
    [
        "DROP TABLE orders",
        "DELETE FROM orders WHERE id = 1",
        "UPDATE orders SET status = 'x'",
        "INSERT INTO orders (id) VALUES (1)",
        "CREATE TABLE evil (id INT)",
        "GRANT ALL ON orders TO public",
    ],
)
def test_forbidden_statements_are_rejected(schema_path: Path, sql: str) -> None:
    result = validate_sql(sql, schema_path=schema_path)
    assert not result.valid


def test_unknown_table_is_rejected(schema_path: Path) -> None:
    result = validate_sql("SELECT * FROM secret_table", schema_path=schema_path)
    assert not result.valid
    assert "secret_table" in result.error


def test_multiple_statements_are_rejected(schema_path: Path) -> None:
    result = validate_sql("SELECT * FROM orders; DROP TABLE orders;", schema_path=schema_path)
    assert not result.valid


def test_missing_schema_file_is_rejected(tmp_path: Path) -> None:
    missing_path = tmp_path / "does_not_exist.json"
    result = validate_sql("SELECT * FROM orders", schema_path=missing_path)
    assert not result.valid
