"use client";

import { useEffect, useRef, useState } from "react";
import type { WorkspaceSummary } from "@/lib/types";
import Icon from "./Icon";

interface WorkspaceSwitcherProps {
  workspaces: WorkspaceSummary[];
  activeWorkspace: WorkspaceSummary;
  onSelect: (workspaceId: string) => void;
  onCreate: (payload: {
    id: string;
    name: string;
    description: string;
    default_dialect: string;
    strict_privacy_mode: boolean;
  }) => Promise<boolean>;
  onNavigate: (view: "catalog" | "metrics" | "admin") => void;
}

function avatarChar(ws: WorkspaceSummary): string {
  const cleaned = (ws.name || ws.id).trim();
  return cleaned ? cleaned[0].toUpperCase() : "D";
}

export default function WorkspaceSwitcher({
  workspaces,
  activeWorkspace,
  onSelect,
  onCreate,
  onNavigate,
}: WorkspaceSwitcherProps) {
  const [open, setOpen] = useState(false);
  const [creating, setCreating] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [newId, setNewId] = useState("");
  const [newName, setNewName] = useState("");
  const [newDesc, setNewDesc] = useState("");
  const [newDialect, setNewDialect] = useState("postgres");
  const [newPrivacy, setNewPrivacy] = useState(false);

  const containerRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!open) return;
    function dismiss(event: PointerEvent) {
      if (event.target instanceof Node && !containerRef.current?.contains(event.target)) {
        setOpen(false);
        setCreating(false);
      }
    }
    function escape(event: KeyboardEvent) {
      if (event.key === "Escape") {
        setOpen(false);
        setCreating(false);
        triggerRef.current?.focus();
      }
    }
    document.addEventListener("pointerdown", dismiss);
    document.addEventListener("keydown", escape);
    return () => {
      document.removeEventListener("pointerdown", dismiss);
      document.removeEventListener("keydown", escape);
    };
  }, [open]);

  function handlePick(wsId: string) {
    setOpen(false);
    setCreating(false);
    if (wsId !== activeWorkspace.id) {
      onSelect(wsId);
    }
  }

  function navigate(view: "catalog" | "metrics" | "admin") {
    setOpen(false);
    setCreating(false);
    onNavigate(view);
    triggerRef.current?.focus();
  }

  async function handleSubmitCreate(e: React.FormEvent) {
    e.preventDefault();
    if (!newId.trim() || !newName.trim() || submitting) return;
    setSubmitting(true);
    try {
      const ok = await onCreate({
        id: newId.trim(),
        name: newName.trim(),
        description: newDesc.trim(),
        default_dialect: newDialect,
        strict_privacy_mode: newPrivacy,
      });
      if (ok) {
        setNewId("");
        setNewName("");
        setNewDesc("");
        setNewPrivacy(false);
        setCreating(false);
        setOpen(false);
      }
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="workspace-switcher" ref={containerRef}>
      <button
        type="button"
        className="workspace-label"
        ref={triggerRef}
        aria-label={`切换业务工作空间：当前 ${activeWorkspace.name}`}
        aria-expanded={open}
        aria-controls="workspace-popover"
        title={`${activeWorkspace.name} · 点击切换或新建业务空间`}
        onClick={() => setOpen((value) => !value)}
      >
        <span className="workspace-avatar" aria-hidden="true">
          {avatarChar(activeWorkspace)}
        </span>
        <span className="workspace-trigger-copy">
          <span className="workspace-trigger-name">{activeWorkspace.name}</span>
          <small>
            {activeWorkspace.default_dialect.toUpperCase()} · {activeWorkspace.table_count} 表 /{" "}
            {activeWorkspace.metric_count} 指标
          </small>
        </span>
        <Icon name="down" size={14} className="workspace-chevron" />
      </button>

      {open && (
        <section
          className="workspace-popover"
          id="workspace-popover"
          aria-label="切换业务工作空间"
        >
          <div className="workspace-popover-heading">
            <span>业务工作空间（{workspaces.length}）</span>
            <button
              type="button"
              className="ws-add-toggle"
              onClick={() => setCreating((v) => !v)}
            >
              {creating ? "返回列表" : "+ 新建空间"}
            </button>
          </div>

          {creating ? (
            <form className="ws-create-form" onSubmit={handleSubmitCreate}>
              <input
                placeholder="空间标识 ID（英文，如 supply_chain）"
                pattern="^[A-Za-z0-9_-]+$"
                value={newId}
                onChange={(e) => setNewId(e.target.value)}
                required
              />
              <input
                placeholder="业务空间名称（如 供应链分析空间）"
                value={newName}
                onChange={(e) => setNewName(e.target.value)}
                required
              />
              <input
                placeholder="业务简介（可选）"
                value={newDesc}
                onChange={(e) => setNewDesc(e.target.value)}
              />
              <select value={newDialect} onChange={(e) => setNewDialect(e.target.value)}>
                <option value="postgres">PostgreSQL</option>
                <option value="mysql">MySQL / MariaDB</option>
                <option value="doris">Apache Doris</option>
                <option value="starrocks">StarRocks</option>
                <option value="duckdb">DuckDB</option>
              </select>
              <label className="ws-privacy-check">
                <input
                  type="checkbox"
                  checked={newPrivacy}
                  onChange={(e) => setNewPrivacy(e.target.checked)}
                />
                <span>开启零数据出境（严格隐私模式）</span>
              </label>
              <button type="submit" className="button button--primary" disabled={submitting}>
                {submitting ? "创建中…" : "创建并切换"}
              </button>
            </form>
          ) : (
            <>
              <div className="ws-list" role="listbox" aria-label="可用工作空间">
                {workspaces.map((ws) => {
                  const selected = ws.id === activeWorkspace.id;
                  return (
                    <button
                      type="button"
                      role="option"
                      aria-selected={selected}
                      key={ws.id}
                      className={selected ? "ws-option active" : "ws-option"}
                      onClick={() => handlePick(ws.id)}
                    >
                      <span className="ws-option-avatar">{avatarChar(ws)}</span>
                      <div className="ws-option-body">
                        <div className="ws-option-title">
                          <strong>{ws.name}</strong>
                          <span className="ws-badge">{ws.default_dialect}</span>
                          {ws.strict_privacy_mode && (
                            <span className="ws-badge ws-badge--privacy">零出境</span>
                          )}
                        </div>
                        <p>{ws.description || "自定义业务分析空间"}</p>
                        <small>
                          {ws.table_count} 张表 · {ws.metric_count} 个指标 · {ws.datasource_count} 数据源
                        </small>
                      </div>
                      {selected && <Icon name="check" size={15} className="ws-check" />}
                    </button>
                  );
                })}
              </div>

              <div className="workspace-popover-actions">
                <button type="button" onClick={() => navigate("catalog")}>
                  <Icon name="database" size={15} />
                  当前空间数据目录
                  <Icon name="chevron" size={13} />
                </button>
                <button type="button" onClick={() => navigate("metrics")}>
                  <Icon name="book" size={15} />
                  当前空间指标口径
                  <Icon name="chevron" size={13} />
                </button>
                <button type="button" onClick={() => navigate("admin")}>
                  <Icon name="shield" size={15} />
                  配置数据源与权限
                  <Icon name="chevron" size={13} />
                </button>
              </div>
            </>
          )}
        </section>
      )}
    </div>
  );
}
