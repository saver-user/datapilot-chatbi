# mcp_servers

DataPilot 的 MCP Server 集合。目前只有一个：`db_connector`，把样例业务库包装成两个 MCP 工具，方便在 Claude Code / Claude Desktop 里直接对数据库做只读探索，不需要启动整个 backend 服务。

## 工具

- `query_database(sql: str)`：只读执行一条 `SELECT` 语句，返回 `{columns, rows, row_count}`（最多返回 200 行）。会拒绝任何非 SELECT 语句、多条语句，以及引用了白名单外表名的查询。白名单来自 `data/schema_description.json`。
- `list_tables()`：返回样例库里所有可查询的表名及中文说明。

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

注册后就可以直接让 Claude 用自然语言查样例库，而不需要先启动前后端服务。
