-- DataPilot 私有化商业版控制面元数据 Schema（M1）
-- 独立于客户业务数据（public schema），集中管理工作空间、数据源、语义层、
-- 通用归因配置、强权限策略、Golden SQL 飞轮与结构化审计日志。

CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;

CREATE SCHEMA IF NOT EXISTS meta;

-- 1. 工作空间（按业务域 / 部门隔离）
CREATE TABLE IF NOT EXISTS meta.workspaces (
    id                  TEXT PRIMARY KEY,
    name                TEXT NOT NULL,
    description         TEXT NOT NULL DEFAULT '',
    strict_privacy_mode BOOLEAN NOT NULL DEFAULT FALSE,
    default_dialect     TEXT NOT NULL DEFAULT 'postgres',
    llm_config_json     JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 2. 客户数据源配置（连接凭证密文落库，只读执行）
CREATE TABLE IF NOT EXISTS meta.datasources (
    id                  TEXT PRIMARY KEY,
    workspace_id        TEXT NOT NULL REFERENCES meta.workspaces(id) ON DELETE CASCADE,
    name                TEXT NOT NULL,
    dialect             TEXT NOT NULL CHECK (dialect IN ('postgres', 'mysql', 'duckdb', 'doris', 'starrocks', 'clickhouse')),
    encrypted_dsn       TEXT NOT NULL,
    read_only           BOOLEAN NOT NULL DEFAULT TRUE,
    statement_timeout_ms INTEGER NOT NULL DEFAULT 5000 CHECK (statement_timeout_ms BETWEEN 500 AND 120000),
    max_rows            INTEGER NOT NULL DEFAULT 1000 CHECK (max_rows BETWEEN 1 AND 10000),
    max_explain_cost    DOUBLE PRECISION,
    is_default          BOOLEAN NOT NULL DEFAULT FALSE,
    status              TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'disabled')),
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_meta_datasources_workspace
    ON meta.datasources(workspace_id);

-- 3. 语义层：物理表 / 视图描述、敏感列分级、逻辑外键
CREATE TABLE IF NOT EXISTS meta.semantic_models (
    id                  TEXT PRIMARY KEY,
    workspace_id        TEXT NOT NULL REFERENCES meta.workspaces(id) ON DELETE CASCADE,
    datasource_id       TEXT REFERENCES meta.datasources(id) ON DELETE SET NULL,
    table_name          TEXT NOT NULL,
    schema_name         TEXT NOT NULL DEFAULT 'public',
    display_name        TEXT NOT NULL DEFAULT '',
    description         TEXT NOT NULL DEFAULT '',
    time_column         TEXT,
    is_fact_table       BOOLEAN NOT NULL DEFAULT FALSE,
    columns_json        JSONB NOT NULL DEFAULT '[]'::jsonb,
    sensitive_columns   TEXT[] NOT NULL DEFAULT '{}',
    relationships_json  JSONB NOT NULL DEFAULT '[]'::jsonb,
    keywords            TEXT[] NOT NULL DEFAULT '{}',
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (workspace_id, schema_name, table_name)
);

CREATE INDEX IF NOT EXISTS idx_meta_semantic_models_workspace
    ON meta.semantic_models(workspace_id);

-- 4. 指标口径库
CREATE TABLE IF NOT EXISTS meta.metrics (
    id                  TEXT PRIMARY KEY,
    workspace_id        TEXT NOT NULL REFERENCES meta.workspaces(id) ON DELETE CASCADE,
    name                TEXT NOT NULL,
    aliases             TEXT[] NOT NULL DEFAULT '{}',
    description         TEXT NOT NULL DEFAULT '',
    sql_expr            TEXT NOT NULL,
    breakdown_sql       TEXT,
    tables              TEXT[] NOT NULL DEFAULT '{}',
    allowed_dimensions  TEXT[] NOT NULL DEFAULT '{}',
    version             INTEGER NOT NULL DEFAULT 1,
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (workspace_id, name)
);

CREATE INDEX IF NOT EXISTS idx_meta_metrics_workspace
    ON meta.metrics(workspace_id);

-- 5. 声明式通用归因模板（供 M2 通用归因引擎消费）
CREATE TABLE IF NOT EXISTS meta.attribution_specs (
    id                  TEXT PRIMARY KEY,
    workspace_id        TEXT NOT NULL REFERENCES meta.workspaces(id) ON DELETE CASCADE,
    name                TEXT NOT NULL,
    metric_name         TEXT NOT NULL,
    spec_json           JSONB NOT NULL,
    enabled             BOOLEAN NOT NULL DEFAULT TRUE,
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (workspace_id, name)
);

-- 6. 强数据访问策略（表白名单 + AST 强制行级谓词 + 敏感列阻断）
CREATE TABLE IF NOT EXISTS meta.access_policies (
    id                  TEXT PRIMARY KEY,
    workspace_id        TEXT NOT NULL REFERENCES meta.workspaces(id) ON DELETE CASCADE,
    subject_type        TEXT NOT NULL CHECK (subject_type IN ('tenant', 'role', 'user')),
    subject_id          TEXT NOT NULL,
    allowed_tables      TEXT[] NOT NULL DEFAULT '{}',
    row_filters_json    JSONB NOT NULL DEFAULT '{}'::jsonb,
    blocked_columns_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    allow_select_star_with_blocked BOOLEAN NOT NULL DEFAULT FALSE,
    enabled             BOOLEAN NOT NULL DEFAULT TRUE,
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (workspace_id, subject_type, subject_id)
);

CREATE INDEX IF NOT EXISTS idx_meta_access_policies_lookup
    ON meta.access_policies(workspace_id, subject_type, subject_id);

-- 7. Golden SQL 已验证问答库（供 M3 准确率飞轮 RAG 检索）
CREATE TABLE IF NOT EXISTS meta.golden_sql (
    id                  TEXT PRIMARY KEY,
    workspace_id        TEXT NOT NULL REFERENCES meta.workspaces(id) ON DELETE CASCADE,
    question            TEXT NOT NULL,
    sql_text            TEXT NOT NULL,
    tables              TEXT[] NOT NULL DEFAULT '{}',
    metrics             TEXT[] NOT NULL DEFAULT '{}',
    embedding_model     TEXT,
    embedding           vector(1024),
    verified_by         TEXT NOT NULL DEFAULT '',
    active              BOOLEAN NOT NULL DEFAULT TRUE,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_meta_golden_sql_workspace_active
    ON meta.golden_sql(workspace_id, active);

-- 8. 结构化合规审计日志（记录改写前/后 SQL 与隐私模式状态）
CREATE TABLE IF NOT EXISTS meta.audit_logs (
    id                  BIGSERIAL PRIMARY KEY,
    workspace_id        TEXT NOT NULL DEFAULT 'default',
    datasource_id       TEXT,
    session_id          TEXT,
    tenant_id           TEXT,
    user_id             TEXT,
    role                TEXT,
    question            TEXT NOT NULL,
    intent              TEXT,
    original_sql        TEXT,
    enforced_sql        TEXT,
    policy_applied      BOOLEAN NOT NULL DEFAULT FALSE,
    privacy_mode        BOOLEAN NOT NULL DEFAULT FALSE,
    tables              TEXT[] NOT NULL DEFAULT '{}',
    row_count           INTEGER NOT NULL DEFAULT 0,
    duration_ms         DOUBLE PRECISION NOT NULL DEFAULT 0,
    status              TEXT NOT NULL DEFAULT 'ok',
    error               TEXT,
    feedback            TEXT CHECK (feedback IN ('up', 'down') OR feedback IS NULL),
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_meta_audit_logs_workspace_time
    ON meta.audit_logs(workspace_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_meta_audit_logs_tenant_time
    ON meta.audit_logs(tenant_id, created_at DESC);
