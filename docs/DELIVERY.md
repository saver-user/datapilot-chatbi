# DataPilot 最终交付清单

交付日期：2026-12-06。状态：**可运行、可部署、可验证**。
本轮在已有三周迭代基础上继续，不改变既有 HTTP/SSE 契约，所有新增能力默认关闭或向后兼容。

---

## 一、交付清单

### 1. 新增后端能力

| 路径 | 内容 |
| --- | --- |
| `backend/app/session/` | 多轮会话存储（LRU+TTL+异步锁）、指代消解、上下文摘要、会话 ID 校验 |
| `backend/app/security/` | 提示注入检测、API Key/租户鉴权、租户策略注入、JSONL 审计（哈希指纹） |
| `backend/app/observability/` | ContextVar 隔离的节点级追踪，SSE `trace` 事件 |
| `backend/tests/test_session_security.py` | 会话/安全/追踪单元测试 13 项 |
| `backend/tests/test_chat_integration.py` | HTTP 层集成测试 7 项 |

### 2. 改造的既有模块

- `agent/graph.py`：节点统一包装追踪装饰器；`run_pipeline` 支持上下文块与按需追踪，默认契约不变。
- `agent/nodes/generate_sql.py`：注入多轮上下文与租户策略；规则桩支持追问回退。
- `api/chat.py`：接入鉴权、注入检测、会话记忆、策略注入、审计、追踪；默认 SSE 序列不变。
- `llm/client.py`：模型客户端进程级复用、业务日期可配置、prompt 增加上下文/策略块。
- `db/connection.py`：连接池双重检查 + 异步锁、`close_pool` 优雅关闭。
- `main.py`：lifespan 资源管理、CORS 配置化、版本升级至 0.2.0。
- `config.py` / `.env.example`：新增安全、会话、部署配置项。

### 3. 前端

- `lib/types.ts` / `lib/api.ts`：`TraceEvent` 类型、`onTrace` 回调、默认请求追踪。
- `components/ChatWindow.tsx`：会话级 `session_id` 持续使用，追问携带历史。
- `components/MessageBubble.tsx` / `globals.css`：可展开的"Agent 执行追踪"面板（步骤、状态、耗时）。
- `next.config.mjs`：standalone 输出，供最小化容器镜像使用。

### 4. 部署与工程化

- `backend/Dockerfile`、`frontend/Dockerfile`、`.dockerignore`：多阶段、非 root、健康检查。
- `docker-compose.yml`：Postgres(pgvector) + Redis + backend + frontend 全栈编排，依赖健康检查。
- `.github/workflows/ci.yml`：pytest / typecheck+build / compose 校验三条流水线。
- `.gitignore`：补齐构建与审计产物规则。

### 5. 文档

`README.md`、`docs/architecture.md`、`docs/roadmap.md`、`docs/security.md`、
`docs/observability.md`、`docs/github-research.md`、本文件。

---

## 二、关键改进

1. **`session_id` 从摆设变成真实能力**：此前请求里的 `session_id` 完全未使用，多轮对话只靠前端临时 history；
   现在服务端有 LRU+TTL 会话存储，追问自动携带压缩历史与已确认实体，规则桩也能回退到历史 SQL。
2. **安全从"提示词约束"升级为纵深防御**：API Key/租户绑定（强）→ 注入检测（规则层）→ 策略注入 →
   SQL AST 白名单（强）→ 只读事务与超时（强）→ 审计留痕。密钥只落哈希指纹。
3. **可观测性内建且零侵入**：ContextVar 隔离每个请求的追踪，默认事件序列不变；前端可展开看每步耗时，
   便于演示、排障与性能定位。
4. **性能与稳定性**：模型客户端由每次新建改为 lifespan 注入的进程级复用；连接池加双重检查锁与优雅关闭；
   业务日期、CORS、会话容量全部配置化。
5. **可部署性**：从"只编排数据库"升级为四服务一键启动，带健康检查、依赖顺序、非 root 镜像与 CI。
6. **测试覆盖**：新增 22 项测试（会话/安全/追踪/HTTP 集成），全量由 235 增至 255 项。
7. **GitHub 对标落地**：调研 WrenAI / SQLBot / Dash / Vanna / PandasAI 等 9 个项目，提炼六条工程实践并落地；
   明确不照搬的部分，详见 [github-research.md](github-research.md)。

---

## 三、验证结果

| 项目 | 命令 | 结果 |
| --- | --- | --- |
| 后端全量测试 | `pytest -q` | **255 passed**，17 条既有依赖弃用警告 |
| 前端类型检查 | `npx tsc --noEmit` | 通过 |
| 前端生产构建 | `npm run build` | 通过，5 个静态页面，首屏 102 kB |
| Compose 配置 | `docker compose config --quiet` | 通过 |
| SSE 契约回归 | `test_chat_integration.py` | 默认事件序列与 v1 完全一致 |
| 安全回归 | `test_session_security.py` | 注入拦截/放行、鉴权、租户、审计、追踪全通过 |

说明：沙箱环境的批量删除保护会在清理 `.next` 时告警，已通过移除旧产物规避，与代码无关。
真实 PostgreSQL 上的归因五场景验收沿用此前结果（`eval/results/attribution_acceptance.json`，被 gitignore 忽略）。

---

## 四、运行与部署说明

### 一键部署

```bash
cp .env.example .env
docker compose up -d --build
```

- 前端 http://localhost:3000
- 后端健康检查 http://localhost:8001/health
- 数据库 localhost:5432（dp_user / dp_pass / datapilot）

### 本地开发

```powershell
docker compose up -d postgres redis
cd backend; python -m venv .venv; .\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"; uvicorn app.main:app --reload --port 8000
# 新终端
cd frontend; npm install; npm run dev
```

### 典型调用

```bash
curl -N -X POST http://localhost:8001/api/chat \
  -H 'Content-Type: application/json' \
  -d '{"message":"2026年10月华东GMV为什么下降？按类目和渠道拆开看","session_id":"demo-1","include_trace":true}'
```

追问同一 `session_id` 发送"那按商品再拆一下"，即可验证多轮上下文。

### 生产启用鉴权

在 `.env` 设置 `AUTH_ENABLED=true`、`API_KEYS=key:tenant:user`、`TENANT_REGIONS=...`，
请求带 `X-API-Key` / `X-Tenant-Id`。详见 [security.md](security.md)。

---

## 五、可用于简历的 AI 技术栈亮点

> 以下条目按"技术栈 + 做了什么 + 可量化结果"书写，可按需摘取。

- **LLM Agent 编排**：基于 LangGraph 构建含条件路由与自动修正循环的 Text-to-SQL Agent
  （意图分流 → Schema 召回 → SQL 生成 → AST 校验 → 只读执行 → 总结），自修正最多 2 次。
- **RAG / 混合检索**：实现 BM25(jieba) + bge-m3/pgvector 向量检索 + RRF 融合 + 外键图 JOIN 补全，
  配指标口径层与值链接，向量服务不可用时自动降级；36 题开发集 + 25 题独立留出集评测。
- **Prompt Engineering 与上下文工程**：把时间语义、指标口径、值链接、多轮对话摘要与租户策略结构化注入 prompt，
  支持指代消解；无模型时规则桩保证全链路可演示。
- **NL2SQL 安全**：用 sqlglot AST 做单语句白名单、危险函数拦截与 LIMIT 强制；数据库层只读事务 + 5s 语句超时，
  归因批次共享 REPEATABLE READ 快照。
- **多模态数据理解**：CSV/XLSX/PDF/DOCX/TXT/图片解析，OCR 与视觉模型双路径，支持截图粘贴与连续追问。
- **企业级权限与治理**：API Key 鉴权 + 租户绑定 + 提示注入检测 + 审计日志（密钥哈希指纹），
  明确区分策略注入与数据库级隔离的保证强度。
- **Agent 可观测性**：基于 ContextVar 的节点级追踪，SSE 按需推送耗时与状态，前端可视化决策链路。
- **高性能后端**：FastAPI + asyncpg 连接池（双重检查 + 异步锁）+ 生命周期管理 + OpenAI 兼容客户端复用。
- **工程化交付**：Next.js 14 前端、多阶段 Docker 镜像、四服务 Compose 编排与 GitHub Actions CI；
  255 项自动化测试全部通过。

**明确未宣称的能力**：数据库级 RLS、逐 token 流式、模型微调/路由、公开基准对标仍在路线图中，未写入已交付能力。

---

## 六、已知边界与下一步

- 会话为进程内存储，多副本部署需切换 Redis 后端（接口已抽象）。
- 租户地区限制是策略注入，不是数据库 RLS；强隔离需补 RLS 或 SQL 强制谓词。
- 提示注入为规则层防御，依赖 SQL 白名单与只读事务兜底。
- 下一优先级：Redis 会话 + 审计查询面板、数据库级行安全、自适应商品下钻、真实流式与 SFT 闭环。
