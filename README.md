# DataPilot：企业级数据分析 Agent 平台（ChatBI + 归因分析）

业务人员用自然语言提问（"华东区上月 GMV 为什么下降？"），系统理解指标口径，在权限范围内安全查询数据库，生成图表，并多步下钻找原因。

当前阶段：**第 2 周调优完成，第 3 周归因分析待开发**。单轮 Text-to-SQL 链路已打通，
混合检索（BM25 + bge-m3 + RRF + 外键补全）、指标口径层、SQL 自修正与安全校验已就位；
配置大模型时走真实模型，未配置时用规则桩跑通全流程。

评测：36 题开发集 + 25 题独立留出集，执行准确率（EX）见 `eval/README.md`。
留出集在修复口径别名与值链接误判后重新跑分，结果写在 `eval/results/handoff_flash_holdout.json`。

## 目录结构

```
backend/          FastAPI + LangGraph 后端
  app/api/        HTTP 路由（健康检查、SSE 对话）
  app/agent/      LangGraph 状态与节点（意图 → schema 召回 → SQL 生成 → 校验 → 执行 → 回答）
  app/sql_guard/  基于 sqlglot 的 SQL AST 安全校验
  app/retrieval/  Schema 召回（当前为关键词匹配，后续换混合检索）
  app/llm/        OpenAI 兼容的模型客户端（vLLM / DeepSeek / 其他网关）
  app/db/         目标业务库只读连接
  tests/          pytest
mcp_servers/      MCP Server（数据库连接器）
frontend/         Next.js + TypeScript 对话界面（SSE 流式）
data/             业务库建表与样例数据（电商示例）
eval/             评测集与评测脚本（执行准确率 EX）
docs/             架构与路线图
```

## 快速开始

前置：Docker Desktop、Python 3.11+、Node.js 20+。

```powershell
# 1. 复制环境变量
Copy-Item .env.example .env

# 2. 启动 PostgreSQL(pgvector) 与 Redis，自动导入样例业务库
docker compose up -d postgres redis

# 3. 后端
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
uvicorn app.main:app --reload --port 8000

# 4. 前端（新开终端）
cd frontend
npm install
npm run dev
```

打开 http://localhost:3000 提问，例如"每个地区的订单总额是多少"。

运行测试：

```powershell
cd backend
pytest
```

## 配置大模型

在 `.env` 中设置 `LLM_BASE_URL`、`LLM_API_KEY`、`LLM_MODEL`，任何 OpenAI 兼容接口都可以（自部署 vLLM、DeepSeek 等）。不设置时，SQL 生成节点使用规则桩，只能回答少数固定问题，用于联调。

## 路线图

见 [docs/roadmap.md](docs/roadmap.md)，架构见 [docs/architecture.md](docs/architecture.md)。
