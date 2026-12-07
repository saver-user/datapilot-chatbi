"""读取 .env 配置，统一通过 settings 单例访问。"""

from __future__ import annotations

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# 本文件路径：backend/app/config.py -> parents[0]=app, [1]=backend, [2]=项目根目录
BASE_DIR = Path(__file__).resolve().parents[2]
DATA_DIR = BASE_DIR / "data"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=str(BASE_DIR / ".env"), extra="ignore")

    llm_base_url: str = ""
    llm_api_key: str = ""
    llm_model: str = ""
    llm_vision_model: str = ""
    llm_vision_base_url: str = ""
    llm_vision_api_key: str = ""
    llm_vision_timeout_seconds: float = Field(default=240.0, gt=0, le=600)
    llm_vision_extra_body: dict = Field(default_factory=dict)

    embedding_base_url: str = "http://localhost:11434"
    embedding_model: str = "bge-m3"

    retrieval_top_k: int = 4
    value_linking_enabled: bool = True

    database_url: str = "postgresql://dp_user:dp_pass@localhost:5432/datapilot"
    redis_url: str = "redis://localhost:6379/0"

    backend_port: int = 8000

    # ---- 安全与治理 ----
    # 默认关闭鉴权，保证演示开箱即用；生产环境设为 true 并配置 api_keys。
    auth_enabled: bool = False
    # 格式：key[:tenant[:user]]，逗号分隔。密钥只以指纹形式进入审计日志。
    api_keys: str = ""
    # 格式：tenant1:华东,华南;tenant2:华北。用于策略注入。
    tenant_regions: str = ""
    # 审计 JSONL 路径；留空则写入项目根目录 logs/audit.jsonl。
    audit_log_path: str = ""

    # ---- 部署与运行时 ----
    # 逗号分隔的允许来源；生产环境应显式配置，不建议使用通配符。
    cors_origins: str = "http://localhost:3000"
    # 覆盖规则桩的"今天"，留空则使用内置样例数据基准日。
    business_date: str = ""
    session_ttl_seconds: float = Field(default=3600.0, gt=0)
    session_max_turns: int = Field(default=12, ge=1)
    session_max_sessions: int = Field(default=500, ge=1)

    @property
    def schema_description_path(self) -> Path:
        return DATA_DIR / "schema_description.json"

    @property
    def metrics_path(self) -> Path:
        return DATA_DIR / "metrics.json"


settings = Settings()
