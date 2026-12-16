"use client";

import { useEffect, useRef, useState } from "react";
import type { FormEvent, KeyboardEvent, ClipboardEvent, DragEvent } from "react";
import Icon from "./Icon";

const ACCEPT = ".csv,.tsv,.xlsx,.xls,.pdf,.docx,.txt,.md,.png,.jpg,.jpeg,.webp";
const ALLOWED = new Set(ACCEPT.split(","));
const MB = 1024 * 1024;

export function fileKind(name: string): "image" | "table" | "document" {
  return /\.(png|jpe?g|webp)$/i.test(name)
    ? "image"
    : /\.(csv|tsv|xlsx|xls)$/i.test(name)
      ? "table"
      : "document";
}

export function fileSize(size: number) {
  return size >= MB ? (size / MB).toFixed(1) + " MB" : Math.max(1, Math.ceil(size / 1024)) + " KB";
}

function FileCard({ file, remove, disabled }: { file: File; remove: () => void; disabled?: boolean }) {
  const [preview, setPreview] = useState("");
  useEffect(() => {
    if (fileKind(file.name) !== "image") return;
    const url = URL.createObjectURL(file);
    setPreview(url);
    return () => URL.revokeObjectURL(url);
  }, [file]);

  return (
    <div className="attachment-card">
      {preview ? (
        <img src={preview} alt={file.name} />
      ) : (
        <span className="attachment-symbol">
          <Icon name={fileKind(file.name) === "table" ? "table" : "file"} size={18} />
        </span>
      )}
      <div>
        <strong title={file.name}>{file.name}</strong>
        <small>{fileSize(file.size)}</small>
      </div>
      <button type="button" disabled={disabled} aria-label={"移除附件 " + file.name} onClick={remove}>
        <Icon name="close" size={14} />
      </button>
    </div>
  );
}

export default function ChatInput({
  disabled,
  onSend,
  onStop,
  contextFiles = [],
  onClearContext,
  workspaceName = "当前业务库",
}: {
  disabled?: boolean;
  onSend: (message: string, files?: File[]) => Promise<boolean | void> | void;
  onStop?: () => void;
  contextFiles?: File[];
  onClearContext?: () => void;
  workspaceName?: string;
}) {
  const [value, setValue] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  const [error, setError] = useState("");
  const [dragging, setDragging] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const picker = useRef<HTMLInputElement>(null);
  const dragDepth = useRef(0);
  const locked = disabled || submitting;
  const hasContext = !!contextFiles.length && !files.length;

  function addFiles(incoming: File[]) {
    if (locked) return;
    const next = [...files];
    const errors: string[] = [];
    for (const file of incoming) {
      const ext = "." + file.name.split(".").pop()?.toLowerCase();
      if (!ALLOWED.has(ext)) {
        errors.push(file.name + "：不支持此类型，Word 请使用 DOCX");
        continue;
      }
      if (!file.size || file.size > 10 * MB) {
        errors.push(file.name + "：单个文件需大于 0 且不超过 10 MB");
        continue;
      }
      if (next.some((item) => item.name === file.name && item.size === file.size && item.lastModified === file.lastModified)) {
        continue;
      }
      if (next.length >= 5) {
        errors.push("每次最多上传 5 个附件");
        break;
      }
      if (next.reduce((sum, item) => sum + item.size, 0) + file.size > 20 * MB) {
        errors.push("本次附件总大小最多 20 MB");
        continue;
      }
      next.push(file);
    }
    setFiles(next);
    setError(errors.join("；"));
  }

  async function submit() {
    const text = value.trim();
    if (locked || (!text && !files.length)) return;
    setSubmitting(true);
    setError("");
    try {
      const accepted = await onSend(
        text || "请概括这些附件的主要内容，并指出值得关注的信息。",
        files.length ? files : undefined
      );
      if (accepted !== false) {
        setValue("");
        setFiles([]);
      }
    } catch {
      setError("发送失败，附件已保留，请重试。");
    } finally {
      setSubmitting(false);
    }
  }

  function handleSubmit(event: FormEvent) {
    event.preventDefault();
    void submit();
  }

  function handleKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      void submit();
    }
  }

  function paste(event: ClipboardEvent<HTMLTextAreaElement>) {
    const pasted = Array.from(event.clipboardData.files);
    if (pasted.length) {
      event.preventDefault();
      addFiles(pasted);
    }
  }

  function enter(event: DragEvent) {
    if (!event.dataTransfer.types.includes("Files")) return;
    event.preventDefault();
    dragDepth.current++;
    setDragging(true);
  }

  function leave(event: DragEvent) {
    event.preventDefault();
    dragDepth.current--;
    if (dragDepth.current <= 0) {
      dragDepth.current = 0;
      setDragging(false);
    }
  }

  function drop(event: DragEvent) {
    event.preventDefault();
    dragDepth.current = 0;
    setDragging(false);
    addFiles(Array.from(event.dataTransfer.files));
  }

  return (
    <form
      className={"composer" + (dragging ? " composer--dragging" : "")}
      onSubmit={handleSubmit}
      onDragEnter={enter}
      onDragLeave={leave}
      onDragOver={(event) => {
        event.preventDefault();
        event.dataTransfer.dropEffect = locked ? "none" : "copy";
      }}
      onDrop={drop}
    >
      <input
        ref={picker}
        type="file"
        aria-label="选择分析附件"
        accept={ACCEPT}
        multiple
        hidden
        disabled={locked}
        onChange={(event) => {
          addFiles(Array.from(event.target.files ?? []));
          event.target.value = "";
        }}
      />

      {dragging && (
        <div className="attachment-dropzone">
          <Icon name="upload" size={26} />
          <strong>松开即可添加分析附件</strong>
          <span>支持表格、文档与截图 · 单次最多 5 个</span>
        </div>
      )}

      {!!files.length && (
        <div className="attachment-list" aria-label="待发送附件">
          {files.map((file, index) => (
            <FileCard
              key={file.name + file.size + file.lastModified}
              file={file}
              disabled={locked}
              remove={() => {
                setFiles((prev) => prev.filter((_, i) => i !== index));
                setError("");
              }}
            />
          ))}
        </div>
      )}

      {hasContext && (
        <div className="attachment-context">
          <Icon name="file" size={14} />
          <span title={contextFiles.map((file) => file.name).join("、")}>
            继续基于附件分析：{contextFiles.map((file) => file.name).join("、")}
          </span>
          <button type="button" disabled={locked} onClick={onClearContext} aria-label="结束附件分析">
            清除附件上下文
            <Icon name="close" size={13} />
          </button>
        </div>
      )}

      <div className="composer-field">
        <Icon name="spark" size={19} />
        <textarea
          aria-label="数据分析问题"
          value={value}
          rows={2}
          maxLength={4000}
          placeholder={
            files.length || hasContext
              ? "输入想对附件追问的内容，或直接发送让系统自动解读…"
              : "输入业务问题（如：各地区本月 GMV 及环比变化），也支持拖拽文件或粘贴截图…"
          }
          disabled={locked}
          onChange={(event) => setValue(event.target.value)}
          onKeyDown={handleKeyDown}
          onPaste={paste}
        />
      </div>

      {error && (
        <p className="attachment-error" role="alert">
          <Icon name="info" size={14} />
          {error}
        </p>
      )}

      <div className="composer-bottom">
        <div className="composer-tools">
          <button
            className="attach-button"
            type="button"
            title="上传 Excel、CSV、PDF、Word 或图片；也支持拖拽、粘贴截图"
            aria-label="添加文件或照片"
            disabled={locked}
            onClick={() => picker.current?.click()}
          >
            <Icon name="paperclip" size={15} />
            <span>添加附件</span>
          </button>
          <span className="composer-source">
            <span className="status-dot" />
            {files.length || hasContext ? "附件内容分析模式" : workspaceName}
          </span>
        </div>

        <div className="composer-actions">
          <span className="keyboard-hint">Enter 发送 · Shift + Enter 换行</span>
          {disabled ? (
            <button
              type="button"
              className="send-button send-button--stop"
              onClick={onStop}
              aria-label="停止回答"
              title="停止当前分析"
            >
              <Icon name="stop" size={14} />
            </button>
          ) : (
            <button
              className="send-button"
              type="submit"
              disabled={submitting || (!value.trim() && !files.length)}
              aria-label="发送问题"
              title="发送问题"
            >
              <Icon name="arrow" size={17} />
            </button>
          )}
        </div>
      </div>

      <div className="attachment-help">
        <span>支持格式：Excel / CSV · PDF / DOCX · PNG / JPG / WEBP</span>
        <span>单个 ≤10 MB · 总计 ≤20 MB · 最多 5 个</span>
      </div>
    </form>
  );
}
