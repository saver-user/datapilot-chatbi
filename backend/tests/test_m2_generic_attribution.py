"""M2 通用配置化归因引擎测试：非电商 B2B SaaS ARR 真实 SQL 执行、跨方言编译、二跳下钻、对平熔断与强权限注入。"""

from __future__ import annotations

import sqlite3
from datetime import date

import pytest
import sqlglot
from fastapi.testclient import TestClient

from app.attribution import (
    AttributionSpec,
    ClarificationNeeded,
    ClueSpec,
    DimensionSpec,
    DrilldownSpec,
    FilterDimensionSpec,
    compile_spec_queries,
    parse_plan_deterministic,
    plan_attribution,
    run_spec_attribution,
)
from app.config import settings
from app.control_plane import InMemoryControlPlaneRepository, configure_control_plane_repo
from app.main import app
from app.sql_guard import DataAccessPolicy


def _build_saas_arr_spec() -> AttributionSpec:
    return AttributionSpec(
        id="saas:arr",
        name="B2B SaaS ARR 归因",
        metric_name="ARR",
        metric_aliases=("ARR", "订阅收入", "年经常性收入"),
        base_from="FROM saas_invoices i JOIN saas_accounts a ON a.id = i.account_id",
        base_where="i.status = 'paid'",
        time_column="i.bill_date",
        metric_expr="SUM(i.arr_amount)",
        unit="元",
        tables=("saas_invoices", "saas_accounts", "saas_usage"),
        filters={
            "region": FilterDimensionSpec(
                name="region",
                label="大区",
                join_clause="",
                column_expr="a.region",
                allowed_values=("华东", "华北"),
                all_aliases=("全国", "全部"),
            )
        },
        dimensions=(
            DimensionSpec(
                name="industry",
                label="行业",
                from_clause="FROM saas_invoices i JOIN saas_accounts a ON a.id = i.account_id",
                group_expr="a.industry",
                metric_expr="SUM(i.arr_amount)",
                reconcile=True,
                drilldown=DrilldownSpec(
                    name="customer",
                    label="客户",
                    from_clause="FROM saas_invoices i JOIN saas_accounts a ON a.id = i.account_id",
                    parent_group_expr="a.industry",
                    child_group_expr="a.company_name",
                    metric_expr="SUM(i.arr_amount)",
                    top_n=3,
                ),
            ),
            DimensionSpec(
                name="tier",
                label="套餐",
                from_clause="FROM saas_invoices i JOIN saas_accounts a ON a.id = i.account_id",
                group_expr="i.plan_tier",
                metric_expr="SUM(i.arr_amount)",
                reconcile=True,
            ),
        ),
        clues=(
            ClueSpec(
                name="usage",
                kind="traffic",
                label="客户月活调用量",
                target_dimension="industry",
                from_clause="FROM saas_usage u JOIN saas_accounts a ON a.id = u.account_id",
                time_column="u.stat_date",
                group_expr="a.industry",
                numerator_expr="SUM(u.api_calls)",
                denominator_expr=None,
                trigger_direction="decrease",
            ),
        ),
    )


def _create_sqlite_saas_db() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE saas_accounts (id INT, tenant_id TEXT, company_name TEXT, industry TEXT, region TEXT)")
    conn.execute("CREATE TABLE saas_invoices (id INT, account_id INT, bill_date TEXT, plan_tier TEXT, arr_amount REAL, status TEXT)")
    conn.execute("CREATE TABLE saas_usage (id INT, account_id INT, stat_date TEXT, api_calls INT)")

    conn.executemany(
        "INSERT INTO saas_accounts VALUES (?, ?, ?, ?, ?)",
        [
            (1, "t1", "星河金融", "金融", "华东"),
            (2, "t1", "海通资管", "金融", "华东"),
            (3, "t1", "宏远制造", "制造", "华东"),
            (4, "t2", "北方工业", "制造", "华北"),
        ],
    )
    # 2026-09（基期）vs 2026-10（当期）：华东金融大跌（星河金融从 100k 跌到 40k），制造微涨
    # 2025-10（去年同期，用于同比测试）
    conn.executemany(
        "INSERT INTO saas_invoices VALUES (?, ?, ?, ?, ?, ?)",
        [
            # 2025-10 去年同期
            (10, 1, "2025-10-10", "企业版", 90000.0, "paid"),
            (11, 3, "2025-10-12", "专业版", 40000.0, "paid"),
            # 2026-09 基期
            (1, 1, "2026-09-10", "企业版", 100000.0, "paid"),
            (2, 2, "2026-09-15", "企业版", 50000.0, "paid"),
            (3, 3, "2026-09-12", "专业版", 40000.0, "paid"),
            (4, 4, "2026-09-18", "专业版", 80000.0, "paid"),
            # 2026-10 当期
            (5, 1, "2026-10-10", "企业版", 40000.0, "paid"),
            (6, 2, "2026-10-15", "企业版", 45000.0, "paid"),
            (7, 3, "2026-10-12", "专业版", 45000.0, "paid"),
            (8, 4, "2026-10-18", "专业版", 80000.0, "paid"),
            # 已取消账单不应计入
            (9, 1, "2026-10-20", "企业版", 99999.0, "cancelled"),
        ],
    )
    conn.executemany(
        "INSERT INTO saas_usage VALUES (?, ?, ?, ?)",
        [
            (1, 1, "2026-09-10", 5000),
            (2, 2, "2026-09-15", 3000),
            (3, 3, "2026-09-12", 2000),
            (4, 1, "2026-10-10", 1500),  # 金融调用量暴跌
            (5, 2, "2026-10-15", 2500),
            (6, 3, "2026-10-12", 2600),
        ],
    )
    return conn


def _sqlite_executor(conn: sqlite3.Connection):
    async def _exec(sqls: list[str]) -> list[tuple[list[str], list[list]]]:
        out = []
        for sql in sqls:
            cur = conn.execute(sql)
            cols = [d[0] for d in (cur.description or [])]
            rows = [list(r) for r in cur.fetchall()]
            out.append((cols, rows))
        return out

    return _exec


async def test_generic_attribution_mom_with_clue_and_second_hop_drilldown() -> None:
    spec = _build_saas_arr_spec()
    _, plan = parse_plan_deterministic(
        "2026年10月华东 ARR 为什么下降？",
        [spec],
        today=date(2026, 11, 24),
    )
    assert plan.compare_mode == "mom"
    assert plan.filters == {"region": "华东"}

    conn = _create_sqlite_saas_db()
    try:
        report = await run_spec_attribution(
            spec,
            plan,
            executor=_sqlite_executor(conn),
            dialect="sqlite",
            question="2026年10月华东 ARR 为什么下降？",
        )
    finally:
        conn.close()

    # 华东基期 100k+50k+40k = 190k，当期 40k+45k+45k = 130k，净变化 -60k
    assert report["baseline"] == 190000.0
    assert report["current"] == 130000.0
    assert report["delta"] == -60000.0

    # 行业拆解：金融 -65k，制造 +5k（总和严格对平 -60k）
    industries = {d["name"]: d for d in report["dimensions"]["industry"]}
    assert industries["金融"]["delta"] == -65000.0
    assert industries["制造"]["delta"] == 5000.0

    # 线索：金融活跃度由 8000 降至 4000，应触发下降线索
    assert len(report["signals"]) == 1
    assert report["signals"][0]["name"] == "金融"
    assert report["signals"][0]["baseline"] == 8000.0
    assert report["signals"][0]["current"] == 4000.0

    # 受控二跳下钻：针对最大跌幅行业「金融」自动下钻客户，星河金融排第一（-60k）
    assert len(report["drilldowns"]) == 1
    dd = report["drilldowns"][0]
    assert dd["parent_value"] == "金融"
    assert dd["child_dimension"] == "customer"
    assert dd["items"][0]["name"] == "星河金融"
    assert dd["items"][0]["delta"] == -60000.0
    assert "星河金融" in report["summary_text"]


async def test_generic_attribution_enforces_m1_row_level_policy_across_all_hops() -> None:
    """不指定地区筛选（问整体），但施加 M1 租户行级策略 tenant_id = 't1'，确认北方 t2 数据绝不泄露。"""
    spec = _build_saas_arr_spec()
    _, plan = parse_plan_deterministic("2026年10月 ARR 为什么下降？", [spec], today=date(2026, 11, 24))
    policy = DataAccessPolicy(row_filters={"saas_accounts": "tenant_id = 't1'"})

    conn = _create_sqlite_saas_db()
    try:
        report = await run_spec_attribution(
            spec,
            plan,
            executor=_sqlite_executor(conn),
            dialect="sqlite",
            access_policy=policy,
        )
    finally:
        conn.close()

    assert report["policy_applied"] is True
    # 剔除了 t2（80k），总基期应只剩 t1 的 190k，而非 270k
    assert report["baseline"] == 190000.0
    assert report["current"] == 130000.0
    # 每一条证据 SQL（含二跳下钻）都必须包含派生表行级过滤
    for ev in report["evidence"]:
        assert "tenant_id = 't1'" in ev["sql"]


async def test_generic_attribution_yoy_non_contiguous_window() -> None:
    spec = _build_saas_arr_spec()
    _, plan = parse_plan_deterministic("2026年10月华东 ARR 同比变化原因", [spec], today=date(2026, 11, 24))
    assert plan.compare_mode == "yoy"
    assert plan.baseline_start == date(2025, 10, 1)
    assert plan.baseline_end == date(2025, 11, 1)

    conn = _create_sqlite_saas_db()
    try:
        report = await run_spec_attribution(
            spec, plan, executor=_sqlite_executor(conn), dialect="sqlite"
        )
    finally:
        conn.close()
    # 2025-10 华东 90k+40k = 130k，2026-10 华东 130k，净变化 0
    assert report["baseline"] == 130000.0
    assert report["current"] == 130000.0
    assert report["delta"] == 0.0


async def test_reconciliation_mismatch_aborts_attribution() -> None:
    spec = _build_saas_arr_spec()
    _, plan = parse_plan_deterministic("2026年10月华东 ARR 为什么下降", [spec], today=date(2026, 11, 24))

    async def bad_executor(sqls: list[str]):
        return [
            (["period", "metric_val", "row_cnt"], [["baseline", 1000, 10], ["current", 800, 8]]),
            # 明细加总只有 700 != 1000，应立即熔断
            (["period", "dimension", "metric_val"], [["baseline", "金融", 700], ["current", "金融", 800]]),
            (["period", "dimension", "metric_val"], [["baseline", "企业版", 1000], ["current", "企业版", 800]]),
            (["period", "dimension", "numerator"], []),
        ]

    with pytest.raises(ValueError, match="未对平"):
        await run_spec_attribution(spec, plan, executor=bad_executor, dialect="postgres")


def test_cross_dialect_compilation_postgres_and_mysql() -> None:
    spec = _build_saas_arr_spec()
    _, plan = parse_plan_deterministic("2026年10月华东 ARR 为什么下降", [spec], today=date(2026, 11, 24))
    for dialect in ("postgres", "mysql", "doris", "duckdb"):
        compiled = compile_spec_queries(spec, plan, dialect=dialect)
        assert len(compiled) >= 3
        target = "mysql" if dialect == "doris" else dialect
        for _, sql in compiled:
            parsed = sqlglot.parse_one(sql, read=target)
            assert parsed is not None


async def test_llm_structured_slot_extractor_and_clarification() -> None:
    spec = _build_saas_arr_spec()

    async def fake_llm_slots(q, specs, today):
        return {
            "spec_id": "saas:arr",
            "compare_mode": "yoy",
            "current_start": "2026-10-01",
            "current_end": "2026-11-01",
            "filters": {"region": "华东"},
            "dimensions": ["industry"],
        }

    matched, plan = await plan_attribution(
        "帮我看看华东去年同期和十月份的订阅收入为啥变了",
        [spec],
        today=date(2026, 11, 24),
        llm_slot_extractor=fake_llm_slots,
    )
    assert matched.id == "saas:arr"
    assert plan.compare_mode == "yoy"
    assert plan.filters == {"region": "华东"}
    assert plan.requested_dimensions == ("industry",)

    # 缺少时间范围时给出结构化澄清与快捷选项
    with pytest.raises(ClarificationNeeded) as exc_info:
        parse_plan_deterministic("华东 ARR 为什么下降", [spec], today=date(2026, 11, 24))
    assert exc_info.value.options


def test_admin_attribution_spec_api(monkeypatch) -> None:
    repo = InMemoryControlPlaneRepository(bootstrap_default=True)
    configure_control_plane_repo(repo)
    monkeypatch.setattr(settings, "admin_api_key", "adm-key")
    spec = _build_saas_arr_spec()
    try:
        with TestClient(app) as client:
            headers = {"X-Admin-Key": "adm-key"}
            resp = client.post(
                "/api/admin/attribution-specs",
                headers=headers,
                json={"workspace_id": "saas", "spec": spec.to_dict()},
            )
            assert resp.status_code == 200
            items = client.get("/api/admin/attribution-specs?workspace_id=saas", headers=headers).json()
            assert len(items) == 1 and items[0]["id"] == "saas:arr"
    finally:
        configure_control_plane_repo(None)
