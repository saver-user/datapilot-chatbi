"""vLLM / SGLang 企业级内网私有化推理网关适配、防公网出境校验与健康探针测试。"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.llm import client as llm_client
from app.main import app


class TestPrivateEndpointPolicy:
    @pytest.mark.parametrize(
        "url",
        [
            "http://vllm:8000/v1",
            "http://sglang:30000/v1",
            "http://localhost:8000/v1",
            "http://127.0.0.1:8000/v1",
            "http://10.0.12.8:8000/v1",
            "http://172.18.0.5:8000/v1",
            "http://192.168.1.99:8000/v1",
            "http://vllm.ai.svc.cluster.local:8000/v1",
            "http://llm.corp.internal:8000/v1",
        ],
    )
    def test_accepts_private_and_container_endpoints(self, url: str):
        assert llm_client.is_private_llm_endpoint(url) is True

    @pytest.mark.parametrize(
        "url",
        [
            "",
            "https://api.openai.com/v1",
            "https://api.deepseek.com/v1",
            "https://api.siliconflow.cn/v1",
            "http://8.8.8.8:8000/v1",
            "ftp://127.0.0.1:8000/v1",
        ],
    )
    def test_rejects_public_or_invalid_endpoints(self, url: str):
        assert llm_client.is_private_llm_endpoint(url) is False


@pytest.mark.asyncio
async def test_vllm_provider_works_without_api_key_and_passes_extra_body(monkeypatch):
    monkeypatch.setattr(settings, "llm_provider", "vllm")
    monkeypatch.setattr(settings, "llm_base_url", "http://vllm:8000/v1")
    monkeypatch.setattr(settings, "llm_api_key", "")
    monkeypatch.setattr(settings, "llm_model", "Qwen2.5-14B-Instruct")
    monkeypatch.setattr(settings, "llm_require_private_endpoint", True)
    monkeypatch.setattr(settings, "llm_extra_body", {"chat_template_kwargs": {"enable_thinking": False}})

    assert llm_client.llm_is_configured() is True
    assert llm_client.resolve_llm_api_key() == "EMPTY"

    captured_kwargs: dict = {}

    async def fake_create(**kwargs):
        captured_kwargs.update(kwargs)
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="```sql\nSELECT 1 AS ok\n```"))]
        )

    fake_shared = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=fake_create)))
    llm_client.configure_llm_client(fake_shared)
    try:
        sql = await llm_client.generate_sql("测试问题", "orders(id)")
    finally:
        llm_client.configure_llm_client(None)

    assert sql == "SELECT 1 AS ok"
    assert captured_kwargs["model"] == "Qwen2.5-14B-Instruct"
    assert captured_kwargs["extra_body"] == {"chat_template_kwargs": {"enable_thinking": False}}


@pytest.mark.asyncio
async def test_private_endpoint_guard_blocks_public_url(monkeypatch):
    monkeypatch.setattr(settings, "llm_provider", "vllm")
    monkeypatch.setattr(settings, "llm_base_url", "https://api.openai.com/v1")
    monkeypatch.setattr(settings, "llm_api_key", "sk-test")
    monkeypatch.setattr(settings, "llm_require_private_endpoint", True)

    with pytest.raises(ValueError, match="拦截公网模型地址"):
        await llm_client.generate_sql("测试", "orders(id)")


def test_health_llm_endpoint_probes_vllm_models(monkeypatch):
    monkeypatch.setattr(settings, "llm_provider", "vllm")
    monkeypatch.setattr(settings, "llm_base_url", "http://vllm:8000/v1")
    monkeypatch.setattr(settings, "llm_api_key", "")
    monkeypatch.setattr(settings, "llm_model", "Qwen2.5-14B-Instruct")
    monkeypatch.setattr(settings, "llm_require_private_endpoint", True)

    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {"object": "list", "data": [{"id": "Qwen2.5-14B-Instruct"}]}

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        get = AsyncMock(return_value=FakeResponse())

    monkeypatch.setattr(httpx, "AsyncClient", FakeAsyncClient)

    client = TestClient(app)
    resp = client.get("/health/llm")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["provider"] == "vllm"
    assert body["private_endpoint"] is True
    assert body["reachable"] is True
    assert body["models"] == ["Qwen2.5-14B-Instruct"]


def test_health_llm_blocks_public_probe_when_strict(monkeypatch):
    monkeypatch.setattr(settings, "llm_provider", "openai")
    monkeypatch.setattr(settings, "llm_base_url", "https://api.deepseek.com/v1")
    monkeypatch.setattr(settings, "llm_api_key", "sk-test")
    monkeypatch.setattr(settings, "llm_require_private_endpoint", True)

    client = TestClient(app)
    resp = client.get("/health/llm")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "blocked_public_endpoint"
    assert body["reachable"] is False
