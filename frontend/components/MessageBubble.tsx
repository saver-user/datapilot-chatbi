import type { ChatMessage } from "@/lib/types";
import SqlResultTable from "./SqlResultTable";

interface MessageBubbleProps {
  message: ChatMessage;
}

/** 单条消息气泡，展示文本、SQL 和查询结果 */
export default function MessageBubble({ message }: MessageBubbleProps) {
  const roleLabel = message.role === "user" ? "我" : "助手";

  return (
    <div className={`message-bubble message-bubble--${message.role}`}>
      <div className="message-bubble__role">{roleLabel}</div>
      <div className="message-bubble__content">{message.content}</div>

      {message.retrieval && message.retrieval.tables.length > 0 && (
        <div className="message-bubble__retrieval">
          召回表：{message.retrieval.tables.join("、")}
          {message.retrieval.metrics.length > 0 &&
            `  ·  指标：${message.retrieval.metrics.join("、")}`}
        </div>
      )}

      {message.sql && (
        <div className="message-bubble__sql">
          <div className="message-bubble__sql-label">生成的 SQL</div>
          <pre>{message.sql}</pre>
        </div>
      )}

      {message.result && (
        <div className="message-bubble__result">
          <SqlResultTable result={message.result} />
        </div>
      )}

      {message.error && <div className="message-bubble__error">错误：{message.error}</div>}
    </div>
  );
}
