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

/** 归因槽位模糊时返回的结构化澄清事件（M2/M3） */
export interface ClarificationEvent {
  type: "clarification";
  message: string;
  options: string[];
}

/** 后端通过 SSE 推送的所有事件类型 */
export type ChatEvent =
  | TraceEvent
  | AttachmentEvent
  | StatusEvent
  | RetrievalEvent
  | AttributionEvent
  | ClarificationEvent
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
  /** 助手消息对应的用户原始提问，用于提交反馈进入校准队列 */
  question?: string;
  /** 助手消息关联的召回信息（如果后端发出了 retrieval 事件） */
  retrieval?: RetrievalData;
  attribution?: AttributionReport;
  /** 结构化澄清选项（M2/M3） */
  clarification?: { message: string; options: string[] };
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
  /** 用户是否已提交点赞/点踩反馈 */
  feedback?: "up" | "down";
}

/** 发往 /api/chat 的请求体 */
export interface ChatRequest {
  message: string;
  session_id?: string;
  workspace_id?: string;
  files?: File[];
  history?: { role: MessageRole; content: string }[];
  /** 是否请求节点追踪事件，默认 false */
  include_trace?: boolean;
  /** 是否开启 LangGraph 节点级真流式进度推送 */
  stream_progress?: boolean;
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

export interface AttributionDrilldown {
  parent_dimension: string;
  parent_label: string;
  parent_value: string;
  parent_delta: number;
  child_dimension: string;
  child_label: string;
  items: Contribution[];
  evidence_stage: string;
}

export interface AttributionReport {
  period: { baseline_start: string; current_start: string; current_end_exclusive: string };
  dimensions: Record<string, Contribution[]>;
  dimension_labels?: Record<string, string>;
  signals: AttributionSignal[];
  drilldowns?: AttributionDrilldown[];
  metric: string;
  unit?: string;
  region: string;
  scope?: string;
  compare_label?: string;
  policy_applied?: boolean;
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

export interface WorkspaceSummary {
  id: string;
  name: string;
  description: string;
  default_dialect: string;
  strict_privacy_mode: boolean;
  table_count: number;
  metric_count: number;
  datasource_count: number;
}

export interface WorkspaceCatalogResponse {
  workspace: {
    id: string;
    name: string;
    description: string;
    strict_privacy_mode: boolean;
    default_dialect: string;
  };
  tables: CatalogTable[];
  metrics: MetricDefinition[];
}

export interface AdminLicenseInfo {
  license_id?: string;
  customer?: string;
  edition: string;
  days_remaining?: number;
  max_datasources?: number;
  max_users?: number;
  features?: string[];
  enforced: boolean;
  valid: boolean;
  reason?: string;
}

/** M3/M4 控制面管理台类型 */
export interface AdminSystemStatus {
  session_backend: string;
  session: Record<string, unknown>;
  control_plane_backend: string;
  strict_privacy_mode: boolean;
  enforce_row_level_policy: boolean;
  supported_dialects: string[];
  license?: AdminLicenseInfo;
}

export interface AdminDataSource {
  id: string;
  workspace_id: string;
  name: string;
  dialect: string;
  dsn_masked: string;
  read_only: boolean;
  statement_timeout_ms: number;
  max_rows: number;
  is_default: boolean;
  status: string;
}

export interface AdminAccessPolicy {
  id: string;
  workspace_id: string;
  subject_type: string;
  subject_id: string;
  allowed_tables: string[];
  row_filters: Record<string, string>;
  blocked_columns: Record<string, string[]>;
  enabled: boolean;
}

export interface AdminFeedbackItem {
  id: string;
  workspace_id: string;
  question: string;
  rating: "up" | "down";
  sql_text: string | null;
  comment: string;
  status: "pending" | "approved" | "dismissed";
  corrected_sql: string | null;
  golden_sql_id: string | null;
  created_at: number;
}

export interface AdminGoldenSql {
  id: string;
  workspace_id: string;
  question: string;
  sql_text: string;
  tables: string[];
  metrics: string[];
  verified_by: string;
  active: boolean;
}
