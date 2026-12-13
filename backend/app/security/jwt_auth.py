"""企业级 JWT / OIDC 会话认证模块（RFC 7519 HS256，零外部依赖）。

用于私有化内网对接企业 SSO / OIDC（企微、钉钉、飞书、Keycloak、ADFS）：
- OIDC 网关验签或后端换票后签发短时效 JWT，携带 sub / tenant_id / role / workspace_id；
- API 边界验签后直接生成 AuthContext，驱动控制面 user > role > tenant 的 AST 强权限隔离。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from dataclasses import dataclass
from typing import Any


class JwtError(PermissionError):
    """JWT 格式非法、签名不匹配或已过期。"""


@dataclass(frozen=True)
class JwtClaims:
    sub: str
    tenant_id: str | None = None
    role: str | None = None
    workspace_id: str = "default"
    iss: str = "datapilot"
    exp: int = 0
    iat: int = 0


def _b64u_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64u_decode(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode((text + padding).encode("ascii"))


def issue_jwt(
    *,
    secret: str,
    sub: str,
    tenant_id: str | None = None,
    role: str | None = None,
    workspace_id: str = "default",
    issuer: str = "datapilot",
    ttl_seconds: int = 3600,
    now: int | None = None,
) -> str:
    if not secret:
        raise ValueError("JWT_SECRET 不能为空")
    ts = int(now if now is not None else time.time())
    header = {"alg": "HS256", "typ": "JWT"}
    payload: dict[str, Any] = {
        "sub": sub,
        "iss": issuer,
        "iat": ts,
        "exp": ts + int(ttl_seconds),
        "workspace_id": workspace_id,
    }
    if tenant_id:
        payload["tenant_id"] = tenant_id
    if role:
        payload["role"] = role

    h_b64 = _b64u_encode(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    p_b64 = _b64u_encode(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{h_b64}.{p_b64}".encode("ascii")
    sig = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
    return f"{h_b64}.{p_b64}.{_b64u_encode(sig)}"


def verify_jwt(
    token: str,
    *,
    secret: str,
    expected_issuer: str | None = None,
    now: int | None = None,
) -> JwtClaims:
    if not secret:
        raise JwtError("服务端未配置 JWT_SECRET")
    parts = token.strip().split(".")
    if len(parts) != 3:
        raise JwtError("Bearer Token 格式无效")
    h_b64, p_b64, s_b64 = parts
    try:
        header = json.loads(_b64u_decode(h_b64).decode("utf-8"))
        if header.get("alg") != "HS256":
            raise JwtError(f"不支持的 JWT 算法：{header.get('alg')}")
        signing_input = f"{h_b64}.{p_b64}".encode("ascii")
        expected_sig = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
        actual_sig = _b64u_decode(s_b64)
    except JwtError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise JwtError("Bearer Token 解码失败") from exc

    if not hmac.compare_digest(actual_sig, expected_sig):
        raise JwtError("Bearer Token 签名校验失败")

    try:
        payload = json.loads(_b64u_decode(p_b64).decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        raise JwtError("Bearer Token 载荷解析失败") from exc

    ts = int(now if now is not None else time.time())
    exp = int(payload.get("exp", 0))
    if exp <= ts:
        raise JwtError("Bearer Token 已过期，请重新登录")

    iss = str(payload.get("iss", ""))
    if expected_issuer and iss != expected_issuer:
        raise JwtError("Bearer Token 签发方不匹配")

    sub = str(payload.get("sub", "")).strip()
    if not sub:
        raise JwtError("Bearer Token 缺少用户标识 sub")

    return JwtClaims(
        sub=sub,
        tenant_id=str(payload["tenant_id"]) if payload.get("tenant_id") else None,
        role=str(payload["role"]) if payload.get("role") else None,
        workspace_id=str(payload.get("workspace_id") or "default"),
        iss=iss,
        exp=exp,
        iat=int(payload.get("iat", 0)),
    )


def map_oidc_claims(
    oidc_userinfo: dict[str, Any],
    *,
    default_tenant: str | None = None,
    default_role: str = "analyst",
) -> dict[str, str | None]:
    """将标准 OIDC / 企微 / 钉钉 / 飞书 UserInfo 映射为 DataPilot 身份上下文。"""
    sub = str(
        oidc_userinfo.get("sub")
        or oidc_userinfo.get("userid")
        or oidc_userinfo.get("unionid")
        or oidc_userinfo.get("email")
        or ""
    ).strip()
    if not sub:
        raise JwtError("OIDC 声明缺少有效用户标识")
    tenant = oidc_userinfo.get("tenant_id") or oidc_userinfo.get("org_id") or oidc_userinfo.get("dept") or default_tenant
    roles = oidc_userinfo.get("roles")
    role = oidc_userinfo.get("role") or (roles[0] if isinstance(roles, list) and roles else default_role)
    return {
        "sub": sub,
        "tenant_id": str(tenant) if tenant else None,
        "role": str(role) if role else None,
    }
