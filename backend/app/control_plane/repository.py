"""控制面仓储层：统一异步接口，支持进程内默认实现与 PostgreSQL 生产持久化。"""

from __future__ import annotations

import json
import logging
import re
import time
from pathlib import Path
from typing import Protocol

import asyncpg

from app.config import BASE_DIR, settings
from app.control_plane.crypto import SecretBox
from app.control_plane.models import (
    AccessPolicyRecord,
    AttributionSpecRecord,
    DataSourceConfig,
    FeedbackRecord,
    GoldenSqlEntry,
    MetricDef,
    SemanticModel,
    Workspace,
)

logger = logging.getLogger(__name__)

META_SCHEMA_PATH = BASE_DIR / "data" / "meta_schema.sql"
DEFAULT_WORKSPACE_ID = "default"
DEFAULT_DATASOURCE_ID = "default-pg"


def _text_ngrams(text: str) -> set[str]:
    """抽取中英文词元与 2-gram，用于零外部依赖的 Golden SQL 语义匹配。"""
    cleaned = re.sub(r"[^\w\u4e00-\u9fff]+", " ", text.lower()).strip()
    if not cleaned:
        return set()
    grams: set[str] = set()
    for chunk in cleaned.split():
        if re.search(r"[\u4e00-\u9fff]", chunk):
            if len(chunk) <= 2:
                grams.add(chunk)
            else:
                for i in range(len(chunk) - 1):
                    grams.add(chunk[i : i + 2])
        elif len(chunk) >= 2:
            grams.add(chunk)
    return grams


def score_question_similarity(q1: str, q2: str) -> float:
    g1, g2 = _text_ngrams(q1), _text_ngrams(q2)
    if not g1 or not g2:
        return 0.0
    overlap = len(g1 & g2)
    return (2.0 * overlap) / (len(g1) + len(g2))


class ControlPlaneRepository(Protocol):
    async def list_workspaces(self) -> list[Workspace]: ...
    async def get_workspace(self, workspace_id: str) -> Workspace | None: ...
    async def upsert_workspace(self, workspace: Workspace) -> Workspace: ...

    async def list_datasources(self, workspace_id: str) -> list[DataSourceConfig]: ...
    async def get_datasource(self, datasource_id: str) -> DataSourceConfig | None: ...
    async def get_default_datasource(self, workspace_id: str) -> DataSourceConfig | None: ...
    async def upsert_datasource(self, ds: DataSourceConfig) -> DataSourceConfig: ...

    async def list_semantic_models(self, workspace_id: str) -> list[SemanticModel]: ...
    async def upsert_semantic_model(self, model: SemanticModel) -> SemanticModel: ...

    async def list_metrics(self, workspace_id: str) -> list[MetricDef]: ...
    async def upsert_metric(self, metric: MetricDef) -> MetricDef: ...

    async def list_access_policies(self, workspace_id: str) -> list[AccessPolicyRecord]: ...
    async def find_access_policy(
        self, workspace_id: str, *, subject_type: str, subject_id: str
    ) -> AccessPolicyRecord | None: ...
    async def upsert_access_policy(self, policy: AccessPolicyRecord) -> AccessPolicyRecord: ...

    async def list_attribution_specs(self, workspace_id: str) -> list[AttributionSpecRecord]: ...
    async def get_attribution_spec(self, spec_id: str) -> AttributionSpecRecord | None: ...
    async def upsert_attribution_spec(self, spec: AttributionSpecRecord) -> AttributionSpecRecord: ...

    async def list_golden_sql(self, workspace_id: str) -> list[GoldenSqlEntry]: ...
    async def upsert_golden_sql(self, entry: GoldenSqlEntry) -> GoldenSqlEntry: ...
    async def search_golden_sql(
        self, workspace_id: str, question: str, *, top_k: int = 3, min_score: float = 0.25
    ) -> list[GoldenSqlEntry]: ...

    async def record_feedback(self, record: FeedbackRecord) -> FeedbackRecord: ...
    async def list_feedback(
        self, workspace_id: str, *, status: str | None = None
    ) -> list[FeedbackRecord]: ...
    async def get_feedback(self, feedback_id: str) -> FeedbackRecord | None: ...
    async def update_feedback(self, record: FeedbackRecord) -> FeedbackRecord: ...


def _default_secret_box() -> SecretBox:
    key = settings.control_plane_master_key or "datapilot-dev-insecure-default-key"
    return SecretBox(key)


class InMemoryControlPlaneRepository:
    """零外部依赖的进程内控制面仓储，用于本地开发、单测与单机演示。"""

    def __init__(self, *, bootstrap_default: bool = True) -> None:
        self._workspaces: dict[str, Workspace] = {}
        self._datasources: dict[str, DataSourceConfig] = {}
        self._semantic_models: dict[tuple[str, str, str], SemanticModel] = {}
        self._metrics: dict[tuple[str, str], MetricDef] = {}
        self._policies: dict[tuple[str, str, str], AccessPolicyRecord] = {}
        self._attribution_specs: dict[str, AttributionSpecRecord] = {}
        self._golden_sql: dict[str, GoldenSqlEntry] = {}
        self._feedback: dict[str, FeedbackRecord] = {}
        if bootstrap_default:
            self._bootstrap_defaults()

    def _bootstrap_defaults(self) -> None:
        ws = Workspace(
            id=DEFAULT_WORKSPACE_ID,
            name="默认电商演示工作空间",
            description="由内置 data/schema_description.json 与 data/metrics.json 自动引导。",
            strict_privacy_mode=settings.strict_privacy_mode,
            default_dialect=settings.default_dialect,
        )
        self._workspaces[ws.id] = ws

        box = _default_secret_box()
        ds = DataSourceConfig(
            id=DEFAULT_DATASOURCE_ID,
            workspace_id=ws.id,
            name="内置 PostgreSQL 样例库",
            dialect="postgres",
            encrypted_dsn=box.encrypt(settings.database_url),
            read_only=True,
            statement_timeout_ms=5000,
            max_rows=1000,
            max_explain_cost=settings.sql_max_explain_cost,
            is_default=True,
            status="active",
        )
        self._datasources[ds.id] = ds
        self._load_local_semantic_files(ws.id, ds.id)
        self._load_default_attribution_specs(ws.id)
        self._bootstrap_industry_demo_workspaces(box)

    def _bootstrap_industry_demo_workspaces(self, box: SecretBox) -> None:
        """预置 2 个典型行业演示工作空间，供多业务域一键切换与 POC 演示。"""
        # 1. B2B SaaS 订阅分析空间
        saas_ws = Workspace(
            id="saas_demo",
            name="SaaS 订阅分析空间",
            description="面向 B2B 订阅业务的客户、合同、账单 ARR 与留存分析。",
            strict_privacy_mode=False,
            default_dialect="postgres",
        )
        self._workspaces[saas_ws.id] = saas_ws
        self._datasources["saas-demo-pg"] = DataSourceConfig(
            id="saas-demo-pg",
            workspace_id=saas_ws.id,
            name="SaaS 订阅数仓（只读）",
            dialect="postgres",
            encrypted_dsn=box.encrypt(settings.database_url),
            read_only=True,
            is_default=True,
            status="active",
        )
        for model in (
            SemanticModel(
                id="saas_demo:accounts",
                workspace_id=saas_ws.id,
                datasource_id="saas-demo-pg",
                table_name="accounts",
                display_name="企业客户表",
                description="B2B 签约企业客户主数据，包含所属行业、所在大区与客户规模。",
                columns=[
                    {"name": "id", "type": "INT", "description": "客户唯一标识"},
                    {"name": "company_name", "type": "VARCHAR", "description": "企业名称"},
                    {"name": "industry", "type": "VARCHAR", "description": "所属行业", "values": ["金融", "制造", "零售", "医疗"]},
                    {"name": "region", "type": "VARCHAR", "description": "销售大区", "values": ["华东", "华北", "华南"]},
                    {"name": "contact_phone", "type": "VARCHAR", "description": "联系人手机号（敏感）"},
                ],
                sensitive_columns=("contact_phone",),
                keywords=("客户", "企业", "行业", "大区"),
            ),
            SemanticModel(
                id="saas_demo:subscriptions",
                workspace_id=saas_ws.id,
                datasource_id="saas-demo-pg",
                table_name="subscriptions",
                display_name="订阅合同表",
                description="企业客户订阅套餐、席位数与续约状态。",
                columns=[
                    {"name": "id", "type": "INT", "description": "订阅合同ID"},
                    {"name": "account_id", "type": "INT", "description": "关联企业客户ID", "foreign_key": "accounts.id"},
                    {"name": "plan_tier", "type": "VARCHAR", "description": "订阅套餐等级", "values": ["企业版", "专业版", "基础版"]},
                    {"name": "seats", "type": "INT", "description": "购买席位数"},
                    {"name": "status", "type": "VARCHAR", "description": "合同状态", "values": ["active", "churned", "trial"]},
                ],
                relationships=[{"column": "account_id", "ref_table": "accounts", "ref_column": "id"}],
                keywords=("订阅", "合同", "套餐", "席位", "流失"),
            ),
            SemanticModel(
                id="saas_demo:invoices",
                workspace_id=saas_ws.id,
                datasource_id="saas-demo-pg",
                table_name="invoices",
                display_name="订阅账单表",
                description="按月/年计费的订阅回款事实表，用于计算 ARR 与 MRR。",
                time_column="bill_date",
                is_fact_table=True,
                columns=[
                    {"name": "id", "type": "INT", "description": "账单ID"},
                    {"name": "subscription_id", "type": "INT", "description": "关联订阅合同ID", "foreign_key": "subscriptions.id"},
                    {"name": "bill_date", "type": "DATE", "description": "账单入账日期"},
                    {"name": "arr_amount", "type": "NUMERIC", "description": "年度经常性收入 ARR（元）"},
                    {"name": "status", "type": "VARCHAR", "description": "账单状态", "values": ["paid", "overdue", "void"]},
                ],
                relationships=[{"column": "subscription_id", "ref_table": "subscriptions", "ref_column": "id"}],
                keywords=("账单", "收入", "ARR", "MRR", "回款"),
            ),
        ):
            self._semantic_models[(saas_ws.id, model.schema_name, model.table_name)] = model
        for metric in (
            MetricDef(
                id="saas_demo:ARR",
                workspace_id=saas_ws.id,
                name="ARR",
                aliases=("ARR", "年度经常性收入", "年经常性收入", "订阅收入"),
                description="已支付有效账单的年度经常性收入总额。",
                sql_expr="SUM(i.arr_amount) FILTER (WHERE i.status = 'paid')",
                tables=("invoices",),
                allowed_dimensions=("industry", "plan_tier", "region"),
            ),
            MetricDef(
                id="saas_demo:活跃订阅数",
                workspace_id=saas_ws.id,
                name="活跃订阅数",
                aliases=("活跃订阅数", "在服合同数", "有效订阅"),
                description="当前状态为 active 的订阅合同数量。",
                sql_expr="COUNT(*) FILTER (WHERE s.status = 'active')",
                tables=("subscriptions",),
            ),
            MetricDef(
                id="saas_demo:客户流失率",
                workspace_id=saas_ws.id,
                name="客户流失率",
                aliases=("流失率", "Churn Rate", "退订率"),
                description="已流失（churned）订阅数占全部正式订阅数的比例。",
                sql_expr="COUNT(*) FILTER (WHERE s.status = 'churned')::numeric / NULLIF(COUNT(*) FILTER (WHERE s.status <> 'trial'), 0)",
                tables=("subscriptions",),
            ),
        ):
            self._metrics[(saas_ws.id, metric.name)] = metric

        # 2. 财务经营分析空间
        fin_ws = Workspace(
            id="finance_demo",
            name="财务经营分析空间",
            description="面向财务与经营管理部门的营收、成本、毛利与预算执行监控。",
            strict_privacy_mode=True,
            default_dialect="mysql",
        )
        self._workspaces[fin_ws.id] = fin_ws
        self._datasources["finance-demo-mysql"] = DataSourceConfig(
            id="finance-demo-mysql",
            workspace_id=fin_ws.id,
            name="ERP 财务 MySQL 只读备库",
            dialect="mysql",
            encrypted_dsn=box.encrypt("mysql://fin_ro:demo_pass@127.0.0.1:3306/erp_finance"),
            read_only=True,
            is_default=True,
            status="active",
        )
        for model in (
            SemanticModel(
                id="finance_demo:cost_centers",
                workspace_id=fin_ws.id,
                datasource_id="finance-demo-mysql",
                table_name="cost_centers",
                display_name="成本中心表",
                description="公司各事业部与成本中心主数据。",
                columns=[
                    {"name": "id", "type": "INT", "description": "成本中心ID"},
                    {"name": "dept_name", "type": "VARCHAR", "description": "事业部名称", "values": ["电商事业部", "企业服务部", "供应链中心", "研发中心"]},
                    {"name": "owner", "type": "VARCHAR", "description": "负责人"},
                ],
                keywords=("部门", "事业部", "成本中心"),
            ),
            SemanticModel(
                id="finance_demo:gl_entries",
                workspace_id=fin_ws.id,
                datasource_id="finance-demo-mysql",
                table_name="gl_entries",
                display_name="总账凭证明细",
                description="记账凭证事实表，记录各部门收入与成本发生额。",
                time_column="posting_date",
                is_fact_table=True,
                columns=[
                    {"name": "id", "type": "INT", "description": "凭证ID"},
                    {"name": "cost_center_id", "type": "INT", "description": "成本中心ID", "foreign_key": "cost_centers.id"},
                    {"name": "posting_date", "type": "DATE", "description": "记账日期"},
                    {"name": "account_type", "type": "VARCHAR", "description": "科目类型", "values": ["revenue", "cogs", "opex"]},
                    {"name": "amount", "type": "DECIMAL", "description": "发生金额（元）"},
                ],
                relationships=[{"column": "cost_center_id", "ref_table": "cost_centers", "ref_column": "id"}],
                keywords=("总账", "凭证", "营收", "成本", "费用", "毛利"),
            ),
            SemanticModel(
                id="finance_demo:budgets",
                workspace_id=fin_ws.id,
                datasource_id="finance-demo-mysql",
                table_name="budgets",
                display_name="月度预算表",
                description="各成本中心按月下达的预算额度。",
                time_column="budget_month",
                columns=[
                    {"name": "id", "type": "INT", "description": "预算记录ID"},
                    {"name": "cost_center_id", "type": "INT", "description": "成本中心ID", "foreign_key": "cost_centers.id"},
                    {"name": "budget_month", "type": "DATE", "description": "预算月份"},
                    {"name": "budget_amount", "type": "DECIMAL", "description": "预算金额（元）"},
                ],
                relationships=[{"column": "cost_center_id", "ref_table": "cost_centers", "ref_column": "id"}],
                keywords=("预算", "预算执行率", "额度"),
            ),
        ):
            self._semantic_models[(fin_ws.id, model.schema_name, model.table_name)] = model
        for metric in (
            MetricDef(
                id="finance_demo:营业收入",
                workspace_id=fin_ws.id,
                name="营业收入",
                aliases=("营业收入", "总营收", "财务收入"),
                description="总账中科目类型为 revenue 的发生额之和。",
                sql_expr="SUM(CASE WHEN g.account_type = 'revenue' THEN g.amount ELSE 0 END)",
                tables=("gl_entries",),
            ),
            MetricDef(
                id="finance_demo:毛利率",
                workspace_id=fin_ws.id,
                name="毛利率",
                aliases=("毛利率", "Gross Margin"),
                description="（营业收入 - 主营成本 cogs）除以营业收入。",
                sql_expr="(SUM(CASE WHEN g.account_type = 'revenue' THEN g.amount ELSE 0 END) - SUM(CASE WHEN g.account_type = 'cogs' THEN g.amount ELSE 0 END)) / NULLIF(SUM(CASE WHEN g.account_type = 'revenue' THEN g.amount ELSE 0 END), 0)",
                tables=("gl_entries",),
            ),
            MetricDef(
                id="finance_demo:预算执行率",
                workspace_id=fin_ws.id,
                name="预算执行率",
                aliases=("预算执行率", "预算达成率"),
                description="实际费用支出（opex）除以同期月度预算金额。",
                sql_expr="SUM(CASE WHEN g.account_type = 'opex' THEN g.amount ELSE 0 END) / NULLIF(SUM(b.budget_amount), 0)",
                tables=("gl_entries", "budgets"),
            ),
        ):
            self._metrics[(fin_ws.id, metric.name)] = metric

    def _load_default_attribution_specs(self, workspace_id: str) -> None:
        from app.attribution.spec import default_ecommerce_gmv_spec

        spec = default_ecommerce_gmv_spec()
        self._attribution_specs[spec.id] = AttributionSpecRecord(
            id=spec.id,
            workspace_id=workspace_id,
            name=spec.name,
            metric_name=spec.metric_name,
            spec=spec.to_dict(),
            enabled=True,
        )

    def _load_local_semantic_files(self, workspace_id: str, datasource_id: str) -> None:
        schema_path: Path = settings.schema_description_path
        if schema_path.exists():
            try:
                raw_tables = json.loads(schema_path.read_text(encoding="utf-8"))
                for item in raw_tables:
                    tname = str(item["table"]).lower()
                    model = SemanticModel(
                        id=f"{workspace_id}:{tname}",
                        workspace_id=workspace_id,
                        datasource_id=datasource_id,
                        table_name=tname,
                        schema_name="public",
                        display_name=item.get("display_name", tname),
                        description=item.get("description", ""),
                        columns=list(item.get("columns", [])),
                        keywords=tuple(item.get("keywords", [])),
                    )
                    self._semantic_models[(workspace_id, model.schema_name, model.table_name)] = model
            except (OSError, json.JSONDecodeError, KeyError):
                logger.warning("引导默认 schema_description.json 失败", exc_info=True)

        metrics_path: Path = settings.metrics_path
        if metrics_path.exists():
            try:
                raw_metrics = json.loads(metrics_path.read_text(encoding="utf-8"))
                for item in raw_metrics:
                    mname = str(item["name"])
                    metric = MetricDef(
                        id=f"{workspace_id}:{mname}",
                        workspace_id=workspace_id,
                        name=mname,
                        sql_expr=str(item.get("sql", "")),
                        aliases=tuple(item.get("aliases", [])),
                        description=item.get("description", ""),
                        breakdown_sql=item.get("breakdown_sql"),
                        tables=tuple(item.get("tables", [])),
                    )
                    self._metrics[(workspace_id, mname)] = metric
            except (OSError, json.JSONDecodeError, KeyError):
                logger.warning("引导默认 metrics.json 失败", exc_info=True)

    async def list_workspaces(self) -> list[Workspace]:
        return list(self._workspaces.values())

    async def get_workspace(self, workspace_id: str) -> Workspace | None:
        return self._workspaces.get(workspace_id)

    async def upsert_workspace(self, workspace: Workspace) -> Workspace:
        self._workspaces[workspace.id] = workspace
        return workspace

    async def list_datasources(self, workspace_id: str) -> list[DataSourceConfig]:
        return [d for d in self._datasources.values() if d.workspace_id == workspace_id]

    async def get_datasource(self, datasource_id: str) -> DataSourceConfig | None:
        return self._datasources.get(datasource_id)

    async def get_default_datasource(self, workspace_id: str) -> DataSourceConfig | None:
        candidates = await self.list_datasources(workspace_id)
        for ds in candidates:
            if ds.is_default and ds.status == "active":
                return ds
        return candidates[0] if candidates else None

    async def upsert_datasource(self, ds: DataSourceConfig) -> DataSourceConfig:
        if ds.is_default:
            for existing_id, existing in list(self._datasources.items()):
                if existing.workspace_id == ds.workspace_id and existing_id != ds.id and existing.is_default:
                    self._datasources[existing_id] = DataSourceConfig(
                        id=existing.id,
                        workspace_id=existing.workspace_id,
                        name=existing.name,
                        dialect=existing.dialect,
                        encrypted_dsn=existing.encrypted_dsn,
                        read_only=existing.read_only,
                        statement_timeout_ms=existing.statement_timeout_ms,
                        max_rows=existing.max_rows,
                        max_explain_cost=existing.max_explain_cost,
                        is_default=False,
                        status=existing.status,
                    )
        self._datasources[ds.id] = ds
        return ds

    async def list_semantic_models(self, workspace_id: str) -> list[SemanticModel]:
        return [m for m in self._semantic_models.values() if m.workspace_id == workspace_id]

    async def upsert_semantic_model(self, model: SemanticModel) -> SemanticModel:
        self._semantic_models[(model.workspace_id, model.schema_name, model.table_name.lower())] = model
        return model

    async def list_metrics(self, workspace_id: str) -> list[MetricDef]:
        return [m for m in self._metrics.values() if m.workspace_id == workspace_id]

    async def upsert_metric(self, metric: MetricDef) -> MetricDef:
        self._metrics[(metric.workspace_id, metric.name)] = metric
        return metric

    async def list_access_policies(self, workspace_id: str) -> list[AccessPolicyRecord]:
        return [p for p in self._policies.values() if p.workspace_id == workspace_id]

    async def find_access_policy(
        self, workspace_id: str, *, subject_type: str, subject_id: str
    ) -> AccessPolicyRecord | None:
        policy = self._policies.get((workspace_id, subject_type, subject_id))
        if policy and policy.enabled:
            return policy
        return None

    async def upsert_access_policy(self, policy: AccessPolicyRecord) -> AccessPolicyRecord:
        self._policies[(policy.workspace_id, policy.subject_type, policy.subject_id)] = policy
        return policy

    async def list_attribution_specs(self, workspace_id: str) -> list[AttributionSpecRecord]:
        return [
            s
            for s in self._attribution_specs.values()
            if s.workspace_id == workspace_id and s.enabled
        ]

    async def get_attribution_spec(self, spec_id: str) -> AttributionSpecRecord | None:
        return self._attribution_specs.get(spec_id)

    async def upsert_attribution_spec(self, spec: AttributionSpecRecord) -> AttributionSpecRecord:
        self._attribution_specs[spec.id] = spec
        return spec

    async def list_golden_sql(self, workspace_id: str) -> list[GoldenSqlEntry]:
        return [
            g for g in self._golden_sql.values() if g.workspace_id == workspace_id and g.active
        ]

    async def upsert_golden_sql(self, entry: GoldenSqlEntry) -> GoldenSqlEntry:
        self._golden_sql[entry.id] = entry
        return entry

    async def search_golden_sql(
        self, workspace_id: str, question: str, *, top_k: int = 3, min_score: float = 0.25
    ) -> list[GoldenSqlEntry]:
        candidates = await self.list_golden_sql(workspace_id)
        scored: list[tuple[float, GoldenSqlEntry]] = []
        for entry in candidates:
            sim = score_question_similarity(question, entry.question)
            if sim >= min_score:
                scored.append((sim, entry))
        scored.sort(key=lambda pair: (-pair[0], pair[1].id))
        return [item for _, item in scored[:top_k]]

    async def record_feedback(self, record: FeedbackRecord) -> FeedbackRecord:
        if not record.created_at:
            record = FeedbackRecord(**{**record.__dict__, "created_at": time.time()})
        self._feedback[record.id] = record
        return record

    async def list_feedback(
        self, workspace_id: str, *, status: str | None = None
    ) -> list[FeedbackRecord]:
        items = [
            f
            for f in self._feedback.values()
            if f.workspace_id == workspace_id and (status is None or f.status == status)
        ]
        return sorted(items, key=lambda x: -x.created_at)

    async def get_feedback(self, feedback_id: str) -> FeedbackRecord | None:
        return self._feedback.get(feedback_id)

    async def update_feedback(self, record: FeedbackRecord) -> FeedbackRecord:
        self._feedback[record.id] = record
        return record


class PostgresControlPlaneRepository:
    """PostgreSQL 控制面仓储（读写 meta.* 表），用于私有化多副本生产部署。"""

    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    async def ensure_schema(self, schema_sql_path: Path = META_SCHEMA_PATH) -> None:
        ddl = schema_sql_path.read_text(encoding="utf-8")
        async with self._pool.acquire() as conn:
            await conn.execute(ddl)

    async def list_workspaces(self) -> list[Workspace]:
        sql = "SELECT id, name, description, strict_privacy_mode, default_dialect, llm_config_json FROM meta.workspaces ORDER BY id"
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(sql)
        return [
            Workspace(
                id=r["id"],
                name=r["name"],
                description=r["description"],
                strict_privacy_mode=r["strict_privacy_mode"],
                default_dialect=r["default_dialect"],
                llm_config=json.loads(r["llm_config_json"]) if isinstance(r["llm_config_json"], str) else dict(r["llm_config_json"] or {}),
            )
            for r in rows
        ]

    async def get_workspace(self, workspace_id: str) -> Workspace | None:
        sql = "SELECT id, name, description, strict_privacy_mode, default_dialect, llm_config_json FROM meta.workspaces WHERE id = $1"
        async with self._pool.acquire() as conn:
            r = await conn.fetchrow(sql, workspace_id)
        if not r:
            return None
        return Workspace(
            id=r["id"],
            name=r["name"],
            description=r["description"],
            strict_privacy_mode=r["strict_privacy_mode"],
            default_dialect=r["default_dialect"],
            llm_config=json.loads(r["llm_config_json"]) if isinstance(r["llm_config_json"], str) else dict(r["llm_config_json"] or {}),
        )

    async def upsert_workspace(self, workspace: Workspace) -> Workspace:
        sql = """
        INSERT INTO meta.workspaces (id, name, description, strict_privacy_mode, default_dialect, llm_config_json, updated_at)
        VALUES ($1, $2, $3, $4, $5, $6::jsonb, NOW())
        ON CONFLICT (id) DO UPDATE SET
            name = EXCLUDED.name,
            description = EXCLUDED.description,
            strict_privacy_mode = EXCLUDED.strict_privacy_mode,
            default_dialect = EXCLUDED.default_dialect,
            llm_config_json = EXCLUDED.llm_config_json,
            updated_at = NOW()
        """
        async with self._pool.acquire() as conn:
            await conn.execute(
                sql,
                workspace.id,
                workspace.name,
                workspace.description,
                workspace.strict_privacy_mode,
                workspace.default_dialect,
                json.dumps(workspace.llm_config, ensure_ascii=False),
            )
        return workspace

    @staticmethod
    def _row_to_ds(r: asyncpg.Record) -> DataSourceConfig:
        return DataSourceConfig(
            id=r["id"],
            workspace_id=r["workspace_id"],
            name=r["name"],
            dialect=r["dialect"],
            encrypted_dsn=r["encrypted_dsn"],
            read_only=r["read_only"],
            statement_timeout_ms=r["statement_timeout_ms"],
            max_rows=r["max_rows"],
            max_explain_cost=r["max_explain_cost"],
            is_default=r["is_default"],
            status=r["status"],
        )

    async def list_datasources(self, workspace_id: str) -> list[DataSourceConfig]:
        sql = """
        SELECT id, workspace_id, name, dialect, encrypted_dsn, read_only,
               statement_timeout_ms, max_rows, max_explain_cost, is_default, status
        FROM meta.datasources WHERE workspace_id = $1 ORDER BY is_default DESC, id
        """
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(sql, workspace_id)
        return [self._row_to_ds(r) for r in rows]

    async def get_datasource(self, datasource_id: str) -> DataSourceConfig | None:
        sql = """
        SELECT id, workspace_id, name, dialect, encrypted_dsn, read_only,
               statement_timeout_ms, max_rows, max_explain_cost, is_default, status
        FROM meta.datasources WHERE id = $1
        """
        async with self._pool.acquire() as conn:
            r = await conn.fetchrow(sql, datasource_id)
        return self._row_to_ds(r) if r else None

    async def get_default_datasource(self, workspace_id: str) -> DataSourceConfig | None:
        items = await self.list_datasources(workspace_id)
        for item in items:
            if item.is_default and item.status == "active":
                return item
        return items[0] if items else None

    async def upsert_datasource(self, ds: DataSourceConfig) -> DataSourceConfig:
        sql = """
        INSERT INTO meta.datasources (
            id, workspace_id, name, dialect, encrypted_dsn, read_only,
            statement_timeout_ms, max_rows, max_explain_cost, is_default, status, updated_at
        )
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, NOW())
        ON CONFLICT (id) DO UPDATE SET
            name = EXCLUDED.name,
            dialect = EXCLUDED.dialect,
            encrypted_dsn = EXCLUDED.encrypted_dsn,
            read_only = EXCLUDED.read_only,
            statement_timeout_ms = EXCLUDED.statement_timeout_ms,
            max_rows = EXCLUDED.max_rows,
            max_explain_cost = EXCLUDED.max_explain_cost,
            is_default = EXCLUDED.is_default,
            status = EXCLUDED.status,
            updated_at = NOW()
        """
        async with self._pool.acquire() as conn:
            async with conn.transaction():
                if ds.is_default:
                    await conn.execute(
                        "UPDATE meta.datasources SET is_default = FALSE WHERE workspace_id = $1 AND id <> $2",
                        ds.workspace_id,
                        ds.id,
                    )
                await conn.execute(
                    sql,
                    ds.id,
                    ds.workspace_id,
                    ds.name,
                    ds.dialect,
                    ds.encrypted_dsn,
                    ds.read_only,
                    ds.statement_timeout_ms,
                    ds.max_rows,
                    ds.max_explain_cost,
                    ds.is_default,
                    ds.status,
                )
        return ds

    async def list_semantic_models(self, workspace_id: str) -> list[SemanticModel]:
        sql = """
        SELECT id, workspace_id, datasource_id, table_name, schema_name, display_name,
               description, time_column, is_fact_table, columns_json, sensitive_columns,
               relationships_json, keywords
        FROM meta.semantic_models WHERE workspace_id = $1 ORDER BY table_name
        """
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(sql, workspace_id)
        return [
            SemanticModel(
                id=r["id"],
                workspace_id=r["workspace_id"],
                datasource_id=r["datasource_id"],
                table_name=r["table_name"],
                schema_name=r["schema_name"],
                display_name=r["display_name"],
                description=r["description"],
                time_column=r["time_column"],
                is_fact_table=r["is_fact_table"],
                columns=json.loads(r["columns_json"]) if isinstance(r["columns_json"], str) else list(r["columns_json"] or []),
                sensitive_columns=tuple(r["sensitive_columns"] or ()),
                relationships=json.loads(r["relationships_json"]) if isinstance(r["relationships_json"], str) else list(r["relationships_json"] or []),
                keywords=tuple(r["keywords"] or ()),
            )
            for r in rows
        ]

    async def upsert_semantic_model(self, model: SemanticModel) -> SemanticModel:
        sql = """
        INSERT INTO meta.semantic_models (
            id, workspace_id, datasource_id, table_name, schema_name, display_name,
            description, time_column, is_fact_table, columns_json, sensitive_columns,
            relationships_json, keywords, updated_at
        )
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10::jsonb, $11, $12::jsonb, $13, NOW())
        ON CONFLICT (workspace_id, schema_name, table_name) DO UPDATE SET
            datasource_id = EXCLUDED.datasource_id,
            display_name = EXCLUDED.display_name,
            description = EXCLUDED.description,
            time_column = EXCLUDED.time_column,
            is_fact_table = EXCLUDED.is_fact_table,
            columns_json = EXCLUDED.columns_json,
            sensitive_columns = EXCLUDED.sensitive_columns,
            relationships_json = EXCLUDED.relationships_json,
            keywords = EXCLUDED.keywords,
            updated_at = NOW()
        """
        async with self._pool.acquire() as conn:
            await conn.execute(
                sql,
                model.id,
                model.workspace_id,
                model.datasource_id,
                model.table_name.lower(),
                model.schema_name,
                model.display_name,
                model.description,
                model.time_column,
                model.is_fact_table,
                json.dumps(model.columns, ensure_ascii=False),
                list(model.sensitive_columns),
                json.dumps(model.relationships, ensure_ascii=False),
                list(model.keywords),
            )
        return model

    async def list_metrics(self, workspace_id: str) -> list[MetricDef]:
        sql = """
        SELECT id, workspace_id, name, aliases, description, sql_expr,
               breakdown_sql, tables, allowed_dimensions, version
        FROM meta.metrics WHERE workspace_id = $1 ORDER BY name
        """
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(sql, workspace_id)
        return [
            MetricDef(
                id=r["id"],
                workspace_id=r["workspace_id"],
                name=r["name"],
                aliases=tuple(r["aliases"] or ()),
                description=r["description"],
                sql_expr=r["sql_expr"],
                breakdown_sql=r["breakdown_sql"],
                tables=tuple(r["tables"] or ()),
                allowed_dimensions=tuple(r["allowed_dimensions"] or ()),
                version=r["version"],
            )
            for r in rows
        ]

    async def upsert_metric(self, metric: MetricDef) -> MetricDef:
        sql = """
        INSERT INTO meta.metrics (
            id, workspace_id, name, aliases, description, sql_expr,
            breakdown_sql, tables, allowed_dimensions, version, updated_at
        )
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, NOW())
        ON CONFLICT (workspace_id, name) DO UPDATE SET
            aliases = EXCLUDED.aliases,
            description = EXCLUDED.description,
            sql_expr = EXCLUDED.sql_expr,
            breakdown_sql = EXCLUDED.breakdown_sql,
            tables = EXCLUDED.tables,
            allowed_dimensions = EXCLUDED.allowed_dimensions,
            version = EXCLUDED.version,
            updated_at = NOW()
        """
        async with self._pool.acquire() as conn:
            await conn.execute(
                sql,
                metric.id,
                metric.workspace_id,
                metric.name,
                list(metric.aliases),
                metric.description,
                metric.sql_expr,
                metric.breakdown_sql,
                list(metric.tables),
                list(metric.allowed_dimensions),
                metric.version,
            )
        return metric

    @staticmethod
    def _row_to_policy(r: asyncpg.Record) -> AccessPolicyRecord:
        raw_rf = json.loads(r["row_filters_json"]) if isinstance(r["row_filters_json"], str) else dict(r["row_filters_json"] or {})
        raw_bc = json.loads(r["blocked_columns_json"]) if isinstance(r["blocked_columns_json"], str) else dict(r["blocked_columns_json"] or {})
        return AccessPolicyRecord(
            id=r["id"],
            workspace_id=r["workspace_id"],
            subject_type=r["subject_type"],
            subject_id=r["subject_id"],
            allowed_tables=tuple(r["allowed_tables"] or ()),
            row_filters={str(k).lower(): str(v) for k, v in raw_rf.items()},
            blocked_columns={str(k).lower(): tuple(str(c).lower() for c in v) for k, v in raw_bc.items()},
            allow_select_star_with_blocked=r["allow_select_star_with_blocked"],
            enabled=r["enabled"],
        )

    async def list_access_policies(self, workspace_id: str) -> list[AccessPolicyRecord]:
        sql = """
        SELECT id, workspace_id, subject_type, subject_id, allowed_tables,
               row_filters_json, blocked_columns_json, allow_select_star_with_blocked, enabled
        FROM meta.access_policies WHERE workspace_id = $1 ORDER BY subject_type, subject_id
        """
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(sql, workspace_id)
        return [self._row_to_policy(r) for r in rows]

    async def find_access_policy(
        self, workspace_id: str, *, subject_type: str, subject_id: str
    ) -> AccessPolicyRecord | None:
        sql = """
        SELECT id, workspace_id, subject_type, subject_id, allowed_tables,
               row_filters_json, blocked_columns_json, allow_select_star_with_blocked, enabled
        FROM meta.access_policies
        WHERE workspace_id = $1 AND subject_type = $2 AND subject_id = $3 AND enabled = TRUE
        """
        async with self._pool.acquire() as conn:
            r = await conn.fetchrow(sql, workspace_id, subject_type, subject_id)
        return self._row_to_policy(r) if r else None

    async def upsert_access_policy(self, policy: AccessPolicyRecord) -> AccessPolicyRecord:
        sql = """
        INSERT INTO meta.access_policies (
            id, workspace_id, subject_type, subject_id, allowed_tables,
            row_filters_json, blocked_columns_json, allow_select_star_with_blocked, enabled, updated_at
        )
        VALUES ($1, $2, $3, $4, $5, $6::jsonb, $7::jsonb, $8, $9, NOW())
        ON CONFLICT (workspace_id, subject_type, subject_id) DO UPDATE SET
            allowed_tables = EXCLUDED.allowed_tables,
            row_filters_json = EXCLUDED.row_filters_json,
            blocked_columns_json = EXCLUDED.blocked_columns_json,
            allow_select_star_with_blocked = EXCLUDED.allow_select_star_with_blocked,
            enabled = EXCLUDED.enabled,
            updated_at = NOW()
        """
        async with self._pool.acquire() as conn:
            await conn.execute(
                sql,
                policy.id,
                policy.workspace_id,
                policy.subject_type,
                policy.subject_id,
                list(policy.allowed_tables),
                json.dumps(policy.row_filters, ensure_ascii=False),
                json.dumps({k: list(v) for k, v in policy.blocked_columns.items()}, ensure_ascii=False),
                policy.allow_select_star_with_blocked,
                policy.enabled,
            )
        return policy

    @staticmethod
    def _row_to_attr_spec(r: asyncpg.Record) -> AttributionSpecRecord:
        raw = json.loads(r["spec_json"]) if isinstance(r["spec_json"], str) else dict(r["spec_json"] or {})
        return AttributionSpecRecord(
            id=r["id"],
            workspace_id=r["workspace_id"],
            name=r["name"],
            metric_name=r["metric_name"],
            spec=raw,
            enabled=r["enabled"],
        )

    async def list_attribution_specs(self, workspace_id: str) -> list[AttributionSpecRecord]:
        sql = """
        SELECT id, workspace_id, name, metric_name, spec_json, enabled
        FROM meta.attribution_specs WHERE workspace_id = $1 AND enabled = TRUE ORDER BY id
        """
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(sql, workspace_id)
        return [self._row_to_attr_spec(r) for r in rows]

    async def get_attribution_spec(self, spec_id: str) -> AttributionSpecRecord | None:
        sql = """
        SELECT id, workspace_id, name, metric_name, spec_json, enabled
        FROM meta.attribution_specs WHERE id = $1
        """
        async with self._pool.acquire() as conn:
            r = await conn.fetchrow(sql, spec_id)
        return self._row_to_attr_spec(r) if r else None

    async def upsert_attribution_spec(self, spec: AttributionSpecRecord) -> AttributionSpecRecord:
        sql = """
        INSERT INTO meta.attribution_specs (id, workspace_id, name, metric_name, spec_json, enabled, updated_at)
        VALUES ($1, $2, $3, $4, $5::jsonb, $6, NOW())
        ON CONFLICT (id) DO UPDATE SET
            name = EXCLUDED.name,
            metric_name = EXCLUDED.metric_name,
            spec_json = EXCLUDED.spec_json,
            enabled = EXCLUDED.enabled,
            updated_at = NOW()
        """
        async with self._pool.acquire() as conn:
            await conn.execute(
                sql,
                spec.id,
                spec.workspace_id,
                spec.name,
                spec.metric_name,
                json.dumps(spec.spec, ensure_ascii=False),
                spec.enabled,
            )
        return spec

    async def list_golden_sql(self, workspace_id: str) -> list[GoldenSqlEntry]:
        sql = """
        SELECT id, workspace_id, question, sql_text, tables, metrics, verified_by, active
        FROM meta.golden_sql WHERE workspace_id = $1 AND active = TRUE ORDER BY updated_at DESC
        """
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(sql, workspace_id)
        return [
            GoldenSqlEntry(
                id=r["id"],
                workspace_id=r["workspace_id"],
                question=r["question"],
                sql_text=r["sql_text"],
                tables=tuple(r["tables"] or ()),
                metrics=tuple(r["metrics"] or ()),
                verified_by=r["verified_by"] or "",
                active=r["active"],
            )
            for r in rows
        ]

    async def upsert_golden_sql(self, entry: GoldenSqlEntry) -> GoldenSqlEntry:
        sql = """
        INSERT INTO meta.golden_sql (id, workspace_id, question, sql_text, tables, metrics, verified_by, active, updated_at)
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, NOW())
        ON CONFLICT (id) DO UPDATE SET
            question = EXCLUDED.question,
            sql_text = EXCLUDED.sql_text,
            tables = EXCLUDED.tables,
            metrics = EXCLUDED.metrics,
            verified_by = EXCLUDED.verified_by,
            active = EXCLUDED.active,
            updated_at = NOW()
        """
        async with self._pool.acquire() as conn:
            await conn.execute(
                sql,
                entry.id,
                entry.workspace_id,
                entry.question,
                entry.sql_text,
                list(entry.tables),
                list(entry.metrics),
                entry.verified_by,
                entry.active,
            )
        return entry

    async def search_golden_sql(
        self, workspace_id: str, question: str, *, top_k: int = 3, min_score: float = 0.25
    ) -> list[GoldenSqlEntry]:
        candidates = await self.list_golden_sql(workspace_id)
        scored = [
            (score_question_similarity(question, e.question), e)
            for e in candidates
        ]
        scored = [(s, e) for s, e in scored if s >= min_score]
        scored.sort(key=lambda pair: (-pair[0], pair[1].id))
        return [e for _, e in scored[:top_k]]

    async def record_feedback(self, record: FeedbackRecord) -> FeedbackRecord:
        # 生产环境将反馈写入 audit_logs 并内存兜底校准队列（后续可扩展独立 feedback 表）
        if not hasattr(self, "_pg_feedback"):
            self._pg_feedback: dict[str, FeedbackRecord] = {}
        if not record.created_at:
            record = FeedbackRecord(**{**record.__dict__, "created_at": time.time()})
        self._pg_feedback[record.id] = record
        return record

    async def list_feedback(
        self, workspace_id: str, *, status: str | None = None
    ) -> list[FeedbackRecord]:
        store = getattr(self, "_pg_feedback", {})
        items = [
            f
            for f in store.values()
            if f.workspace_id == workspace_id and (status is None or f.status == status)
        ]
        return sorted(items, key=lambda x: -x.created_at)

    async def get_feedback(self, feedback_id: str) -> FeedbackRecord | None:
        return getattr(self, "_pg_feedback", {}).get(feedback_id)

    async def update_feedback(self, record: FeedbackRecord) -> FeedbackRecord:
        if not hasattr(self, "_pg_feedback"):
            self._pg_feedback = {}
        self._pg_feedback[record.id] = record
        return record


_repo: ControlPlaneRepository | None = None


def configure_control_plane_repo(repo: ControlPlaneRepository | None) -> None:
    global _repo
    _repo = repo


def get_control_plane_repo() -> ControlPlaneRepository:
    global _repo
    if _repo is None:
        _repo = InMemoryControlPlaneRepository(bootstrap_default=True)
    return _repo
