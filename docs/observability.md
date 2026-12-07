# 多轮会话与可观测性

## 一、多轮会话（session_id）

前端 `ChatWindow` 在页面生命周期内生成 `session_id`，"发起新分析"会重置它。
后端 `POST /api/chat` 接收该字段并接入 `app/session/`：

- 进程内 LRU 存储：默认最多 500 个会话、每会话 12 轮、TTL 3600 秒，均可配置。
- 每轮只保存问题 / 回答摘要 / SQL / 命中表 / 意图，不复制原始业务数据。
- `session_id` 只允许字母、数字、下划线、连字符（1-128），非法值返回 400。
- 多副本部署时可替换为 Redis 实现，`SessionStore` 接口保持不变。

指代消解（`app/session/context.py`）是规则驱动的，不调用模型：
- 检测"它 / 这个 / 继续 / 再拆一下"等追问信号；
- 从历史问题提取地区、时间、指标等实体；
- 把压缩后的对话摘要作为 `## 对话历史` 块注入 SQL 生成 prompt，由模型完成真正的消解；
- 无模型（规则桩）模式下，追问回退到最近一条有可执行 SQL 的历史问题。

追问示例：

```
用户：2026年10月华东GMV是多少
助手：195,837.35 元
用户：那按类目再拆一下      ← 命中追问，携带历史地区与时间上下文
```

## 二、节点级追踪（按需开启）

默认 SSE 事件序列保持兼容：`retrieval / sql / result / attribution / answer / error / done`。
请求体加 `"include_trace": true` 时，在最前面多发一条 `trace` 事件：

```json
{"type":"trace","steps":[
  {"node":"intent","duration_ms":0.12,"status":"ok","detail":""},
  {"node":"schema_retrieve","duration_ms":8.4,"status":"ok","detail":""},
  {"node":"generate_sql","duration_ms":412.7,"status":"ok","detail":""}
]}
```

实现要点（`app/observability/tracing.py`）：
- `ContextVar` 隔离每个请求的追踪收集器，天然支持并发；
- 装饰器包裹 LangGraph 节点，记录耗时与成功/失败状态；
- 追踪失败不影响主链路；不开启时零额外开销；
- 前端默认请求追踪，在助手消息下方可展开"Agent 执行追踪 · N 步 / xxx ms"。

## 三、健康检查与资源管理

- `GET /health`：存活探针，Docker Compose 与前端都用它判断后端可用性。
- FastAPI lifespan：启动时创建复用型模型客户端，退出时释放模型客户端与数据库连接池。
- 连接池使用双重检查 + 异步锁，避免并发首请求重复建池。
- 模型客户端由进程级共享，减少每次调用的 TLS 握手开销；未走 lifespan 的测试自动回退到临时客户端。
