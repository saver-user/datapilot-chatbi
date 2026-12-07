# 架构说明

当前实现：Text-to-SQL 与混合检索、受限 GMV 归因、附件分析、多轮会话、安全治理与按需追踪。

## 请求链路

~~~text
Next.js 对话界面
  → POST /api/chat
      ├ API 边界：API Key 鉴权 / 租户识别 → 提示注入检测 → session_id 校验
      ├ 会话层：读取历史 → 指代消解 → 上下文摘要 + 租户策略
      ↓
  → LangGraph
      ├ intent → attribution（有边界的归因分支）
      └ intent → schema_retrieve → generate_sql ⇄ validate_sql / execute_sql → answer
  → SSE：trace? / retrieval / sql / result / attribution / answer / error / done
  → 旁路：会话摘要写回 + JSONL 审计
~~~

SSE 默认事件序列与 v1 保持一致；`include_trace=true` 时在最前面增加 `trace` 事件。
节点追踪使用 `ContextVar` 隔离请求，不污染 LangGraph 状态契约。

## 模块实现状态

| 模块 | 当前职责与边界 |
| --- | --- |
| `frontend/` | 工作台界面；SSE 事件分发、证据展开、附件上传、会话内多轮追问、Agent 追踪面板 |
| `backend/app/api/` | `/health`、`/api/chat`（SSE）、`/api/chat/files`（附件）；鉴权与注入检测在 `chat.py` |
| `backend/app/agent/` | LangGraph 分流与 SQL 自修正；节点统一包追踪装饰器 |
| `backend/app/attribution/` | 完整自然月 GMV 环比、类目/渠道贡献、库存/流量线索、金额对平 |
| `backend/app/retrieval/` | BM25 + bge-m3/pgvector + RRF + 外键补全、指标口径、值链接与词组保护 |
| `backend/app/llm/` | OpenAI 兼容客户端；lifespan 注入复用实例；多轮上下文与租户策略进入 prompt |
| `backend/app/session/` | 进程内 LRU+TTL 会话、指代消解、上下文摘要（不复制原始业务数据） |
| `backend/app/security/` | 注入检测、API Key/租户、策略注入、JSONL 审计（密钥只存哈希指纹） |
| `backend/app/observability/` | 节点级耗时与状态追踪，按需开启 |
| `backend/app/sql_guard/` | sqlglot AST 只读校验、表白名单、危险函数限制、强制 LIMIT |
| `backend/app/db/` | asyncpg 连接池（双重检查 + 锁）、只读事务、语句 5s 超时、归因 35s 总超时 |
| `mcp_servers/` | MCP 数据库连接器；当前后端直接调用 `app/db/`，未通过 MCP 执行 |
| `data/` | 10 张业务表、样例数据、Schema 描述与指标口径 |
| `eval/` | 36 题开发集、25 题留出集、检索评测与归因验收 |

## 安全边界

纵深防御分层：API 鉴权（强）→ 注入检测（规则层）→ 租户策略注入（模型遵循，非强制）→
SQL AST 白名单（强）→ 数据库只读事务与超时（强）→ 审计留痕（可追溯）。

**租户行级范围目前是策略注入 + 审计，不是数据库级 RLS。** 需要强隔离时应配合
PostgreSQL RLS 或在 `sql_guard` 增加强制谓词注入，详见 [security.md](security.md)。

## 归因可信度

SQL 模板不接受自由 SQL，也不由模型直接生成；只插入日期解析结果与固定枚举地区。
订单金额与类目明细分别聚合，避免重复累加。类目、渠道贡献分别对平；失败、截断、缺可比月份时不输出贡献报告。
库存缺货与流量下降只标作线索，不宣称因果。详见 [attribution.md](attribution.md)。

## 部署与运维

- 多阶段 Dockerfile（Python slim / Node alpine），运行镜像非 root。
- Compose 编排 Postgres(pgvector)、Redis、backend、frontend，含健康检查与依赖顺序。
- CI：后端 pytest、前端 typecheck + build、Compose 配置校验。
- 运行时配置集中在 `.env`，CORS、业务日期、会话容量、鉴权与审计路径均可配。

## 后续迭代

- 会话存储切 Redis 以支持多副本；审计落结构化数据库并接入查询面板。
- 数据库级行安全（RLS）与强制谓词注入；工具调用权限最小化。
- 自适应商品下钻、更多指标与比较窗口；模型路由与 SFT 闭环。
- 真正的逐 token 流式与公开基准评测。
