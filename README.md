# DataPilot：企业级数据分析 Agent 平台（ChatBI + 归因分析）

业务人员用自然语言提问（"华东区上月 GMV 为什么下降？"），系统理解指标口径，在受控权限内安全查询数据库，
生成可核查的证据链，并支持多轮追问。

当前状态：**Text-to-SQL + 混合检索 + GMV 归因 + 附件分析 + 多轮会话 + 安全治理 + 可观测追踪**，
后端 255 项测试通过，前端 TypeScript 与生产构建通过，提供一键 Docker Compose 部署。

## 核心能力

- **自然语言问数**：LangGraph 编排（意图 → Schema 召回 → SQL 生成 → AST 校验 → 只读执行 → 总结），
  校验/执行失败自动修正最多 2 次；未配置大模型时用规则桩跑通全流程。
- **混合 Schema 检索**：jieba/BM25 + bge-m3/pgvector + RRF 融合 + 外键 JOIN 补全 + 值链接与业务词组保护。
- **可信归因**：完整自然月 GMV 环比 → 类目/渠道贡献 → 库存/流量线索，同一只读快照内最多 6 条查询，
  金额对平、零分母处理、数据缺口提示，区分数值贡献与相关性线索。
- **多模态附件**：CSV/XLSX/PDF/DOCX/TXT/图片，支持拖拽、截图粘贴、OCR 与视觉识图、连续追问。
- **多轮会话**（新增）：`session_id` 接入进程内 LRU+TTL 存储，追问自动携带历史上下文与指代消解。
- **安全治理**（新增）：可选 API Key 鉴权与租户绑定、提示注入拦截、租户策略注入、JSONL 审计留痕。
- **可观测性**（新增）：按需开启的 Agent 节点级耗时追踪，前端可展开查看。
- **生产工程化**（新增）：多阶段 Docker 镜像、完整 Compose 编排、健康检查、CI（pytest + typecheck + build）。

## 目录结构

```
backend/          FastAPI + LangGraph 后端
  app/agent/      状态图与节点
  app/retrieval/  混合检索（BM25 + 向量 + RRF + 值链接）
  app/sql_guard/  sqlglot AST 安全校验
  app/attribution/ 有边界的 GMV 归因分析
  app/attachments/ 文件解析与 OCR
  app/session/    [新] 多轮会话与指代消解
  app/security/   [新] 鉴权、注入检测、审计
  app/observability/ [新] 节点追踪
  tests/          pytest（255 项）
frontend/         Next.js 14 + TypeScript（SSE 流式界面）
mcp_servers/      MCP 数据库连接器
data/             10 张业务表、样例数据、Schema 描述与指标口径
eval/             36 题开发集 + 25 题留出集 + 归因验收
docs/             架构、路线图、安全、可观测性、GitHub 调研、交付清单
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
| `SESSION_TTL_SECONDS` / `SESSION_MAX_TURNS` | 会话容量与时效 | 3600 / 12 |
| `AUDIT_LOG_PATH` | 审计 JSONL 路径 | `logs/audit.jsonl` |

完整说明见 [安全与治理](docs/security.md)、[多轮会话与可观测性](docs/observability.md)。

## 文档索引

- [架构说明](docs/architecture.md) · [路线图](docs/roadmap.md)
- [GitHub 同类项目调研](docs/github-research.md)
- [归因能力边界](docs/attribution.md) · [附件能力](docs/attachments.md)
- [安全与治理](docs/security.md) · [多轮会话与可观测性](docs/observability.md)
- [最终交付清单与简历亮点](docs/DELIVERY.md)
- [从 Croli 恢复的项目交接](docs/handoff.md)
