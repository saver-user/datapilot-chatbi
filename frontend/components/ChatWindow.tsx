"use client";

import { useRef, useState } from "react";
import { sendChatMessage } from "@/lib/api";
import type { ChatMessage } from "@/lib/types";
import ChatInput from "./ChatInput";
import MessageBubble from "./MessageBubble";

const PENDING_PLACEHOLDER = "正在生成 SQL…";

/** 生成一个简单的随机 id，用于区分消息和会话 */
function generateId(): string {
  return Math.random().toString(36).slice(2) + Date.now().toString(36);
}

/** 维护消息列表 state，并驱动与后端的 SSE 对话流程 */
export default function ChatWindow() {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [isSending, setIsSending] = useState(false);
  const sessionIdRef = useRef<string>(generateId());

  function updateAssistantMessage(id: string, patch: Partial<ChatMessage>) {
    setMessages((prev) =>
      prev.map((message) => (message.id === id ? { ...message, ...patch } : message))
    );
  }

  async function handleSend(text: string) {
    const userMessage: ChatMessage = {
      id: generateId(),
      role: "user",
      content: text,
    };

    const assistantId = generateId();
    const assistantMessage: ChatMessage = {
      id: assistantId,
      role: "assistant",
      content: PENDING_PLACEHOLDER,
      pending: true,
    };

    setMessages((prev) => [...prev, userMessage, assistantMessage]);
    setIsSending(true);

    try {
      await sendChatMessage(
        { message: text, session_id: sessionIdRef.current },
        {
          onRetrieval: (event) => {
            updateAssistantMessage(assistantId, {
              retrieval: { tables: event.tables, metrics: event.metrics },
            });
          },
          onSql: (event) => {
            updateAssistantMessage(assistantId, { sql: event.sql });
          },
          onResult: (event) => {
            updateAssistantMessage(assistantId, {
              result: { columns: event.columns, rows: event.rows },
            });
          },
          onAnswer: (event) => {
            updateAssistantMessage(assistantId, { content: event.content, pending: false });
          },
          onError: (event) => {
            updateAssistantMessage(assistantId, {
              content: "",
              error: event.message,
              pending: false,
            });
          },
          onDone: () => {
            setIsSending(false);
          },
        }
      );
    } catch (error) {
      const message = error instanceof Error ? error.message : "请求发生未知错误";
      updateAssistantMessage(assistantId, { content: "", error: message, pending: false });
    } finally {
      setIsSending(false);
    }
  }

  return (
    <div className="chat-window">
      <div className="chat-window__messages">
        {messages.length === 0 && (
          <p className="chat-window__empty">向 DataPilot 提出一个数据分析问题试试看。</p>
        )}
        {messages.map((message) => (
          <MessageBubble key={message.id} message={message} />
        ))}
      </div>
      <ChatInput disabled={isSending} onSend={handleSend} />
    </div>
  );
}
