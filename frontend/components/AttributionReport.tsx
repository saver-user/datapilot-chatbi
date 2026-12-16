"use client";

import { useState } from "react";
import type { AttributionReport as Report, Contribution } from "@/lib/types";
import Icon from "./Icon";
import SqlResultTable from "./SqlResultTable";

export const money = (value: number) =>
  new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 2, minimumFractionDigits: 2 }).format(value);

const stageLabels: Record<string, string> = {
  overview: "指标变化验证",
  category: "类目贡献拆解",
  channel: "渠道贡献拆解",
  inventory: "供应侧库存证据",
  traffic: "流量侧活跃证据",
  coverage: "日期覆盖完整性检查",
};

const defaultDimTitles: Record<string, [string, string]> = {
  category: ["类目维度贡献拆解", "按商品类目定位净变化主要来源"],
  channel: ["渠道维度贡献拆解", "按销售渠道定位净变化主要来源"],
};

export function ContributionChart({
  rows,
  title,
  subtitle,
  unit = "元",
}: {
  rows: Contribution[];
  title: string;
  subtitle: string;
  unit?: string;
}) {
  const max = Math.max(...rows.map((r) => Math.abs(r.delta)), 1);
  return (
    <section className="contribution-chart">
      <div className="section-heading">
        <div>
          <h3>{title}</h3>
          <p>{subtitle}</p>
        </div>
        <span className="unit-label">变化额 / {unit}</span>
      </div>
      <div className="bar-chart">
        {rows.map((row, index) => (
          <div className="bar-row" key={row.name}>
            <div className="bar-label">
              <span className="rank">{String(index + 1).padStart(2, "0")}</span>
              <strong>{row.name}</strong>
              <span className={row.delta < 0 ? "bar-value" : "bar-value positive"}>
                {row.delta > 0 ? "+" : "−"}
                {money(Math.abs(row.delta))}
              </span>
            </div>
            <div className="bar-track">
              <span
                className={row.delta < 0 ? "bar-fill bar-fill--negative" : "bar-fill bar-fill--positive"}
                style={{ width: Math.max((Math.abs(row.delta) / max) * 100, 2) + "%" }}
              />
            </div>
            <div className="bar-caption">
              <span>
                {row.contribution_pct === null
                  ? "净变化为零，不计算贡献"
                  : "净变化贡献 " + row.contribution_pct.toFixed(2) + "%"}
              </span>
              <span>
                {row.change_pct === null
                  ? "新增分组"
                  : "环比 " + (row.change_pct > 0 ? "+" : "") + row.change_pct.toFixed(1) + "%"}
              </span>
            </div>
          </div>
        ))}
      </div>
    </section>
  );
}

export function SummaryMetrics({ report }: { report: Report }) {
  const unit = report.unit ?? "元";
  const prefix = unit === "元" ? "¥" : "";
  return (
    <div className="metric-grid">
      <article className="metric-card">
        <div className="metric-label">
          <span>当期 {report.metric}</span>
          <Icon name="chart" size={16} />
        </div>
        <div className="metric-value">
          {prefix && <small>{prefix}</small>}
          {money(report.current)}
        </div>
        <div className="metric-foot">
          统计周期：{report.period.current_start.slice(0, 7)} · {report.scope || report.region}
        </div>
      </article>
      <article className="metric-card">
        <div className="metric-label">
          <span>{report.compare_label || "环比"}变动幅度</span>
          <Icon name="trend" size={16} />
        </div>
        <div className={report.delta < 0 ? "metric-value negative" : "metric-value positive"}>
          {report.change_pct === null
            ? "—"
            : (report.change_pct > 0 ? "+" : "") + report.change_pct.toFixed(2)}
          <small>%</small>
        </div>
        <div className="metric-foot">
          {report.delta < 0 ? "较基期减少 " : "较基期增加 "}
          <b>
            {prefix}
            {money(Math.abs(report.delta))}
          </b>
        </div>
      </article>
      <article className="metric-card">
        <div className="metric-label">
          <span>对比基期 {report.metric}</span>
          <Icon name="calendar" size={16} />
        </div>
        <div className="metric-value">
          {prefix && <small>{prefix}</small>}
          {money(report.baseline)}
        </div>
        <div className="metric-foot">
          基期周期：{report.period.baseline_start.slice(0, 7)} · 相同指标口径
        </div>
      </article>
    </div>
  );
}

export function DrilldownCards({ report }: { report: Report }) {
  if (!report.drilldowns?.length) return null;
  const unit = report.unit ?? "元";
  return (
    <section className="drilldown-section">
      <div className="section-heading">
        <div>
          <h3>重点异常分组受控二跳下钻</h3>
          <p>沿着贡献度最高的异常分组继续下钻，定位核心影响明细</p>
        </div>
        <span className="pill pill--blue">自动二跳证据</span>
      </div>
      <div className="drilldown-grid">
        {report.drilldowns.map((dd) => (
          <ContributionChart
            key={dd.evidence_stage}
            rows={dd.items}
            title={`${dd.parent_label}「${dd.parent_value}」→ ${dd.child_label} Top ${dd.items.length}`}
            subtitle={`父分组变化 ${dd.parent_delta > 0 ? "+" : "−"}${money(Math.abs(dd.parent_delta))} ${unit}`}
            unit={unit}
          />
        ))}
      </div>
    </section>
  );
}

export function SignalCards({ report }: { report: Report }) {
  return (
    <section className="signals">
      <div className="section-heading">
        <div>
          <h3>关联业务线索核查</h3>
          <p>交叉核验库存与流量侧同期异动，辅助定位业务根因</p>
        </div>
        <span className="pill pill--amber">相关性线索</span>
      </div>
      {report.signals.length ? (
        <div className="signal-grid">
          {report.signals.map((signal, index) => (
            <article className="signal-card" key={signal.kind + signal.name + index}>
              <div className="signal-icon">
                <Icon name={signal.kind === "inventory" ? "box" : "globe"} size={17} />
              </div>
              <div>
                <span className="eyebrow">
                  线索 {String(index + 1).padStart(2, "0")} ·{" "}
                  {signal.kind === "inventory" ? "供应侧" : "流量侧"}
                </span>
                <h4>
                  {signal.name}
                  {signal.kind === "inventory" ? " 缺货率上升" : " 活跃/流量下降"}
                </h4>
                <p>
                  {signal.baseline_pct !== undefined
                    ? "异常占比从 " +
                      signal.baseline_pct.toFixed(2) +
                      "% 变化至 " +
                      (signal.current_pct ?? 0).toFixed(2) +
                      "%。"
                    : "累计指标从 " +
                      (signal.baseline ?? 0).toLocaleString("zh-CN") +
                      " 降至 " +
                      (signal.current ?? 0).toLocaleString("zh-CN") +
                      "，降幅 " +
                      (signal.change_pct ?? 0).toFixed(2) +
                      "%。"}
                </p>
                <span className="signal-source">
                  <Icon name="database" size={12} />
                  {signal.evidence_stage}
                </span>
              </div>
            </article>
          ))}
        </div>
      ) : (
        <div className="quiet-note">当前关联线索数据中，未发现与指标下降方向一致的显著异常。</div>
      )}
      <p className="evidence-note">
        <Icon name="info" size={14} />
        提示：关联线索仅反映同期相关性，不直接等同于因果关系；不同维度的贡献占比不可跨维度累加。
      </p>
    </section>
  );
}

export function EvidencePanel({ report }: { report: Report }) {
  const [copiedStage, setCopiedStage] = useState<string>("");

  async function copySql(stage: string, sql: string) {
    try {
      await navigator.clipboard.writeText(sql);
      setCopiedStage(stage);
      setTimeout(() => setCopiedStage(""), 1800);
    } catch {}
  }

  return (
    <div className="evidence-panel">
      <div className="section-heading">
        <div>
          <h3>可审计查询证据链</h3>
          <p>在同一只读事务快照下顺序执行的 {report.evidence.length} 条标准 SQL</p>
        </div>
        <span className="pill pill--green">
          <Icon name="shield" size={13} />
          {report.policy_applied ? "只读 · 已强制行级隔离" : "只读安全执行"}
        </span>
      </div>
      {report.evidence.map((step, index) => {
        const key = `${step.stage}-${index}`;
        return (
          <details className="evidence-step" key={key}>
            <summary>
              <span className="step-number">{String(index + 1).padStart(2, "0")}</span>
              <span>{stageLabels[step.stage] ?? step.stage}</span>
              <span className="step-count">{step.rows.length} 行结果</span>
              <Icon name="down" size={15} />
            </summary>
            <div className="evidence-body">
              <div className="sql-code-wrap">
                <button
                  type="button"
                  className="sql-copy-btn"
                  onClick={() => void copySql(key, step.sql)}
                >
                  <Icon name={copiedStage === key ? "check" : "copy"} size={12} />
                  {copiedStage === key ? "已复制" : "复制 SQL"}
                </button>
                <pre className="sql-code">{step.sql}</pre>
              </div>
              <SqlResultTable result={step} compact />
            </div>
          </details>
        );
      })}
      {!!report.warnings.length && (
        <div className="report-notes">
          {report.warnings.map((w) => (
            <p key={w}>
              <Icon name="info" size={13} />
              {w}
            </p>
          ))}
        </div>
      )}
    </div>
  );
}

export default function AttributionReportView({
  report,
  compact = false,
}: {
  report: Report;
  compact?: boolean;
}) {
  const [tab, setTab] = useState<"overview" | "evidence">("overview");
  const dimensionEntries = Object.entries(report.dimensions || {});
  const unit = report.unit ?? "元";

  return (
    <div className={compact ? "attribution-view attribution-view--compact" : "attribution-view"}>
      {!compact && (
        <div className="report-tabs" role="tablist" aria-label="报告视图切换">
          <button
            role="tab"
            aria-selected={tab === "overview"}
            className={tab === "overview" ? "active" : ""}
            onClick={() => setTab("overview")}
          >
            <Icon name="chart" size={15} />
            归因概览
          </button>
          <button
            role="tab"
            aria-selected={tab === "evidence"}
            className={tab === "evidence" ? "active" : ""}
            onClick={() => setTab("evidence")}
          >
            <Icon name="code" size={15} />
            查询证据 <span>{report.evidence.length}</span>
          </button>
        </div>
      )}
      {tab === "overview" ? (
        <>
          <SummaryMetrics report={report} />
          <div className="charts-grid">
            {dimensionEntries.map(([dimKey, rows]) => {
              const label = report.dimension_labels?.[dimKey] ?? dimKey;
              const preset = defaultDimTitles[dimKey];
              return (
                <ContributionChart
                  key={dimKey}
                  rows={rows}
                  title={preset ? preset[0] : `按${label}拆解贡献`}
                  subtitle={preset ? preset[1] : `按${label}拆解 ${report.metric} 净变化`}
                  unit={unit}
                />
              );
            })}
          </div>
          <DrilldownCards report={report} />
          <SignalCards report={report} />
          {compact && (
            <details className="compact-evidence">
              <summary>
                <Icon name="code" size={15} />
                展开查看 {report.evidence.length} 步只读查询证据
                <Icon name="down" size={14} />
              </summary>
              <EvidencePanel report={report} />
            </details>
          )}
        </>
      ) : (
        <EvidencePanel report={report} />
      )}
    </div>
  );
}
