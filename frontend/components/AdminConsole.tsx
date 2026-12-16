"use client";

import { useCallback, useEffect, useState } from "react";
import {
  approveAdminFeedback,
  fetchAdminDatasources,
  fetchAdminFeedback,
  fetchAdminGoldenSql,
  fetchAdminPolicies,
  fetchAdminStatus,
  testAdminDatasource,
  upsertAdminDatasource,
  upsertAdminPolicy,
} from "@/lib/api";
import type {
  AdminAccessPolicy,
  AdminDataSource,
  AdminFeedbackItem,
  AdminGoldenSql,
  AdminSystemStatus,
} from "@/lib/types";
import Icon from "./Icon";

type AdminTab = "status" | "datasources" | "policies" | "flywheel";

export default function AdminConsole({
  workspaceId = "default",
  workspaceName = "默认工作空间",
  onToast,
}: {
  workspaceId?: string;
  workspaceName?: string;
  onToast: (msg: string) => void;
}) {
  const [adminKey, setAdminKey] = useState("");
  const [tab, setTab] = useState<AdminTab>("status");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  const [status, setStatus] = useState<AdminSystemStatus | null>(null);
  const [datasources, setDatasources] = useState<AdminDataSource[]>([]);
  const [policies, setPolicies] = useState<AdminAccessPolicy[]>([]);
  const [feedbacks, setFeedbacks] = useState<AdminFeedbackItem[]>([]);
  const [goldens, setGoldens] = useState<AdminGoldenSql[]>([]);

  // 数据源新建表单
  const [dsId, setDsId] = useState("");
  const [dsName, setDsName] = useState("");
  const [dsDialect, setDsDialect] = useState("mysql");
  const [dsDsn, setDsDsn] = useState("");

  // 强权限策略新建表单
  const [polId, setPolId] = useState("");
  const [polSubjectType, setPolSubjectType] = useState("tenant");
  const [polSubjectId, setPolSubjectId] = useState("");
  const [polTables, setPolTables] = useState("orders, regions");
  const [polRowTable, setPolRowTable] = useState("orders");
  const [polRowExpr, setPolRowExpr] = useState("region_id = 1");
  const [polBlockedTable, setPolBlockedTable] = useState("users");
  const [polBlockedCols, setPolBlockedCols] = useState("");

  // 校准工作台编辑中的 SQL
  const [draftSqls, setDraftSqls] = useState<Record<string, string>>({});

  const loadAll = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const [st, dss, pols, fbs, gs] = await Promise.all([
        fetchAdminStatus(adminKey),
        fetchAdminDatasources(adminKey, workspaceId),
        fetchAdminPolicies(adminKey, workspaceId),
        fetchAdminFeedback(adminKey, workspaceId),
        fetchAdminGoldenSql(adminKey, workspaceId),
      ]);
      setStatus(st);
      setDatasources(dss);
      setPolicies(pols);
      setFeedbacks(fbs);
      setGoldens(gs);
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载控制面数据失败");
    } finally {
      setLoading(false);
    }
  }, [adminKey, workspaceId]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  async function handleCreateDatasource(e: React.FormEvent) {
    e.preventDefault();
    if (!dsId.trim() || !dsName.trim() || !dsDsn.trim()) return;
    try {
      await upsertAdminDatasource(adminKey, {
        id: dsId.trim(),
        name: dsName.trim(),
        dialect: dsDialect,
        dsn: dsDsn.trim(),
        workspace_id: workspaceId,
      });
      setDsId("");
      setDsName("");
      setDsDsn("");
      onToast("数据源已加密保存");
      await loadAll();
    } catch (err) {
      onToast(err instanceof Error ? err.message : "保存数据源失败");
    }
  }

  async function handleTestDatasource(id: string) {
    try {
      const res = await testAdminDatasource(adminKey, id);
      onToast(`连接成功（${res.dialect} ${res.server_version} · ${res.latency_ms} ms）`);
    } catch (err) {
      onToast(err instanceof Error ? err.message : "连通性测试失败");
    }
  }

  async function handleCreatePolicy(e: React.FormEvent) {
    e.preventDefault();
    if (!polId.trim() || !polSubjectId.trim()) return;
    const allowedTables = polTables
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean);
    const rowFilters: Record<string, string> = {};
    if (polRowTable.trim() && polRowExpr.trim()) {
      rowFilters[polRowTable.trim()] = polRowExpr.trim();
    }
    const blockedColumns: Record<string, string[]> = {};
    const bCols = polBlockedCols
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean);
    if (polBlockedTable.trim() && bCols.length) {
      blockedColumns[polBlockedTable.trim()] = bCols;
    }
    try {
      await upsertAdminPolicy(adminKey, {
        id: polId.trim(),
        subject_type: polSubjectType,
        subject_id: polSubjectId.trim(),
        allowed_tables: allowedTables,
        row_filters: rowFilters,
        blocked_columns: blockedColumns,
        workspace_id: workspaceId,
      });
      setPolId("");
      setPolSubjectId("");
      onToast("AST 强权限策略已生效");
      await loadAll();
    } catch (err) {
      onToast(err instanceof Error ? err.message : "保存权限策略失败");
    }
  }

  async function handleApproveFeedback(fb: AdminFeedbackItem) {
    const sql = (draftSqls[fb.id] ?? fb.sql_text ?? "").trim();
    if (!sql) {
      onToast("请填写校准后的标准只读 SQL");
      return;
    }
    try {
      await approveAdminFeedback(adminKey, fb.id, { corrected_sql: sql, verified_by: "admin" });
      onToast("已通过安全校验并发布为 Golden SQL");
      await loadAll();
    } catch (err) {
      onToast(err instanceof Error ? err.message : "校准入库失败");
    }
  }

  const pendingCount = feedbacks.filter((f) => f.status === "pending").length;

  return (
    <div className="admin-console">
      <div className="admin-ws-banner">
        <span>
          当前治理工作空间：<strong>{workspaceName}</strong> <code>{workspaceId}</code>
        </span>
        <small>数据源连接凭证、AST 行列级策略与 Golden SQL 均按工作空间严格隔离</small>
      </div>

      <div className="admin-toolbar">
        <div className="admin-tabs" role="tablist">
          <button
            type="button"
            className={tab === "status" ? "active" : ""}
            onClick={() => setTab("status")}
          >
            系统与隐私
          </button>
          <button
            type="button"
            className={tab === "datasources" ? "active" : ""}
            onClick={() => setTab("datasources")}
          >
            多数据源 ({datasources.length})
          </button>
          <button
            type="button"
            className={tab === "policies" ? "active" : ""}
            onClick={() => setTab("policies")}
          >
            AST 强权限 ({policies.length})
          </button>
          <button
            type="button"
            className={tab === "flywheel" ? "active" : ""}
            onClick={() => setTab("flywheel")}
          >
            Golden SQL 飞轮 {pendingCount > 0 ? `(${pendingCount} 待校准)` : `(${goldens.length})`}
          </button>
        </div>

        <div className="admin-key-bar">
          <label className="admin-key-input-wrap">
            <Icon name="key" size={14} />
            <input
              type="password"
              aria-label="管理密钥 X-Admin-Key"
              placeholder="管理密钥 X-Admin-Key（若已启用）"
              value={adminKey}
              onChange={(e) => setAdminKey(e.target.value)}
            />
          </label>
          <button type="button" className="button" onClick={loadAll} disabled={loading}>
            <Icon name="refresh" size={14} className={loading ? "spin" : ""} />
            刷新
          </button>
        </div>
      </div>

      {error && (
        <div className="error-box" role="alert">
          <Icon name="info" size={18} />
          <div>
            <strong>无法访问控制面接口</strong>
            <p>{error}</p>
          </div>
        </div>
      )}

      {tab === "status" && (
        status ? (
        <div className="admin-grid">
          <article className="admin-card">
            <div className="admin-card-head">
              <span className="eyebrow">SESSION BACKEND</span>
              <span className="pill pill--blue">{status.session_backend.toUpperCase()}</span>
            </div>
            <h3>多轮会话存储引擎</h3>
            <p>私有化多副本部署建议配置 SESSION_BACKEND=redis，确保水平扩容不丢失多轮分析上下文。</p>
          </article>

          <article className="admin-card">
            <div className="admin-card-head">
              <span className="eyebrow">PRIVACY GOVERNANCE</span>
              <span className={status.strict_privacy_mode ? "pill pill--green" : "pill"}>
                {status.strict_privacy_mode ? "已启用" : "未启用"}
              </span>
            </div>
            <h3>零数据出境模式</h3>
            <p>启用 STRICT_PRIVACY_MODE 后，明细结果行不会发送至外部大模型，自动切换为本地确定性摘要。</p>
          </article>

          <article className="admin-card">
            <div className="admin-card-head">
              <span className="eyebrow">ROW-LEVEL SECURITY</span>
              <span className={status.enforce_row_level_policy ? "pill pill--green" : "pill pill--blue"}>
                {status.enforce_row_level_policy ? "全局强制" : "按策略触发"}
              </span>
            </div>
            <h3>AST 强行级与列级隔离</h3>
            <p>控制面配置的策略通过 sqlglot 派生表改写强制注入，从语法树层抵御 OR 1=1 与子查询越权。</p>
          </article>

          <article className="admin-card">
            <div className="admin-card-head">
              <span className="eyebrow">SUPPORTED DIALECTS</span>
              <span className="pill">{status.supported_dialects.length} 种方言</span>
            </div>
            <h3>跨方言只读连接器</h3>
            <p>{status.supported_dialects.join(" · ")}</p>
          </article>

          {status.license && (
            <article className="admin-card">
              <div className="admin-card-head">
                <span className="eyebrow">ENTERPRISE LICENSE</span>
                <span className={status.license.valid ? "pill pill--green" : "pill pill--red"}>
                  {status.license.valid ? "授权有效" : "授权异常"}
                </span>
              </div>
              <h3>离线授权 · {status.license.edition.toUpperCase()}</h3>
              <p>
                授权主体：{status.license.customer || "本地演示环境"} ·{" "}
                {status.license.enforced
                  ? `剩余 ${status.license.days_remaining ?? 0} 天 · 数据源上限 ${status.license.max_datasources ?? "-"}`
                  : "当前未开启强制授权校验（LICENSE_ENFORCED=false）"}
              </p>
            </article>
          )}

          <article className="admin-card">
            <div className="admin-card-head">
              <span className="eyebrow">EMBED & IM BOT</span>
              <span className="pill pill--blue">企业集成</span>
            </div>
            <h3>门户嵌入与 IM 机器人</h3>
            <p>
              iframe 嵌入地址：<code>/?embed=1</code>
              <br />
              IM Webhook：<code>POST /api/integrations/im/feishu|dingtalk|wecom</code>
            </p>
          </article>
        </div>
        ) : (
          !error && (
            <div className="quiet-note">
              {loading ? "正在加载控制面系统与隐私配置…" : "暂未读取到控制面系统状态，请点击右上角刷新重试。"}
            </div>
          )
        )
      )}

      {tab === "datasources" && (
        <div className="admin-split">
          <section className="admin-panel">
            <div className="admin-panel-head">
              <h3>已注册只读数据源</h3>
              <span className="pill">{datasources.length} 个连接</span>
            </div>
            {!datasources.length && <p className="quiet-note">当前工作空间暂无已注册的自定义只读数据源。</p>}
            {datasources.map((ds) => (
              <div className="admin-list-item" key={ds.id}>
                <div>
                  <strong>
                    {ds.name} <code>{ds.dialect}</code>
                  </strong>
                  <p>
                    ID: {ds.id} · {ds.dsn_masked} · 超时 {ds.statement_timeout_ms}ms · 上限 {ds.max_rows} 行
                  </p>
                </div>
                <button
                  type="button"
                  className="button button--sm"
                  onClick={() => handleTestDatasource(ds.id)}
                >
                  测试连通
                </button>
              </div>
            ))}
          </section>

          <form className="admin-panel admin-form" onSubmit={handleCreateDatasource}>
            <div className="admin-panel-head">
              <h3>注册只读数据源</h3>
              <span className="pill pill--green">密文落库</span>
            </div>
            <div className="admin-form-row">
              <div className="form-field">
                <label htmlFor="ds-id">数据源 ID</label>
                <input
                  id="ds-id"
                  placeholder="如 erp-mysql"
                  value={dsId}
                  onChange={(e) => setDsId(e.target.value)}
                  required
                />
              </div>
              <div className="form-field">
                <label htmlFor="ds-dialect">数据库方言</label>
                <select id="ds-dialect" value={dsDialect} onChange={(e) => setDsDialect(e.target.value)}>
                  <option value="postgres">PostgreSQL</option>
                  <option value="mysql">MySQL 8 / MariaDB</option>
                  <option value="doris">Apache Doris</option>
                  <option value="starrocks">StarRocks</option>
                  <option value="duckdb">DuckDB 文件分析</option>
                </select>
              </div>
            </div>
            <div className="form-field">
              <label htmlFor="ds-name">展示名称</label>
              <input
                id="ds-name"
                placeholder="如 ERP MySQL 只读备库"
                value={dsName}
                onChange={(e) => setDsName(e.target.value)}
                required
              />
            </div>
            <div className="form-field">
              <label htmlFor="ds-dsn">只读连接串（DSN）</label>
              <input
                id="ds-dsn"
                type="password"
                placeholder="输入只读账号 DSN，落库时自动加密存储"
                value={dsDsn}
                onChange={(e) => setDsDsn(e.target.value)}
                required
              />
            </div>
            <button type="submit" className="button button--primary">
              加密注册数据源
            </button>
          </form>
        </div>
      )}

      {tab === "policies" && (
        <div className="admin-split">
          <section className="admin-panel">
            <div className="admin-panel-head">
              <h3>已生效 AST 强访问策略</h3>
              <span className="pill">{policies.length} 条策略</span>
            </div>
            {!policies.length && <p className="quiet-note">暂无自定义策略，默认使用工作空间表白名单。</p>}
            {policies.map((p) => (
              <div className="admin-list-item" key={p.id}>
                <div>
                  <strong>
                    {p.subject_type}:{p.subject_id} <code>{p.id}</code>
                  </strong>
                  <p>表白名单：{p.allowed_tables.length ? p.allowed_tables.join(", ") : "全部业务表"}</p>
                  {!!Object.keys(p.row_filters).length && (
                    <p>行级谓词：{JSON.stringify(p.row_filters)}</p>
                  )}
                  {!!Object.keys(p.blocked_columns).length && (
                    <p>敏感列阻断：{JSON.stringify(p.blocked_columns)}</p>
                  )}
                </div>
              </div>
            ))}
          </section>

          <form className="admin-panel admin-form" onSubmit={handleCreatePolicy}>
            <div className="admin-panel-head">
              <h3>新增行级 / 列级强权限策略</h3>
              <span className="pill pill--blue">sqlglot AST</span>
            </div>
            <div className="form-field">
              <label htmlFor="pol-id">策略 ID</label>
              <input
                id="pol-id"
                placeholder="如 pol-east-region"
                value={polId}
                onChange={(e) => setPolId(e.target.value)}
                required
              />
            </div>
            <div className="admin-form-row">
              <div className="form-field">
                <label htmlFor="pol-type">授权主体类型</label>
                <select id="pol-type" value={polSubjectType} onChange={(e) => setPolSubjectType(e.target.value)}>
                  <option value="tenant">租户 (tenant)</option>
                  <option value="role">角色 (role)</option>
                  <option value="user">用户 (user)</option>
                </select>
              </div>
              <div className="form-field">
                <label htmlFor="pol-subject">主体标识</label>
                <input
                  id="pol-subject"
                  placeholder="如 east_branch"
                  value={polSubjectId}
                  onChange={(e) => setPolSubjectId(e.target.value)}
                  required
                />
              </div>
            </div>
            <div className="form-field">
              <label htmlFor="pol-tables">允许访问表白名单（逗号分隔，留空不收窄）</label>
              <input
                id="pol-tables"
                placeholder="orders, regions"
                value={polTables}
                onChange={(e) => setPolTables(e.target.value)}
              />
            </div>
            <div className="admin-form-row">
              <div className="form-field">
                <label htmlFor="pol-row-table">行级受控表名</label>
                <input
                  id="pol-row-table"
                  placeholder="orders"
                  value={polRowTable}
                  onChange={(e) => setPolRowTable(e.target.value)}
                />
              </div>
              <div className="form-field">
                <label htmlFor="pol-row-expr">强制 SQL 过滤谓词</label>
                <input
                  id="pol-row-expr"
                  placeholder="region_id = 1"
                  value={polRowExpr}
                  onChange={(e) => setPolRowExpr(e.target.value)}
                />
              </div>
            </div>
            <div className="admin-form-row">
              <div className="form-field">
                <label htmlFor="pol-blk-table">敏感列所在表名</label>
                <input
                  id="pol-blk-table"
                  placeholder="users"
                  value={polBlockedTable}
                  onChange={(e) => setPolBlockedTable(e.target.value)}
                />
              </div>
              <div className="form-field">
                <label htmlFor="pol-blk-cols">禁用敏感列（逗号分隔）</label>
                <input
                  id="pol-blk-cols"
                  placeholder="phone, id_card"
                  value={polBlockedCols}
                  onChange={(e) => setPolBlockedCols(e.target.value)}
                />
              </div>
            </div>
            <button type="submit" className="button button--primary">
              保存并立即强制生效
            </button>
          </form>
        </div>
      )}

      {tab === "flywheel" && (
        <div className="admin-split">
          <section className="admin-panel">
            <div className="admin-panel-head">
              <h3>点踩待校准队列</h3>
              <span className={pendingCount > 0 ? "pill pill--amber" : "pill"}>
                {pendingCount} 条待处理
              </span>
            </div>
            {!feedbacks.length && (
              <p className="quiet-note">暂无用户反馈记录；在「智能问数」点击「口径纠偏」后会进入此队列。</p>
            )}
            {feedbacks.map((fb) => (
              <div className="admin-feedback-card" key={fb.id}>
                <div className="admin-fb-head">
                  <span className={fb.rating === "down" ? "pill pill--amber" : "pill pill--green"}>
                    {fb.rating === "down" ? "待校准" : "准确"} · {fb.status}
                  </span>
                  <strong>{fb.question}</strong>
                </div>
                {fb.comment && <p className="admin-fb-comment">业务备注：{fb.comment}</p>}
                {fb.status === "pending" && (
                  <>
                    <textarea
                      rows={3}
                      placeholder="输入分析师修正后的标准只读 SQL"
                      value={draftSqls[fb.id] ?? fb.sql_text ?? ""}
                      onChange={(e) => setDraftSqls((prev) => ({ ...prev, [fb.id]: e.target.value }))}
                    />
                    <button
                      type="button"
                      className="button button--primary"
                      onClick={() => handleApproveFeedback(fb)}
                    >
                      安全校验并入库 Golden SQL
                    </button>
                  </>
                )}
              </div>
            ))}
          </section>

          <section className="admin-panel">
            <div className="admin-panel-head">
              <h3>已生效 Golden SQL 知识库</h3>
              <span className="pill pill--green">{goldens.length} 条标准口径</span>
            </div>
            {!goldens.length && (
              <p className="quiet-note">入库后的标准问答将自动作为 Few-shot 注入后续相似问题的 SQL 生成上下文。</p>
            )}
            {goldens.map((g) => (
              <div className="admin-list-item admin-list-item--stack" key={g.id}>
                <strong>{g.question}</strong>
                <pre className="sql-code">{g.sql_text}</pre>
                <small>
                  审核人：{g.verified_by || "admin"} · ID: {g.id}
                </small>
              </div>
            ))}
          </section>
        </div>
      )}
    </div>
  );
}
