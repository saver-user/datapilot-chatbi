import type {
  AnswerEvent,
  ChatRequest,
  DoneEvent,
  ErrorEvent,
  ResultEvent,
  RetrievalEvent,
  SqlEvent,
} from "./types";

/**
 * 发往后端的聊天请求回调集合。
 * 不使用 EventSource，因为它不支持 POST 请求体，
 * 这里手动读取 fetch 响应的 ReadableStream 并解析 SSE 格式。
 */
export interface ChatStreamCallbacks {
  onRetrieval?: (event: RetrievalEvent) => void;
  onSql?: (event: SqlEvent) => void;
  onResult?: (event: ResultEvent) => void;
  onAnswer?: (event: AnswerEvent) => void;
  onError?: (event: ErrorEvent) => void;
  onDone?: (event: DoneEvent) => void;
}

const BACKEND_URL = process.env.NEXT_PUBLIC_BACKEND_URL ?? "http://localhost:8000";

/**
 * 向后端发起对话请求，并以回调方式分发解析出的 SSE 事件。
 */
export async function sendChatMessage(
  request: ChatRequest,
  callbacks: ChatStreamCallbacks,
  signal?: AbortSignal
): Promise<void> {
  const response = await fetch(`${BACKEND_URL}/api/chat`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify(request),
    signal,
  });

  if (!response.ok || !response.body) {
    callbacks.onError?.({
      type: "error",
      message: `请求失败，状态码：${response.status}`,
    });
    return;
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";

  while (true) {
    const { value, done } = await reader.read();
    if (done) {
      break;
    }
    buffer = drainEvents(buffer + decoder.decode(value, { stream: true }), callbacks);
  }

  // 冲刷解码器里残留的不完整多字节字符，再处理最后一条没有以空行结尾的事件
  buffer = drainEvents(buffer + decoder.decode(), callbacks);
  if (buffer.trim().length > 0) {
    dispatchRawEvent(buffer, callbacks);
  }
}

/**
 * 从缓冲区里切出所有完整的 SSE 事件（以空行分隔）并分发，返回尚未完整的尾巴留给下一次读取。
 * 统一把 CRLF 换成 LF；对整个缓冲区做替换，这样 "\r" 和 "\n" 被切在两个 chunk 时也能正确合并。
 */
function drainEvents(text: string, callbacks: ChatStreamCallbacks): string {
  let buffer = text.replace(/\r\n/g, "\n");
  let separatorIndex = buffer.indexOf("\n\n");
  while (separatorIndex !== -1) {
    const rawEvent = buffer.slice(0, separatorIndex);
    buffer = buffer.slice(separatorIndex + 2);
    dispatchRawEvent(rawEvent, callbacks);
    separatorIndex = buffer.indexOf("\n\n");
  }
  return buffer;
}

function isStringArray(value: unknown): value is string[] {
  return Array.isArray(value) && value.every((item) => typeof item === "string");
}

/** 解析单条 SSE 文本块（可能包含多行 "data:"）并分发给对应回调，未知或格式不对的事件直接忽略 */
function dispatchRawEvent(rawEvent: string, callbacks: ChatStreamCallbacks): void {
  // 按 SSE 规范，同一事件的多行 data 用换行拼接，冒号后的单个空格不算内容
  const dataLines = rawEvent
    .split("\n")
    .filter((part) => part.startsWith("data:"))
    .map((part) => part.slice("data:".length).replace(/^ /, ""));
  if (dataLines.length === 0) {
    return;
  }
  const jsonText = dataLines.join("\n").trim();
  if (!jsonText) {
    return;
  }

  let parsed: unknown;
  try {
    parsed = JSON.parse(jsonText);
  } catch {
    callbacks.onError?.({ type: "error", message: "无法解析服务端返回的事件数据" });
    return;
  }
  if (typeof parsed !== "object" || parsed === null) {
    return;
  }

  const event = parsed as { type?: unknown } & Record<string, unknown>;
  switch (event.type) {
    case "retrieval":
      callbacks.onRetrieval?.({
        type: "retrieval",
        tables: isStringArray(event.tables) ? event.tables : [],
        metrics: isStringArray(event.metrics) ? event.metrics : [],
      });
      break;
    case "sql":
      callbacks.onSql?.(event as unknown as SqlEvent);
      break;
    case "result":
      callbacks.onResult?.(event as unknown as ResultEvent);
      break;
    case "answer":
      callbacks.onAnswer?.(event as unknown as AnswerEvent);
      break;
    case "error":
      callbacks.onError?.(event as unknown as ErrorEvent);
      break;
    case "done":
      callbacks.onDone?.(event as unknown as DoneEvent);
      break;
    default:
      break;
  }
}
