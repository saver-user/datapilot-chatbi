"use client";

import { useState } from "react";
import type { FormEvent } from "react";

interface ChatInputProps {
  disabled?: boolean;
  onSend: (message: string) => void;
}

/** 文本输入框 + 发送按钮 */
export default function ChatInput({ disabled, onSend }: ChatInputProps) {
  const [value, setValue] = useState("");

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const trimmed = value.trim();
    if (!trimmed || disabled) {
      return;
    }
    onSend(trimmed);
    setValue("");
  }

  return (
    <form className="chat-input" onSubmit={handleSubmit}>
      <input
        className="chat-input__field"
        type="text"
        value={value}
        placeholder="请输入你的数据分析问题…"
        disabled={disabled}
        onChange={(event) => setValue(event.target.value)}
      />
      <button className="chat-input__button" type="submit" disabled={disabled || !value.trim()}>
        发送
      </button>
    </form>
  );
}
