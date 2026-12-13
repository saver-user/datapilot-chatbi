# Changelog

本项目遵循语义化版本规范，记录每次对外开源迭代的核心变化。

## [v1.0.0] - 2026-12-13

企业级私有化与商业化能力全面升级（M1–M4），后端测试扩展至 **288 项**全绿，前端 TypeScript 与生产构建全通过。

### 新增（Added）
- **M1 · 控制面与多数据源连接器**
  - 新增 `backend/app/control_plane/` 与 `data/meta_schema.sql`：支持工作空间、数据源配置、访问策略、语义模型、归因规格、反馈与 Golden SQL 的持久化控制面（`memory` / `postgres`）。
  - 新增 `backend/app/connectors/`：内置只读连接器注册表，支持 PostgreSQL、MySQL、Apache Doris、StarRocks、DuckDB，支持 DSN 对称加密存储、脱敏展示、在线连通测试与 Schema 自动内省。
  - 新增 `backend/app/api/control_plane.py`：提供 `/api/admin/*`、`/api/workspaces/*`、`/api/auth/*`、反馈与飞轮审批等管理接口。
- **M1 · 跨方言 AST 强权限与零数据出境**
  - 新增 `backend/app/sql_guard/policy.py` 并升级 `validator.py`：支持多方言 `sqlglot` AST 安全校验、派生表包装式强行级过滤（Row-Level Policy）、敏感列阻断与 `EXPLAIN` 执行代价护栏。
  - 新增 `STRICT_PRIVACY_MODE` 零数据出境模式：查询结果明细不发送给外部大模型，改由本地确定性模板汇总。
- **M2 · 通用归因引擎与语义工作区检索**
  - 新增 `backend/app/attribution/spec.py`、`planner.py`、`engine.py`：支持自定义指标、维度与时间窗口的通用可配置归因分析，跨方言生成有界只读查询并输出结构化证据链。
  - 升级 `backend/app/retrieval/`：支持按工作空间隔离的语义目录检索与高基数模糊值链接。
- **M3 · Golden SQL 数据飞轮与 BI 前端升级**
  - 打通「用户反馈 → 管理台审核 → Golden SQL 入库 → Few-shot 注入」闭环飞轮。
  - 新增 `frontend/components/SmartChart.tsx`（纯 SVG 柱状图/折线图/环形图与自动推荐切换）与 `frontend/components/AdminConsole.tsx`（控制面可视化管理台）。
  - 增强 `ChatWindow`、`AttributionReport`、`SqlResultTable`、`WorkspaceSwitcher`、`MessageBubble`：支持 CSV 导出、工作空间切换与 `?embed=1` 纯净 iframe 门户嵌入模式。
- **M4 · 企业私有化部署与生态集成**
  - 新增 `backend/app/licensing/`：支持离线 License 签发 CLI（`python -m app.licensing.cli issue`）与运行时配额/到期校验。
  - 新增 `backend/app/security/jwt_auth.py`：支持企业 OIDC/SSO 换取短时效 HS256 JWT 及角色/租户权限映射。
  - 新增 `backend/app/session/redis_store.py`：支持基于 Redis 的多副本无状态会话存储（`SESSION_BACKEND=redis`）。
  - 新增 `backend/app/integrations/im_bot.py` 与 `backend/app/api/integrations.py`：支持飞书、钉钉、企业微信机器人 Webhook 接入。
  - 新增 `deploy/k8s/datapilot-deployment.yaml`、`deploy/build_offline_bundle.ps1` 与 [私有化离线部署与商业运维手册](docs/private-deployment.md)。

### 变更（Changed）
- `docker-compose.yml`：数据库初始化自动加载 `00_meta_schema.sql`。
- `.env.example` 与 `backend/app/config.py`：补齐控制面、强行级策略、零数据出境、Redis 会话、JWT、离线 License 与 IM 机器人配置项。
- `backend/pyproject.toml`：新增可选依赖组 `connectors`（`aiomysql`、`duckdb`）与 `enterprise`（`cryptography`）。
- 后端应用版本号更新为 `1.0.0-enterprise`。

### 测试（Testing）
- 新增 6 个里程碑测试模块（`test_m1_*` ~ `test_m4_*`），后端单元测试与集成测试由 255 项增至 **288 项**全部通过。

---

## [v0.2.0] - 2026-12-06

- 企业级可交付改造：多轮会话（LRU+TTL 与指代消解）、API Key/租户鉴权、提示注入拦截、JSONL 审计、Agent 节点级可观测追踪、多阶段 Docker 镜像与 GitHub Actions CI（255 项测试通过）。

## [v0.1.0] - 2026-11-30

- 完成 Text-to-SQL LangGraph 骨架、10 表电商样例库与指标口径层、BM25 + bge-m3 混合检索与值链接、GMV 归因分析、多模态附件与 36 题开发集 + 25 题留出集评测体系。
