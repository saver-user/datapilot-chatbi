# DataPilot Enterprise 私有化离线部署与商业运维手册

本文档面向企业客户 IT 运维与实施团队，覆盖离线部署、安全治理、离线 License 授权、企业 SSO/IM 接入与多数据源配置。

---

## 一、 架构与零外网依赖说明

控制面与运行时栈保持极简 4 组件，无额外重运维中间件：
- **PostgreSQL 16（`pgvector` + `pg_trgm`）**：控制面元数据（`meta.*` 8 张表）、向量检索与高基数模糊实体链接。
- **Redis 7**：多副本无状态会话存储（`SESSION_BACKEND=redis`）。
- **Backend（FastAPI + LangGraph）**：只读连接器（PG / MySQL / Doris / StarRocks / DuckDB）、跨方言 `sqlglot` AST 强权限改写引擎、通用归因引擎与 Golden SQL 飞轮。
- **Frontend（Next.js 14）**：智能问数、纯 SVG BI 图表与 CSV 导出、归因证据链、控制面管理台与 `?embed=1` 纯净 iframe 嵌入模式。

### 零数据出境与内网 vLLM GPU 私有化推理（推荐金融/国企/大厂启用）
在 `.env` 中开启 `STRICT_PRIVACY_MODE=true` 与 `LLM_REQUIRE_PRIVATE_ENDPOINT=true`：
1. 仅将脱敏后的表结构与指标口径发给内网私有推理服务（`vLLM` / `SGLang`），代码层硬拦截任何公网 `LLM_BASE_URL`；
2. SQL 在客户内网执行；
3. **查询结果明细绝不回传给外部大模型**，直接由本地确定性模板 + 前端表格/图表呈现。

一键启动 **PostgreSQL + Redis + Backend + Frontend + vLLM GPU 推理引擎**：
```bash
# 将本地权重挂载到 ./models（无需联网下载），默认开启 --enable-prefix-caching 复用 Schema 前缀
docker compose -f docker-compose.yml -f docker-compose.vllm.yml up -d
# 验证内网推理引擎就绪状态与已加载模型
curl -s http://localhost:8001/health/llm
```

---

## 二、 离线交付打包与内网安装

### 1. 在出包机生成离线交付包
```powershell
.\deploy\build_offline_bundle.ps1 -Version 1.0.0
```
产物位于 `dist\datapilot-offline-bundle\`（含 `images.tar`、`docker-compose.yml`、`.env.prod.example`、`data\meta_schema.sql`）。

### 2. 在客户内网加载启动
```bash
docker load -i images.tar
cp .env.prod.example .env
# 编辑 .env：填写控制面主密钥、ADMIN_API_KEY、JWT_SECRET、离线 License 与内网模型地址
docker compose up -d
```
K8s 生产集群可直接修改并应用 `deploy/k8s/datapilot-deployment.yaml`。

---

## 三、 离线 License 签发与校验

### 签发客户证书（交付侧执行）
```bash
cd backend
python -m app.licensing.cli issue \
  --customer "星河集团" \
  --days 365 \
  --max-datasources 20 \
  --max-users 200 \
  --secret "<LICENSE_SIGNING_SECRET>"
```

### 校验与启用
在客户 `.env` 中设置：
```env
LICENSE_ENFORCED=true
LICENSE_SIGNING_SECRET=<同签发密钥>
LICENSE_KEY=dp-lic-v1.<...>
```
可通过控制面管理台或 `GET /api/admin/license` 实时核查到期天数、授权模块与数据源配额。

---

## 四、 企业 SSO / JWT 身份与强行级权限

1. 企业 OIDC / 企微 / 钉钉 / 飞书网关完成单点登录后，调用 `POST /api/auth/token`（携带 `X-Admin-Key`）将 `userinfo` 换取短时效 HS256 JWT；
2. 客户端请求 `/api/chat` 携带 `Authorization: Bearer <token>`；
3. 后端自动提取 `user_id / role / tenant_id`，按 `user > role > tenant` 优先级加载控制面 `meta.access_policies`，通过 `sqlglot` AST 派生表包装强制执行行级过滤与敏感列阻断。

---

## 五、 企微 / 钉钉 / 飞书机器人与 iframe 门户嵌入

- **IM Webhook 地址**：
  - 飞书：`POST /api/integrations/im/feishu`（内置 `url_verification` 握手）
  - 钉钉：`POST /api/integrations/im/dingtalk`
  - 企业微信：`POST /api/integrations/im/wecom`
  - 建议配置 `IM_BOT_VERIFY_TOKEN`，校验请求头 `X-IM-Token` 或回调体 `token`。
- **现有 BI / ERP 门户嵌入**：
  ```html
  <iframe src="https://datapilot.internal.corp/?embed=1" width="100%" height="760" frameborder="0"></iframe>
  ```
