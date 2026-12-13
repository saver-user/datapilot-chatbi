"""控制面管理 API（M1）：工作空间、数据源管理/连通测试/内省、强数据访问策略与系统状态。"""

from __future__ import annotations

import hmac
import time
import uuid
from dataclasses import asdict

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field

from app.attribution.spec import AttributionSpec
from app.config import settings
from app.connectors.base import ConnectorError
from app.connectors.registry import get_connector_registry
from app.control_plane.crypto import SecretBox, mask_dsn
from app.control_plane.models import (
    SUPPORTED_DIALECTS,
    AccessPolicyRecord,
    AttributionSpecRecord,
    DataSourceConfig,
    FeedbackRecord,
    GoldenSqlEntry,
    MetricDef,
    SemanticModel,
    Workspace,
)
from app.control_plane.repository import DEFAULT_WORKSPACE_ID, get_control_plane_repo
from app.licensing import LicenseError, enforce_license_feature, get_active_license
from app.retrieval.catalog import get_workspace_catalog, invalidate_workspace_catalog
from app.security.auth import resolve_auth
from app.security.jwt_auth import issue_jwt, map_oidc_claims
from app.session.store import get_session_store
from app.sql_guard.validator import validate_sql

router = APIRouter(prefix="/api/admin", tags=["control-plane"])
feedback_router = APIRouter(tags=["feedback"])
auth_router = APIRouter(prefix="/api/auth", tags=["auth"])
workspace_router = APIRouter(prefix="/api/workspaces", tags=["workspaces"])


def _require_admin(x_admin_key: str | None = Header(default=None, alias="X-Admin-Key")) -> None:
    """管理端鉴权：配置了 ADMIN_API_KEY 时强制校验；开启 AUTH_ENABLED 但未配置 ADMIN_API_KEY 时默认拒绝。"""
    expected = settings.admin_api_key.strip()
    if expected:
        if not x_admin_key or not hmac.compare_digest(x_admin_key, expected):
            raise HTTPException(status_code=401, detail="缺少或无效的 X-Admin-Key")
        return
    if settings.auth_enabled:
        raise HTTPException(status_code=403, detail="生产鉴权已启用但未配置 ADMIN_API_KEY，管理接口已锁定")


def _secret_box() -> SecretBox:
    return SecretBox(settings.control_plane_master_key or "datapilot-dev-insecure-default-key")


class DataSourceCreateRequest(BaseModel):
    id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    workspace_id: str = Field(default=DEFAULT_WORKSPACE_ID, min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=128)
    dialect: str = Field(default="postgres")
    dsn: str = Field(min_length=1, max_length=1024)
    statement_timeout_ms: int = Field(default=5000, ge=500, le=120000)
    max_rows: int = Field(default=1000, ge=1, le=10000)
    max_explain_cost: float | None = Field(default=None, gt=0)
    is_default: bool = False


class AccessPolicyUpsertRequest(BaseModel):
    id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_:-]+$")
    workspace_id: str = Field(default=DEFAULT_WORKSPACE_ID, min_length=1, max_length=64)
    subject_type: str = Field(pattern=r"^(tenant|role|user)$")
    subject_id: str = Field(min_length=1, max_length=64)
    allowed_tables: list[str] = Field(default_factory=list)
    row_filters: dict[str, str] = Field(default_factory=dict)
    blocked_columns: dict[str, list[str]] = Field(default_factory=dict)
    allow_select_star_with_blocked: bool = False
    enabled: bool = True


def _serialize_datasource(ds: DataSourceConfig, box: SecretBox) -> dict:
    try:
        masked = mask_dsn(box.decrypt(ds.encrypted_dsn))
    except Exception:  # noqa: BLE001
        masked = "***"
    return {
        "id": ds.id,
        "workspace_id": ds.workspace_id,
        "name": ds.name,
        "dialect": ds.dialect,
        "dsn_masked": masked,
        "read_only": ds.read_only,
        "statement_timeout_ms": ds.statement_timeout_ms,
        "max_rows": ds.max_rows,
        "max_explain_cost": ds.max_explain_cost,
        "is_default": ds.is_default,
        "status": ds.status,
    }


@router.get("/system/status", dependencies=[Depends(_require_admin)])
async def system_status() -> dict:
    store = get_session_store()
    session_stats = await store.stats()
    try:
        lic = get_active_license().to_public_dict()
    except LicenseError as exc:
        lic = {"valid": False, "enforced": True, "reason": str(exc), "edition": "unlicensed"}
    return {
        "session_backend": settings.session_backend,
        "session": session_stats,
        "control_plane_backend": settings.control_plane_backend,
        "strict_privacy_mode": settings.strict_privacy_mode,
        "enforce_row_level_policy": settings.enforce_row_level_policy,
        "supported_dialects": list(SUPPORTED_DIALECTS),
        "license": lic,
    }


@router.get("/license", dependencies=[Depends(_require_admin)])
async def license_status() -> dict:
    try:
        return get_active_license().to_public_dict()
    except LicenseError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


class TokenExchangeRequest(BaseModel):
    """企业内网 OIDC / SSO 声明换取短时效 JWT（受 X-Admin-Key 保护，由 SSO 网关调用）。"""

    userinfo: dict
    workspace_id: str = Field(default=DEFAULT_WORKSPACE_ID, max_length=64)
    default_tenant: str | None = None
    default_role: str = "analyst"


@auth_router.post("/token", dependencies=[Depends(_require_admin)])
async def exchange_token(payload: TokenExchangeRequest) -> dict:
    if not settings.jwt_secret:
        raise HTTPException(status_code=503, detail="服务端尚未配置 JWT_SECRET")
    mapped = map_oidc_claims(
        payload.userinfo,
        default_tenant=payload.default_tenant,
        default_role=payload.default_role,
    )
    token = issue_jwt(
        secret=settings.jwt_secret,
        sub=str(mapped["sub"]),
        tenant_id=mapped["tenant_id"],
        role=mapped["role"],
        workspace_id=payload.workspace_id,
        issuer=settings.jwt_issuer,
        ttl_seconds=settings.jwt_ttl_seconds,
    )
    return {
        "access_token": token,
        "token_type": "bearer",
        "expires_in": settings.jwt_ttl_seconds,
        "user": mapped,
    }


class WorkspaceUpsertRequest(BaseModel):
    id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    name: str = Field(min_length=1, max_length=128)
    description: str = Field(default="", max_length=500)
    strict_privacy_mode: bool = False
    default_dialect: str = Field(default="postgres")


@router.get("/workspaces", dependencies=[Depends(_require_admin)])
async def list_workspaces() -> list[dict]:
    repo = get_control_plane_repo()
    return [asdict(ws) for ws in await repo.list_workspaces()]


@router.post("/workspaces", dependencies=[Depends(_require_admin)])
async def upsert_workspace(payload: WorkspaceUpsertRequest) -> dict:
    dialect = payload.default_dialect.lower()
    if dialect not in SUPPORTED_DIALECTS:
        raise HTTPException(status_code=400, detail=f"不支持的方言：{payload.default_dialect}")
    repo = get_control_plane_repo()
    ws = Workspace(
        id=payload.id,
        name=payload.name,
        description=payload.description,
        strict_privacy_mode=payload.strict_privacy_mode,
        default_dialect=dialect,
    )
    saved = await repo.upsert_workspace(ws)
    invalidate_workspace_catalog(saved.id)
    return asdict(saved)


@workspace_router.get("")
async def public_list_workspaces() -> list[dict]:
    """面向前端工作台返回可切换的业务工作空间及统计摘要。"""
    repo = get_control_plane_repo()
    workspaces = await repo.list_workspaces()
    result: list[dict] = []
    for ws in workspaces:
        models = await repo.list_semantic_models(ws.id)
        metrics = await repo.list_metrics(ws.id)
        datasources = await repo.list_datasources(ws.id)
        result.append(
            {
                "id": ws.id,
                "name": ws.name,
                "description": ws.description,
                "default_dialect": ws.default_dialect,
                "strict_privacy_mode": ws.strict_privacy_mode,
                "table_count": len(models),
                "metric_count": len(metrics),
                "datasource_count": len(datasources),
            }
        )
    return result


@workspace_router.get("/{workspace_id}/catalog")
async def public_workspace_catalog(workspace_id: str) -> dict:
    """返回指定工作空间的业务表结构与指标口径，供前端切换业务空间时实时刷新目录。"""
    repo = get_control_plane_repo()
    ws = await repo.get_workspace(workspace_id)
    if ws is None:
        raise HTTPException(status_code=404, detail=f"工作空间不存在：{workspace_id}")
    models = await repo.list_semantic_models(workspace_id)
    metrics = await repo.list_metrics(workspace_id)
    tables_payload = [
        {
            "table": m.table_name,
            "display_name": m.display_name or m.table_name,
            "description": m.description,
            "columns": [
                {
                    "name": c.get("name", ""),
                    "type": c.get("type", ""),
                    "description": c.get("description", ""),
                    **({"values": c["values"]} if c.get("values") else {}),
                }
                for c in (m.columns or [])
            ],
        }
        for m in models
    ]
    metrics_payload = [
        {
            "name": mt.name,
            "description": mt.description,
            "aliases": list(mt.aliases),
            "sql": mt.sql_expr,
            "tables": list(mt.tables),
        }
        for mt in metrics
    ]
    return {
        "workspace": asdict(ws),
        "tables": tables_payload,
        "metrics": metrics_payload,
    }


@router.get("/datasources", dependencies=[Depends(_require_admin)])
async def list_datasources(workspace_id: str = DEFAULT_WORKSPACE_ID) -> list[dict]:
    repo = get_control_plane_repo()
    box = _secret_box()
    return [_serialize_datasource(ds, box) for ds in await repo.list_datasources(workspace_id)]


@router.post("/datasources", dependencies=[Depends(_require_admin)])
async def upsert_datasource(payload: DataSourceCreateRequest) -> dict:
    dialect = payload.dialect.lower()
    if dialect not in SUPPORTED_DIALECTS:
        raise HTTPException(status_code=400, detail=f"不支持的方言：{payload.dialect}")
    repo = get_control_plane_repo()
    try:
        lic = enforce_license_feature("multi_datasource")
        if lic.enforced:
            existing = await repo.list_datasources(payload.workspace_id)
            if not any(d.id == payload.id for d in existing) and len(existing) >= lic.max_datasources:
                raise LicenseError(
                    f"数据源数量已达当前 License 上限（{lic.max_datasources} 个），请联系升级授权"
                )
    except LicenseError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    box = _secret_box()
    ds = DataSourceConfig(
        id=payload.id,
        workspace_id=payload.workspace_id,
        name=payload.name,
        dialect=dialect,
        encrypted_dsn=box.encrypt(payload.dsn),
        read_only=True,
        statement_timeout_ms=payload.statement_timeout_ms,
        max_rows=payload.max_rows,
        max_explain_cost=payload.max_explain_cost,
        is_default=payload.is_default,
        status="active",
    )
    saved = await repo.upsert_datasource(ds)
    await get_connector_registry().invalidate(saved.id)
    return _serialize_datasource(saved, box)


@router.post("/datasources/{datasource_id}/test", dependencies=[Depends(_require_admin)])
async def test_datasource(datasource_id: str) -> dict:
    repo = get_control_plane_repo()
    ds = await repo.get_datasource(datasource_id)
    if ds is None:
        raise HTTPException(status_code=404, detail="数据源不存在")
    try:
        connector = await get_connector_registry().get(ds)
        return await connector.test_connection()
    except ConnectorError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post("/datasources/{datasource_id}/introspect", dependencies=[Depends(_require_admin)])
async def introspect_datasource(datasource_id: str, schema: str | None = None) -> dict:
    """自动内省目标数据源的表结构，并同步写入控制面语义层。"""
    repo = get_control_plane_repo()
    ds = await repo.get_datasource(datasource_id)
    if ds is None:
        raise HTTPException(status_code=404, detail="数据源不存在")
    try:
        connector = await get_connector_registry().get(ds)
        tables = await connector.introspect_schema(schema=schema)
    except ConnectorError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    imported: list[str] = []
    for tbl in tables:
        model = SemanticModel(
            id=f"{ds.workspace_id}:{ds.id}:{tbl.schema}.{tbl.name}",
            workspace_id=ds.workspace_id,
            datasource_id=ds.id,
            table_name=tbl.name.lower(),
            schema_name=tbl.schema,
            display_name=tbl.name,
            description=tbl.comment,
            columns=[
                {
                    "name": c.name,
                    "type": c.data_type,
                    "nullable": c.nullable,
                    "description": c.comment,
                }
                for c in tbl.columns
            ],
        )
        await repo.upsert_semantic_model(model)
        imported.append(f"{tbl.schema}.{tbl.name}")
    return {"datasource_id": ds.id, "imported_count": len(imported), "tables": imported}


@router.get("/policies", dependencies=[Depends(_require_admin)])
async def list_policies(workspace_id: str = DEFAULT_WORKSPACE_ID) -> list[dict]:
    repo = get_control_plane_repo()
    return [asdict(p) for p in await repo.list_access_policies(workspace_id)]


@router.post("/policies", dependencies=[Depends(_require_admin)])
async def upsert_policy(payload: AccessPolicyUpsertRequest) -> dict:
    repo = get_control_plane_repo()
    record = AccessPolicyRecord(
        id=payload.id,
        workspace_id=payload.workspace_id,
        subject_type=payload.subject_type,
        subject_id=payload.subject_id,
        allowed_tables=tuple(t.lower() for t in payload.allowed_tables),
        row_filters={k.lower(): v for k, v in payload.row_filters.items()},
        blocked_columns={
            k.lower(): tuple(c.lower() for c in cols)
            for k, cols in payload.blocked_columns.items()
        },
        allow_select_star_with_blocked=payload.allow_select_star_with_blocked,
        enabled=payload.enabled,
    )
    saved = await repo.upsert_access_policy(record)
    return asdict(saved)


class SemanticModelUpsertRequest(BaseModel):
    id: str = Field(min_length=1, max_length=128)
    workspace_id: str = Field(default=DEFAULT_WORKSPACE_ID, min_length=1, max_length=64)
    datasource_id: str | None = None
    table_name: str = Field(min_length=1, max_length=128)
    schema_name: str = Field(default="public", max_length=64)
    display_name: str = ""
    description: str = ""
    time_column: str | None = None
    is_fact_table: bool = False
    columns: list[dict] = Field(default_factory=list)
    sensitive_columns: list[str] = Field(default_factory=list)
    relationships: list[dict] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)


class MetricUpsertRequest(BaseModel):
    id: str = Field(min_length=1, max_length=128)
    workspace_id: str = Field(default=DEFAULT_WORKSPACE_ID, min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=128)
    sql_expr: str = Field(min_length=1, max_length=2000)
    aliases: list[str] = Field(default_factory=list)
    description: str = ""
    breakdown_sql: str | None = None
    tables: list[str] = Field(default_factory=list)
    allowed_dimensions: list[str] = Field(default_factory=list)
    version: int = Field(default=1, ge=1)


class AttributionSpecUpsertRequest(BaseModel):
    workspace_id: str = Field(default=DEFAULT_WORKSPACE_ID, min_length=1, max_length=64)
    enabled: bool = True
    spec: dict


@router.get("/semantic-models", dependencies=[Depends(_require_admin)])
async def list_semantic_models(workspace_id: str = DEFAULT_WORKSPACE_ID) -> list[dict]:
    repo = get_control_plane_repo()
    return [asdict(m) for m in await repo.list_semantic_models(workspace_id)]


@router.post("/semantic-models", dependencies=[Depends(_require_admin)])
async def upsert_semantic_model(payload: SemanticModelUpsertRequest) -> dict:
    repo = get_control_plane_repo()
    model = SemanticModel(
        id=payload.id,
        workspace_id=payload.workspace_id,
        datasource_id=payload.datasource_id,
        table_name=payload.table_name.lower(),
        schema_name=payload.schema_name,
        display_name=payload.display_name or payload.table_name,
        description=payload.description,
        time_column=payload.time_column,
        is_fact_table=payload.is_fact_table,
        columns=payload.columns,
        sensitive_columns=tuple(c.lower() for c in payload.sensitive_columns),
        relationships=payload.relationships,
        keywords=tuple(payload.keywords),
    )
    saved = await repo.upsert_semantic_model(model)
    invalidate_workspace_catalog(payload.workspace_id)
    return asdict(saved)


@router.get("/metrics", dependencies=[Depends(_require_admin)])
async def list_metrics(workspace_id: str = DEFAULT_WORKSPACE_ID) -> list[dict]:
    repo = get_control_plane_repo()
    return [asdict(m) for m in await repo.list_metrics(workspace_id)]


@router.post("/metrics", dependencies=[Depends(_require_admin)])
async def upsert_metric(payload: MetricUpsertRequest) -> dict:
    repo = get_control_plane_repo()
    metric = MetricDef(
        id=payload.id,
        workspace_id=payload.workspace_id,
        name=payload.name,
        sql_expr=payload.sql_expr,
        aliases=tuple(payload.aliases),
        description=payload.description,
        breakdown_sql=payload.breakdown_sql,
        tables=tuple(t.lower() for t in payload.tables),
        allowed_dimensions=tuple(payload.allowed_dimensions),
        version=payload.version,
    )
    saved = await repo.upsert_metric(metric)
    invalidate_workspace_catalog(payload.workspace_id)
    return asdict(saved)


@router.get("/attribution-specs", dependencies=[Depends(_require_admin)])
async def list_attribution_specs(workspace_id: str = DEFAULT_WORKSPACE_ID) -> list[dict]:
    repo = get_control_plane_repo()
    return [asdict(s) for s in await repo.list_attribution_specs(workspace_id)]


@router.post("/attribution-specs", dependencies=[Depends(_require_admin)])
async def upsert_attribution_spec(payload: AttributionSpecUpsertRequest) -> dict:
    try:
        parsed = AttributionSpec.from_dict(payload.spec)
    except (KeyError, ValueError, TypeError) as exc:
        raise HTTPException(status_code=400, detail=f"归因模板格式非法：{exc}") from exc
    repo = get_control_plane_repo()
    record = AttributionSpecRecord(
        id=parsed.id,
        workspace_id=payload.workspace_id,
        name=parsed.name,
        metric_name=parsed.metric_name,
        spec=parsed.to_dict(),
        enabled=payload.enabled,
    )
    saved = await repo.upsert_attribution_spec(record)
    return asdict(saved)


# ---- M3 准确率飞轮：用户反馈与 Golden SQL 校准工作台 ----


class FeedbackSubmitRequest(BaseModel):
    workspace_id: str = Field(default=DEFAULT_WORKSPACE_ID, min_length=1, max_length=64)
    question: str = Field(min_length=1, max_length=4000)
    rating: str = Field(pattern=r"^(up|down)$")
    sql_text: str | None = Field(default=None, max_length=8000)
    answer_excerpt: str = Field(default="", max_length=1000)
    comment: str = Field(default="", max_length=1000)
    session_id: str | None = Field(default=None, max_length=128)


class FeedbackApproveRequest(BaseModel):
    corrected_sql: str = Field(min_length=1, max_length=8000)
    verified_by: str = Field(default="admin", max_length=64)
    tables: list[str] = Field(default_factory=list)
    metrics: list[str] = Field(default_factory=list)
    dialect: str = Field(default="postgres", max_length=32)


class GoldenSqlUpsertRequest(BaseModel):
    id: str | None = Field(default=None, max_length=64)
    workspace_id: str = Field(default=DEFAULT_WORKSPACE_ID, min_length=1, max_length=64)
    question: str = Field(min_length=1, max_length=4000)
    sql_text: str = Field(min_length=1, max_length=8000)
    tables: list[str] = Field(default_factory=list)
    metrics: list[str] = Field(default_factory=list)
    verified_by: str = Field(default="admin", max_length=64)
    dialect: str = Field(default="postgres", max_length=32)


async def _validate_golden_sql(sql_text: str, workspace_id: str, dialect: str) -> str:
    ws_catalog = await get_workspace_catalog(workspace_id)
    whitelist = set(ws_catalog.table_names) if ws_catalog.tables else None
    result = validate_sql(
        sql_text,
        schema_path=None if whitelist is not None else settings.schema_description_path,
        table_whitelist=whitelist,
        dialect=dialect,
    )
    if not result.valid or not result.sql:
        raise HTTPException(status_code=400, detail=f"校准 SQL 未通过安全校验：{result.error}")
    return result.sql


@feedback_router.post("/api/chat/feedback")
async def submit_feedback(
    payload: FeedbackSubmitRequest,
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
) -> dict:
    """业务用户点赞/点踩反馈入口；差评自动进入管理员待校准队列。"""
    try:
        auth = resolve_auth(x_api_key, x_tenant_id)
    except PermissionError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    repo = get_control_plane_repo()
    record = FeedbackRecord(
        id=f"fb-{uuid.uuid4().hex[:12]}",
        workspace_id=payload.workspace_id,
        question=payload.question,
        rating=payload.rating,
        sql_text=payload.sql_text,
        answer_excerpt=payload.answer_excerpt,
        comment=payload.comment,
        session_id=payload.session_id,
        tenant_id=auth.tenant_id,
        user_id=auth.user_id,
        status="pending" if payload.rating == "down" else "approved",
        created_at=time.time(),
    )
    saved = await repo.record_feedback(record)
    return asdict(saved)


@router.get("/feedback", dependencies=[Depends(_require_admin)])
async def list_feedback(
    workspace_id: str = DEFAULT_WORKSPACE_ID,
    status: str | None = None,
) -> list[dict]:
    repo = get_control_plane_repo()
    return [asdict(f) for f in await repo.list_feedback(workspace_id, status=status)]


@router.post("/feedback/{feedback_id}/approve", dependencies=[Depends(_require_admin)])
async def approve_feedback(feedback_id: str, payload: FeedbackApproveRequest) -> dict:
    """分析师校准 SQL 并一键沉淀为 Golden SQL（写入前强制经 sql_guard 校验）。"""
    repo = get_control_plane_repo()
    fb = await repo.get_feedback(feedback_id)
    if fb is None:
        raise HTTPException(status_code=404, detail="反馈记录不存在")
    safe_sql = await _validate_golden_sql(payload.corrected_sql, fb.workspace_id, payload.dialect)
    golden_id = f"gs-{uuid.uuid4().hex[:12]}"
    golden = GoldenSqlEntry(
        id=golden_id,
        workspace_id=fb.workspace_id,
        question=fb.question,
        sql_text=safe_sql,
        tables=tuple(t.lower() for t in payload.tables),
        metrics=tuple(payload.metrics),
        verified_by=payload.verified_by,
        active=True,
    )
    await repo.upsert_golden_sql(golden)
    updated = FeedbackRecord(
        **{
            **asdict(fb),
            "status": "approved",
            "corrected_sql": safe_sql,
            "golden_sql_id": golden_id,
        }
    )
    await repo.update_feedback(updated)
    return {"feedback": asdict(updated), "golden_sql": asdict(golden)}


@router.get("/golden-sql", dependencies=[Depends(_require_admin)])
async def list_golden_sql(workspace_id: str = DEFAULT_WORKSPACE_ID) -> list[dict]:
    repo = get_control_plane_repo()
    return [asdict(g) for g in await repo.list_golden_sql(workspace_id)]


@router.post("/golden-sql", dependencies=[Depends(_require_admin)])
async def upsert_golden_sql(payload: GoldenSqlUpsertRequest) -> dict:
    safe_sql = await _validate_golden_sql(payload.sql_text, payload.workspace_id, payload.dialect)
    repo = get_control_plane_repo()
    entry = GoldenSqlEntry(
        id=payload.id or f"gs-{uuid.uuid4().hex[:12]}",
        workspace_id=payload.workspace_id,
        question=payload.question,
        sql_text=safe_sql,
        tables=tuple(t.lower() for t in payload.tables),
        metrics=tuple(payload.metrics),
        verified_by=payload.verified_by,
        active=True,
    )
    saved = await repo.upsert_golden_sql(entry)
    return asdict(saved)
