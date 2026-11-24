"""测试 app.sql_guard.validator，纯逻辑，不依赖数据库。"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from app.sql_guard.validator import validate_sql

FAKE_SCHEMA = [
    {"table": "orders", "columns": []},
    {"table": "regions", "columns": []},
    {"table": "users", "columns": []},
    {"table": "order_items", "columns": []},
    {"table": "products", "columns": []},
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


def _limit_of(sql: str) -> str | None:
    match = re.search(r"LIMIT (\w+)\s*$", sql.upper())
    return match.group(1) if match else None


# ===== CTE / 集合运算 / 子查询 / 窗口函数 =====


def test_cte_name_is_not_treated_as_table(schema_path: Path) -> None:
    sql = (
        "WITH monthly AS (SELECT region_id, SUM(total_amount) AS gmv FROM orders GROUP BY region_id) "
        "SELECT r.name, m.gmv FROM monthly m JOIN regions r ON r.id = m.region_id"
    )
    result = validate_sql(sql, schema_path=schema_path)
    assert result.valid, result.error
    assert _limit_of(result.sql) == "200"


def test_chained_ctes_and_cte_in_subquery(schema_path: Path) -> None:
    sql = (
        "WITH a AS (SELECT id, user_id FROM orders), b AS (SELECT user_id FROM a) "
        "SELECT * FROM b WHERE user_id IN (SELECT user_id FROM a)"
    )
    result = validate_sql(sql, schema_path=schema_path)
    assert result.valid, result.error


def test_recursive_cte_passes(schema_path: Path) -> None:
    sql = (
        "WITH RECURSIVE t(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM t WHERE n < 5) "
        "SELECT n FROM t"
    )
    result = validate_sql(sql, schema_path=schema_path)
    assert result.valid, result.error


def test_cte_body_with_unknown_table_is_rejected(schema_path: Path) -> None:
    sql = "WITH a AS (SELECT * FROM secret_table) SELECT * FROM a"
    result = validate_sql(sql, schema_path=schema_path)
    assert not result.valid
    assert "secret_table" in result.error


def test_cte_name_outside_its_scope_is_checked_as_real_table(schema_path: Path) -> None:
    sql = (
        "SELECT * FROM (WITH pg_tables AS (SELECT 1 AS x) SELECT * FROM pg_tables) s, pg_tables"
    )
    result = validate_sql(sql, schema_path=schema_path)
    assert not result.valid
    assert "pg_tables" in result.error


def test_data_modifying_cte_is_rejected(schema_path: Path) -> None:
    sql = "WITH d AS (DELETE FROM orders RETURNING *) SELECT * FROM d"
    result = validate_sql(sql, schema_path=schema_path)
    assert not result.valid


@pytest.mark.parametrize("op", ["UNION", "UNION ALL", "INTERSECT", "EXCEPT"])
def test_set_operations_pass_and_get_outer_limit(schema_path: Path, op: str) -> None:
    sql = f"SELECT user_id FROM orders {op} SELECT id FROM users"
    result = validate_sql(sql, schema_path=schema_path)
    assert result.valid, result.error
    assert op in result.sql.upper()
    assert _limit_of(result.sql) == "200"
    assert result.sql.upper().count("LIMIT") == 1


def test_union_branch_with_unknown_table_is_rejected(schema_path: Path) -> None:
    result = validate_sql(
        "SELECT id FROM orders UNION SELECT id FROM secret_table", schema_path=schema_path
    )
    assert not result.valid
    assert "secret_table" in result.error


def test_subqueries_in_from_and_where_pass(schema_path: Path) -> None:
    sql = (
        "SELECT t.region_id, t.gmv FROM ("
        "  SELECT region_id, SUM(total_amount) AS gmv FROM orders GROUP BY region_id"
        ") t WHERE t.region_id IN (SELECT id FROM regions WHERE name = '华东')"
    )
    result = validate_sql(sql, schema_path=schema_path)
    assert result.valid, result.error
    assert "'华东'" in result.sql


def test_subquery_with_unknown_table_is_rejected(schema_path: Path) -> None:
    sql = "SELECT * FROM orders WHERE user_id IN (SELECT id FROM secret_table)"
    result = validate_sql(sql, schema_path=schema_path)
    assert not result.valid
    assert "secret_table" in result.error


def test_window_function_and_filter_pass(schema_path: Path) -> None:
    sql = (
        "SELECT region_id, "
        "SUM(total_amount) FILTER (WHERE status <> 'cancelled') AS gmv, "
        "RANK() OVER (ORDER BY SUM(total_amount) DESC) AS rk "
        "FROM orders GROUP BY region_id"
    )
    result = validate_sql(sql, schema_path=schema_path)
    assert result.valid, result.error
    assert "FILTER(WHERE" in result.sql.upper().replace(" (", "(")
    assert "OVER" in result.sql.upper()


def test_parenthesized_select_passes(schema_path: Path) -> None:
    result = validate_sql("(SELECT id FROM orders)", schema_path=schema_path)
    assert result.valid, result.error


def test_table_function_generate_series_passes(schema_path: Path) -> None:
    sql = "SELECT d::date AS day FROM generate_series('2026-10-01'::date, '2026-10-31'::date, '1 day') AS d"
    result = validate_sql(sql, schema_path=schema_path)
    assert result.valid, result.error


def test_valid_sql_is_normalized(schema_path: Path) -> None:
    result = validate_sql("select id from orders where status = 'completed'", schema_path=schema_path)
    assert result.valid
    assert result.sql == "SELECT id FROM orders WHERE status = 'completed' LIMIT 200"


# ===== schema 限定 =====


def test_public_schema_is_allowed(schema_path: Path) -> None:
    result = validate_sql("SELECT * FROM public.orders", schema_path=schema_path)
    assert result.valid, result.error


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM meta.schema_embeddings",
        "SELECT o.id FROM orders o JOIN meta.schema_embeddings e ON e.doc_id = o.status",
        "SELECT * FROM pg_catalog.pg_tables",
        "SELECT * FROM information_schema.tables",
        "SELECT * FROM pg_tables",
        "SELECT * FROM meta.orders",
        "SELECT * FROM otherdb.public.orders",
    ],
)
def test_non_public_or_system_tables_are_rejected(schema_path: Path, sql: str) -> None:
    result = validate_sql(sql, schema_path=schema_path)
    assert not result.valid
    assert "不允许访问的表" in result.error


# ===== 危险函数、SELECT INTO、行锁 =====


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT pg_sleep(10)",
        "SELECT * FROM orders WHERE pg_sleep(10) IS NOT NULL",
        "SELECT pg_sleep_for('5 minutes')",
        "SELECT pg_catalog.pg_sleep(1)",
        "SELECT * FROM orders WHERE id IN (SELECT 1 FROM regions WHERE PG_SLEEP(1) IS NULL)",
        "SELECT pg_read_file('/etc/passwd')",
        "SELECT pg_read_binary_file('/etc/passwd')",
        "SELECT pg_ls_dir('.')",
        "SELECT pg_stat_file('postgresql.conf')",
        "SELECT lo_import('/etc/passwd')",
        "SELECT lo_export(1, '/tmp/x')",
        "SELECT dblink('host=evil', 'SELECT 1')",
        "SELECT dblink_exec('host=evil', 'DROP TABLE orders')",
        "SELECT set_config('statement_timeout', '0', false)",
        "SELECT current_setting('data_directory')",
        "SELECT pg_terminate_backend(123)",
        "SELECT pg_cancel_backend(123)",
        "SELECT version()",
    ],
)
def test_dangerous_functions_are_rejected(schema_path: Path, sql: str) -> None:
    result = validate_sql(sql, schema_path=schema_path)
    assert not result.valid
    assert "禁止调用的函数" in result.error


def test_common_functions_are_allowed(schema_path: Path) -> None:
    sql = (
        "SELECT DATE_TRUNC('month', order_date) AS month, COALESCE(SUM(total_amount), 0) AS amt, "
        "ROUND(AVG(total_amount), 2) AS avg_amt, LOWER(status) AS s "
        "FROM orders GROUP BY 1, 4"
    )
    result = validate_sql(sql, schema_path=schema_path)
    assert result.valid, result.error


def test_select_into_is_rejected(schema_path: Path) -> None:
    result = validate_sql("SELECT * INTO backup_orders FROM orders", schema_path=schema_path)
    assert not result.valid
    assert "INTO" in result.error


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM orders FOR UPDATE",
        "SELECT * FROM orders FOR SHARE",
        "SELECT * FROM orders FOR NO KEY UPDATE",
        "SELECT * FROM (SELECT * FROM orders FOR UPDATE) t",
    ],
)
def test_row_locks_are_rejected(schema_path: Path, sql: str) -> None:
    result = validate_sql(sql, schema_path=schema_path)
    assert not result.valid


# ===== LIMIT =====


def test_large_limit_is_capped(schema_path: Path) -> None:
    result = validate_sql("SELECT * FROM orders LIMIT 5000", schema_path=schema_path)
    assert result.valid
    assert _limit_of(result.sql) == "1000"


def test_limit_at_max_is_kept(schema_path: Path) -> None:
    result = validate_sql("SELECT * FROM orders LIMIT 1000", schema_path=schema_path)
    assert result.valid
    assert _limit_of(result.sql) == "1000"


def test_limit_all_is_capped(schema_path: Path) -> None:
    result = validate_sql("SELECT * FROM orders LIMIT ALL", schema_path=schema_path)
    assert result.valid
    assert _limit_of(result.sql) == "1000"


def test_large_limit_with_offset_is_capped(schema_path: Path) -> None:
    result = validate_sql("SELECT * FROM orders LIMIT 5000 OFFSET 20", schema_path=schema_path)
    assert result.valid
    assert "LIMIT 1000" in result.sql.upper()
    assert "OFFSET 20" in result.sql.upper()


def test_fetch_first_large_is_capped(schema_path: Path) -> None:
    result = validate_sql(
        "SELECT * FROM orders FETCH FIRST 5000 ROWS ONLY", schema_path=schema_path
    )
    assert result.valid
    assert "5000" not in result.sql


def test_union_large_limit_is_capped(schema_path: Path) -> None:
    result = validate_sql(
        "SELECT id FROM orders UNION SELECT id FROM users LIMIT 99999", schema_path=schema_path
    )
    assert result.valid
    assert _limit_of(result.sql) == "1000"


def test_inner_limit_untouched_and_outer_limit_added(schema_path: Path) -> None:
    sql = "SELECT * FROM (SELECT * FROM orders ORDER BY total_amount DESC LIMIT 5) t"
    result = validate_sql(sql, schema_path=schema_path)
    assert result.valid
    assert "LIMIT 5)" in result.sql.upper()
    assert _limit_of(result.sql) == "200"