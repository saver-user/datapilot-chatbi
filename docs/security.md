# 安全与治理

本文档说明 DataPilot 当前的安全边界。设计原则来自 GitHub 调研中对 Dash / SQLBot / WrenAI 的对比：
**真正的约束来自系统与数据库，不来自提示词请求。**

## 一、纵深防御层次

| 层次 | 实现 | 保证强度 |
| --- | --- | --- |
| API 边界 | 可选 API Key 鉴权（`AUTH_ENABLED` / `API_KEYS`）、租户绑定、session_id 格式校验、消息长度限制 | 强（拒绝即拒绝） |
| 输入过滤 | 提示注入规则检测，拦截明显的系统指令篡改与控制符 | 中（规则层，不宣称完备） |
| 语境隔离 | 租户策略注入 SQL 生成 prompt，明确可见地区 | 弱（模型遵循，非强制） |
| SQL 校验 | sqlglot AST：单语句、SELECT/WITH、表白名单、禁危险函数、强制 LIMIT | 强（结构化校验） |
| 数据库执行 | asyncpg 只读事务、语句 5s 超时、归因批次 35s 总超时、REPEATABLE READ 快照 | 强（数据库级强制） |
| 审计留痕 | JSONL 记录问题、SQL、租户、耗时、状态；密钥只存哈希指纹 | 可追溯（旁路，不影响主链路） |

## 二、启用鉴权

默认 `AUTH_ENABLED=false`，便于本地演示。生产环境：

```env
AUTH_ENABLED=true
API_KEYS=demo_key:demo:alice,finance_key:finance:bob
TENANT_REGIONS=demo:华东,华南;finance:全国
```

调用示例：

```bash
curl -N -X POST http://localhost:8001/api/chat \
  -H 'Content-Type: application/json' \
  -H 'X-API-Key: demo_key' \
  -H 'X-Tenant-Id: demo' \
  -d '{"message":"上月华东GMV是多少","session_id":"s-1"}'
```

规则：
- Key 绑定的租户优先于 header；两者不一致直接 401，客户端无法伪造租户。
- 审计日志只记录 `sha256(key)[:12]` 指纹，不记录明文。
- 未启用鉴权时，`tenant_id` 可从请求体或 header 传入，仅用于策略注入与审计。

## 三、租户行级范围的诚实说明

当前实现是**策略注入 + 审计留痕**：模型被明确告知可见地区，审计记录可追责。
它不是数据库级行安全（RLS）。若需要强隔离，应部署为：
1. 每个租户独立的只读数据库角色 / PostgreSQL RLS 策略；或
2. 在 `sql_guard` 中增加强制谓词注入（对事实表追加地区过滤），并配套测试。

在项目文档中不要把当前能力表述为"数据库级权限隔离"。

## 四、提示注入检测的边界

`app/security/injection.py` 拦截：覆盖系统指令、索要系统提示、角色越权、伪造对话控制符、绕过限制。
正常业务问题（如"订单状态为已取消的有哪些"）不受影响，配套测试覆盖两类样本。

它只是纵深防御的一层。即使绕过，攻击者仍受 SQL 白名单与只读事务约束，
最坏情况是在允许的表范围内执行一条只读查询，无法写入或读取文件系统。

## 五、审计记录格式

`logs/audit.jsonl`（可用 `AUDIT_LOG_PATH` 覆盖）每行一条：

```json
{
  "question": "上月华东GMV",
  "session_id": "s-1",
  "tenant_id": "demo",
  "user_id": "alice",
  "intent": "data_query",
  "sql": "SELECT ...",
  "tables": ["orders", "regions"],
  "row_count": 4,
  "duration_ms": 128.4,
  "status": "ok",
  "error": null,
  "ts": 1765000000.0
}
```
