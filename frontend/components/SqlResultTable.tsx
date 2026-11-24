import type { SqlResultData } from "@/lib/types";

interface SqlResultTableProps {
  result: SqlResultData;
}

/** 把查询结果的 columns/rows 渲染成简单表格 */
export default function SqlResultTable({ result }: SqlResultTableProps) {
  const { columns, rows } = result;

  if (rows.length === 0) {
    return <p className="sql-result-empty">查询结果为空</p>;
  }

  return (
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
                <td key={cellIndex}>{String(cell)}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
