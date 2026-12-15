"""FastAPI 应用入口。"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from openai import AsyncOpenAI

from app.api.attachments import UploadLimitMiddleware, router as attachments_router
from app.api.chat import router as chat_router
from app.api.control_plane import auth_router, feedback_router, router as control_plane_router, workspace_router
from app.api.health import router as health_router
from app.api.integrations import router as integrations_router
from app.config import settings
from app.connectors.registry import close_all_connectors
from app.db.connection import close_pool
from app.llm.client import (
    LLM_TIMEOUT_SECONDS,
    configure_llm_client,
    llm_is_configured,
    resolve_llm_api_key,
)
from app.session.store import close_session_store

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """统一管理外部资源：启动时准备复用客户端，退出时优雅释放。"""
    client: AsyncOpenAI | None = None
    if llm_is_configured():
        client = AsyncOpenAI(
            base_url=settings.llm_base_url or None,
            api_key=resolve_llm_api_key(),
            timeout=LLM_TIMEOUT_SECONDS,
        )
        configure_llm_client(client)
        logger.info(
            "模型客户端已初始化：provider=%s model=%s base_url=%s",
            settings.llm_provider,
            settings.llm_model or "default",
            settings.llm_base_url or "default",
        )
    try:
        yield
    finally:
        configure_llm_client(None)
        if client is not None:
            await client.close()
        await close_all_connectors()
        await close_session_store()
        await close_pool()
        logger.info("外部资源已释放")


app = FastAPI(title="DataPilot Backend", version="1.0.0-enterprise", lifespan=lifespan)

app.add_middleware(UploadLimitMiddleware)

_origins = [origin.strip() for origin in settings.cors_origins.split(",") if origin.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(health_router)
app.include_router(chat_router)
app.include_router(attachments_router)
app.include_router(control_plane_router)
app.include_router(workspace_router)
app.include_router(feedback_router)
app.include_router(auth_router)
app.include_router(integrations_router)
