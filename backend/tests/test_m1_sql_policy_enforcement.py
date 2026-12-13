"""M1 安全对抗与跨方言 AST 强权限改写测试。"""

from __future__ import annotations

import sqlite3
import sqlglot
from sqlglot import exp

from app.sql_guard import (
    DataAccessPolicy,
    compile_tenant_region_policy,
    validate_sql,
)

TABLES = {"orders", "regions", "users", "products", "inventory", "daily_traffic"}


def test_cross_dialect_mysql_and_duckdb_forbidden_functions() -> None:
    mysql_ok = validate_sql(
        "SELECT region_id, SUM(total_amount) FROM `orders` GROUP BY region_id",
        table_whitelist=TABLES,
        dialect="mysql",
    )
    assert mysql_ok.valid and mysql_ok.sql is not None
    assert "LIMIT 200" in mysql_ok.sql

    doris_ok = validate_sql(
        "SELECT COUNT(*) FROM orders",
        table_whitelist=TABLES,
        dialect="doris",
    )
    assert doris_ok.valid

    mysql_bad = validate_sql(
        "SELECT LOAD_FILE('/etc/passwd') FROM orders",
        table_whitelist=TABLES,
        dialect="mysql",
    )
    assert not mysql_bad.valid and "禁止调用的函数" in (mysql_bad.error or "")

    mysql_sleep = validate_sql(
        "SELECT SLEEP(5) FROM orders",
        table_whitelist=TABLES,
        dialect="mysql",
    )
    assert not mysql_sleep.valid

    duckdb_bad = validate_sql(
        "SELECT * FROM read_parquet('/tmp/secret.parquet')",
        table_whitelist=TABLES,
        dialect="duckdb",
    )
    assert not duckdb_bad.valid

    duckdb_ok = validate_sql(
        "SELECT id FROM main.orders",
        table_whitelist=TABLES,
        dialect="duckdb",
    )
    assert duckdb_ok.valid


def test_row_filter_wraps_table_and_blocks_or_1_eq_1_bypass() -> None:
    """用真实内存 SQLite 执行改写后的 SQL，从结果集层面验证 OR 1=1 无法绕过行级过滤。"""
    policy = DataAccessPolicy(row_filters={"orders": "tenant_id = 'acme'"})
    attack_sql = "SELECT id, tenant_id FROM orders WHERE status = 'completed' OR 1 = 1"

    res = validate_sql(attack_sql, table_whitelist=TABLES, policy=policy)
    assert res.valid and res.sql is not None
    assert res.policy_applied is True
    assert res.enforced_tables == ("orders",)

    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE orders (id INT, tenant_id TEXT, status TEXT)")
    conn.executemany(
        "INSERT INTO orders VALUES (?, ?, ?)",
        [(1, "acme", "completed"), (2, "acme", "pending"), (3, "other", "completed")],
    )
    rows = conn.execute(res.sql).fetchall()
    conn.close()
    assert rows == [(1, "acme"), (2, "acme")]


def test_row_filter_covers_alias_join_union_cte_and_subquery() -> None:
    policy = DataAccessPolicy(row_filters={"orders": "region_id = 1"})

    # 1) 带别名 + LEFT JOIN
    join_res = validate_sql(
        "SELECT o.id, r.name FROM orders AS o LEFT JOIN regions r ON o.region_id = r.id",
        table_whitelist=TABLES,
        policy=policy,
    )
    assert join_res.valid and join_res.sql is not None
    assert "AS o" in join_res.sql
    assert "region_id = 1" in join_res.sql

    # 2) UNION ALL 双分支必须全部包装
    union_res = validate_sql(
        "SELECT id FROM orders WHERE status = 'a' UNION ALL SELECT id FROM orders WHERE status = 'b'",
        table_whitelist=TABLES,
        policy=policy,
    )
    assert union_res.valid and union_res.sql is not None
    assert union_res.sql.count("region_id = 1") == 2

    # 3) CTE 内部真实表被包装，外层引用同名 CTE 不被重复包装
    cte_res = validate_sql(
        "WITH orders_cte AS (SELECT id, total_amount FROM orders) SELECT SUM(total_amount) FROM orders_cte",
        table_whitelist=TABLES,
        policy=policy,
    )
    assert cte_res.valid and cte_res.sql is not None
    assert cte_res.sql.count("region_id = 1") == 1

    # 4) 标量子查询内部也必须被包装
    sub_res = validate_sql(
        "SELECT id FROM regions WHERE id IN (SELECT region_id FROM orders)",
        table_whitelist=TABLES,
        policy=policy,
    )
    assert sub_res.valid and sub_res.sql is not None
    assert "region_id = 1" in sub_res.sql


def test_compile_tenant_region_policy_handles_single_multi_and_national() -> None:
    assert compile_tenant_region_policy([]) is None
    assert compile_tenant_region_policy(["全国"]) is None

    policy = compile_tenant_region_policy(["华东", "华南"])
    assert policy is not None
    res = validate_sql(
        "SELECT r.name, SUM(o.total_amount) FROM orders o JOIN regions r ON o.region_id = r.id GROUP BY r.name",
        table_whitelist=TABLES,
        policy=policy,
    )
    assert res.valid and res.sql is not None
    assert res.policy_applied is True
    assert set(res.enforced_tables) == {"orders", "regions"}
    assert "'华东'" in res.sql and "'华南'" in res.sql
    # 确认生成的是可被 sqlglot 重新解析的合法 SQL
    reparsed = sqlglot.parse_one(res.sql, read="postgres")
    assert isinstance(reparsed, exp.Select)


def test_blocked_columns_blocks_projection_where_order_and_select_star() -> None:
    policy = DataAccessPolicy(
        blocked_columns={"users": frozenset({"phone", "id_card"})},
        allowed_tables=frozenset({"users", "orders"}),
    )

    # 显式投影敏感列
    r1 = validate_sql("SELECT id, phone FROM users", table_whitelist=TABLES, policy=policy)
    assert not r1.valid and "敏感列" in (r1.error or "")

    # WHERE 条件盲注敏感列
    r2 = validate_sql("SELECT id FROM users WHERE phone LIKE '138%'", table_whitelist=TABLES, policy=policy)
    assert not r2.valid and "敏感列" in (r2.error or "")

    # ORDER BY 侧信道排序敏感列
    r3 = validate_sql("SELECT u.id FROM users u ORDER BY u.id_card", table_whitelist=TABLES, policy=policy)
    assert not r3.valid and "敏感列" in (r3.error or "")

    # SELECT * / u.* 绕过
    r4 = validate_sql("SELECT * FROM users", table_whitelist=TABLES, policy=policy)
    assert not r4.valid and "SELECT *" in (r4.error or "")

    r5 = validate_sql("SELECT u.* FROM users u", table_whitelist=TABLES, policy=policy)
    assert not r5.valid and "u.*" in (r5.error or "")

    # COUNT(*) 聚合计数应正常放行
    r6 = validate_sql("SELECT COUNT(*) FROM users", table_whitelist=TABLES, policy=policy)
    assert r6.valid

    # 只查非敏感列应正常放行
    r7 = validate_sql("SELECT u.id, u.member_level FROM users u", table_whitelist=TABLES, policy=policy)
    assert r7.valid

    # 不在 allowed_tables 中的表被拒绝
    r8 = validate_sql("SELECT id FROM products", table_whitelist=TABLES, policy=policy)
    assert not r8.valid and "不允许访问的表" in (r8.error or "")


def test_malicious_policy_predicate_is_rejected() -> None:
    bad_policy = DataAccessPolicy(row_filters={"orders": "pg_sleep(5) IS NULL"})
    res = validate_sql("SELECT id FROM orders", table_whitelist=TABLES, policy=bad_policy)
    assert not res.valid and "禁止函数" in (res.error or "")
