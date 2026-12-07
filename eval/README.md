# DataPilot 评测说明

本目录用于评测 Text-to-SQL 链路的执行准确率（Execution Accuracy，EX）：
把评测集里的自然语言问题交给后端，比较后端生成 SQL 的执行结果，与人工标注的
`expected_sql` 执行结果是否一致。

## 文件说明

- `eval_set.jsonl`：评测集，每行一个 JSON 对象，字段含义：
  - `id`：样例编号
  - `question`：中文自然语言问题
  - `expected_sql`：人工标注的标准 SQL（基于 `data/schema.sql` + `data/seed.sql` 的样例数据）
  - `alt_expected_sqls`（可选）：同样正确的其他参考 SQL，见下文"输出解读"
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
- `执行准确率 EX`：仅在加 `--with-backend` 且后端可用时计算，按下面的宽松口径判定一致的样例占比。
  - 行数必须相同，忽略行序（TopN 的取舍由 LIMIT / WITH TIES 决定行集合本身）。
  - 期望结果的每一列都要一一对应到实际结果中不同的一列（按取值匹配，不看列名和列顺序），
    投影后逐行逐值相等；实际结果允许多出列（如多带了 ID、名称或中间计数），不允许缺列、多行或少行。
  - 数值按相对/绝对误差 1e-4 比较，兼容 ROUND 到 2 位与不取整；比率四舍五入到 2 位（0.7267 → 0.73）仍判错。
  - 零点的时间戳（DATE_TRUNC 的结果）视为日期，`'YYYY-MM-DD'` 字符串视为日期，`'YYYY-MM'` 视为当月 1 日。
  - 题目可以带 `alt_expected_sqls`（同样正确的其他结果形态，例如"9 月和 10 月分别是多少"的宽表写法、并列名次的不同取舍），
    与任意一个参考答案一致即算对。
- `严格口径 EX`：第 2 周的旧规则，列数、列顺序、取值类型完全一致（数值保留 4 位小数），同样接受 `alt_expected_sqls`，
  用于和历史结果对比。
- `--output 文件.json` 把每题的召回表、SQL、回答、耗时和两种口径的判定写成 JSON；`--timeout` 设置单题超时（默认 300 秒）。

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

## GMV 归因验收

~~~powershell
backend\.venv\Scripts\python.exe eval\eval_attribution.py
~~~

需要已导入 data/seed.sql 的数据库，不需要启动 HTTP 服务或配置模型。脚本核对四地区及全国的订单金额与贡献对平、华东库存/流量线索和未下降时的问题前提，结果写入 eval/results/attribution_acceptance.json。这是五场景样例验收，不能作为独立测试集上的归因准确率。详细边界见 [docs/attribution.md](../docs/attribution.md)。
