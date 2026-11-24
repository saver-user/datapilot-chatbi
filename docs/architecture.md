# 架构说明

本文档描述 DataPilot 的整体架构，并标注每个模块在当前阶段（v1，第 1 周基本框架）
的实现状态：**已实现** / **骨架（简化实现）** / **规划中（后续路线图）**。

## 整体链路

```
┌────────────┐      HTTP POST /api/chat          ┌──────────────────────┐
│  前端       │ ───────────────────────────────▶ │  FastAPI 网关         │
│ Next.js     │                                   │  app/api/             │
│ (SSE 对话)  │ ◀─────────────────────────────── │  - GET  /health        │
└────────────┘   text/event-stream                │  - POST /api/chat      │
                  data: {"type": "sql", ...}      └───────────┬───────────┘
                  data: {"type": "result", ...}               │
                  data: {"type": "answer", ...}                │ 调用
                  data: {"type": "done"}                       ▼
                                                   ┌──────────────────────┐
                                                   │  LangGraph 编排        │
                                                   │  app/agent/            │
                                                   │  状态机节点：           │
                                                   │  1. intent   意图理解   │
                                                   │  2. retrieve schema召回 │
                                                   │  3. generate SQL生成   │
                                                   │  4. guard    安全校验   │
                                                   │  5. execute  只读执行   │
                                                   │  6. answer   自然语言化 │
                                                   └───────────┬───────────┘
                                                               │
                        ┌──────────────────────┬──────────────┼──────────────────────┐
                        ▼                       ▼              ▼                      ▼
              ┌──────────────────┐   ┌──────────────────┐ ┌──────────────┐  ┌──────────────────┐
              │ app/retrieval/    │   │ app/llm/          │ │app/sql_guard/│  │ app/db/            │
              │ Schema 召回       │   │ OpenAI 兼容客户端  │ │sqlglot AST   │  │ 只读数据库连接      │
              │（关键词匹配，       │   │ + 规则桩          │ │安全校验       │  │（psycopg 连接池）   │
              │ 读取              │   │（未配置 LLM_*     │ │（禁止写操作、  │  │                    │
              │ data/schema_      │   │ 环境变量时启用）    │ │强制 LIMIT 等）│  │                    │
              │ description.json）│   │                   │ │              │  │                    │
              └──────────────────┘   └──────────────────┘ └──────┬───────┘  └─────────┬──────────┘
                                                                   │  校验通过的 SQL         │ 执行
                                                                   └────────────────────────┘
                                                                              │
                                                                              ▼
                                                                   ┌──────────────────────┐
                                                                   │  mcp_servers/          │
                                                                   │  MCP Server            │
                                                                   │（数据库连接器，         │
                                                                   │  封装对业务库的只读查询）│
                                                                   └───────────┬───────────┘
                                                                               ▼
                                                                   ┌──────────────────────┐
                                                                   │  PostgreSQL(pgvector)  │
                                                                   │  data/schema.sql       │
                                                                   │  data/seed.sql         │
                                                                   │  （电商样例库）          │
                                                                   └──────────────────────┘
```

## 模块状态一览

| 模块 | 职责 | v1 状态 |
| --- | --- | --- |
| `frontend/`（Next.js） | SSE 对话界面，渲染 sql / result / answer 事件 | 已实现（单轮对话，非逐 token 流式） |
| `backend/app/api/` | `GET /health`、`POST /api/chat`（SSE） | 已实现 |
| `backend/app/agent/` | LangGraph 状态机：意图 → schema 召回 → SQL 生成 → 校验 → 执行 → 回答 | 骨架（单轮，线性链路，无多步下钻/重试循环） |
| `backend/app/retrieval/` | Schema 召回 | 骨架（关键词匹配 `data/schema_description.json`） |
| `backend/app/llm/` | 模型客户端 | 骨架（OpenAI 兼容客户端 + 未配置模型时的规则桩，只覆盖固定问题） |
| `backend/app/sql_guard/` | SQL 安全校验 | 骨架（sqlglot AST 校验：只允许 SELECT、禁止多语句、强制 LIMIT） |
| `backend/app/db/` | 只读数据库连接 | 骨架（psycopg 异步连接池，只执行只读查询） |
| `mcp_servers/` | MCP Server 数据库连接器 | 骨架（最小可用的查询工具） |
| `data/` | 建表 + 样例数据 + schema 描述 | 已实现（electronics 电商样例，覆盖 2 个自然月） |
| `eval/` | 评测集 + 执行准确率（EX）脚本 | 已实现（6-8 题，覆盖规则桩与需要 LLM 的问题） |

## 规划中（后续路线图，详见 [roadmap.md](./roadmap.md)）

以下能力**在 v1 中不存在**，是后续周迭代的内容，不要在当前代码里寻找它们：

- 归因分析多步下钻（指标异常 → 自动拆解维度 → 定位根因）
- 混合检索（向量检索 + 关键词检索）替换当前的纯关键词 Schema 召回
- 扩展到更多业务表、更复杂的 schema
- 模型微调（SFT + GRPO）与多模型路由成本对比
- 行级权限、提示注入防御、SQL 执行沙箱等安全加固
- 评测集扩充，对标 BIRD 等公开 Text-to-SQL benchmark
- 前端追踪面板（可视化每一步 Agent 决策与耗时）
- 真正的逐 token 流式生成（v1 是整条链路跑完后依次发出事件，不是真流式）
