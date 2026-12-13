"""M4 私有化商业封装测试：离线 License 授权与额度拦截、HS256 JWT/RBAC 与飞书/钉钉/企微机器人。"""

from __future__ import annotations

import json
import time
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.control_plane import AccessPolicyRecord, InMemoryControlPlaneRepository, configure_control_plane_repo
from app.licensing import LicenseError, issue_license, verify_license_token
from app.main import app
from app.security.jwt_auth import JwtError, issue_jwt, verify_jwt
from app.session.store import SessionStore


def test_offline_license_issue_verify_tamper_and_expiry() -> None:
    now = 1_765_000_000
    token = issue_license(
        customer="星河集团",
        signing_secret="lic-secret-1",
        days=30,
        max_datasources=5,
        features=("text_to_sql", "attribution", "multi_datasource"),
        now=now,
    )
    info = verify_license_token(token, signing_secret="lic-secret-1", now=now + 100)
    assert info.customer == "星河集团"
    assert info.max_datasources == 5
    assert info.has_feature("attribution")
    assert not info.has_feature("im_bot")

    # 篡改密文必须失败
    tampered = token[:-3] + ("xyz" if not token.endswith("xyz") else "abc")
    with pytest.raises(LicenseError):
        verify_license_token(tampered, signing_secret="lic-secret-1", now=now + 100)

    # 过期必须失败
    with pytest.raises(LicenseError, match="已过期"):
        verify_license_token(token, signing_secret="lic-secret-1", now=now + 31 * 86400)


def test_license_enforces_datasource_quota_via_admin_api(monkeypatch) -> None:
    repo = InMemoryControlPlaneRepository(bootstrap_default=True)
    configure_control_plane_repo(repo)
    secret = "lic-prod-secret"
    # 默认引导已有 1 个数据源，上限设为 1 则新增第 2 个必须被 403 拦截
    token = issue_license(
        customer="限额测试客户",
        signing_secret=secret,
        days=30,
        max_datasources=1,
        features=("multi_datasource",),
    )
    monkeypatch.setattr(settings, "admin_api_key", "adm")
    monkeypatch.setattr(settings, "license_enforced", True)
    monkeypatch.setattr(settings, "license_signing_secret", secret)
    monkeypatch.setattr(settings, "license_key", token)

    try:
        with TestClient(app) as client:
            headers = {"X-Admin-Key": "adm"}
            lic_resp = client.get("/api/admin/license", headers=headers)
            assert lic_resp.status_code == 200
            assert lic_resp.json()["customer"] == "限额测试客户"

            blocked = client.post(
                "/api/admin/datasources",
                headers=headers,
                json={
                    "id": "second-ds",
                    "name": "超额数据源",
                    "dialect": "mysql",
                    "dsn": "mysql://u:p@127.0.0.1:3306/db",
                },
            )
            assert blocked.status_code == 403
            assert "上限" in blocked.json()["detail"]
    finally:
        configure_control_plane_repo(None)


def test_jwt_oidc_token_exchange_and_role_based_access_policy(monkeypatch) -> None:
    repo = InMemoryControlPlaneRepository(bootstrap_default=True)
    configure_control_plane_repo(repo)
    monkeypatch.setattr(settings, "admin_api_key", "adm-jwt")
    monkeypatch.setattr(settings, "jwt_secret", "hs256-super-secret")
    monkeypatch.setattr(settings, "auth_enabled", True)
    monkeypatch.setattr("app.api.chat.get_session_store", lambda: SessionStore())

    # 校验 JWT 过期拦截
    expired = issue_jwt(secret="hs256-super-secret", sub="u1", ttl_seconds=-10)
    with pytest.raises(JwtError, match="过期"):
        verify_jwt(expired, secret="hs256-super-secret")

    captured_kwargs: dict = {}

    async def fake_pipeline(question: str, **kwargs):
        captured_kwargs.update(kwargs)
        return {"answer": "ok", "intent": "data_query", "retrieved_tables": ["orders"]}

    monkeypatch.setattr("app.api.chat.run_pipeline", fake_pipeline)

    try:
        with TestClient(app) as client:
            # 1. 配置按 role 生效的强访问策略
            pol_resp = client.post(
                "/api/admin/policies",
                headers={"X-Admin-Key": "adm-jwt"},
                json={
                    "id": "pol-role-east",
                    "subject_type": "role",
                    "subject_id": "east_manager",
                    "allowed_tables": ["orders"],
                    "row_filters": {"orders": "region_id = 1"},
                },
            )
            assert pol_resp.status_code == 200

            # 2. 模拟 OIDC 网关换取 JWT
            tok_resp = client.post(
                "/api/auth/token",
                headers={"X-Admin-Key": "adm-jwt"},
                json={
                    "userinfo": {
                        "sub": "emp_007",
                        "tenant_id": "corp_a",
                        "roles": ["east_manager"],
                    }
                },
            )
            assert tok_resp.status_code == 200
            jwt_token = tok_resp.json()["access_token"]

            # 3. 携带 Bearer JWT 访问 /api/chat，应自动匹配 role=east_manager 的强权限策略
            chat_resp = client.post(
                "/api/chat",
                headers={"Authorization": f"Bearer {jwt_token}"},
                json={"message": "查询订单总额"},
            )
            assert chat_resp.status_code == 200
            assert "access_policy" in captured_kwargs
            assert captured_kwargs["access_policy"].row_filters == {"orders": "region_id = 1"}
    finally:
        configure_control_plane_repo(None)


def test_im_bot_feishu_dingtalk_wecom_webhooks(monkeypatch) -> None:
    monkeypatch.setattr(settings, "im_bot_verify_token", "im-secret-token")

    fake_run = AsyncMock(
        return_value={"answer": "华东 10 月 GMV 为 142,404.80 元。", "sql": "SELECT 1"}
    )

    with patch("app.api.integrations.run_pipeline", new=fake_run):
        with TestClient(app) as client:
            # 1. 错误 token 拒绝
            unauth = client.post(
                "/api/integrations/im/dingtalk",
                json={"text": {"content": "查GMV"}},
            )
            assert unauth.status_code == 401

            headers = {"X-IM-Token": "im-secret-token"}

            # 2. 飞书 URL 验证握手
            challenge = client.post(
                "/api/integrations/im/feishu",
                headers=headers,
                json={"type": "url_verification", "challenge": "abc-123"},
            )
            assert challenge.status_code == 200
            assert challenge.json() == {"challenge": "abc-123"}

            # 3. 飞书正常问数
            feishu = client.post(
                "/api/integrations/im/feishu",
                headers=headers,
                json={
                    "header": {"tenant_key": "t-feishu"},
                    "event": {
                        "sender": {"sender_id": {"open_id": "ou_1"}},
                        "message": {
                            "chat_id": "oc_1",
                            "content": json.dumps({"text": "@DataPilot 华东10月GMV是多少"}),
                        },
                    },
                },
            )
            assert feishu.status_code == 200
            assert feishu.json()["msg_type"] == "interactive"
            assert "142,404.80" in feishu.json()["card"]["elements"][0]["content"]

            # 4. 钉钉正常问数
            ding = client.post(
                "/api/integrations/im/dingtalk",
                headers=headers,
                json={"text": {"content": "各地区订单额"}, "senderStaffId": "staff1", "conversationId": "c1"},
            )
            assert ding.status_code == 200
            assert ding.json()["msgtype"] == "markdown"

            # 5. 企业微信正常问数
            wecom = client.post(
                "/api/integrations/im/wecom",
                headers=headers,
                json={"text": {"content": "上月销量前五"}, "FromUserName": "u_wc"},
            )
            assert wecom.status_code == 200
            assert wecom.json()["msgtype"] == "markdown"


def test_multi_workspace_list_catalog_and_create_api(monkeypatch) -> None:
    repo = InMemoryControlPlaneRepository(bootstrap_default=True)
    configure_control_plane_repo(repo)
    monkeypatch.setattr(settings, "admin_api_key", "")
    monkeypatch.setattr(settings, "auth_enabled", False)

    try:
        with TestClient(app) as client:
            ws_list = client.get("/api/workspaces")
            assert ws_list.status_code == 200
            ids = {w["id"] for w in ws_list.json()}
            assert {"default", "saas_demo", "finance_demo"}.issubset(ids)

            saas_cat = client.get("/api/workspaces/saas_demo/catalog")
            assert saas_cat.status_code == 200
            assert {t["table"] for t in saas_cat.json()["tables"]} == {
                "accounts",
                "subscriptions",
                "invoices",
            }
            assert any(m["name"] == "ARR" for m in saas_cat.json()["metrics"])

            created = client.post(
                "/api/admin/workspaces",
                json={
                    "id": "supply_chain",
                    "name": "供应链分析空间",
                    "description": "仓储、采购与履约监控",
                    "default_dialect": "doris",
                    "strict_privacy_mode": True,
                },
            )
            assert created.status_code == 200
            assert created.json()["id"] == "supply_chain"

            ws_after = client.get("/api/workspaces").json()
            assert any(w["id"] == "supply_chain" and w["strict_privacy_mode"] for w in ws_after)
    finally:
        configure_control_plane_repo(None)
