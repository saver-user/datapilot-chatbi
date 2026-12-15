# DataPilot：企业级数据分析 Agent 平台（ChatBI + 归因分析）

[![CI](https://github.com/saver-user/datapilot-chatbi/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/saver-user/datapilot-chatbi/actions/workflows/ci.yml)
![Tests](https://img.shields.io/badge/pytest-307%20passed-2ea44f)
![Holdout EX](https://img.shields.io/badge/Holdout%20EX-25%2F25%20(100%25)-1d4ed8)
![Private LLM](https://img.shields.io/badge/Private%20LLM-vLLM%20%7C%20SGLang%20%7C%20Zero--Exfil-0f766e)
![Stack](https://img.shields.io/badge/Stack-FastAPI%20%C2%B7%20LangGraph%20%C2%B7%20Next.js%2014-334155)

业务人员用自然语言提问（"华东区上月 GMV 为什么下降？"），系统理解指标口径，在受控权限内安全查询数据库，
生成可核查的证据链，并支持多轮追问。

当前状态：**v1.0.0-enterprise** —— 覆盖 **Text-to-SQL + 混合检索 + 通用归因引擎 + 多数据源控制面 + AST 强行级权限 + 内网 vLLM 私有推理零数据出境 + Golden SQL 飞轮 + BI 图表/管理台 + 企业私有化封装（离线部署/K8s/License/SSO-JWT/IM 机器人）**，
后端 **307 项**测试全部通过，前端 TypeScript 与生产构建通过，支持 Docker Compose、vLLM GPU 叠加编排、Kubernetes 与断网离线交付包部署。

## 界面预览

| 智能问数工作台（支持多模态附件与连续追问） | 企业分析总览与工作空间 |
| :---: | :---: |
| ![DataPilot 智能问数](docs/images/datapilot-chatbi.png) | ![DataPilot 分析总览](docs/images/datapilot-workbench.png) |

## 系统架构

```mermaid
flowchart LR
    UI["Next.js 14 前端<br/>SSE 流式对话 / SmartChart / AdminConsole"] --> API["FastAPI 网关<br/>SSO-JWT / 注入拦截 / Redis 多副本会话"]
    API --> G["LangGraph 状态图<br/>意图分流 → Schema 召回 → SQL 自修正(≤2次) → 归因汇总"]
    G --> R["混合检索与语义目录<br/>BM25 + bge-m3/pgvector + RRF + 值链接 + Golden SQL"]
    G --> AST["sqlglot 跨方言 AST 安全层<br/>白名单 / 派生表强行级过滤 / 敏感列阻断 / EXPLAIN 护栏"]
    G --> LLM["私有化模型网关<br/>内网 vLLM(Prefix Caching) / SGLang / 零数据出境校验"]
    AST --> DB[("多数据源只读连接器<br/>PG / MySQL / Doris / StarRocks / DuckDB")]
```

## 核心能力

- **自然语言问数**：LangGraph 编排（意图 → Schema 召回 → SQL 生成 → AST 校验 → 只读执行 → 总结），
  校验/执行失败自动修正最多 2 次；支持 `STRICT_PRIVACY_MODE` 零数据出境模式（查询结果明细不回传外部大模型）与 `LLM_REQUIRE_PRIVATE_ENDPOINT` 内网地址强校验，配套 `docker-compose.vllm.yml` 一键接入内网 vLLM GPU 推理（开启 `--enable-prefix-caching`）及 `/health/llm` 探针。
- **语义工作区与混合检索**：多工作空间隔离，jieba/BM25 + bge-m3/pgvector + RRF 融合 + 外键 JOIN 补全 + 高基数模糊值链接与业务词组保护。
- **多数据源控制面**：支持 PostgreSQL / MySQL / Apache Doris / StarRocks / DuckDB 只读连接器，凭证对称加密存储、在线连通测试与 Schema 自动内省，配套 `meta.*` 控制面元数据表。
- **AST 强安全治理**：跨方言 `sqlglot` AST 白名单校验、派生表包装式强行级过滤（Row-Level Policy）、敏感列阻断、EXPLAIN 执行代价护栏、提示注入拦截、API Key / 企业 SSO HS256 JWT 鉴权与 JSONL 审计留痕。
- **通用可信归因**：从固定 GMV 归因升级为可配置的通用归因引擎（自定义指标、多维度下钻、多窗口环比/同比），同一只读快照内有界查询，金额对平、零分母处理、数据缺口提示，区分数值贡献与相关性线索。
- **Golden SQL 数据飞轮**：支持问答反馈收集、管理台审核入库与 Few-shot 自动注入，持续提升业务 SQL 准确率。
- **前端 BI 与管理体验**：Next.js 14 SSE 流式对话、纯 SVG 智能图表（柱状图/折线图/环形图/表格切换与 CSV 导出）、归因证据链、Agent 节点级耗时追踪、控制面管理台（`AdminConsole`）以及 `?embed=1` 纯净 iframe 门户嵌入模式。
- **多模态附件与多轮会话**：支持 CSV/XLSX/PDF/DOCX/TXT/图片（拖拽、粘贴、OCR 与视觉识图）；多轮会话支持进程内 LRU+TTL 与 **Redis 多副本无状态存储**，追问自动携带历史上下文与指代消解。
- **企业私有化封装**：离线 License 签发 CLI 与运行时校验、飞书/钉钉/企业微信机器人 Webhook 接入、Kubernetes 生产清单、断网离线交付包构建脚本与 GitHub Actions CI。

## 目录结构

```
backend/             FastAPI + LangGraph 后端
  app/agent/         状态图与节点（含零数据出境汇总与流式事件）
  app/api/           对话、附件、控制面管理、鉴权、反馈与 IM 回调路由
  app/retrieval/     多工作区混合检索（BM25 + 向量 + RRF + 值链接）
  app/connectors/    [新] 只读多数据源连接器（PG / MySQL / Doris / StarRocks / DuckDB）
  app/control_plane/ [新] 控制面模型、仓储与凭证加密存储
  app/sql_guard/     跨方言 sqlglot AST 校验与强行级/列级权限改写
  app/attribution/   通用可配置归因引擎（spec / planner / engine）
  app/attachments/   文件解析与 OCR
  app/session/       多轮会话与指代消解（Memory / Redis 多副本）
  app/security/      API Key / SSO-JWT 鉴权、注入检测、审计
  app/licensing/     [新] 离线 License 签发 CLI 与校验
  app/integrations/  [新] 飞书 / 钉钉 / 企业微信机器人接入
  app/observability/ 节点级耗时追踪
  tests/             pytest（288 项）
frontend/            Next.js 14 + TypeScript（SSE 对话、SmartChart、AdminConsole、iframe 嵌入）
mcp_servers/         MCP 数据库连接器
data/                控制面元数据表（meta_schema.sql）+ 10 张业务样例表与指标口径
deploy/              [新] Kubernetes 部署清单与断网离线交付包构建脚本
eval/                36 题开发集 + 25 题留出集 + 归因验收
docs/                架构、路线图、安全、可观测性、私有化运维手册、交付清单
```

## 快速开始

### 方式 A：Docker Compose 一键部署（推荐）

```bash
cp .env.example .env
docker compose up -d --build
```

- 前端：http://localhost:3000
- 后端：http://localhost:8001/health
- 数据库：localhost:5432（dp_user / dp_pass / datapilot）

### 方式 B：本地开发

前置：Python 3.11+、Node.js 20+、Docker Desktop（仅数据库）。

```powershell
Copy-Item .env.example .env
docker compose up -d postgres redis
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
uvicorn app.main:app --reload --port 8000

# 新终端
cd frontend
npm install
npm run dev
```

未配置 `LLM_API_KEY` 时只能用规则桩回答少数示例问题；配置任意 OpenAI 兼容接口后走真实模型。

## 验证

```bash
# 后端
cd backend && pytest -q

# 前端
cd frontend && npx tsc --noEmit && npm run build

# 归因样例验收
backend\.venv\Scripts\python.exe eval\eval_attribution.py
```

## 配置要点

| 变量 | 作用 | 默认 |
| --- | --- | --- |
| `LLM_BASE_URL` / `LLM_API_KEY` / `LLM_MODEL` | 文本模型 | 空（规则桩） |
| `LLM_VISION_*` | 视觉模型，支持独立地址与密钥 | 空（OCR） |
| `EMBEDDING_BASE_URL` / `EMBEDDING_MODEL` | 向量检索，不可用时退化 BM25 | Ollama / bge-m3 |
| `DATABASE_URL` / `REDIS_URL` | 业务库与缓存 | 本地 |
| `CORS_ORIGINS` | 允许的前端来源 | `http://localhost:3000` |
| `AUTH_ENABLED` / `API_KEYS` / `TENANT_REGIONS` | 鉴权与租户策略 | 关闭 |
| `ENFORCE_ROW_LEVEL_POLICY` / `STRICT_PRIVACY_MODE` | AST 强行级权限改写 / 零数据出境模式 | 关闭 |
| `CONTROL_PLANE_BACKEND` / `CONTROL_PLANE_MASTER_KEY` / `ADMIN_API_KEY` | 控制面存储、凭证加密主密钥与管理端密钥 | `memory` / 空 |
| `DEFAULT_DIALECT` / `SQL_MAX_EXPLAIN_COST` | 默认 SQL 方言与 EXPLAIN 代价上限 | `postgres` / 空 |
| `SESSION_BACKEND` / `SESSION_TTL_SECONDS` / `SESSION_MAX_TURNS` | 会话存储（`memory`/`redis`）、时效与轮数 | `memory` / 3600 / 12 |
| `JWT_SECRET` / `LICENSE_ENFORCED` / `IM_BOT_VERIFY_TOKEN` | 企业 SSO-JWT、离线 License 与 IM 机器人校验 | 关闭 / 空 |
| `AUDIT_LOG_PATH` | 审计 JSONL 路径 | `logs/audit.jsonl` |

完整说明见 [私有化离线部署与商业运维手册](docs/private-deployment.md)、[安全与治理](docs/security.md)、[多轮会话与可观测性](docs/observability.md)。

## 文档索引

- [架构说明](docs/architecture.md) · [路线图](docs/roadmap.md) · [变更日志](CHANGELOG.md)
- [私有化离线部署与商业运维手册](docs/private-deployment.md)
- [GitHub 同类项目调研](docs/github-research.md)
- [归因能力边界](docs/attribution.md) · [附件能力](docs/attachments.md)
- [安全与治理](docs/security.md) · [多轮会话与可观测性](docs/observability.md)
- [最终交付清单与简历亮点](docs/DELIVERY.md)
- [从 Croli 恢复的项目交接](docs/handoff.md)
