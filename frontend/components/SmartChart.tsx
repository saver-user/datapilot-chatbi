"use client";

import { useMemo, useState } from "react";
import type { SqlResultData } from "@/lib/types";

export type ChartMode = "table" | "bar" | "line" | "donut";

interface NumericSeries {
  colIndex: number;
  name: string;
  values: number[];
}

interface ChartAnalysis {
  canChart: boolean;
  labelIndex: number;
  labels: string[];
  series: NumericSeries[];
  recommended: ChartMode;
  canDonut: boolean;
}

const DATE_LIKE_RE = /^\d{4}[-/]\d{1,2}(?:[-/]\d{1,2})?/;
const PALETTE = ["#2563eb", "#0ea5e9", "#10b981", "#f59e0b", "#ef4444", "#8b5cf6", "#ec4899", "#14b8a6"];

function toNumber(v: unknown): number | null {
  if (typeof v === "number" && Number.isFinite(v)) return v;
  if (typeof v === "string" && v.trim() !== "") {
    const n = Number(v.replace(/,/g, ""));
    if (Number.isFinite(n)) return n;
  }
  return null;
}

export function analyzeResultForChart(result: SqlResultData): ChartAnalysis {
  const { columns, rows } = result;
  if (columns.length < 2 || rows.length < 2 || rows.length > 60) {
    return { canChart: false, labelIndex: 0, labels: [], series: [], recommended: "table", canDonut: false };
  }

  const numericCols: NumericSeries[] = [];
  let labelIndex = -1;

  for (let c = 0; c < columns.length; c++) {
    const parsed = rows.map((r) => toNumber(r[c]));
    const numericCount = parsed.filter((v) => v !== null).length;
    if (numericCount >= Math.ceil(rows.length * 0.8)) {
      numericCols.push({
        colIndex: c,
        name: columns[c],
        values: parsed.map((v) => v ?? 0),
      });
    } else if (labelIndex === -1) {
      labelIndex = c;
    }
  }

  if (numericCols.length === 0) {
    return { canChart: false, labelIndex: 0, labels: [], series: [], recommended: "table", canDonut: false };
  }

  // 如果全部是数值列，默认第 0 列当横轴标签
  if (labelIndex === -1) {
    if (numericCols.length < 2) {
      return { canChart: false, labelIndex: 0, labels: [], series: [], recommended: "table", canDonut: false };
    }
    labelIndex = numericCols[0].colIndex;
    numericCols.shift();
  }

  const labels = rows.map((r) => String(r[labelIndex] ?? ""));
  const isTimeSeries = labels.length >= 3 && labels.filter((l) => DATE_LIKE_RE.test(l)).length >= Math.ceil(labels.length * 0.8);
  const firstVals = numericCols[0].values;
  const canDonut = labels.length <= 8 && firstVals.every((v) => v >= 0) && firstVals.some((v) => v > 0);
  const recommended: ChartMode = isTimeSeries ? "line" : labels.length <= 20 ? "bar" : "table";

  return { canChart: true, labelIndex, labels, series: numericCols, recommended, canDonut };
}

function formatCompact(val: number): string {
  const abs = Math.abs(val);
  if (abs >= 1e8) return (val / 1e8).toFixed(2) + "亿";
  if (abs >= 1e4) return (val / 1e4).toFixed(1) + "万";
  if (Number.isInteger(val)) return val.toLocaleString("zh-CN");
  return val.toLocaleString("zh-CN", { maximumFractionDigits: 2 });
}

export function exportResultToCsv(result: SqlResultData, filename = "datapilot-query-result.csv"): void {
  const escape = (cell: unknown) => {
    const s = cell === null || cell === undefined ? "" : String(cell);
    return /[",\n\r]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
  };
  const lines = [
    result.columns.map(escape).join(","),
    ...result.rows.map((row) => row.map(escape).join(",")),
  ];
  // UTF-8 BOM 确保 Windows Excel 直接打开不乱码
  const blob = new Blob(["\uFEFF" + lines.join("\r\n")], { type: "text/csv;charset=utf-8;" });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  anchor.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export default function SmartChart({
  analysis,
  mode,
  seriesIndex,
}: {
  analysis: ChartAnalysis;
  mode: Exclude<ChartMode, "table">;
  seriesIndex: number;
}) {
  const [hovered, setHovered] = useState<number | null>(null);
  const activeSeries = analysis.series[seriesIndex] ?? analysis.series[0];

  const stats = useMemo(() => {
    const vals = activeSeries.values;
    const min = Math.min(0, ...vals);
    const max = Math.max(0, ...vals);
    const span = max - min || 1;
    const total = vals.reduce((s, v) => s + Math.max(0, v), 0) || 1;
    return { min, max, span, total };
  }, [activeSeries]);

  const width = 640;
  const height = 240;
  const pad = { top: 20, right: 20, bottom: 44, left: 60 };
  const plotW = width - pad.left - pad.right;
  const plotH = height - pad.top - pad.bottom;

  if (mode === "donut") {
    const cx = 130;
    const cy = 115;
    const r = 78;
    const innerR = 46;
    let angle = -Math.PI / 2;
    const slices = activeSeries.values.map((val, idx) => {
      const ratio = Math.max(0, val) / stats.total;
      const sweep = ratio * Math.PI * 2;
      const start = angle;
      const end = angle + sweep;
      angle = end;
      const largeArc = sweep > Math.PI ? 1 : 0;
      const x1 = cx + r * Math.cos(start);
      const y1 = cy + r * Math.sin(start);
      const x2 = cx + r * Math.cos(end);
      const y2 = cy + r * Math.sin(end);
      const ix1 = cx + innerR * Math.cos(end);
      const iy1 = cy + innerR * Math.sin(end);
      const ix2 = cx + innerR * Math.cos(start);
      const iy2 = cy + innerR * Math.sin(start);
      const d =
        ratio >= 0.9999
          ? `M ${cx - r},${cy} A ${r},${r} 0 1,0 ${cx + r},${cy} A ${r},${r} 0 1,0 ${cx - r},${cy} M ${cx - innerR},${cy} A ${innerR},${innerR} 0 1,1 ${cx + innerR},${cy} A ${innerR},${innerR} 0 1,1 ${cx - innerR},${cy} Z`
          : `M ${x1},${y1} A ${r},${r} 0 ${largeArc},1 ${x2},${y2} L ${ix1},${iy1} A ${innerR},${innerR} 0 ${largeArc},0 ${ix2},${iy2} Z`;
      return { d, color: PALETTE[idx % PALETTE.length], label: analysis.labels[idx], val, ratio };
    });

    return (
      <div className="smart-chart smart-chart--donut">
        <svg viewBox="0 0 260 230" className="smart-chart-svg smart-chart-svg--donut" role="img" aria-label={activeSeries.name}>
          {slices.map((slice, idx) => (
            <path
              key={idx}
              d={slice.d}
              fill={slice.color}
              opacity={hovered === null || hovered === idx ? 0.92 : 0.35}
              onMouseEnter={() => setHovered(idx)}
              onMouseLeave={() => setHovered(null)}
            />
          ))}
          <text x={cx} y={cy - 4} textAnchor="middle" className="chart-center-label">
            {hovered !== null ? slices[hovered].label.slice(0, 8) : activeSeries.name.slice(0, 8)}
          </text>
          <text x={cx} y={cy + 16} textAnchor="middle" className="chart-center-value">
            {hovered !== null ? `${(slices[hovered].ratio * 100).toFixed(1)}%` : formatCompact(stats.total)}
          </text>
        </svg>
        <div className="donut-legend">
          {slices.map((slice, idx) => (
            <div
              key={idx}
              className={hovered === idx ? "donut-legend-item active" : "donut-legend-item"}
              onMouseEnter={() => setHovered(idx)}
              onMouseLeave={() => setHovered(null)}
            >
              <span className="legend-dot" style={{ background: slice.color }} />
              <span className="legend-name">{slice.label}</span>
              <strong>{formatCompact(slice.val)}</strong>
              <small>{(slice.ratio * 100).toFixed(1)}%</small>
            </div>
          ))}
        </div>
      </div>
    );
  }

  const zeroY = pad.top + ((stats.max - 0) / stats.span) * plotH;
  const count = analysis.labels.length;
  const stepX = plotW / Math.max(count, 1);

  return (
    <div className="smart-chart">
      {hovered !== null && (
        <div className="smart-chart-tooltip">
          <strong>{analysis.labels[hovered]}</strong>
          <span>{activeSeries.name}：{formatCompact(activeSeries.values[hovered])}</span>
        </div>
      )}
      <svg viewBox={`0 0 ${width} ${height}`} className="smart-chart-svg" role="img" aria-label={activeSeries.name}>
        {[0, 0.25, 0.5, 0.75, 1].map((t) => {
          const y = pad.top + t * plotH;
          const v = stats.max - t * stats.span;
          return (
            <g key={t}>
              <line x1={pad.left} y1={y} x2={width - pad.right} y2={y} className="chart-grid" />
              <text x={pad.left - 8} y={y + 4} textAnchor="end" className="chart-axis-text">
                {formatCompact(v)}
              </text>
            </g>
          );
        })}
        <line x1={pad.left} y1={zeroY} x2={width - pad.right} y2={zeroY} className="chart-zero-line" />

        {mode === "bar" &&
          activeSeries.values.map((val, idx) => {
            const barW = Math.max(8, Math.min(36, stepX * 0.62));
            const x = pad.left + idx * stepX + (stepX - barW) / 2;
            const yVal = pad.top + ((stats.max - val) / stats.span) * plotH;
            const y = Math.min(yVal, zeroY);
            const h = Math.max(2, Math.abs(zeroY - yVal));
            return (
              <g
                key={idx}
                onMouseEnter={() => setHovered(idx)}
                onMouseLeave={() => setHovered(null)}
              >
                <rect
                  x={x}
                  y={y}
                  width={barW}
                  height={h}
                  rx={4}
                  fill={val >= 0 ? "#2563eb" : "#ef4444"}
                  opacity={hovered === null || hovered === idx ? 0.9 : 0.45}
                />
                {(count <= 10 || idx % Math.ceil(count / 8) === 0) && (
                  <text
                    x={x + barW / 2}
                    y={height - 14}
                    textAnchor="middle"
                    className="chart-axis-text"
                  >
                    {analysis.labels[idx].length > 9 ? analysis.labels[idx].slice(0, 8) + "…" : analysis.labels[idx]}
                  </text>
                )}
              </g>
            );
          })}

        {mode === "line" && (
          <>
            <polyline
              fill="none"
              stroke="#2563eb"
              strokeWidth={2.5}
              strokeLinejoin="round"
              strokeLinecap="round"
              points={activeSeries.values
                .map((val, idx) => {
                  const x = pad.left + (count === 1 ? plotW / 2 : (idx / (count - 1)) * plotW);
                  const y = pad.top + ((stats.max - val) / stats.span) * plotH;
                  return `${x},${y}`;
                })
                .join(" ")}
            />
            {activeSeries.values.map((val, idx) => {
              const x = pad.left + (count === 1 ? plotW / 2 : (idx / (count - 1)) * plotW);
              const y = pad.top + ((stats.max - val) / stats.span) * plotH;
              return (
                <g
                  key={idx}
                  onMouseEnter={() => setHovered(idx)}
                  onMouseLeave={() => setHovered(null)}
                >
                  <circle cx={x} cy={y} r={hovered === idx ? 5.5 : 3.5} fill="#2563eb" stroke="#fff" strokeWidth={1.5} />
                  {(count <= 8 || idx % Math.ceil(count / 7) === 0 || idx === count - 1) && (
                    <text x={x} y={height - 14} textAnchor="middle" className="chart-axis-text">
                      {analysis.labels[idx].slice(-5)}
                    </text>
                  )}
                </g>
              );
            })}
          </>
        )}
      </svg>
    </div>
  );
}
