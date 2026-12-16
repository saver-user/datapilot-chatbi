"use client";

import { useMemo, useState } from "react";
import type { SqlResultData } from "@/lib/types";
import Icon from "./Icon";
import SmartChart, {
  analyzeResultForChart,
  exportResultToCsv,
  type ChartMode,
} from "./SmartChart";

interface SqlResultTableProps {
  result: SqlResultData;
  /** 在归因证据折叠面板等紧凑区域中默认只展示表格 */
  compact?: boolean;
}

/** 把查询结果智能渲染为可切换的 BI 图表 / 表格，并支持一键导出 Excel 友好 CSV */
export default function SqlResultTable({ result, compact = false }: SqlResultTableProps) {
  const { columns, rows } = result;
  const analysis = useMemo(() => analyzeResultForChart(result), [result]);
  const [mode, setMode] = useState<ChartMode>(() =>
    !compact && analysis.canChart ? analysis.recommended : "table"
  );
  const [seriesIndex, setSeriesIndex] = useState(0);

  if (rows.length === 0) {
    return <p className="sql-result-empty">查询结果为空</p>;
  }

  return (
    <div className="sql-result-container">
      {!compact && (
        <div className="result-toolbar">
          <div className="result-view-tabs" role="tablist" aria-label="结果展示方式">
            <button
              type="button"
              className={mode === "table" ? "active" : ""}
              onClick={() => setMode("table")}
            >
              <Icon name="table" size={13} />
              表格
            </button>
            {analysis.canChart && (
              <>
                <button
                  type="button"
                  className={mode === "bar" ? "active" : ""}
                  onClick={() => setMode("bar")}
                >
                  <Icon name="barChart" size={13} />
                  柱状图
                </button>
                <button
                  type="button"
                  className={mode === "line" ? "active" : ""}
                  onClick={() => setMode("line")}
                >
                  <Icon name="chart" size={13} />
                  折线图
                </button>
                {analysis.canDonut && (
                  <button
                    type="button"
                    className={mode === "donut" ? "active" : ""}
                    onClick={() => setMode("donut")}
                  >
                    <Icon name="pieChart" size={13} />
                    环形图
                  </button>
                )}
              </>
            )}
          </div>
          <div className="result-toolbar-right">
            {mode !== "table" && analysis.series.length > 1 && (
              <select
                className="series-select"
                aria-label="选择图表指标"
                value={seriesIndex}
                onChange={(e) => setSeriesIndex(Number(e.target.value))}
              >
                {analysis.series.map((s, idx) => (
                  <option key={s.name} value={idx}>
                    {s.name}
                  </option>
                ))}
              </select>
            )}
            <button
              type="button"
              className="csv-export-btn"
              onClick={() => exportResultToCsv(result)}
            >
              <Icon name="download" size={13} />
              导出 CSV
            </button>
          </div>
        </div>
      )}

      {mode !== "table" && analysis.canChart ? (
        <SmartChart analysis={analysis} mode={mode} seriesIndex={seriesIndex} />
      ) : (
        <div className="sql-result-table-wrapper">
          <table className="sql-result-table">
            <thead>
              <tr>
                {columns.map((column) => (
                  <th key={column}>{column}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((row, rowIndex) => (
                <tr key={rowIndex}>
                  {row.map((cell, cellIndex) => (
                    <td key={cellIndex}>{cell === null || cell === undefined ? "—" : String(cell)}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
