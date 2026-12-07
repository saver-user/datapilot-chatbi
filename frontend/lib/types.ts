// 与后端 /api/chat 接口契约对应的类型定义
// 参考根目录 README.md 中的 "后端 HTTP 接口契约" 一节

/** Schema 召回结果事件（在 sql 事件之前发出，可选） */
export interface RetrievalEvent {
  type: "retrieval";
  tables: string[];
  metrics: string[];
}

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

/** 单个 Agent 节点的执行追踪（按需开启 include_trace） */
export interface TraceStep {
  node: string;
  duration_ms: number;
  status: "ok" | "error";
  detail: string;
}
export interface TraceEvent {
  type: "trace";
  steps: TraceStep[];
}

/** 后端通过 SSE 推送的所有事件类型 */
export type ChatEvent =
  | TraceEvent
  | AttachmentEvent
  | StatusEvent
  | RetrievalEvent
  | AttributionEvent
  | SqlEvent
  | ResultEvent
  | AnswerEvent
  | ErrorEvent
  | DoneEvent;

/** 对话角色 */
export type MessageRole = "user" | "assistant";

/** 查询结果数据（用于在消息气泡中展示表格） */
export interface SqlResultData {
  columns: string[];
  rows: unknown[][];
}

/** 召回信息（用于在消息气泡中展示本次用到的表和指标） */
export interface RetrievalData {
  tables: string[];
  metrics: string[];
}

/** 聊天消息 */
export interface ChatMessage {
  id: string;
  role: MessageRole;
  /** 展示的文本内容，助手消息在收到最终回答前可能是占位文案 */
  content: string;
  /** 助手消息关联的召回信息（如果后端发出了 retrieval 事件） */
  retrieval?: RetrievalData;
  attribution?: AttributionReport;
  /** 助手消息关联的 SQL（如果已生成） */
  sql?: string;
  /** 助手消息关联的查询结果（如果已返回） */
  result?: SqlResultData;
  /** 是否发生错误 */
  error?: string;
  /** 是否仍在等待后端响应 */
  pending?: boolean;
  status?: string;
  attachments?: MessageAttachment[];
  sources?: AttachmentInfo[];
  /** 按需开启的节点追踪，用于展示 Agent 决策步骤与耗时 */
  trace?: TraceStep[];
}

/** 发往 /api/chat 的请求体 */
export interface ChatRequest {
  message: string;
  session_id?: string;
  files?: File[];
  history?: { role: MessageRole; content: string }[];
  /** 是否请求节点追踪事件，默认 false */
  include_trace?: boolean;
}

/** 每个分析步骤的查询证据，可由用户展开核查。 */
export interface AttributionEvidence {
  stage: string;
  sql: string;
  columns: string[];
  rows: unknown[][];
}

export interface Contribution {
  name: string;
  baseline: number;
  current: number;
  delta: number;
  change_pct: number | null;
  contribution_pct: number | null;
}
export interface AttributionSignal {
  kind: "inventory" | "traffic";
  name: string;
  baseline?: number;
  current?: number;
  change_pct?: number;
  baseline_pct?: number;
  current_pct?: number;
  stockout_product_region_days?: number;
  evidence_stage: string;
}
export interface CatalogTable {
  table: string;
  description: string;
  columns: { name: string; type: string; description: string; values?: string[] }[];
}
export interface MetricDefinition { name: string; description: string; aliases: string[]; sql: string; tables: string[] }

export interface AttributionReport {
  period: { baseline_start: string; current_start: string; current_end_exclusive: string };
  dimensions: { category: Contribution[]; channel: Contribution[] };
  signals: AttributionSignal[];
  metric: string;
  region: string;
  baseline: number;
  current: number;
  delta: number;
  change_pct: number | null;
  warnings: string[];
  evidence: AttributionEvidence[];
}

export interface AttributionEvent {
  type: "attribution";
  report: AttributionReport;
}

export interface MessageAttachment { name: string; size: number; kind: "image" | "table" | "document"; previewUrl?: string }
export interface AttachmentInfo { analysis_mode?: "vision" | "ocr"; name: string; size: number; kind: "image" | "table" | "document"; characters: number; pages?: number | null; tables: {name: string; label: string; columns: string[]; rows: number}[]; warnings: string[] }
export interface AttachmentEvent { type: "attachments"; files: AttachmentInfo[] }
export interface StatusEvent { type: "status"; message: string }
