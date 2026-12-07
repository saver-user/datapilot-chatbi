"""Multipart chat. Files are parsed for this request and never imported into the business DB."""
from __future__ import annotations

import asyncio
import logging

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pathlib import PurePosixPath

from pydantic import BaseModel, Field, TypeAdapter, ValidationError
from starlette.datastructures import UploadFile

from app.api.chat import _sse_event
from app.attachments.parsers import AttachmentError, MAX_FILE_BYTES, MAX_TOTAL_BYTES, MAX_FILES, ALLOWED, parse_attachment, safe_name
from app.attachments.service import analyze

logger = logging.getLogger(__name__)
router = APIRouter()
_parse_slots = asyncio.Semaphore(2)


class HistoryMessage(BaseModel):
    role: str = Field(pattern="^(user|assistant)$")
    content: str = Field(max_length=3000)


class UploadTooLarge(Exception):
    pass


class UploadLimitMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope.get("path") != "/api/chat/files":
            return await self.app(scope, receive, send)
        limit = MAX_TOTAL_BYTES + 1024*1024
        size = 0
        async def limited_receive():
            nonlocal size
            message = await receive()
            size += len(message.get("body", b""))
            if size > limit:
                raise UploadTooLarge()
            return message
        try:
            headers = dict(scope.get("headers", []))
            if int(headers.get(b"content-length", b"0")) > limit:
                raise UploadTooLarge()
            await self.app(scope, limited_receive, send)
        except UploadTooLarge:
            await JSONResponse({"detail": "本次附件总大小最多 20 MB。"}, status_code=413)(scope, receive, send)


async def _file_events(raw_files: list[tuple[str, bytes]], question: str, history: list[dict]):
    try:
        attachments = []
        for index, (name, data) in enumerate(raw_files, 1):
            yield _sse_event({"type": "status", "message": f"正在读取附件 {index}/{len(raw_files)}：{name}"})
            async with _parse_slots:
                parsed = await asyncio.to_thread(parse_attachment, name, data)
            attachments.append(parsed)
        async for event in analyze(attachments, question, history):
            yield _sse_event(event)
    except asyncio.CancelledError:
        raise
    except AttachmentError as exc:
        yield _sse_event({"type": "error", "message": str(exc)})
    except Exception:
        logger.exception("Attachment analysis failed")
        yield _sse_event({"type": "error", "message": "附件分析服务暂时不可用，请稍后重试；如启用了视觉模型，请确认模型支持图片输入。"})
    finally:
        raw_files.clear()
    yield _sse_event({"type": "done"})


@router.post("/api/chat/files")
async def chat_files(request: Request):
    if not request.headers.get("content-type", "").startswith("multipart/form-data"):
        raise HTTPException(415, "请使用 multipart/form-data 上传附件。")
    async with request.form(max_files=MAX_FILES, max_fields=4, max_part_size=100000) as form:
        uploads = form.getlist("files")
        if not uploads or len(uploads) > MAX_FILES or any(not isinstance(item, UploadFile) for item in uploads):
            raise HTTPException(422, "每次请上传 1–5 个文件。")
        question = form.get("message", "")
        if not isinstance(question, str) or len(question) > 4000:
            raise HTTPException(422, "问题最多 4000 字。")
        question = question.strip() or "请概括这些附件的主要内容，并指出值得关注的信息。"
        try:
            history = TypeAdapter(list[HistoryMessage]).validate_json(str(form.get("history", "[]")))
            if len(history) > 6:
                raise ValueError("Too many history messages")
        except (ValidationError, ValueError):
            raise HTTPException(422, "会话上下文格式错误。") from None
        raw_files, total = [], 0
        for upload in uploads:
            name = safe_name(upload.filename or "")
            if PurePosixPath(name.lower()).suffix not in ALLOWED:
                raise HTTPException(415, f"{name}：不支持的文件类型。")
            data = await upload.read(MAX_FILE_BYTES+1)
            if not data or len(data) > MAX_FILE_BYTES:
                raise HTTPException(413, f"{name}：文件不能为空，单个文件最多 10 MB。")
            total += len(data)
            if total > MAX_TOTAL_BYTES:
                raise HTTPException(413, "本次附件总大小最多 20 MB。")
            raw_files.append((name, data))
    return StreamingResponse(_file_events(raw_files, question, [item.model_dump() for item in history]),
                             media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
