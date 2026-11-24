"""健康检查路由。"""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter()


@router.get("/health")
async def health() -> dict:
    """存活检查，供运维 / 前端探测后端是否可用。"""
    return {"status": "ok"}
