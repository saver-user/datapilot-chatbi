# mcp_servers

DataPilot 的 MCP Server 集合。目前只有一个：`db_connector`，把样例业务库包装成几个 MCP 工具，方便在 Claude Code / Claude Desktop 里直接对数据库做只读探索、查看指标口径，不需要启动整个 backend 服务。

## 工具

- `list_tables()`：返回样例库里全部 10 张业务表（regions、channels、users、products、promotions、orders、order_items、refunds、inventory、daily_traffic）的表名和中文说明，来自 `data/schema_description.json`。
- `describe_table(table_name: str)`：返回一张表的说明和全部字段，每个字段含 `name`、`type`、`description`，有枚举值时带 `values`，有外键时带 `foreign_key`（格式 `表.列`，用来写 JOIN 条件）。表名不存在时返回 `error` 和 `available_tables`。
- `list_metrics()`：返回 `data/metrics.json` 里的指标口径（GMV、订单总额、净销售额、订单量、客单价、退款率、转化率、销量、缺货天数），每条含 `name`、`aliases`、`description`、`sql`、`tables`。
- `query_database(sql: str)`：只读执行一条查询，返回 `{sql, columns, rows, row_count}`，其中 `sql` 是补过 LIMIT 后实际执行的语句。

## query_database 的只读校验

用 sqlglot 解析 SQL AST 后检查，不通过时返回 `{"error": "原因"}`，不会连数据库：

- 只允许单条 `SELECT`，可以带 `WITH`、子查询、`UNION`；多条语句、`INSERT/UPDATE/DELETE/DROP/COPY` 等一律拒绝，`WITH` 里嵌套的 `DELETE ... RETURNING` 也会被拒绝。
- 拒绝 `SELECT INTO`（会建表）和 `FOR UPDATE / FOR SHARE` 行锁。
- 只能访问 `public` schema 下白名单里的业务表，白名单来自 `data/schema_description.json`。`meta.*`（平台向量索引）、`pg_catalog.*`、`information_schema.*` 以及带库名前缀的写法都会被拒绝。`WITH` 定义的临时结果集名和 `generate_series` 允许使用。
- 禁止调用 `pg_*`、`lo_*`、`dblink*`、`set_config`、`current_setting`、`query_to_xml` 等系统函数。
- 没写 `LIMIT` 或 `LIMIT` 超过 200 时改成 `LIMIT 200`。

执行时还会在只读事务里设置 `statement_timeout = 5000` 和 `search_path = public`。

## 独立运行

```powershell
cd mcp_servers
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e .
python db_connector/server.py
```

需要先在根目录 `.env`（或环境变量）里设置 `DATABASE_URL`，默认值和 `docker-compose.yml` 里的样例库账号一致：

```
DATABASE_URL=postgresql://dp_user:dp_pass@localhost:5432/datapilot
```

`list_tables`、`describe_table`、`list_metrics` 只读本地 JSON 文件，数据库没启动时也能用。

## 注册到 Claude Code

在项目的 MCP 配置（例如 `.mcp.json`）里加一项：

```json
{
  "mcpServers": {
    "datapilot-db": {
      "command": "D:\\Claude的项目--企业级数据分析 Agent 平台（ChatBI + 归因分析）\\mcp_servers\\.venv\\Scripts\\python.exe",
      "args": [
        "D:\\Claude的项目--企业级数据分析 Agent 平台（ChatBI + 归因分析）\\mcp_servers\\db_connector\\server.py"
      ]
    }
  }
}
```

注册后可以先让 Claude 调 `list_tables` / `describe_table` / `list_metrics` 了解表结构和口径，再用 `query_database` 跑查询，不需要先启动前后端服务。
