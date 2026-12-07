"use client";

import { useEffect, useRef, useState } from "react";
import Icon from "./Icon";

export default function WorkspaceSwitcher({ tableCount, metricCount, onNavigate }: {
  tableCount: number;
  metricCount: number;
  onNavigate: (view: "catalog" | "metrics") => void;
}) {
  const [open, setOpen] = useState(false);
  const containerRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!open) return;
    function dismiss(event: PointerEvent) {
      if (event.target instanceof Node && !containerRef.current?.contains(event.target)) setOpen(false);
    }
    function escape(event: KeyboardEvent) {
      if (event.key === "Escape") {
        setOpen(false);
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

  function navigate(view: "catalog" | "metrics") {
    setOpen(false);
    onNavigate(view);
    triggerRef.current?.focus();
  }

  return <div className="workspace-switcher" ref={containerRef} onBlur={event => {
    if (!event.currentTarget.contains(event.relatedTarget)) setOpen(false);
  }}>
    <button type="button" className="workspace-label" ref={triggerRef}
      aria-label="电商分析空间" aria-expanded={open} aria-controls="workspace-popover"
      title="查看工作空间" onClick={() => setOpen(value => !value)}>
      <span className="workspace-avatar" aria-hidden="true">D</span>
      <span className="workspace-trigger-copy">电商分析空间<small>DEMO WORKSPACE</small></span>
      <Icon name="down" size={14} className="workspace-chevron"/>
    </button>
    {open && <section className="workspace-popover" id="workspace-popover" aria-label="工作空间详情">
      <div className="workspace-popover-heading"><span>当前工作空间</span><Icon name="check" size={15}/></div>
      <strong className="workspace-popover-name">电商分析空间</strong>
      <p>本地电商样例数据，用于问数与归因分析。</p>
      <div className="workspace-popover-stats"><span><b>{tableCount}</b> 张业务表</span><span><b>{metricCount}</b> 个指标</span></div>
      <div className="workspace-popover-actions">
        <button type="button" onClick={() => navigate("catalog")}><Icon name="database" size={16}/>浏览数据目录<Icon name="chevron" size={13}/></button>
        <button type="button" onClick={() => navigate("metrics")}><Icon name="book" size={16}/>查看指标口径<Icon name="chevron" size={13}/></button>
      </div>
      <p className="workspace-popover-note">当前仅接入此样例空间</p>
    </section>}
  </div>;
}
