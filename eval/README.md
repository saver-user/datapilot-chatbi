# DataPilot 评测说明

本目录用于评测 Text-to-SQL 链路的执行准确率（Execution Accuracy，EX）：
把评测集里的自然语言问题交给后端，比较后端生成 SQL 的执行结果，与人工标注的
`expected_sql` 执行结果是否一致。

## 文件说明

- `eval_set.jsonl`：评测集，每行一个 JSON 对象，字段含义：
  - `id`：样例编号
  - `question`：中文自然语言问题
  - `expected_sql`：人工标注的标准 SQL（基于 `data/schema.sql` + `data/seed.sql` 的样例数据）
  - `requires_llm`：`true` 表示这道题需要真正的大模型才能回答正确，规则桩大概率答不对；
    `false` 表示规则桩也可能覆盖到（通常是 README 示例或简单的计数/求和问题）
- `run_eval.py`：评测脚本

## 准备工作

1. 启动数据库（在项目根目录执行，注意给带空格的路径加引号）：

   ```powershell
   docker compose up -d postgres
   ```

2. 安装依赖（任选其一）：

   ```powershell
   pip install "psycopg[binary,pool]"
   # 或者直接安装 backend 的依赖，里面已经包含 psycopg
   pip install -e "./backend[dev]"
   ```

3. 复制根目录 `.env.example` 为 `.env` 并确认 `DATABASE_URL` 指向本机的 Postgres。

## 运行方式

只验证评测集里的 `expected_sql` 本身能否在数据库里正确执行（不需要启动后端）：

```powershell
python eval/run_eval.py
```

同时请求本地后端 `/api/chat`，比较后端返回的 SQL 执行结果与标准答案是否一致，
计算执行准确率 EX（需要先启动 backend 服务：`uvicorn app.main:app --port 8000`）：

```powershell
python eval/run_eval.py --with-backend
```

如果后端没有启动，脚本会打印提示"请先启动 backend 服务"，并自动降级为只验证
`expected_sql` 本身，不会因为连不上后端而直接崩溃。

## 输出解读

- `expected_sql 有效性`：评测集里有多少条的 `expected_sql` 能在当前数据库中无报错执行，
  用于检查样例数据和标注 SQL 是否自洽。
- `执行准确率 EX`：仅在加 `--with-backend` 且后端可用时计算，含义是
  "后端生成的 SQL 执行结果" 与 "`expected_sql` 执行结果"（忽略行序）完全一致的样例占比。

## Schema 召回评测

`eval_set.jsonl` 每题还带有 `gold_tables`（写对 SQL 至少需要的表）、`difficulty`（easy/medium/hard）、
`category`（单表查询、多表关联、时间计算、指标口径、子查询/CTE、归因下钻）。`expected_sql` 为 `null`
的题目（开放式归因问题）只参与召回评测，不参与 EX。

先构建向量索引（需要 Postgres 和 Ollama bge-m3），再对比四种召回模式：

```powershell
cd backend
.venv\Scripts\python.exe -m app.retrieval.index_cli
.venv\Scripts\python.exe ..\eval\eval_retrieval.py --verbose
```

输出 keyword（第 1 周基线）/ bm25 / vector / hybrid 的 Recall、完全召回率、精确率、平均表数、平均耗时，
`--verbose` 打印每个模式漏召回的题目。明细 JSON 写到 `eval/results/`（已加入 .gitignore）。

## 后续计划

当前评测集 36 题，仅覆盖单轮 Text-to-SQL。后续会按 [docs/roadmap.md](../docs/roadmap.md)
扩充题量并对齐 BIRD 等公开 Text-to-SQL 评测集的题型分布，同时为归因下钻场景设计多步评测。
