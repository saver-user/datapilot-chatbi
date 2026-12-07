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
    api_key_fingerprint: str | None = None


def _parse_api_keys(raw: str) -> dict[str, tuple[str | None, str | None]]:
    """格式：key[:tenant[:user]]，逗号分隔。只存指纹，不保留明文 key。"""
    mapping: dict[str, tuple[str | None, str | None]] = {}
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
        mapping[key] = (tenant, user)
    return mapping


def resolve_auth(api_key: str | None = None, tenant_header: str | None = None) -> AuthContext:
    """解析 API Key 与租户。未启用鉴权时仍接受租户 header 以便策略注入。"""
    tenant = tenant_header.strip() if tenant_header and tenant_header.strip() else None
    if not settings.auth_enabled:
        return AuthContext(authenticated=False, tenant_id=tenant)

    if not api_key:
        raise PermissionError("缺少 API Key")
    keys = _parse_api_keys(settings.api_keys)
    entry = keys.get(api_key)
    if entry is None:
        raise PermissionError("API Key 无效")

    # Key 绑定的租户优先于 header，防止客户端伪造租户越权。
    bound_tenant, bound_user = entry
    effective_tenant = bound_tenant or tenant
    if bound_tenant and tenant and bound_tenant != tenant:
        raise PermissionError("租户标识与 API Key 不匹配")
    # 哈希指纹：即使 Key 很短也不会在审计日志中泄露原文。
    fingerprint = hashlib.sha256(api_key.encode("utf-8")).hexdigest()[:12]
    return AuthContext(
        authenticated=True,
        tenant_id=effective_tenant,
        user_id=bound_user,
        api_key_fingerprint=fingerprint,
    )


def tenant_policy_prompt(tenant_id: str | None) -> str:
    """按租户生成注入到 SQL 生成 prompt 的策略文本。"""
    if not tenant_id or not settings.tenant_regions:
        return ""
    allowed: list[str] = []
    for item in settings.tenant_regions.split(";"):
        if ":" not in item:
            continue
        name, regions = item.split(":", 1)
        if name.strip() == tenant_id:
            allowed = [r.strip() for r in regions.split(",") if r.strip()]
            break
    if not allowed:
        return ""
    region_list = "、".join(allowed)
    return (
        f"## 数据访问策略（租户 {tenant_id}）\n"
        f"当前租户仅可查看 {region_list} 的数据。所有涉及地区的查询都必须把结果限制在这些地区内，"
        "不得输出其他地区的明细或汇总；如用户要求其他地区，直接说明无权限。"
    )
