# GitHub 同类项目调研与可借鉴实践

调研日期：2026-12-06。方法：GitHub 仓库检索（按 stars / topic 排序）后精读目标项目 README 与架构说明，
只提炼与 DataPilot 当前阶段相关的工程实践，不照抄功能范围。

## 一、对标项目全景

| 项目 | Stars | 定位 | 架构/功能亮点 | 对 DataPilot 的可借鉴点 |
| --- | ---: | --- | --- | --- |
| [Canner/WrenAI](https://github.com/Canner/WrenAI) | 18.5k | GenBI / 受治理的 Text-to-SQL | 开放语义层（MDL）、20+ 数据源、图表与仪表盘、MCP 集成、context engineering | 语义层与指标口径分离的治理思路；MCP 作为集成面而非直接调用 DB |
| [dataease/SQLBot](https://github.com/dataease/SQLBot) | 7.3k | 中文智能问数（RAG） | 工作空间级资源隔离、细粒度数据权限、术语库/SQL 示例校准、Web 嵌入与 MCP | 多租户边界、术语库与"越问越准"反馈闭环、可嵌入部署 |
| [vanna-ai/vanna](https://github.com/vanna-ai/vanna) | 23.8k（已归档） | RAG Text-to-SQL | 训练数据（DDL/文档/SQL 样例）驱动的检索增强 | RAG 样例库的组织方式；注意其已归档，不宜作为活跃依赖 |
| [sinaptik-ai/pandas-ai](https://github.com/sinaptik-ai/pandas-ai) | 24.0k | 对话式数据分析 | LLM + RAG 统一 SQL/CSV/Parquet 分析 | 多模态数据源的统一抽象 |
| [agno-agi/dash](https://github.com/agno-agi/dash) | 2.3k | 自学习数据 Agent | 六层上下文、自学习循环、双 schema 强制隔离、JWT+RBAC、五类评测 | 最有价值：把"只读"做成工具/系统级约束；知识+学习双系统；分层评测 |
| [Dataherald/dataherald](https://github.com/Dataherald/dataherald) | 3.6k | NL2SQL | RAG + 微调闭环 | SQL 样例反哺微调的数据组织 |
| [OtterMind/Chat2DB](https://github.com/OtterMind/Chat2DB) | 28.4k | 数据库客户端 + AI | 40+ 数据库、MCP、桌面/Web/Docker/CLI 多形态 | 部署形态与 MCP 集成面设计 |

## 二、提炼出的六条工程实践

1. **治理先于生成**：WrenAI / SQLBot 都把语义层、指标口径、术语库放在模型之外。DataPilot 已有 `metrics.json` 与混合检索，
   本轮补上会话上下文与策略注入，让"口径"和"权限"同样外置可审计。
2. **安全是系统约束，不是提示词请求**（Dash）：只读由数据库事务和 AST 校验保证，不靠"请不要写 SQL"。
   DataPilot 已有只读事务 + sqlglot 白名单；本轮补充注入检测、租户上下文与审计留痕。
3. **上下文是数据，记忆是数据**（Dash 六层上下文）：表结构、业务标注、已验证 SQL、学习、运行时上下文分层存储。
   DataPilot 本轮把 `session_id` 从摆设变成真实的多轮会话存储，并做指代消解。
4. **可观测性内建**（Dash tracing / WrenAI 治理面板）：每一步的输入、输出、耗时可查。DataPilot 本轮增加节点级追踪事件。
5. **部署形态要"无聊但可靠"**（Dash 原文：infrastructure is boring on purpose）：Dockerfile + Compose + 健康检查 + CI。
   DataPilot 此前只编排了 Postgres/Redis，本轮补齐应用服务与 CI。
6. **评测要分层**（Dash 五类评测）：准确性、路由、安全、治理、边界。DataPilot 已有 EX 与归因验收，本轮补安全与会话的回归测试。

## 三、明确不照搬的部分

- 不引入 Dash/Agno、WrenAI 等框架替换现有 LangGraph 链路：会破坏已通过的 235 项测试与既有接口契约。
- 不接入 Vanna（已归档）作为运行时依赖，仅参考其 RAG 数据组织。
- 不做 20+ 数据源、仪表盘设计器、Slack 机器人：超出当前"可交付单平台"的边界。
- 行级权限采用"策略注入 + 审计留痕 + 可选强制地区过滤"的渐进方案，并在文档中明确其保证强度，
  不把提示词层面的约束宣称为数据库级强隔离。
