"""鉴权上下文与租户策略：默认关闭鉴权以保证演示开箱即用，生产可配置启用。

设计取舍（对齐 Dash / SQLBot 的调研结论）：
- 鉴权在 API 边界完成，Agent 链路只消费 AuthContext，不自己解析 header。
- 行级范围目前以"策略注入 + 审计留痕"为主；是否在 SQL 层强制注入过滤由配置控制，
  文档中会明确两种模式的保证强度，不把提示词约束宣称为数据库级隔离。
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from app.config import settings


@dataclass(frozen=True)
class AuthContext:
    authenticated: bool = False
    tenant_id: str | None = None
    user_id: str | None = None
    role: str | None = None
    auth_method: str = "none"  # none | api_key | jwt
    api_key_fingerprint: str | None = None


def _parse_api_keys(raw: str) -> dict[str, tuple[str | None, str | None, str | None]]:
    """格式：key[:tenant[:user[:role]]]，逗号分隔。只存指纹，不保留明文 key。"""
    mapping: dict[str, tuple[str | None, str | None, str | None]] = {}
    for item in raw.split(","):
        item = item.strip()
        if not item:
            continue
        parts = item.split(":")
        key = parts[0].strip()
        if not key:
            continue
        tenant = parts[1].strip() if len(parts) > 1 and parts[1].strip() else None
        user = parts[2].strip() if len(parts) > 2 and parts[2].strip() else None
        role = parts[3].strip() if len(parts) > 3 and parts[3].strip() else None
        mapping[key] = (tenant, user, role)
    return mapping


def _extract_bearer(authorization: str | None) -> str | None:
    if not authorization:
        return None
    parts = authorization.strip().split(None, 1)
    if len(parts) == 2 and parts[0].lower() == "bearer" and parts[1].strip():
        return parts[1].strip()
    return None


def resolve_auth(
    api_key: str | None = None,
    tenant_header: str | None = None,
    *,
    authorization: str | None = None,
) -> AuthContext:
    """解析 Bearer JWT 或 API Key 与租户/角色。未启用鉴权时仍接受租户 header 以便策略注入。"""
    tenant = tenant_header.strip() if tenant_header and tenant_header.strip() else None
    bearer = _extract_bearer(authorization)

    # 1. 优先解析企业 SSO / OIDC 换取的 Bearer JWT
    if bearer and settings.jwt_secret:
        from app.security.jwt_auth import verify_jwt

        claims = verify_jwt(
            bearer,
            secret=settings.jwt_secret,
            expected_issuer=settings.jwt_issuer or None,
        )
        if claims.tenant_id and tenant and claims.tenant_id != tenant:
            raise PermissionError("租户标识与 JWT 声明不匹配")
        return AuthContext(
            authenticated=True,
            tenant_id=claims.tenant_id or tenant,
            user_id=claims.sub,
            role=claims.role,
            auth_method="jwt",
        )

    if not settings.auth_enabled:
        return AuthContext(authenticated=False, tenant_id=tenant)

    if bearer and not settings.jwt_secret:
        raise PermissionError("服务端未配置 JWT_SECRET，无法校验 Bearer Token")

    if not api_key:
        raise PermissionError("缺少 API Key 或 Bearer Token")
    keys = _parse_api_keys(settings.api_keys)
    entry = keys.get(api_key)
    if entry is None:
        raise PermissionError("API Key 无效")

    # Key 绑定的租户优先于 header，防止客户端伪造租户越权。
    bound_tenant, bound_user, bound_role = entry
    effective_tenant = bound_tenant or tenant
    if bound_tenant and tenant and bound_tenant != tenant:
        raise PermissionError("租户标识与 API Key 不匹配")
    # 哈希指纹：即使 Key 很短也不会在审计日志中泄露原文。
    fingerprint = hashlib.sha256(api_key.encode("utf-8")).hexdigest()[:12]
    return AuthContext(
        authenticated=True,
        tenant_id=effective_tenant,
        user_id=bound_user,
        role=bound_role,
        auth_method="api_key",
        api_key_fingerprint=fingerprint,
    )


def tenant_allowed_regions(tenant_id: str | None) -> list[str]:
    """解析 TENANT_REGIONS 中当前租户允许访问的地区列表。"""
    if not tenant_id or not settings.tenant_regions:
        return []
    for item in settings.tenant_regions.split(";"):
        if ":" not in item:
            continue
        name, regions = item.split(":", 1)
        if name.strip() == tenant_id:
            return [r.strip() for r in regions.split(",") if r.strip()]
    return []


def tenant_policy_prompt(tenant_id: str | None) -> str:
    """按租户生成注入到 SQL 生成 prompt 的策略文本。"""
    allowed = tenant_allowed_regions(tenant_id)
    if not allowed:
        return ""
    region_list = "、".join(allowed)
    return (
        f"## 数据访问策略（租户 {tenant_id}）\n"
        f"当前租户仅可查看 {region_list} 的数据。所有涉及地区的查询都必须把结果限制在这些地区内，"
        "不得输出其他地区的明细或汇总；如用户要求其他地区，直接说明无权限。"
    )


async def resolve_access_policy(
    auth: AuthContext,
    *,
    workspace_id: str = "default",
    role: str | None = None,
):
    """解析当前请求应强制执行的 AST 数据访问策略（DataAccessPolicy）。

    优先级：控制面持久化策略（user > role > tenant）> ENFORCE_ROW_LEVEL_POLICY 开关编译的地区策略。
    未配置且未开启强制开关时返回 None，保持既有默认行为。
    """
    from app.control_plane.repository import get_control_plane_repo
    from app.sql_guard.policy import DataAccessPolicy, compile_tenant_region_policy

    repo = get_control_plane_repo()
    lookup_chain: list[tuple[str, str]] = []
    if auth.user_id:
        lookup_chain.append(("user", auth.user_id))
    if role:
        lookup_chain.append(("role", role))
    if auth.tenant_id:
        lookup_chain.append(("tenant", auth.tenant_id))

    for subject_type, subject_id in lookup_chain:
        record = await repo.find_access_policy(
            workspace_id, subject_type=subject_type, subject_id=subject_id
        )
        if record is not None:
            return DataAccessPolicy.from_record(record)

    if settings.enforce_row_level_policy and auth.tenant_id:
        return compile_tenant_region_policy(tenant_allowed_regions(auth.tenant_id))
    return None
