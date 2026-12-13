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
        <span>当前管理工作空间：<strong>{workspaceName}</strong> <code>{workspaceId}</code></span>
        <small>数据源、AST 强权限与 Golden SQL 均按工作空间严格隔离</small>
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
          <input
            type="password"
            placeholder="管理密钥 X-Admin-Key（若已启用）"
            value={adminKey}
            onChange={(e) => setAdminKey(e.target.value)}
          />
          <button type="button" className="button button--quiet" onClick={loadAll} disabled={loading}>
            <Icon name="refresh" size={14} className={loading ? "spin" : ""} />
            刷新
          </button>
        </div>
      </div>

      {error && (
        <div className="error-box" role="alert">
          <Icon name="info" />
          <div>
            <strong>无法访问控制面接口</strong>
            <p>{error}</p>
          </div>
        </div>
      )}

      {tab === "status" && status && (
        <div className="admin-grid">
          <article className="admin-card">
            <span className="eyebrow">SESSION BACKEND</span>
            <h3>会话存储：{status.session_backend.toUpperCase()}</h3>
            <p>私有化多副本部署建议设置 SESSION_BACKEND=redis，确保水平扩容不丢多轮上下文。</p>
          </article>
          <article className="admin-card">
            <span className="eyebrow">PRIVACY GOVERNANCE</span>
            <h3>零数据出境：{status.strict_privacy_mode ? "已开启" : "未开启"}</h3>
            <p>开启 STRICT_PRIVACY_MODE 后，查询结果行绝不发送给外部大模型，改用本地确定性摘要。</p>
          </article>
          <article className="admin-card">
            <span className="eyebrow">ROW-LEVEL SECURITY</span>
            <h3>AST 强行级隔离：{status.enforce_row_level_policy ? "全局强制" : "按策略触发"}</h3>
            <p>控制面配置的策略始终通过 sqlglot 派生表包装强制生效，抵御 OR 1=1 与子查询绕过。</p>
          </article>
          <article className="admin-card">
            <span className="eyebrow">SUPPORTED DIALECTS</span>
            <h3>跨方言只读连接器</h3>
            <p>{status.supported_dialects.join(" · ")}</p>
          </article>
          {status.license && (
            <article className="admin-card">
              <span className="eyebrow">ENTERPRISE LICENSE</span>
              <h3>
                离线授权：{status.license.edition.toUpperCase()} ·{" "}
                {status.license.valid ? "有效" : "异常"}
              </h3>
              <p>
                客户：{status.license.customer || "本地演示"} ·{" "}
                {status.license.enforced
                  ? `剩余 ${status.license.days_remaining ?? 0} 天 · 数据源上限 ${status.license.max_datasources ?? "-"}`
                  : "当前未开启强制授权（LICENSE_ENFORCED=false）"}
              </p>
            </article>
          )}
          <article className="admin-card">
            <span className="eyebrow">EMBED & IM BOT</span>
            <h3>iframe 嵌入与企业 IM 接入</h3>
            <p>
              门户嵌入地址：<code>/?embed=1</code>；IM Webhook：
              <code>POST /api/integrations/im/feishu|dingtalk|wecom</code>
            </p>
          </article>
        </div>
      )}

      {tab === "datasources" && (
        <div className="admin-split">
          <section className="admin-panel">
            <h3>已注册只读数据源</h3>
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
                  className="button button--quiet"
                  onClick={() => handleTestDatasource(ds.id)}
                >
                  测试连通
                </button>
              </div>
            ))}
          </section>
          <form className="admin-panel admin-form" onSubmit={handleCreateDatasource}>
            <h3>新增客户只读数据源（密文存储）</h3>
            <input placeholder="数据源 ID（如 erp-mysql）" value={dsId} onChange={(e) => setDsId(e.target.value)} required />
            <input placeholder="展示名称（如 ERP MySQL 备库）" value={dsName} onChange={(e) => setDsName(e.target.value)} required />
            <select value={dsDialect} onChange={(e) => setDsDialect(e.target.value)}>
              <option value="postgres">PostgreSQL</option>
              <option value="mysql">MySQL 8 / MariaDB</option>
              <option value="doris">Apache Doris</option>
              <option value="starrocks">StarRocks</option>
              <option value="duckdb">DuckDB 文件分析</option>
            </select>
            <input
              type="password"
              placeholder="只读连接串 DSN（落库自动加密）"
              value={dsDsn}
              onChange={(e) => setDsDsn(e.target.value)}
              required
            />
            <button type="submit" className="button">
              加密注册数据源
            </button>
          </form>
        </div>
      )}

      {tab === "policies" && (
        <div className="admin-split">
          <section className="admin-panel">
            <h3>已生效 AST 强访问策略</h3>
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
            <h3>配置新行级/列级强权限策略</h3>
            <input placeholder="策略 ID（如 pol-east）" value={polId} onChange={(e) => setPolId(e.target.value)} required />
            <div className="admin-form-row">
              <select value={polSubjectType} onChange={(e) => setPolSubjectType(e.target.value)}>
                <option value="tenant">租户 (tenant)</option>
                <option value="role">角色 (role)</option>
                <option value="user">用户 (user)</option>
              </select>
              <input placeholder="主体标识（如 east_branch）" value={polSubjectId} onChange={(e) => setPolSubjectId(e.target.value)} required />
            </div>
            <input placeholder="允许访问表（逗号分隔，留空不收窄）" value={polTables} onChange={(e) => setPolTables(e.target.value)} />
            <div className="admin-form-row">
              <input placeholder="行级受控表名" value={polRowTable} onChange={(e) => setPolRowTable(e.target.value)} />
              <input placeholder="强制 SQL 谓词（如 region_id = 1）" value={polRowExpr} onChange={(e) => setPolRowExpr(e.target.value)} />
            </div>
            <div className="admin-form-row">
              <input placeholder="敏感列所在表名" value={polBlockedTable} onChange={(e) => setPolBlockedTable(e.target.value)} />
              <input placeholder="禁用敏感列（逗号分隔，如 phone,id_card）" value={polBlockedCols} onChange={(e) => setPolBlockedCols(e.target.value)} />
            </div>
            <button type="submit" className="button">
              保存并立即强制生效
            </button>
          </form>
        </div>
      )}

      {tab === "flywheel" && (
        <div className="admin-split">
          <section className="admin-panel">
            <h3>点踩待校准队列 ({pendingCount})</h3>
            {!feedbacks.length && <p className="quiet-note">暂无用户反馈记录；在「智能问数」点击 👎 口径纠偏后会出现在这里。</p>}
            {feedbacks.map((fb) => (
              <div className="admin-feedback-card" key={fb.id}>
                <div className="admin-fb-head">
                  <span className={fb.rating === "down" ? "pill pill--amber" : "pill"}>
                    {fb.rating === "down" ? "👎 待校准" : "👍 准确"} · {fb.status}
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
                      className="button"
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
            <h3>已生效 Golden SQL 知识库 ({goldens.length})</h3>
            {!goldens.length && (
              <p className="quiet-note">入库后的标准问答会自动作为 Few-shot 注入后续相似问题的 SQL 生成上下文。</p>
            )}
            {goldens.map((g) => (
              <div className="admin-list-item admin-list-item--stack" key={g.id}>
                <strong>{g.question}</strong>
                <pre className="sql-code">{g.sql_text}</pre>
                <small>审核人：{g.verified_by || "admin"} · ID: {g.id}</small>
              </div>
            ))}
          </section>
        </div>
      )}
    </div>
  );
}
