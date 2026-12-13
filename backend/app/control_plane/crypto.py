"""数据源凭证对称加密工具。

设计取舍（面向私有化离线交付）：
- 若环境安装了 cryptography，支持 Fernet（AES-128-CBC + HMAC-SHA256，前缀 "fernet:"）；
- 未安装额外密码学依赖时，回退到标准库实现的 Encrypt-then-MAC：
  PBKDF2-HMAC-SHA256 派生加密密钥与认证密钥 + 随机 16 字节 nonce 的 SHA-256 计数流加密 + HMAC-SHA256 防篡改（前缀 "v1:"）。
- 主密钥为空时仅允许本地开发模式使用临时派生密钥并记录警告；生产环境应通过 CONTROL_PLANE_MASTER_KEY 显式注入。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import os
from urllib.parse import urlsplit, urlunsplit

logger = logging.getLogger(__name__)

try:  # pragma: no cover - 可选依赖
    from cryptography.fernet import Fernet, InvalidToken as _FernetInvalidToken
except ImportError:  # pragma: no cover
    Fernet = None  # type: ignore[assignment]
    _FernetInvalidToken = Exception


class SecretError(ValueError):
    """密文损坏、密钥不匹配或格式非法。"""


def _derive_key_material(master_key: str, *, salt: bytes, length: int = 64) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", master_key.encode("utf-8"), salt, 100_000, dklen=length)


def _keystream(enc_key: bytes, nonce: bytes, length: int) -> bytes:
    blocks: list[bytes] = []
    counter = 0
    produced = 0
    while produced < length:
        block = hashlib.sha256(enc_key + nonce + counter.to_bytes(4, "big")).digest()
        blocks.append(block)
        produced += len(block)
        counter += 1
    return b"".join(blocks)[:length]


class SecretBox:
    """凭证加解密器：支持 fernet 与标准库 v1 两种格式。"""

    def __init__(self, master_key: str) -> None:
        if not master_key:
            raise ValueError("master_key 不能为空")
        self._master_key = master_key
        self._fernet = None
        if Fernet is not None:
            raw = hashlib.sha256(master_key.encode("utf-8")).digest()
            self._fernet = Fernet(base64.urlsafe_b64encode(raw))

    def encrypt(self, plaintext: str) -> str:
        raw = plaintext.encode("utf-8")
        if self._fernet is not None:
            token = self._fernet.encrypt(raw).decode("ascii")
            return f"fernet:{token}"

        salt = os.urandom(16)
        nonce = os.urandom(16)
        material = _derive_key_material(self._master_key, salt=salt, length=64)
        enc_key, mac_key = material[:32], material[32:]
        stream = _keystream(enc_key, nonce, len(raw))
        ciphertext = bytes(a ^ b for a, b in zip(raw, stream, strict=True))
        body = salt + nonce + ciphertext
        tag = hmac.new(mac_key, body, hashlib.sha256).digest()
        encoded = base64.urlsafe_b64encode(body + tag).decode("ascii")
        return f"v1:{encoded}"

    def decrypt(self, token: str) -> str:
        if token.startswith("fernet:"):
            if self._fernet is None:
                raise SecretError("当前环境未安装 cryptography，无法解密 fernet 凭证")
            try:
                return self._fernet.decrypt(token[7:].encode("ascii")).decode("utf-8")
            except _FernetInvalidToken as exc:
                raise SecretError("凭证解密失败或密钥不匹配") from exc

        if not token.startswith("v1:"):
            raise SecretError("未知的凭证密文格式")
        try:
            payload = base64.urlsafe_b64decode(token[3:].encode("ascii"))
        except Exception as exc:  # noqa: BLE001
            raise SecretError("凭证 Base64 解码失败") from exc
        if len(payload) < 16 + 16 + 32:
            raise SecretError("凭证密文长度非法")
        salt = payload[:16]
        nonce = payload[16:32]
        ciphertext = payload[32:-32]
        tag = payload[-32:]

        material = _derive_key_material(self._master_key, salt=salt, length=64)
        enc_key, mac_key = material[:32], material[32:]
        expected_tag = hmac.new(mac_key, payload[:-32], hashlib.sha256).digest()
        if not hmac.compare_digest(tag, expected_tag):
            raise SecretError("凭证完整性校验失败或密钥不匹配")
        stream = _keystream(enc_key, nonce, len(ciphertext))
        raw = bytes(a ^ b for a, b in zip(ciphertext, stream, strict=True))
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise SecretError("凭证内容解码失败") from exc


def mask_dsn(dsn: str) -> str:
    """对 DSN 中的密码脱敏，仅用于日志和前端展示。"""
    if "://" not in dsn:
        return dsn
    parts = urlsplit(dsn)
    if parts.password is None:
        return dsn
    host = parts.hostname or ""
    if parts.port is not None:
        host = f"{host}:{parts.port}"
    user = parts.username or ""
    netloc = f"{user}:***@{host}" if user else f"***@{host}"
    return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))
