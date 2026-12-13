# 路线图

按周推进，每周在前一周骨架基础上扩展，不回头推翻已有接口契约
（详见根目录 README.md 中的 HTTP 接口契约）。

## 第 1 周：基本框架（已完成）

- 打通单轮 Text-to-SQL 链路骨架：前端 SSE 对话 → FastAPI 网关 → LangGraph 编排
  （意图 → schema 召回 → SQL 生成 → sqlglot 安全校验 → 只读执行 → 自然语言回答）
- 未配置大模型（`LLM_BASE_URL` 等留空）时，SQL 生成节点使用规则桩，覆盖少量固定问题，
  保证前后端联调时全流程可跑通
- 落地电商样例数据库（`data/schema.sql` + `data/seed.sql`）与 Schema 描述
  （`data/schema_description.json`，供关键词召回使用）
- 搭建最小评测集与执行准确率（EX）评测脚本（`eval/`）
- Docker Compose 一键启动 PostgreSQL(pgvector) + Redis

## 第 2 周：混合检索 + 扩展表（已完成）

- Schema 召回从纯关键词匹配升级为混合检索（jieba/BM25 + bge-m3/pgvector + RRF 融合 + 外键图补全 JOIN 路径）
- 业务库扩展到 10 张表（促销活动、退款、库存、流量等），覆盖更复杂的真实场景
- 结构化指标口径层 `data/metrics.json`（别名、SQL 片段、按商品/类目拆分的明细口径），
  覆盖 GMV、净销售额、订单量、客单价、退款率、转化率、销量、缺货天数
- 值链接：`eval` 到的维度取值写入 prompt，避免模型猜枚举值；保护词组机制排除
  「折扣力度」中的「折扣」这类伪枚举命中
- SQL 自修正与执行校验升级；36 题评测集 `eval/eval_set.jsonl` + 25 题独立留出集
  `eval/holdout_set.jsonl`，用留出集数字避免对评测集过拟合
- 接入 DeepSeek（flash / v4-pro），完成两模型准确率与时延对比，默认模型设为 `deepseek-flash`

## 第 3 周：归因分析多步下钻（首轮已实现，继续迭代）

- 已实现：LangGraph 归因分支，完整自然月 GMV 环比 → 类目/渠道贡献 → 库存/流量线索 → 附查询证据的报告
- 已实现：6 查询预算、只读一致性快照、金额对平、失败停止、数据覆盖提示；前端展示步骤证据
- 待开发：依据证据自适应下钻到商品，扩展指标与比较窗口
- 待开发：多轮对话中的上下文追问（"那华东具体是哪个品类下降？"）
- 详细边界和验收方式见 [attribution.md](attribution.md)

## 第 3 周补充交付（本轮完成，2026-12-06）

- 已实现：`session_id` 接入进程内 LRU+TTL 会话存储，追问携带上下文摘要与指代消解。
- 已实现：可选 API Key 鉴权与租户绑定、提示注入拦截、租户策略注入、JSONL 审计（密钥哈希指纹）。
- 已实现：按需开启的 Agent 节点级追踪（SSE `trace` 事件 + 前端面板）。
- 已实现：LLM 客户端复用、连接池并发保护、lifespan 优雅关闭、CORS/业务日期可配置。
- 已实现：多阶段 Dockerfile、完整 Compose 编排、健康检查、GitHub Actions CI。
- 已实现：会话/安全/集成测试 22 项，后端合计 255 项通过。
- 详细边界见 [security.md](security.md)、[observability.md](observability.md)、[github-research.md](github-research.md)。

## 第 4 周：评测集扩充，对标 BIRD

- 在现有 36 题开发集 + 25 题留出集基础上继续扩充，覆盖更广的题型分布（嵌套查询、聚合、多表关联、时间窗口等）
- 参考 BIRD 等公开 Text-to-SQL benchmark 的评测方法完善执行准确率（EX）与
  精确匹配（EM）等指标

## 第 5 周：模型微调与模型路由

- 基于积累的问答日志做 SFT（监督微调），并探索 GRPO 等强化学习方法提升 SQL 生成质量
- 引入多模型路由：按问题复杂度选择不同规模/成本的模型，做成本与准确率的对比分析

## 第 6 周：安全加固

- 行级权限（按用户角色限制可见的地区/数据范围）—— 本轮已做策略注入 + 审计版本，数据库级 RLS 仍待开发
- 提示注入防御（识别并拒绝试图篡改系统指令的输入）—— 本轮已完成规则层拦截
- SQL 执行沙箱（资源限额、超时控制、审计日志）—— 本轮已补齐审计，限额与超时原有机制保留

## 第 7 周：前端打磨与追踪面板

- 优化对话界面交互细节（加载态、错误提示、图表展示）
- 新增 Agent 决策追踪面板，可视化每一步节点的输入/输出与耗时，便于调试与演示

## v1.0.0 企业级私有化与商业化升级（已完成，2026-12-13）

- **M1 · 控制面与强权限**：落地 `meta.*` 控制面元数据表与加密仓储、多数据源只读连接器（PG / MySQL / Doris / StarRocks / DuckDB）、跨方言 `sqlglot` AST 强行级过滤与敏感列阻断、EXPLAIN 代价上限及 `STRICT_PRIVACY_MODE` 零数据出境模式。
- **M2 · 通用归因与语义工作区**：归因引擎升级为自定义指标/维度/窗口的通用可配置架构，混合检索与值链接支持按工作空间隔离。
- **M3 · 数据飞轮与 BI 前端**：打通「反馈 → 审核 → Golden SQL Few-shot 注入」飞轮；前端新增纯 SVG 智能图表（`SmartChart`）、CSV 导出、控制面管理台（`AdminConsole`）及 `?embed=1` iframe 门户嵌入。
- **M4 · 私有化封装与运维**：新增 Redis 多副本会话、SSO/HS256 JWT、离线 License 签发 CLI 与校验、飞书/钉钉/企业微信机器人 Webhook、K8s 部署清单与断网离线交付包脚本，后端测试增至 288 项全通过。
- 详见 [私有化离线部署与商业运维手册](private-deployment.md) 与 [CHANGELOG.md](../CHANGELOG.md)。
