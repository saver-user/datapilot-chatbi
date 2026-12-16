"use client";

import { useState } from "react";
import type { ChatMessage } from "@/lib/types";
import Icon, { BrandMark } from "./Icon";
import AttributionReportView from "./AttributionReport";
import SqlResultTable from "./SqlResultTable";
import AnswerContent from "./AnswerContent";
import { fileSize } from "./ChatInput";

interface MessageBubbleProps {
  message: ChatMessage;
  onClarify?: (option: string) => void;
  onFeedback?: (message: ChatMessage, rating: "up" | "down", comment?: string) => Promise<void>;
}

export default function MessageBubble({ message, onClarify, onFeedback }: MessageBubbleProps) {
  const [copied, setCopied] = useState(false);
  const [sqlCopied, setSqlCopied] = useState(false);
  const [copyError, setCopyError] = useState(false);
  const [showDownForm, setShowDownForm] = useState(false);
  const [downComment, setDownComment] = useState("");
  const [submittingFb, setSubmittingFb] = useState(false);

  async function copy() {
    try {
      await navigator.clipboard.writeText(message.content);
      setCopied(true);
      setTimeout(() => setCopied(false), 1800);
    } catch {
      setCopyError(true);
    }
  }

  async function copySql(sql: string) {
    try {
      await navigator.clipboard.writeText(sql);
      setSqlCopied(true);
      setTimeout(() => setSqlCopied(false), 1800);
    } catch {}
  }

  async function sendFb(rating: "up" | "down", comment = "") {
    if (!onFeedback || submittingFb) return;
    setSubmittingFb(true);
    try {
      await onFeedback(message, rating, comment);
      setShowDownForm(false);
      setDownComment("");
    } finally {
      setSubmittingFb(false);
    }
  }

  if (message.role === "user") {
    return (
      <article className="user-message">
        <span className="user-avatar">我</span>
        <div className="user-message-body">
          {!!message.attachments?.length && (
            <div className="message-attachments">
              {message.attachments.map((file, index) => (
                <div className="sent-attachment" key={index}>
                  {file.previewUrl ? (
                    <img src={file.previewUrl} alt={file.name} />
                  ) : (
                    <Icon name={file.kind === "table" ? "table" : "file"} size={18} />
                  )}
                  <div>
                    <strong>{file.name}</strong>
                    <small>{fileSize(file.size)}</small>
                  </div>
                </div>
              ))}
            </div>
          )}
          <p>{message.content}</p>
        </div>
      </article>
    );
  }

  return (
    <article className="assistant-message">
      <div className="assistant-heading">
        <BrandMark small />
        <strong>DataPilot</strong>
        <span className="assistant-status">
          {message.pending ? "正在分析" : message.error ? "执行中断" : "分析完成"}
        </span>
        {!message.pending && !message.error && <Icon name="check" size={14} className="positive" />}
      </div>

      {!!message.sources?.length && (
        <details className="attachment-sources">
          <summary>
            <Icon name="paperclip" size={15} />
            已解析 {message.sources.length} 个附件来源
            <Icon name="down" size={14} />
          </summary>
          <div>
            {message.sources.map((file, index) => (
              <section key={index}>
                <strong>{file.name}</strong>
                <span>
                  {file.kind === "image"
                    ? file.analysis_mode === "vision"
                      ? "视觉识图"
                      : "图片 OCR"
                    : file.kind === "table"
                      ? "表格数据"
                      : "文档正文"}
                  {file.pages ? ` · ${file.pages} 页` : ""}
                  {file.characters ? ` · ${file.characters.toLocaleString()} 字` : ""}
                </span>
                {file.tables.map((table) => (
                  <p key={table.name}>
                    <code>{table.name}</code> {table.label} · {table.rows.toLocaleString()} 行 ·{" "}
                    {table.columns.length} 列
                  </p>
                ))}
                {file.warnings.map((warning, i) => (
                  <p className="source-warning" key={i}>
                    <Icon name="info" size={12} />
                    {warning}
                  </p>
                ))}
              </section>
            ))}
          </div>
        </details>
      )}

      {message.pending ? (
        <div className="thinking">
          <span className="thinking-dots">
            <i />
            <i />
            <i />
          </span>
          <div>
            {message.status || "正在查询和分析数据"}
            <p>
              {message.status
                ? "实时推送 Agent 执行节点进度，可随时点击停止"
                : "正在检索指标口径、校验只读 SQL 并汇总分析结果"}
            </p>
          </div>
        </div>
      ) : (
        <>
          {message.error && (
            <div className="error-box" role="alert">
              <Icon name="info" size={18} />
              <div>
                <strong>本次分析未能完成</strong>
                <p>{message.error}</p>
              </div>
            </div>
          )}

          {message.attribution ? (
            <>
              <AttributionReportView report={message.attribution} compact />
              <details className="narrative-details">
                <summary>
                  <Icon name="file" size={15} />
                  查看完整文字分析结论
                  <Icon name="down" size={14} />
                </summary>
                <AnswerContent text={message.content} />
              </details>
            </>
          ) : (
            <AnswerContent text={message.content} />
          )}

          {!!message.clarification?.options.length && (
            <div className="clarification-options">
              {message.clarification.options.map((opt) => (
                <button
                  type="button"
                  key={opt}
                  className="clarification-chip"
                  onClick={() => onClarify?.(opt)}
                >
                  {opt}
                </button>
              ))}
            </div>
          )}

          {message.sql && (
            <details className="query-details">
              <summary>
                <Icon name="code" size={15} />
                {message.sources?.length ? "查看附件计算 SQL" : "查看生成的只读 SQL"}
                <Icon name="down" size={14} />
              </summary>
              <div className="sql-code-wrap">
                <button
                  type="button"
                  className="sql-copy-btn"
                  onClick={() => void copySql(message.sql!)}
                >
                  <Icon name={sqlCopied ? "check" : "copy"} size={12} />
                  {sqlCopied ? "已复制" : "复制 SQL"}
                </button>
                <pre className="sql-code">{message.sql}</pre>
              </div>
            </details>
          )}

          {message.result && (
            <div className="query-result">
              <div className="result-label">
                <Icon name="table" size={15} />
                查询结果明细
                <span>共 {message.result.rows.length} 行</span>
              </div>
              <SqlResultTable result={message.result} />
            </div>
          )}

          {message.retrieval && (
            <div className="retrieval-tags">
              <Icon name="database" size={13} />
              引用数据表：
              {message.retrieval.tables.map((t) => (
                <span key={t}>{t}</span>
              ))}
            </div>
          )}

          {!!message.trace?.length && (
            <details className="query-details trace-details">
              <summary>
                <Icon name="target" size={15} />
                Agent 执行追踪 · {message.trace.length} 个步骤 /{" "}
                {message.trace.reduce((sum, step) => sum + step.duration_ms, 0).toFixed(0)} ms
                <Icon name="down" size={14} />
              </summary>
              <div className="trace-list">
                {message.trace.map((step, index) => (
                  <div className="trace-step" key={index}>
                    <span
                      className={
                        step.status === "error"
                          ? "trace-status trace-status--error"
                          : "trace-status"
                      }
                    >
                      {step.status === "error" ? "失败" : "完成"}
                    </span>
                    <strong>{step.node}</strong>
                    {step.detail && <small>{step.detail}</small>}
                    <span>{step.duration_ms.toFixed(1)} ms</span>
                  </div>
                ))}
              </div>
            </details>
          )}

          {!message.error && message.content && (
            <div className="message-actions">
              <button type="button" onClick={copy}>
                <Icon name={copied ? "check" : "copy"} size={14} />
                {copied ? "已复制" : copyError ? "复制失败，请手动选取" : "复制结论"}
              </button>
              {onFeedback && (
                <>
                  <button
                    type="button"
                    className={message.feedback === "up" ? "fb-btn fb-btn--active" : "fb-btn"}
                    disabled={submittingFb || !!message.feedback}
                    onClick={() => sendFb("up")}
                  >
                    <Icon name="thumbsUp" size={13} />
                    {message.feedback === "up" ? "已确认准确" : "结论准确"}
                  </button>
                  <button
                    type="button"
                    className={message.feedback === "down" ? "fb-btn fb-btn--warn" : "fb-btn"}
                    disabled={submittingFb || !!message.feedback}
                    onClick={() => setShowDownForm((v) => !v)}
                  >
                    <Icon name="thumbsDown" size={13} />
                    {message.feedback === "down" ? "已提交校准队列" : "口径纠偏"}
                  </button>
                </>
              )}
            </div>
          )}

          {showDownForm && !message.feedback && (
            <div className="feedback-drawer">
              <input
                type="text"
                placeholder="简述问题原因（例如：应排除已取消订单、时间口径应按付款日）"
                value={downComment}
                onChange={(e) => setDownComment(e.target.value)}
              />
              <button
                type="button"
                className="button button--primary"
                disabled={submittingFb}
                onClick={() => sendFb("down", downComment)}
              >
                提交至校准队列
              </button>
            </div>
          )}
        </>
      )}
    </article>
  );
}
