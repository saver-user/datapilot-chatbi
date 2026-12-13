"""企业 IM 机器人统一适配器（飞书 Feishu / 钉钉 DingTalk / 企业微信 WeCom）。"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

SUPPORTED_IM_PROVIDERS = ("feishu", "dingtalk", "wecom")
_AT_MENTION_RE = re.compile(r"@\S+\s*")


@dataclass(frozen=True)
class IncomingImMessage:
    provider: str
    question: str
    user_id: str
    session_id: str
    tenant_id: str | None = None
    challenge: str | None = None  # 飞书 url_verification 握手


def _clean_question(raw: str) -> str:
    return _AT_MENTION_RE.sub("", raw or "").strip()


def parse_im_payload(provider: str, payload: dict[str, Any]) -> IncomingImMessage:
    """将飞书 / 钉钉 / 企业微信回调 JSON 归一化为统一问数请求。"""
    p = provider.lower()
    if p not in SUPPORTED_IM_PROVIDERS:
        raise ValueError(f"不支持的 IM 渠道：{provider}")

    if p == "feishu":
        if payload.get("type") == "url_verification" and payload.get("challenge"):
            return IncomingImMessage(
                provider="feishu",
                question="",
                user_id="feishu-verify",
                session_id="feishu-verify",
                challenge=str(payload["challenge"]),
            )
        event = payload.get("event") or {}
        message = event.get("message") or {}
        raw_content = message.get("content", "")
        text = raw_content
        if isinstance(raw_content, str) and raw_content.strip().startswith("{"):
            try:
                text = json.loads(raw_content).get("text", "")
            except json.JSONDecodeError:
                text = raw_content
        sender = ((event.get("sender") or {}).get("sender_id") or {}).get("open_id") or "feishu-user"
        chat_id = message.get("chat_id") or sender
        tenant = (payload.get("header") or {}).get("tenant_key")
        return IncomingImMessage(
            provider="feishu",
            question=_clean_question(str(text)),
            user_id=str(sender),
            session_id=f"feishu-{chat_id}"[:120],
            tenant_id=str(tenant) if tenant else None,
        )

    if p == "dingtalk":
        text = (payload.get("text") or {}).get("content") or payload.get("content") or ""
        sender = payload.get("senderStaffId") or payload.get("senderId") or "dingtalk-user"
        conv = payload.get("conversationId") or sender
        tenant = payload.get("chatbotCorpId")
        return IncomingImMessage(
            provider="dingtalk",
            question=_clean_question(str(text)),
            user_id=str(sender),
            session_id=f"dingtalk-{conv}"[:120],
            tenant_id=str(tenant) if tenant else None,
        )

    # wecom（企业微信机器人 JSON 回调格式）
    text = (
        (payload.get("text") or {}).get("content")
        or payload.get("Content")
        or payload.get("message")
        or ""
    )
    sender = payload.get("FromUserName") or payload.get("userid") or "wecom-user"
    chat_id = payload.get("ChatId") or sender
    tenant = payload.get("CorpId") or payload.get("tenant_id")
    return IncomingImMessage(
        provider="wecom",
        question=_clean_question(str(text)),
        user_id=str(sender),
        session_id=f"wecom-{chat_id}"[:120],
        tenant_id=str(tenant) if tenant else None,
    )


def format_im_reply(provider: str, *, question: str, answer: str, sql: str | None = None) -> dict[str, Any]:
    """将 DataPilot 回答格式化为对应 IM 平台的标准 Markdown 卡片消息。"""
    md_lines = [f"**DataPilot 数据分析**", f"> 问题：{question}", "", answer or "已完成分析。"]
    if sql:
        md_lines.extend(["", f"```sql\n{sql}\n```"])
    markdown_body = "\n".join(md_lines)
    p = provider.lower()

    if p == "feishu":
        return {
            "msg_type": "interactive",
            "card": {
                "header": {"title": {"tag": "plain_text", "content": "DataPilot 数据洞察"}},
                "elements": [{"tag": "markdown", "content": markdown_body}],
            },
        }
    if p == "dingtalk":
        return {
            "msgtype": "markdown",
            "markdown": {"title": "DataPilot 数据洞察", "text": markdown_body},
        }
    return {
        "msgtype": "markdown",
        "markdown": {"content": markdown_body},
    }
