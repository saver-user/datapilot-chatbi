"""读取 .env 配置，统一通过 settings 单例访问。"""

from __future__ import annotations

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# 本文件路径：backend/app/config.py -> parents[0]=app, [1]=backend, [2]=项目根目录
BASE_DIR = Path(__file__).resolve().parents[2]
DATA_DIR = BASE_DIR / "data"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=str(BASE_DIR / ".env"), extra="ignore")

    llm_base_url: str = ""
    llm_api_key: str = ""
    llm_model: str = ""

    embedding_base_url: str = "http://localhost:11434"
    embedding_model: str = "bge-m3"

    retrieval_top_k: int = 4
    value_linking_enabled: bool = True

    database_url: str = "postgresql://dp_user:dp_pass@localhost:5432/datapilot"
    redis_url: str = "redis://localhost:6379/0"

    backend_port: int = 8000

    @property
    def schema_description_path(self) -> Path:
        return DATA_DIR / "schema_description.json"

    @property
    def metrics_path(self) -> Path:
        return DATA_DIR / "metrics.json"


settings = Settings()
