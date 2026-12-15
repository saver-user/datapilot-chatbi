"""健康检查路由。"""

from __future__ import annotations

from fastapi import APIRouter

from app.llm.client import probe_llm_backend

router = APIRouter()


@router.get("/health")
async def health() -> dict:
    """存活检查，供运维 / 前端探测后端是否可用。"""
    return {"status": "ok"}


@router.get("/health/llm")
async def health_llm() -> dict:
    """探测内网私有化模型推理引擎（vLLM / SGLang / Ollama）就绪状态与已加载模型列表。"""
    return await probe_llm_backend()
