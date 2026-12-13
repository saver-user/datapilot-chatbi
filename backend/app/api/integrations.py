"""企业 IM 机器人回调路由：POST /api/integrations/im/{provider}（feishu / dingtalk / wecom）。"""

from __future__ import annotations

import hmac
from typing import Any

from fastapi import APIRouter, Header, HTTPException

from app.agent.graph import run_pipeline
from app.config import settings
from app.integrations.im_bot import SUPPORTED_IM_PROVIDERS, format_im_reply, parse_im_payload
from app.licensing import LicenseError, enforce_license_feature
from app.security.auth import AuthContext, resolve_access_policy, tenant_policy_prompt
from app.security.injection import detect_injection

router = APIRouter(prefix="/api/integrations", tags=["integrations"])


@router.post("/im/{provider}")
async def im_webhook(
    provider: str,
    payload: dict[str, Any],
    x_im_token: str | None = Header(default=None, alias="X-IM-Token"),
) -> dict[str, Any]:
    if provider.lower() not in SUPPORTED_IM_PROVIDERS:
        raise HTTPException(status_code=404, detail=f"不支持的 IM 渠道：{provider}")

    try:
        enforce_license_feature("im_bot")
    except LicenseError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc

    expected_token = settings.im_bot_verify_token.strip()
    if expected_token:
        body_token = str(payload.get("token") or (payload.get("header") or {}).get("token") or "")
        provided = x_im_token or body_token
        if not provided or not hmac.compare_digest(provided, expected_token):
            raise HTTPException(status_code=401, detail="IM Webhook 校验令牌无效")

    msg = parse_im_payload(provider, payload)
    if msg.challenge is not None:
        return {"challenge": msg.challenge}
    if not msg.question:
        return format_im_reply(provider, question="（空消息）", answer="请 @DataPilot 并输入您想分析的业务问题。")

    verdict = detect_injection(msg.question)
    if verdict.blocked:
        return format_im_reply(
            provider,
            question=msg.question,
            answer="该问题未通过安全校验，请换一种业务表述重试。",
        )

    auth = AuthContext(
        authenticated=True,
        tenant_id=msg.tenant_id,
        user_id=msg.user_id,
        auth_method="im_bot",
    )
    policy = await resolve_access_policy(auth)
    pipeline_kwargs: dict[str, object] = {
        "policy_context": tenant_policy_prompt(auth.tenant_id),
    }
    if policy is not None:
        pipeline_kwargs["access_policy"] = policy
    if settings.strict_privacy_mode:
        pipeline_kwargs["strict_privacy_mode"] = True

    state = await run_pipeline(msg.question, **pipeline_kwargs)
    return format_im_reply(
        provider,
        question=msg.question,
        answer=state.get("answer") or state.get("error") or "暂无可展示结论。",
        sql=state.get("sql"),
    )
