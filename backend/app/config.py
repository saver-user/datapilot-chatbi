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

    llm_provider: str = "openai"  # openai | vllm | sglang | ollama
    llm_base_url: str = ""
    llm_api_key: str = ""
    llm_model: str = ""
    # 私有化强约束：开启后禁止将 LLM 请求发往公网地址（仅放行内网/本机/容器服务名）
    llm_require_private_endpoint: bool = False
    # 透传给 vLLM / SGLang 等推理引擎的扩展参数（如 guided_decoding_backend / chat_template_kwargs）
    llm_extra_body: dict = Field(default_factory=dict)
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
    session_backend: str = "memory"  # memory | redis
    session_ttl_seconds: float = Field(default=3600.0, gt=0)
    session_max_turns: int = Field(default=12, ge=1)
    session_max_sessions: int = Field(default=500, ge=1)

    # ---- 私有化商业版控制面与安全增强（M1）----
    # 零数据出境模式：开启后不将查询结果行回传给外部大模型，改用本地确定性摘要。
    strict_privacy_mode: bool = False
    # 开启后将 TENANT_REGIONS 编译为 AST 强行级谓词注入，而不仅是提示词约束。
    enforce_row_level_policy: bool = False
    # 控制面持久化后端：memory | postgres
    control_plane_backend: str = "memory"
    # 数据源凭证加密主密钥；私有化生产环境应显式设置强随机密钥。
    control_plane_master_key: str = ""
    # 默认数据源 SQL 方言：postgres | mysql | duckdb | doris | starrocks | clickhouse
    default_dialect: str = "postgres"
    # 可选 EXPLAIN 总代价熔断阈值；留空不拦截。
    sql_max_explain_cost: float | None = None
    # 控制面管理接口密钥（请求头 X-Admin-Key）；留空时若 auth_enabled=true 则拒绝管理访问。
    admin_api_key: str = ""

    # ---- 私有化商业封装（M4：离线 License / 企业 JWT-SSO / IM 机器人）----
    license_enforced: bool = False
    license_key: str = ""
    license_signing_secret: str = ""
    jwt_secret: str = ""
    jwt_issuer: str = "datapilot"
    jwt_ttl_seconds: int = Field(default=3600, ge=60, le=86400 * 30)
    # 企业 IM Webhook 校验 Token（支持 feishu / dingtalk / wecom）
    im_bot_verify_token: str = ""

    @property
    def schema_description_path(self) -> Path:
        return DATA_DIR / "schema_description.json"

    @property
    def metrics_path(self) -> Path:
        return DATA_DIR / "metrics.json"


settings = Settings()
