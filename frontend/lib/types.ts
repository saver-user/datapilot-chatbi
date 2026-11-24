// 与后端 /api/chat 接口契约对应的类型定义
// 参考根目录 README.md 中的 "后端 HTTP 接口契约" 一节

/** 生成/校验通过的 SQL 事件 */
export interface SqlEvent {
  type: "sql";
  sql: string;
}

/** 查询结果事件（最多 200 行） */
export interface ResultEvent {
  type: "result";
  columns: string[];
  rows: unknown[][];
}

/** 最终自然语言回答事件 */
export interface AnswerEvent {
  type: "answer";
  content: string;
}

/** 任意阶段出错事件 */
export interface ErrorEvent {
  type: "error";
  message: string;
}

/** 流结束标记事件 */
export interface DoneEvent {
  type: "done";
}

/** 后端通过 SSE 推送的所有事件类型 */
export type ChatEvent = SqlEvent | ResultEvent | AnswerEvent | ErrorEvent | DoneEvent;

/** 对话角色 */
export type MessageRole = "user" | "assistant";

/** 查询结果数据（用于在消息气泡中展示表格） */
export interface SqlResultData {
  columns: string[];
  rows: unknown[][];
}

/** 聊天消息 */
export interface ChatMessage {
  id: string;
  role: MessageRole;
  /** 展示的文本内容，助手消息在收到最终回答前可能是占位文案 */
  content: string;
  /** 助手消息关联的 SQL（如果已生成） */
  sql?: string;
  /** 助手消息关联的查询结果（如果已返回） */
  result?: SqlResultData;
  /** 是否发生错误 */
  error?: string;
  /** 是否仍在等待后端响应 */
  pending?: boolean;
}

/** 发往 /api/chat 的请求体 */
export interface ChatRequest {
  message: string;
  session_id?: string;
}
