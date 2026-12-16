"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import {
  sendChatMessage,
  checkBackendHealth,
  submitChatFeedback,
  fetchWorkspaces,
  fetchWorkspaceCatalog,
  createAdminWorkspace,
} from "@/lib/api";
import type {
  AttributionReport,
  CatalogTable,
  ChatMessage,
  MetricDefinition,
  WorkspaceSummary,
} from "@/lib/types";
import Icon, { BrandMark } from "./Icon";
import type { IconName } from "./Icon";
import ChatInput, { fileKind } from "./ChatInput";
import MessageBubble from "./MessageBubble";
import AttributionReportView from "./AttributionReport";
import WorkspaceSwitcher from "./WorkspaceSwitcher";
import AdminConsole from "./AdminConsole";

const EXAMPLE = "2026年10月华东 GMV 为什么下降？按类目和渠道拆开看";

type PromptItem = { icon: IconName; label: string; text: string; tag: string };

const PROMPTS_BY_WORKSPACE: Record<string, PromptItem[]> = {
  default: [
    { icon: "target", label: "找到变化背后的线索", text: EXAMPLE, tag: "归因分析" },
    { icon: "chart", label: "看清地区销售表现", text: "每个地区的订单总额是多少", tag: "数据查询" },
    { icon: "layers", label: "对比全国经营变化", text: "2026年10月全国 GMV 为什么变化？", tag: "维度拆解" },
  ],
  saas_demo: [
    { icon: "chart", label: "查看各行业 ARR 分布", text: "各行业的 ARR 分别是多少", tag: "订阅分析" },
    { icon: "layers", label: "评估订阅套餐结构", text: "各套餐等级的活跃订阅数和流失率是多少", tag: "留存洞察" },
    { icon: "target", label: "排查重点大区变化", text: "华东区企业版客户的 ARR 汇总", tag: "客户分层" },
  ],
  finance_demo: [
    { icon: "chart", label: "核对各事业部营收", text: "各事业部的营业收入分别是多少", tag: "财务经营" },
    { icon: "layers", label: "查看毛利率表现", text: "按成本中心统计营业收入和毛利率", tag: "盈利分析" },
    { icon: "target", label: "跟踪预算执行率", text: "各事业部的预算执行率是多少", tag: "预算管控" },
  ],
};

function promptsForWorkspace(ws: WorkspaceSummary, metrics: MetricDefinition[]): PromptItem[] {
  if (PROMPTS_BY_WORKSPACE[ws.id]) return PROMPTS_BY_WORKSPACE[ws.id];
  const m1 = metrics[0]?.name || "核心指标";
  const m2 = metrics[1]?.name || "关键明细";
  return [
    { icon: "chart", label: `查看 ${m1}`, text: `统计当前的 ${m1}`, tag: "指标查询" },
    { icon: "layers", label: `拆解 ${m2}`, text: `按主要维度拆解 ${m2}`, tag: "维度拆解" },
    { icon: "target", label: "探索业务表数据", text: "展示核心业务表最近 10 条汇总记录", tag: "快速探索" },
  ];
}

type View = "overview" | "chat" | "catalog" | "metrics" | "admin";

const navGroups: { title: string; items: { id: View; label: string; icon: IconName; tag?: string }[] }[] = [
  {
    title: "分析工作台",
    items: [
      { id: "overview", label: "分析总览", icon: "grid" },
      { id: "chat", label: "智能问数", icon: "chat", tag: "AI" },
    ],
  },
  {
    title: "语义与资产",
    items: [
      { id: "catalog", label: "数据目录", icon: "database" },
      { id: "metrics", label: "指标口径", icon: "book" },
    ],
  },
  {
    title: "平台治理",
    items: [{ id: "admin", label: "控制面管理", icon: "shield" }],
  },
];

const generateId = () => Math.random().toString(36).slice(2) + Date.now().toString(36);

export default function ChatWindow({
  tables: initialTables,
  metrics: initialMetrics,
}: {
  tables: CatalogTable[];
  metrics: MetricDefinition[];
}) {
  const defaultWorkspace: WorkspaceSummary = useMemo(
    () => ({
      id: "default",
      name: "默认电商演示工作空间",
      description: "订单、商品、用户、流量与库存全链路建模，支持指标查询与多维归因诊断。",
      default_dialect: "postgres",
      strict_privacy_mode: false,
      table_count: initialTables.length,
      metric_count: initialMetrics.length,
      datasource_count: 1,
    }),
    [initialTables.length, initialMetrics.length]
  );

  const [workspaces, setWorkspaces] = useState<WorkspaceSummary[]>([defaultWorkspace]);
  const [activeWorkspaceId, setActiveWorkspaceId] = useState<string>("default");
  const [tables, setTables] = useState<CatalogTable[]>(initialTables);
  const [metrics, setMetrics] = useState<MetricDefinition[]>(initialMetrics);
  const [catalogLoading, setCatalogLoading] = useState(false);

  const [view, setView] = useState<View>("overview");
  const [embedMode, setEmbedMode] = useState(false);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [isSending, setIsSending] = useState(false);
  const [activeFiles, setActiveFiles] = useState<File[]>([]);
  const previewUrls = useRef<string[]>([]);
  const [health, setHealth] = useState<"checking" | "online" | "offline">("checking");
  const [sample, setSample] = useState<AttributionReport | null>(null);
  const [sampleError, setSampleError] = useState("");
  const [sampleLoading, setSampleLoading] = useState(true);
  const [refreshKey, setRefreshKey] = useState(0);
  const [filter, setFilter] = useState("");
  const [toast, setToast] = useState("");
  const sessionId = useRef(generateId());
  const abortRef = useRef<AbortController | null>(null);
  const inFlight = useRef(false);
  const endRef = useRef<HTMLDivElement>(null);

  const activeWorkspace = useMemo(
    () => workspaces.find((w) => w.id === activeWorkspaceId) ?? defaultWorkspace,
    [workspaces, activeWorkspaceId, defaultWorkspace]
  );

  const activePrompts = useMemo(
    () => promptsForWorkspace(activeWorkspace, metrics),
    [activeWorkspace, metrics]
  );

  useEffect(() => {
    if (typeof window === "undefined") return;
    const params = new URLSearchParams(window.location.search);
    if (params.get("embed") === "1") {
      setEmbedMode(true);
      setView("chat");
    }
    const wsParam = params.get("workspace");
    if (wsParam) {
      setActiveWorkspaceId(wsParam);
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    fetchWorkspaces(controller.signal)
      .then((list) => {
        if (list.length) setWorkspaces(list);
      })
      .catch(() => {});
    return () => controller.abort();
  }, [refreshKey]);

  useEffect(() => {
    if (activeWorkspaceId === "default") {
      setTables(initialTables);
      setMetrics(initialMetrics);
      return;
    }
    const controller = new AbortController();
    setCatalogLoading(true);
    fetchWorkspaceCatalog(activeWorkspaceId, controller.signal)
      .then((res) => {
        setTables(res.tables);
        setMetrics(res.metrics);
      })
      .catch(() => {
        setTables([]);
        setMetrics([]);
      })
      .finally(() => setCatalogLoading(false));
    return () => controller.abort();
  }, [activeWorkspaceId, initialTables, initialMetrics]);

  useEffect(() => {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 5000);
    checkBackendHealth(controller.signal)
      .then((ok) => setHealth(ok ? "online" : "offline"))
      .catch(() => setHealth("offline"));
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [refreshKey]);

  useEffect(() => {
    if (activeWorkspaceId !== "default") {
      setSampleLoading(false);
      return;
    }
    const controller = new AbortController();
    let alive = true;
    setSampleLoading(true);
    setSampleError("");
    let received = false;
    sendChatMessage(
      { message: EXAMPLE, workspace_id: "default" },
      {
        onAttribution: (event) => {
          received = true;
          if (alive) setSample(event.report);
        },
        onError: (event) => {
          if (alive) setSampleError(event.message);
        },
      },
      controller.signal
    )
      .then(() => {
        if (alive && !received) setSampleError((prev) => prev || "样例分析暂未返回，请重试。");
      })
      .catch((error) => {
        if (alive && error.name !== "AbortError")
          setSampleError("无法读取样例分析，请检查分析服务后重试。");
      })
      .finally(() => {
        if (alive) setSampleLoading(false);
      });
    return () => {
      alive = false;
      controller.abort();
    };
  }, [refreshKey, activeWorkspaceId]);

  useEffect(() => {
    if (view === "chat") endRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [messages, view]);

  useEffect(() => {
    if (view !== "chat") window.scrollTo({ top: 0, behavior: "auto" });
  }, [view]);

  useEffect(
    () => () => {
      abortRef.current?.abort();
      previewUrls.current.forEach((url) => URL.revokeObjectURL(url));
    },
    []
  );

  useEffect(() => {
    if (!toast) return;
    const timer = setTimeout(() => setToast(""), 2800);
    return () => clearTimeout(timer);
  }, [toast]);

  function handleSelectWorkspace(nextId: string) {
    if (inFlight.current) {
      setToast("当前分析正在执行，完成后再切换工作空间");
      return;
    }
    const target = workspaces.find((w) => w.id === nextId);
    setActiveWorkspaceId(nextId);
    setMessages([]);
    setActiveFiles([]);
    previewUrls.current.forEach((url) => URL.revokeObjectURL(url));
    previewUrls.current = [];
    sessionId.current = generateId();
    setFilter("");
    setToast(`已切换至「${target?.name || nextId}」，上下文与数据目录已同步隔离`);
  }

  async function handleCreateWorkspace(payload: {
    id: string;
    name: string;
    description: string;
    default_dialect: string;
    strict_privacy_mode: boolean;
  }): Promise<boolean> {
    try {
      await createAdminWorkspace("", payload);
      const latest = await fetchWorkspaces();
      if (latest.length) setWorkspaces(latest);
      handleSelectWorkspace(payload.id);
      setToast(`已创建并切换至业务空间「${payload.name}」`);
      return true;
    } catch (err) {
      setToast(err instanceof Error ? err.message : "创建工作空间失败（请确认管理密钥配置）");
      return false;
    }
  }

  function update(id: string, patch: Partial<ChatMessage>) {
    setMessages((prev) => prev.map((m) => (m.id === id ? { ...m, ...patch } : m)));
  }

  async function handleSend(text: string, selectedFiles?: File[]) {
    if (inFlight.current) return false;
    const files = selectedFiles ?? activeFiles;
    const attachments = files.map((file) => {
      const kind = fileKind(file.name);
      const previewUrl = kind === "image" ? URL.createObjectURL(file) : undefined;
      if (previewUrl) previewUrls.current.push(previewUrl);
      return { name: file.name, size: file.size, kind, previewUrl };
    });
    inFlight.current = true;
    setView("chat");
    setIsSending(true);
    const id = generateId();
    const controller = new AbortController();
    abortRef.current = controller;
    setMessages((prev) => [
      ...prev,
      { id: generateId(), role: "user", content: text, attachments },
      { id, role: "assistant", content: "", question: text, pending: true },
    ]);
    let settled = false;
    let success = false;
    try {
      await sendChatMessage(
        {
          message: text,
          session_id: sessionId.current,
          workspace_id: activeWorkspaceId,
          include_trace: true,
          stream_progress: true,
          files,
          history: messages
            .filter((message) => !message.pending && !message.error)
            .slice(-6)
            .map((message) => ({ role: message.role, content: message.content.slice(0, 3000) })),
        },
        {
          onTrace: (event) => update(id, { trace: event.steps }),
          onStatus: (event) => update(id, { status: event.message }),
          onAttachments: (event) => update(id, { sources: event.files }),
          onAttribution: (event) => update(id, { attribution: event.report }),
          onClarification: (event) =>
            update(id, { clarification: { message: event.message, options: event.options } }),
          onRetrieval: (event) =>
            update(id, { retrieval: { tables: event.tables, metrics: event.metrics } }),
          onSql: (event) => update(id, { sql: event.sql }),
          onResult: (event) => update(id, { result: { columns: event.columns, rows: event.rows } }),
          onAnswer: (event) => {
            setHealth("online");
            settled = true;
            success = true;
            update(id, { content: event.content, pending: false });
          },
          onError: (event) => {
            settled = true;
            success = false;
            update(id, { error: event.message, pending: false });
          },
        },
        controller.signal
      );
      if (!settled) update(id, { pending: false, error: "分析连接已结束，未收到完整回答，请重试。" });
    } catch (error) {
      success = false;
      if (!controller.signal.aborted) setHealth("offline");
      update(id, {
        pending: false,
        error: controller.signal.aborted ? "已停止本次回答。" : "连接分析服务失败，请检查服务后重试。",
      });
    } finally {
      inFlight.current = false;
      setIsSending(false);
      abortRef.current = null;
    }
    if (success && files.length) setActiveFiles(files);
    return success;
  }

  function newConversation() {
    if (inFlight.current) return;
    setMessages([]);
    setActiveFiles([]);
    previewUrls.current.forEach((url) => URL.revokeObjectURL(url));
    previewUrls.current = [];
    sessionId.current = generateId();
    setView("chat");
  }

  async function exportReport() {
    const report =
      view === "chat"
        ? messages
            .filter((message) => message.role === "assistant" && !message.pending && !message.error && message.content)
            .map((message) => ({
              workspace_id: activeWorkspaceId,
              content: message.content,
              sources: message.sources,
              sql: message.sql,
              result: message.result,
              attribution: message.attribution,
            }))
        : sample;
    if (!report || (Array.isArray(report) && !report.length)) {
      setToast("分析完成后即可导出报告");
      return;
    }
    const blob = new Blob([JSON.stringify(report, null, 2)], { type: "application/json;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = `DataPilot-${activeWorkspaceId}-${view === "chat" ? "会话分析" : "归因报告"}.json`;
    anchor.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    setToast("报告已导出，包含分析结论与查询证据");
  }

  async function handleFeedback(message: ChatMessage, rating: "up" | "down", comment = "") {
    try {
      await submitChatFeedback({
        workspace_id: activeWorkspaceId,
        question: message.question || message.content.slice(0, 100),
        rating,
        sql_text: message.sql,
        answer_excerpt: message.content.slice(0, 500),
        comment,
        session_id: sessionId.current,
      });
      update(message.id, { feedback: rating });
      setToast(
        rating === "up"
          ? "已记录正向反馈"
          : `已进入「${activeWorkspace.name}」校准队列，可在控制面管理台修正并入库 Golden SQL`
      );
    } catch (error) {
      setToast(error instanceof Error ? error.message : "提交反馈失败");
    }
  }

  const titles: Record<View, [string, string]> = {
    overview: ["分析总览", `空间「${activeWorkspace.name}」的经营归因洞察与数据资产概览`],
    chat: ["智能问数", `基于「${activeWorkspace.name}」语义层与只读数据源的自然语言分析工作台`],
    catalog: ["数据目录", `浏览「${activeWorkspace.name}」已建模的业务表结构、字段类型与业务含义`],
    metrics: ["指标口径", `统一「${activeWorkspace.name}」的核心业务指标定义与标准 SQL 计算逻辑`],
    admin: ["控制面管理", `管理「${activeWorkspace.name}」的多数据源、AST 强权限策略与 Golden SQL 飞轮`],
  };
  const subtitle = titles[view];

  const normalizedFilter = filter.trim().toLowerCase();
  const visibleTables = tables.filter((t) =>
    !normalizedFilter ||
    (t.table + t.description + t.columns.map((c) => c.name + c.description).join(""))
      .toLowerCase()
      .includes(normalizedFilter)
  );
  const visibleMetrics = metrics.filter((m) =>
    !normalizedFilter ||
    (m.name + m.description + m.aliases.join(" ") + m.tables.join(" "))
      .toLowerCase()
      .includes(normalizedFilter)
  );

  return (
    <div className={embedMode ? "app-shell app-shell--embed" : "app-shell"}>
      {!embedMode && (
        <aside className="sidebar">
          <div className="sidebar-header">
            <a className="brand" href="/" aria-label="DataPilot 首页">
              <BrandMark />
              <span className="brand-text">
                <span className="brand-name">DataPilot</span>
                <span className="brand-sub">ENTERPRISE BI</span>
              </span>
            </a>
          </div>

          <div className="sidebar-body">
            <WorkspaceSwitcher
              workspaces={workspaces}
              activeWorkspace={activeWorkspace}
              onSelect={handleSelectWorkspace}
              onCreate={handleCreateWorkspace}
              onNavigate={(nextView) => {
                setView(nextView);
                setFilter("");
              }}
            />

            <button className="new-analysis" onClick={newConversation} disabled={isSending} title="新建分析对话">
              <Icon name="plus" size={16} />
              <span className="new-analysis-text">新建分析对话</span>
              <span className="new-analysis-kbd">↗</span>
            </button>

            {navGroups.map((group) => (
              <div className="nav-group" key={group.title}>
                <div className="nav-caption">{group.title}</div>
                <nav className="main-nav" aria-label={group.title}>
                  {group.items.map((item) => (
                    <button
                      key={item.id}
                      aria-label={item.label}
                      title={item.label}
                      aria-current={view === item.id ? "page" : undefined}
                      className={view === item.id ? "nav-item active" : "nav-item"}
                      onClick={() => {
                        setView(item.id);
                        setFilter("");
                      }}
                    >
                      <Icon name={item.icon} size={17} />
                      <span>{item.label}</span>
                      {item.tag && <span className="nav-tag">{item.tag}</span>}
                    </button>
                  ))}
                </nav>
              </div>
            ))}

            <div className="sidebar-context">
              <div className="nav-caption">
                当前会话 <span>{activeWorkspace.id}</span>
              </div>
              {messages
                .filter((m) => m.role === "user")
                .slice(-4)
                .reverse()
                .map((m) => (
                  <button
                    key={m.id}
                    onClick={() => setView("chat")}
                    className="recent-item"
                    title={m.content}
                  >
                    <Icon name="chat" size={13} />
                    <span>{m.content}</span>
                  </button>
                ))}
              {!messages.length && <p className="no-history">暂无提问记录，发起新对话开始分析</p>}
            </div>
          </div>

          <div className="sidebar-bottom">
            <div className="connection-card">
              <span
                className={
                  health === "online"
                    ? "status-dot"
                    : health === "offline"
                      ? "status-dot status-dot--danger"
                      : "status-dot status-dot--muted"
                }
              />
              <div>
                分析引擎
                <small>
                  {health === "online" ? "运行正常 · 已连接" : health === "checking" ? "正在检测状态…" : "服务连接中断"}
                </small>
              </div>
              <Icon name="database" size={16} />
            </div>
            <div className="profile">
              <span className="profile-avatar">DP</span>
              <div>
                数据分析师
                <small>DataPilot Enterprise</small>
              </div>
              <span className="profile-version">v1.0</span>
            </div>
          </div>
        </aside>
      )}

      <div className="workspace">
        {!embedMode && (
          <header className="topbar">
            <div className="breadcrumbs">
              <span>{activeWorkspace.name}</span>
              <Icon name="chevron" size={13} />
              <strong>{subtitle[0]}</strong>
            </div>
            <div className="topbar-right">
              <span className="environment">
                <span
                  className={
                    health === "online"
                      ? "status-dot"
                      : health === "offline"
                        ? "status-dot status-dot--danger"
                        : "status-dot status-dot--muted"
                  }
                />
                {activeWorkspace.default_dialect.toUpperCase()}
                {activeWorkspace.strict_privacy_mode ? " · 零数据出境" : " · 私有化企业版"}
              </span>
              <span className="top-avatar" title={activeWorkspace.name} aria-label={activeWorkspace.name}>
                {(activeWorkspace.name || activeWorkspace.id)[0]?.toUpperCase()}
              </span>
            </div>
          </header>
        )}

        <main className={"main-content main-content--" + view}>
          <div className="page-heading">
            <div>
              <div className="eyebrow">WORKSPACE / {activeWorkspace.id.toUpperCase()}</div>
              <h1>{subtitle[0]}</h1>
              <p>{subtitle[1]}</p>
            </div>
            <div className="page-actions">
              {view === "overview" && activeWorkspaceId === "default" && (
                <button
                  className="button"
                  onClick={() => setRefreshKey((v) => v + 1)}
                  disabled={sampleLoading}
                >
                  <Icon name="refresh" size={15} className={sampleLoading ? "spin" : ""} />
                  刷新分析
                </button>
              )}
              {(view === "overview" || view === "chat") && (
                <button
                  className="button"
                  onClick={exportReport}
                  disabled={
                    view === "chat"
                      ? !messages.some((m) => m.role === "assistant" && !m.pending && !m.error && m.content)
                      : !sample || activeWorkspaceId !== "default"
                  }
                >
                  <Icon name="download" size={15} />
                  导出报告
                </button>
              )}
              {view === "chat" && messages.length > 0 && (
                <button className="button button--primary" onClick={newConversation} disabled={isSending}>
                  <Icon name="plus" size={15} />
                  新建对话
                </button>
              )}
            </div>
          </div>

          {view === "overview" && (
            <>
              <section className="hero-panel">
                <div className="hero-copy">
                  <span className="hero-kicker">
                    <span className="hero-kicker-dot" />
                    {activeWorkspace.name} · 智能归因与自助取数
                  </span>
                  <h2>从经营指标异动，直达可验证的数据证据链</h2>
                  <p>
                    {activeWorkspace.description ||
                      "基于企业级统一语义层与只读 SQL 沙箱，支持自然语言查数、多维贡献拆解与权限行级隔离。"}
                  </p>
                  <div className="hero-cta-row">
                    <button onClick={() => setView("chat")} className="button button--primary">
                      <Icon name="chat" size={15} />
                      开始智能问数
                    </button>
                    <button onClick={() => setView("catalog")} className="button">
                      <Icon name="database" size={15} />
                      浏览数据目录
                    </button>
                    <button onClick={() => setView("admin")} className="button button--quiet">
                      <Icon name="shield" size={15} />
                      数据源与权限配置
                    </button>
                  </div>
                </div>

                <div className="hero-metrics-grid" aria-label="当前工作空间核心资产指标">
                  <div className="hero-stat-tile">
                    <div className="hero-stat-top">
                      <span>已建模业务表</span>
                      <Icon name="database" size={15} />
                    </div>
                    <strong className="hero-stat-value">{tables.length}</strong>
                    <span className="hero-stat-sub">只读语义层托管</span>
                  </div>
                  <div className="hero-stat-tile">
                    <div className="hero-stat-top">
                      <span>统一业务指标</span>
                      <Icon name="book" size={15} />
                    </div>
                    <strong className="hero-stat-value">{metrics.length}</strong>
                    <span className="hero-stat-sub">标准化口径定义</span>
                  </div>
                  <div className="hero-stat-tile">
                    <div className="hero-stat-top">
                      <span>只读数据源</span>
                      <Icon name="layers" size={15} />
                    </div>
                    <strong className="hero-stat-value">{activeWorkspace.datasource_count}</strong>
                    <span className="hero-stat-sub">方言：{activeWorkspace.default_dialect.toUpperCase()}</span>
                  </div>
                  <div className="hero-stat-tile">
                    <div className="hero-stat-top">
                      <span>安全治理</span>
                      <Icon name="shield" size={15} />
                    </div>
                    <strong className="hero-stat-value hero-stat-value--sm">AST 强隔离</strong>
                    <span className="hero-stat-sub">
                      {activeWorkspace.strict_privacy_mode ? "零数据出境已启用" : "行级策略校验就绪"}
                    </span>
                  </div>
                </div>
              </section>

              {activeWorkspaceId === "default" ? (
                <>
                  <div className="overview-section-title">
                    <div>
                      <span className="eyebrow">FEATURED ATTRIBUTION</span>
                      <h2>重点指标归因报告</h2>
                      <p>基于样例库实时计算的多维贡献拆解、受控二跳下钻与关联业务线索。</p>
                    </div>
                    <span className="sample-label">
                      <Icon name="database" size={14} />
                      实时查询只读样例库
                    </span>
                  </div>
                  <section className="featured-report">
                    <div className="report-heading">
                      <div className="report-heading-title">
                        <span className="report-icon">
                          <Icon name="target" size={20} />
                        </span>
                        <div>
                          <h3>华东地区 GMV 环比下降归因分析</h3>
                          <p>
                            <Icon name="calendar" size={13} />
                            2026 年 10 月 <span>对比 2026 年 9 月</span>
                            <b>分析范围：华东地区</b>
                          </p>
                        </div>
                      </div>
                      <span
                        className={
                          sampleError
                            ? "pill pill--red"
                            : sampleLoading
                              ? "pill"
                              : "pill pill--green"
                        }
                      >
                        <span
                          className={
                            sampleError
                              ? "status-dot status-dot--danger"
                              : sampleLoading
                                ? "status-dot status-dot--muted"
                                : "status-dot"
                          }
                        />
                        {sampleLoading ? "正在分析" : sampleError ? "需要重试" : "已完成校验"}
                      </span>
                    </div>
                    {sampleLoading ? (
                      <div className="report-skeleton" role="status">
                        <div className="skeleton-metrics">
                          <i />
                          <i />
                          <i />
                        </div>
                        <div className="skeleton-chart" />
                        <p>正在连接只读数据源，核对指标金额并整理归因证据…</p>
                      </div>
                    ) : sampleError ? (
                      <div className="sample-error">
                        <Icon name="info" size={24} />
                        <h3>暂时无法读取分析结果</h3>
                        <p>{sampleError}</p>
                        <button className="button button--primary" onClick={() => setRefreshKey((v) => v + 1)}>
                          重新连接
                        </button>
                      </div>
                    ) : (
                      sample && <AttributionReportView report={sample} />
                    )}
                  </section>
                </>
              ) : (
                <section className="ws-overview-card">
                  <div className="section-heading">
                    <div>
                      <h3>{activeWorkspace.name} · 业务域隔离状态</h3>
                      <p>
                        当前工作空间已独立配置语义层、只读数据源、AST 行级权限策略与 Golden SQL 知识库，可在「控制面管理」接入生产{" "}
                        {activeWorkspace.default_dialect.toUpperCase()} 数据库。
                      </p>
                    </div>
                    <span className={activeWorkspace.strict_privacy_mode ? "pill pill--amber" : "pill pill--blue"}>
                      {activeWorkspace.strict_privacy_mode ? "零数据出境已启用" : "标准分析模式"}
                    </span>
                  </div>
                  <div className="ws-overview-stats">
                    <div>
                      <strong>{tables.length}</strong>
                      <span>已建模业务表</span>
                    </div>
                    <div>
                      <strong>{metrics.length}</strong>
                      <span>统一业务指标</span>
                    </div>
                    <div>
                      <strong>{activeWorkspace.default_dialect.toUpperCase()}</strong>
                      <span>默认 SQL 方言</span>
                    </div>
                    <div>
                      <strong>{activeWorkspace.datasource_count}</strong>
                      <span>已挂载只读数据源</span>
                    </div>
                  </div>
                </section>
              )}

              <section className="prompt-section">
                <div className="section-heading">
                  <div>
                    <h3>推荐分析场景</h3>
                    <p>点击以下任意问题，立即进入「{activeWorkspace.name}」智能问数工作台执行分析</p>
                  </div>
                </div>
                <div className="prompt-grid">
                  {activePrompts.map((p) => (
                    <button
                      className="prompt-card"
                      key={p.label}
                      onClick={() => handleSend(p.text)}
                      disabled={isSending}
                    >
                      <div className="prompt-card-top">
                        <span className="prompt-icon">
                          <Icon name={p.icon} size={17} />
                        </span>
                        <span className="prompt-tag">{p.tag}</span>
                      </div>
                      <h4>{p.label}</h4>
                      <p>{p.text}</p>
                      <Icon name="upRight" size={16} className="prompt-arrow" />
                    </button>
                  ))}
                </div>
              </section>
            </>
          )}

          {view === "chat" && (
            <div className="chat-layout">
              <div className="conversation" aria-live="polite" aria-relevant="additions text">
                {!messages.length ? (
                  <div className="chat-welcome">
                    <div className="welcome-mark">
                      <BrandMark />
                    </div>
                    <span className="eyebrow">WORKSPACE · {activeWorkspace.name}</span>
                    <h2>
                      用业务语言提问，<span>直达数据结论</span>
                    </h2>
                    <p>
                      当前已接入 {tables.length} 张业务表与 {metrics.length} 个标准指标口径；支持自由查数、归因定位，也可直接上传表格、文档或粘贴截图。
                    </p>
                    <div className="welcome-capabilities">
                      <span className="pill">只读 SQL 沙箱校验</span>
                      <span className="pill">自动图表可视化</span>
                      <span className="pill">多维归因下钻</span>
                      <span className="pill">附件与截图解析</span>
                    </div>
                    <div className="welcome-prompts">
                      {activePrompts.map((p) => (
                        <button key={p.label} onClick={() => handleSend(p.text)}>
                          <Icon name={p.icon} size={17} />
                          <span>{p.text}</span>
                          <Icon name="arrow" size={15} />
                        </button>
                      ))}
                    </div>
                    <div className="welcome-hint">
                      <Icon name="info" size={14} />
                      点击左上角工作空间切换器，可在不同业务域之间一键切换并隔离会话上下文。
                    </div>
                  </div>
                ) : (
                  messages.map((m) => (
                    <MessageBubble
                      key={m.id}
                      message={m}
                      onClarify={(opt) => void handleSend(opt)}
                      onFeedback={handleFeedback}
                    />
                  ))
                )}
                <div ref={endRef} />
              </div>
              <div className="composer-container">
                <ChatInput
                  key={`${activeWorkspaceId}-${sessionId.current}`}
                  disabled={isSending}
                  onSend={handleSend}
                  contextFiles={activeFiles}
                  workspaceName={activeWorkspace.name}
                  onClearContext={() => setActiveFiles([])}
                  onStop={() => abortRef.current?.abort()}
                />
                <p className="composer-note">
                  <Icon name="shield" size={13} />
                  当前空间：{activeWorkspace.name} · 只读执行与 AST 策略保护 · 业务决策请结合原始查询证据
                </p>
              </div>
            </div>
          )}

          {view === "catalog" && (
            <>
              <div className="catalog-banner">
                <span className="catalog-symbol">
                  <Icon name="database" size={24} />
                </span>
                <div>
                  <h2>{activeWorkspace.name} · 业务数据目录</h2>
                  <p>{activeWorkspace.description || "该业务空间下已建模的只读业务表与字段说明。"}</p>
                </div>
                <div className="catalog-total">
                  <strong>{tables.length}</strong>
                  <span>张业务表</span>
                </div>
              </div>
              <div className="catalog-tools">
                <div className="section-heading">
                  <h3>
                    数据表结构 <span className="count-label">{visibleTables.length}</span>
                  </h3>
                </div>
                <label className="catalog-search">
                  <Icon name="search" size={15} />
                  <input
                    placeholder="按表名、字段名或业务描述筛选…"
                    aria-label="搜索数据目录"
                    value={filter}
                    onChange={(e) => setFilter(e.target.value)}
                  />
                </label>
              </div>
              {catalogLoading ? (
                <div className="quiet-note">正在加载「{activeWorkspace.name}」数据目录…</div>
              ) : (
                <div className="catalog-grid">
                  {visibleTables.map((t) => (
                    <details className="table-card" key={t.table}>
                      <summary>
                        <span className="table-symbol">
                          <Icon name="table" size={16} />
                        </span>
                        <div>
                          <h3>{t.table}</h3>
                          <p>{t.columns.length} 个字段 · 点击展开字段定义</p>
                        </div>
                        <Icon name="down" size={15} />
                      </summary>
                      <p className="table-card-desc">{t.description}</p>
                      <div className="table-fields-wrap">
                        <table className="table-fields-table">
                          <thead>
                            <tr>
                              <th>字段名</th>
                              <th>类型</th>
                              <th>业务说明</th>
                            </tr>
                          </thead>
                          <tbody>
                            {t.columns.map((c) => (
                              <tr key={c.name}>
                                <td>
                                  <code>{c.name}</code>
                                </td>
                                <td>
                                  <span className="type-badge">{c.type}</span>
                                </td>
                                <td>
                                  {c.description}
                                  {c.values && (
                                    <span className="field-values">枚举：{c.values.join(" / ")}</span>
                                  )}
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    </details>
                  ))}
                </div>
              )}
              {!catalogLoading && !visibleTables.length && (
                <div className="quiet-note">
                  当前工作空间暂无匹配的数据表；可在「控制面管理 → 多数据源」接入业务库后自动内省导入。
                </div>
              )}
            </>
          )}

          {view === "metrics" && (
            <>
              <div className="catalog-banner">
                <span className="catalog-symbol">
                  <Icon name="book" size={24} />
                </span>
                <div>
                  <h2>{activeWorkspace.name} · 统一指标口径库</h2>
                  <p>每个指标均绑定标准业务定义、同义词与 SQL 计算口径，消除跨部门统计分歧。</p>
                </div>
                <div className="catalog-total">
                  <strong>{metrics.length}</strong>
                  <span>个业务指标</span>
                </div>
              </div>

              <div className="catalog-tools">
                <div className="section-heading">
                  <h3>
                    标准指标列表 <span className="count-label">{visibleMetrics.length}</span>
                  </h3>
                </div>
                <label className="catalog-search">
                  <Icon name="search" size={15} />
                  <input
                    placeholder="按指标名称、别名或关联表筛选…"
                    aria-label="搜索指标口径"
                    value={filter}
                    onChange={(e) => setFilter(e.target.value)}
                  />
                </label>
              </div>

              {!visibleMetrics.length ? (
                <div className="quiet-note">
                  {metrics.length
                    ? "未找到匹配的业务指标，请尝试其他关键词。"
                    : "当前业务空间暂未配置指标口径，可通过控制面 API 或管理台添加。"}
                </div>
              ) : (
                <div className="metrics-grid">
                  {visibleMetrics.map((metric, index) => (
                    <article className="definition-card" key={metric.name}>
                      <div className="definition-top">
                        <span>M-{String(index + 1).padStart(2, "0")}</span>
                        <Icon name="layers" size={17} />
                      </div>
                      <h2>{metric.name}</h2>
                      <p>{metric.description}</p>
                      <div className="alias-tags">
                        {metric.aliases.slice(0, 5).map((a) => (
                          <span key={a}>{a}</span>
                        ))}
                      </div>
                      <details>
                        <summary>
                          <Icon name="code" size={14} />
                          查看 SQL 计算口径
                          <Icon name="down" size={14} />
                        </summary>
                        <div className="sql-code-wrap">
                          <pre className="sql-code">{metric.sql}</pre>
                        </div>
                      </details>
                      <div className="definition-source">
                        <Icon name="database" size={13} />
                        {metric.tables.join(" · ")}
                      </div>
                    </article>
                  ))}
                </div>
              )}
            </>
          )}

          {view === "admin" && (
            <AdminConsole
              workspaceId={activeWorkspaceId}
              workspaceName={activeWorkspace.name}
              onToast={setToast}
            />
          )}

          {view !== "chat" && (
            <footer className="workspace-footer">
              <span>
                <BrandMark small />
                DataPilot <span>· 企业级智能分析与归因平台</span>
              </span>
              <span>当前空间：{activeWorkspace.name} · DataPilot Enterprise</span>
            </footer>
          )}
        </main>
      </div>

      {toast && (
        <div className="toast" role="status">
          <Icon name="check" size={16} />
          {toast}
        </div>
      )}
    </div>
  );
}
