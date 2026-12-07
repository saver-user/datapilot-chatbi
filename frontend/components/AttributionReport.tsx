"use client";

import { useState } from "react";
import type { AttributionReport as Report, Contribution } from "@/lib/types";
import Icon from "./Icon";
import SqlResultTable from "./SqlResultTable";

export const money = (value: number) => new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 2, minimumFractionDigits: 2 }).format(value);
const stageLabels: Record<string, string> = { overview: "GMV 变化验证", category: "类目贡献", channel: "渠道贡献", inventory: "库存证据", traffic: "流量证据", coverage: "日期覆盖检查" };

export function ContributionChart({ rows, title, subtitle }: { rows: Contribution[]; title: string; subtitle: string }) {
  const max = Math.max(...rows.map((r) => Math.abs(r.delta)), 1);
  return <section className="contribution-chart"><div className="section-heading"><div><h3>{title}</h3><p>{subtitle}</p></div><span className="unit-label">变化额 / 元</span></div>
    <div className="bar-chart">{rows.map((row, index) => <div className="bar-row" key={row.name}><div className="bar-label"><span className="rank">{String(index + 1).padStart(2, "0")}</span><strong>{row.name}</strong><span className={row.delta < 0 ? "bar-value" : "bar-value positive"}>{row.delta > 0 ? "+" : "−"}{money(Math.abs(row.delta))}</span></div><div className="bar-track"><span className={row.delta < 0 ? "bar-fill" : "bar-fill bar-fill--positive"} style={{ width: Math.max(Math.abs(row.delta) / max * 100, 1) + "%" }} /></div><div className="bar-caption">{row.contribution_pct === null ? "净变化为零，不计算贡献" : "净变化贡献 " + row.contribution_pct.toFixed(2) + "%"}<span>{row.change_pct === null ? "新增分组" : "环比 " + (row.change_pct > 0 ? "+" : "") + row.change_pct.toFixed(1) + "%"}</span></div></div>)}</div>
  </section>;
}

export function SummaryMetrics({ report }: { report: Report }) {
  return <div className="metric-grid">
    <article className="metric-card"><div className="metric-label">当期 GMV <Icon name="chart" size={17}/></div><div className="metric-value"><small>¥</small>{money(report.current)}</div><div className="metric-foot">{report.period.current_start.slice(0,7)} · {report.region}</div></article>
    <article className="metric-card"><div className="metric-label">环比变化 <Icon name="trend" size={17}/></div><div className={report.delta < 0 ? "metric-value negative" : "metric-value positive"}>{report.change_pct === null ? "—" : (report.change_pct > 0 ? "+" : "") + report.change_pct.toFixed(2)}<small>%</small></div><div className="metric-foot">{report.delta < 0 ? "较基期减少" : "较基期增加"} <b>¥{money(Math.abs(report.delta))}</b></div></article>
    <article className="metric-card"><div className="metric-label">分析基期 <Icon name="calendar" size={17}/></div><div className="metric-value"><small>¥</small>{money(report.baseline)}</div><div className="metric-foot">{report.period.baseline_start.slice(0,7)} · 相同指标口径</div></article>
  </div>;
}

export function SignalCards({ report }: { report: Report }) {
  return <section className="signals"><div className="section-heading"><div><h3>发现值得追踪的线索</h3><p>从变化出发，交叉核查业务证据</p></div><span className="pill pill--amber">相关性线索</span></div>
    {report.signals.length ? <div className="signal-grid">{report.signals.map((signal,index)=><article className="signal-card" key={signal.kind + signal.name}><div className="signal-icon"><Icon name={signal.kind === "inventory" ? "box" : "globe"}/></div><div><span className="eyebrow">线索 {String(index+1).padStart(2,"0")} · {signal.kind === "inventory" ? "供应侧" : "流量侧"}</span><h4>{signal.name}{signal.kind === "inventory" ? "缺货率上升" : "访客流量下降"}</h4><p>{signal.kind === "inventory" ? "缺货快照占比从 " + signal.baseline_pct?.toFixed(2) + "% 上升到 " + signal.current_pct?.toFixed(2) + "%。" : "日 UV 累加值从 " + signal.baseline?.toLocaleString("zh-CN") + " 降至 " + signal.current?.toLocaleString("zh-CN") + "，变化 " + signal.change_pct?.toFixed(2) + "%。"}</p><span className="signal-source"><Icon name="database" size={12}/>{signal.kind === "inventory" ? "inventory · 库存日快照" : "daily_traffic · 每日流量"}</span></div></article>)}</div> : <div className="quiet-note">当前库存与流量数据中，没有发现与下降方向一致的线索。</div>}
    <p className="evidence-note"><Icon name="info" size={14}/>这些线索尚不能证明因果关系；跨维度贡献不可累加。</p>
  </section>;
}

export function EvidencePanel({ report }: { report: Report }) {
  return <div className="evidence-panel"><div className="section-heading"><div><h3>每一个结论，都有据可查</h3><p>在同一只读快照中完成的 {report.evidence.length} 个查询</p></div><span className="pill"><Icon name="shield" size={13}/>只读执行</span></div>{report.evidence.map((step,index)=><details className="evidence-step" key={step.stage}><summary><span className="step-number">{String(index+1).padStart(2,"0")}</span><span>{stageLabels[step.stage] ?? step.stage}</span><span className="step-count">{step.rows.length} 行结果</span><Icon name="down" size={15}/></summary><div className="evidence-body"><pre className="sql-code">{step.sql}</pre><SqlResultTable result={step}/></div></details>)}<div className="report-notes">{report.warnings.map(w=><p key={w}><Icon name="info" size={13}/>{w}</p>)}</div></div>;
}

export default function AttributionReportView({ report, compact = false }: { report: Report; compact?: boolean }) {
  const [tab,setTab]=useState<"overview"|"evidence">("overview");
  return <div className={compact ? "attribution-view attribution-view--compact" : "attribution-view"}>
    {!compact && <div className="report-tabs" role="tablist" aria-label="报告内容"><button role="tab" aria-selected={tab === "overview"} className={tab === "overview" ? "active" : ""} onClick={()=>setTab("overview")}><Icon name="chart" size={16}/>归因概览</button><button role="tab" aria-selected={tab === "evidence"} className={tab === "evidence" ? "active" : ""} onClick={()=>setTab("evidence")}><Icon name="code" size={16}/>查询证据 <span>{report.evidence.length}</span></button></div>}
    {tab === "overview" ? <><SummaryMetrics report={report}/><div className="charts-grid"><ContributionChart rows={report.dimensions.category} title="哪些类目影响了变化？" subtitle="按类目拆解 GMV 净变化"/><ContributionChart rows={report.dimensions.channel} title="变化主要来自哪里？" subtitle="按渠道拆解 GMV 净变化"/></div><SignalCards report={report}/>{compact && <details className="compact-evidence"><summary><Icon name="code" size={16}/>查看 {report.evidence.length} 步查询证据<Icon name="down" size={15}/></summary><EvidencePanel report={report}/></details>}</> : <EvidencePanel report={report}/>}
  </div>;
}
