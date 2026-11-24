import type {
  AnswerEvent,
  ChatEvent,
  ChatRequest,
  DoneEvent,
  ErrorEvent,
  ResultEvent,
  SqlEvent,
} from "./types";

/**
 * 发往后端的聊天请求回调集合。
 * 不使用 EventSource，因为它不支持 POST 请求体，
 * 这里手动读取 fetch 响应的 ReadableStream 并解析 SSE 格式。
 */
export interface ChatStreamCallbacks {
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
    buffer += decoder.decode(value, { stream: true });

    // SSE 事件之间以空行（"\n\n"）分隔
    let separatorIndex = buffer.indexOf("\n\n");
    while (separatorIndex !== -1) {
      const rawEvent = buffer.slice(0, separatorIndex);
      buffer = buffer.slice(separatorIndex + 2);
      dispatchRawEvent(rawEvent, callbacks);
      separatorIndex = buffer.indexOf("\n\n");
    }
  }

  // 处理流结束后缓冲区中残余的最后一条事件（如果没有以空行结尾）
  if (buffer.trim().length > 0) {
    dispatchRawEvent(buffer, callbacks);
  }
}

/** 解析单条形如 "data: <json>" 的 SSE 文本块并分发给对应回调 */
function dispatchRawEvent(rawEvent: string, callbacks: ChatStreamCallbacks): void {
  const line = rawEvent
    .split("\n")
    .find((part) => part.startsWith("data:"));
  if (!line) {
    return;
  }
  const jsonText = line.slice("data:".length).trim();
  if (!jsonText) {
    return;
  }

  let event: ChatEvent;
  try {
    event = JSON.parse(jsonText) as ChatEvent;
  } catch {
    callbacks.onError?.({ type: "error", message: "无法解析服务端返回的事件数据" });
    return;
  }

  switch (event.type) {
    case "sql":
      callbacks.onSql?.(event);
      break;
    case "result":
      callbacks.onResult?.(event);
      break;
    case "answer":
      callbacks.onAnswer?.(event);
      break;
    case "error":
      callbacks.onError?.(event);
      break;
    case "done":
      callbacks.onDone?.(event);
      break;
    default:
      break;
  }
}
