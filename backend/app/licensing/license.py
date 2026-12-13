"""私有化商业版离线 License 授权引擎（M4）。

特性：
- 零外部密码学依赖开箱可用（HMAC-SHA256 防篡改签名，格式 `dp-lic-v1.<payload_b64>.<sig_b64>`），
  支持到期时间、最大数据源数、最大用户数与企业模块开关控制；
- 默认 `LICENSE_ENFORCED=false` 时返回社区/演示授权，保证本地开发与既有测试无阻碍运行；
- 开启 `LICENSE_ENFORCED=true` 时严格校验签名与有效期，并在控制面强制执行数据源额度与功能边界。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from dataclasses import dataclass, field
from typing import Any

from app.config import settings

LICENSE_PREFIX = "dp-lic-v1"
DEFAULT_ENTERPRISE_FEATURES = (
    "text_to_sql",
    "attribution",
    "attachments",
    "multi_datasource",
    "im_bot",
    "strict_privacy",
)


class LicenseError(PermissionError):
    """License 缺失、签名无效、已过期或超出授权额度。"""


@dataclass(frozen=True)
class LicenseInfo:
    license_id: str
    customer: str
    edition: str  # community | enterprise
    issued_at: int
    expires_at: int
    max_datasources: int = 10
    max_users: int = 100
    features: tuple[str, ...] = DEFAULT_ENTERPRISE_FEATURES
    enforced: bool = False
    valid: bool = True
    reason: str = ""

    @property
    def days_remaining(self) -> int:
        if self.expires_at <= 0:
            return 9999
        return max(0, int((self.expires_at - time.time()) // 86400))

    def has_feature(self, feature: str) -> bool:
        return "*" in self.features or feature in self.features

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "license_id": self.license_id,
            "customer": self.customer,
            "edition": self.edition,
            "issued_at": self.issued_at,
            "expires_at": self.expires_at,
            "days_remaining": self.days_remaining,
            "max_datasources": self.max_datasources,
            "max_users": self.max_users,
            "features": list(self.features),
            "enforced": self.enforced,
            "valid": self.valid,
            "reason": self.reason,
        }


def _b64_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64_decode(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode((text + padding).encode("ascii"))


def _sign_bytes(data: bytes, secret: str) -> bytes:
    return hmac.new(secret.encode("utf-8"), data, hashlib.sha256).digest()


def issue_license(
    *,
    customer: str,
    signing_secret: str,
    days: int = 365,
    edition: str = "enterprise",
    max_datasources: int = 20,
    max_users: int = 200,
    features: tuple[str, ...] = DEFAULT_ENTERPRISE_FEATURES,
    license_id: str | None = None,
    now: int | None = None,
) -> str:
    """签发离线 License 令牌（供商务/私有化交付使用）。"""
    if not signing_secret:
        raise ValueError("signing_secret 不能为空")
    if days < 1:
        raise ValueError("授权天数必须 >= 1")
    ts = int(now if now is not None else time.time())
    payload = {
        "license_id": license_id or f"LIC-{ts}",
        "customer": customer,
        "edition": edition,
        "issued_at": ts,
        "expires_at": ts + days * 86400,
        "max_datasources": max_datasources,
        "max_users": max_users,
        "features": list(features),
    }
    raw_payload = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
    payload_b64 = _b64_encode(raw_payload)
    sig_b64 = _b64_encode(_sign_bytes(payload_b64.encode("ascii"), signing_secret))
    return f"{LICENSE_PREFIX}.{payload_b64}.{sig_b64}"


def verify_license_token(
    token: str,
    *,
    signing_secret: str,
    now: int | None = None,
) -> LicenseInfo:
    """离线验签并解析 License；任何篡改、格式非法或过期均抛出 LicenseError。"""
    if not token or not token.strip():
        raise LicenseError("未配置离线授权 License")
    if not signing_secret:
        raise LicenseError("未配置 LICENSE_SIGNING_SECRET，无法校验 License")
    parts = token.strip().split(".")
    if len(parts) != 3 or parts[0] != LICENSE_PREFIX:
        raise LicenseError("License 格式无效")
    _, payload_b64, sig_b64 = parts
    try:
        actual_sig = _b64_decode(sig_b64)
        expected_sig = _sign_bytes(payload_b64.encode("ascii"), signing_secret)
    except Exception as exc:  # noqa: BLE001
        raise LicenseError("License 签名解码失败") from exc

    if not hmac.compare_digest(actual_sig, expected_sig):
        raise LicenseError("License 签名校验失败，证书可能被篡改或密钥不匹配")

    try:
        payload = json.loads(_b64_decode(payload_b64).decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        raise LicenseError("License 载荷解析失败") from exc

    ts = int(now if now is not None else time.time())
    expires_at = int(payload.get("expires_at", 0))
    if expires_at <= ts:
        raise LicenseError(f"License 已过期（到期时间戳：{expires_at}），请联系续期")

    return LicenseInfo(
        license_id=str(payload.get("license_id", "unknown")),
        customer=str(payload.get("customer", "未命名客户")),
        edition=str(payload.get("edition", "enterprise")),
        issued_at=int(payload.get("issued_at", 0)),
        expires_at=expires_at,
        max_datasources=int(payload.get("max_datasources", 10)),
        max_users=int(payload.get("max_users", 100)),
        features=tuple(str(f) for f in (payload.get("features") or ())),
        enforced=True,
        valid=True,
    )


def get_active_license() -> LicenseInfo:
    """获取当前实例的生效授权信息；未启用强制授权时返回演示/社区模式授权。"""
    if not settings.license_enforced:
        if settings.license_key and settings.license_signing_secret:
            try:
                return verify_license_token(
                    settings.license_key, signing_secret=settings.license_signing_secret
                )
            except LicenseError as exc:
                return LicenseInfo(
                    license_id="community-fallback",
                    customer="本地演示/社区模式",
                    edition="community",
                    issued_at=0,
                    expires_at=0,
                    enforced=False,
                    valid=False,
                    reason=str(exc),
                )
        return LicenseInfo(
            license_id="community-dev",
            customer="本地演示/未开启强制授权",
            edition="community",
            issued_at=0,
            expires_at=0,
            max_datasources=99,
            max_users=999,
            features=DEFAULT_ENTERPRISE_FEATURES,
            enforced=False,
            valid=True,
        )

    return verify_license_token(
        settings.license_key,
        signing_secret=settings.license_signing_secret,
    )


def enforce_license_feature(feature: str) -> LicenseInfo:
    """检查指定企业功能是否在当前授权范围内；强制模式下不满足直接抛 LicenseError。"""
    info = get_active_license()
    if info.enforced and not info.has_feature(feature):
        raise LicenseError(f"当前授权（{info.edition}）未包含功能模块：{feature}")
    return info
