"""企业外部集成适配器包（飞书 / 钉钉 / 企业微信）。"""

from app.integrations.im_bot import (
    SUPPORTED_IM_PROVIDERS,
    IncomingImMessage,
    format_im_reply,
    parse_im_payload,
)

__all__ = [
    "IncomingImMessage",
    "SUPPORTED_IM_PROVIDERS",
    "format_im_reply",
    "parse_im_payload",
]
