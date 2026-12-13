"""M2 多工作空间语义层、逻辑外键 Steiner 树补全、权限剪枝与控制面热更新测试。"""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from app.agent.graph import run_pipeline
from app.config import settings
from app.control_plane import (
    InMemoryControlPlaneRepository,
    MetricDef,
    SemanticModel,
    Workspace,
    configure_control_plane_repo,
)
from app.main import app
from app.retrieval.catalog import get_workspace_catalog, invalidate_workspace_catalog
from app.retrieval.hybrid import retrieve
from app.retrieval.value_linking import ValueLink, ValueRef, merge_value_links
from app.sql_guard import DataAccessPolicy


async def _seed_saas_workspace(repo: InMemoryControlPlaneRepository) -> None:
    await repo.upsert_workspace(
        Workspace(id="saas", name="B2B SaaS 订阅域", default_dialect="postgres")
    )
    await repo.upsert_semantic_model(
        SemanticModel(
            id="saas:accounts",
            workspace_id="saas",
            table_name="accounts",
            description="企业客户主表",
            columns=[
                {"name": "id", "type": "INT", "description": "客户ID"},
                {"name": "company_name", "type": "TEXT", "description": "公司名称"},
                {"name": "industry", "type": "TEXT", "description": "所属行业", "values": ["金融", "制造", "零售"]},
                {"name": "contact_phone", "type": "TEXT", "description": "联系人手机号"},
            ],
            sensitive_columns=("contact_phone",),
            keywords=("客户", "行业", "公司"),
        )
    )
    await repo.upsert_semantic_model(
        SemanticModel(
            id="saas:subscriptions",
            workspace_id="saas",
            table_name="subscriptions",
            description="订阅合同桥接表",
            columns=[
                {"name": "id", "type": "INT", "description": "订阅ID"},
                {"name": "account_id", "type": "INT", "description": "客户ID"},
                {"name": "plan_tier", "type": "TEXT", "description": "套餐等级", "values": ["企业版", "专业版"]},
            ],
            # 仅通过控制面逻辑外键声明（无物理 FK）
            relationships=[
                {"column": "account_id", "ref_table": "accounts", "ref_column": "id"}
            ],
            keywords=("订阅", "套餐"),
        )
    )
    await repo.upsert_semantic_model(
        SemanticModel(
            id="saas:invoices",
            workspace_id="saas",
            table_name="invoices",
            description="账单回款事实表",
            time_column="bill_date",
            is_fact_table=True,
            columns=[
                {"name": "id", "type": "INT", "description": "账单ID"},
                {"name": "subscription_id", "type": "INT", "description": "订阅ID"},
                {"name": "bill_date", "type": "DATE", "description": "账单日期"},
                {"name": "arr_amount", "type": "NUMERIC", "description": "年度经常性收入 ARR"},
            ],
            relationships=[
                {"column": "subscription_id", "ref_table": "subscriptions", "ref_column": "id"}
            ],
            keywords=("账单", "收入", "ARR"),
        )
    )
    await repo.upsert_metric(
        MetricDef(
            id="saas:ARR",
            workspace_id="saas",
            name="ARR",
            aliases=("ARR", "年经常性收入", "订阅收入"),
            description="有效订阅账单的年度经常性收入之和",
            sql_expr="SUM(inv.arr_amount)",
            tables=("invoices",),
        )
    )
    invalidate_workspace_catalog("saas")


async def test_workspace_catalog_logical_fk_steiner_completion_and_policy_pruning() -> None:
    repo = InMemoryControlPlaneRepository(bootstrap_default=True)
    configure_control_plane_repo(repo)
    try:
        await _seed_saas_workspace(repo)
        catalog = await get_workspace_catalog("saas")
        assert set(catalog.table_names) == {"accounts", "subscriptions", "invoices"}
        assert len(catalog.edges) == 2

        # 问金融行业的 ARR：命中 accounts + invoices，应自动沿逻辑外键补全中间表 subscriptions
        res = await retrieve("金融行业的 ARR 是多少", mode="hybrid", workspace_id="saas", top_k=2)
        assert "ARR" in res.metrics
        assert {"accounts", "subscriptions", "invoices"}.issubset(set(res.tables))
        assert "subscriptions.account_id = accounts.id" in res.context
        assert "invoices.subscription_id = subscriptions.id" in res.context

        # 叠加权限策略：隐藏 accounts.contact_phone，并禁止访问 invoices
        policy = DataAccessPolicy(
            allowed_tables=frozenset({"accounts", "subscriptions"}),
            blocked_columns={"accounts": frozenset({"contact_phone"})},
        )
        pruned = await retrieve(
            "金融行业的客户订阅情况",
            mode="hybrid",
            workspace_id="saas",
            access_policy=policy,
        )
        assert "invoices" not in pruned.tables
        assert "contact_phone" not in pruned.context
        assert "company_name" in pruned.context
    finally:
        invalidate_workspace_catalog()
        configure_control_plane_repo(None)


async def test_custom_workspace_pipeline_uses_workspace_table_whitelist(monkeypatch) -> None:
    repo = InMemoryControlPlaneRepository(bootstrap_default=True)
    configure_control_plane_repo(repo)
    monkeypatch.setattr(settings, "llm_api_key", "test-key")
    try:
        await _seed_saas_workspace(repo)
        saas_sql = (
            "SELECT a.industry, SUM(i.arr_amount) AS arr "
            "FROM invoices i "
            "JOIN subscriptions s ON i.subscription_id = s.id "
            "JOIN accounts a ON s.account_id = a.id "
            "GROUP BY a.industry"
        )
        with (
            patch("app.agent.nodes.generate_sql.generate_sql", new=AsyncMock(return_value=saas_sql)),
            patch("app.agent.nodes.execute_sql.execute_query", new=AsyncMock(return_value=(["industry", "arr"], [["金融", 500000]]))),
            patch("app.agent.nodes.answer.summarize_answer", new=AsyncMock(return_value="金融行业 ARR 为 500,000。")),
        ):
            result = await run_pipeline("各行业 ARR 是多少", workspace_id="saas")
        assert result.get("error") is None
        assert result.get("sql_error") is None
        assert result["rows"] == [["金融", 500000]]
    finally:
        invalidate_workspace_catalog()
        configure_control_plane_repo(None)


def test_admin_semantic_models_and_metrics_api_hot_reloads_cache(monkeypatch) -> None:
    repo = InMemoryControlPlaneRepository(bootstrap_default=True)
    configure_control_plane_repo(repo)
    monkeypatch.setattr(settings, "admin_api_key", "adm")
    try:
        with TestClient(app) as client:
            headers = {"X-Admin-Key": "adm"}
            r1 = client.post(
                "/api/admin/semantic-models",
                headers=headers,
                json={
                    "id": "fin:gl_entries",
                    "workspace_id": "finance",
                    "table_name": "gl_entries",
                    "description": "总账凭证明细",
                    "columns": [{"name": "amount", "type": "NUMERIC", "description": "金额"}],
                    "sensitive_columns": ["audit_note"],
                },
            )
            assert r1.status_code == 200
            r2 = client.post(
                "/api/admin/metrics",
                headers=headers,
                json={
                    "id": "fin:ebitda",
                    "workspace_id": "finance",
                    "name": "EBITDA",
                    "aliases": ["息税折旧摊销前利润"],
                    "sql_expr": "SUM(amount)",
                    "tables": ["gl_entries"],
                },
            )
            assert r2.status_code == 200
            assert len(client.get("/api/admin/semantic-models?workspace_id=finance", headers=headers).json()) == 1
            assert len(client.get("/api/admin/metrics?workspace_id=finance", headers=headers).json()) == 1
    finally:
        invalidate_workspace_catalog()
        configure_control_plane_repo(None)


def test_merge_value_links_deduplicates_mentions() -> None:
    base = [ValueLink("金融", (ValueRef("accounts", "industry", "金融"),), True)]
    extra = [
        ValueLink("金融", (ValueRef("accounts", "industry", "金融科技"),), False),
        ValueLink("星河科技", (ValueRef("accounts", "company_name", "星河科技有限公司"),), False),
    ]
    merged = merge_value_links(base, extra)
    assert [m.mention for m in merged] == ["金融", "星河科技"]
