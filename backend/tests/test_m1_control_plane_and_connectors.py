"""M1 控制面、凭证加密、多数据源连接器、Redis 会话与严格隐私模式测试。"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from app.agent.graph import run_pipeline
from app.config import settings
from app.connectors import (
    ConnectorError,
    ConnectorRegistry,
    DuckDBConnector,
    MySQLConnector,
    PostgresConnector,
    QueryCostError,
    QueryResult,
)
from app.connectors.mysql import parse_mysql_dsn
from app.control_plane import (
    AccessPolicyRecord,
    DataSourceConfig,
    InMemoryControlPlaneRepository,
    SecretBox,
    configure_control_plane_repo,
    mask_dsn,
)
from app.control_plane.crypto import SecretError
from app.main import app
from app.session.redis_store import RedisSessionStore
from app.session.store import SessionStore, SessionTurn
from app.sql_guard import compile_tenant_region_policy


# ---- 1. 凭证加密与 DSN 脱敏 ----


def test_secret_box_roundtrip_randomness_and_tamper_detection() -> None:
    box = SecretBox("super-secret-master-key")
    dsn = "postgresql://readonly:P@ssw0rd!@10.0.0.8:5432/prod_dw"

    c1 = box.encrypt(dsn)
    c2 = box.encrypt(dsn)
    assert c1 != c2  # 随机 salt/nonce
    assert dsn not in c1
    assert box.decrypt(c1) == dsn
    assert box.decrypt(c2) == dsn

    # 篡改密文必须触发完整性失败
    tampered = c1[:-4] + ("AAAA" if not c1.endswith("AAAA") else "BBBB")
    with pytest.raises(SecretError):
        box.decrypt(tampered)

    # 错误主密钥无法解密
    other = SecretBox("wrong-key")
    with pytest.raises(SecretError):
        other.decrypt(c1)

    assert mask_dsn(dsn) == "postgresql://readonly:***@10.0.0.8:5432/prod_dw"


# ---- 2. 控制面仓储 ----


async def test_in_memory_control_plane_bootstraps_and_manages_datasources() -> None:
    repo = InMemoryControlPlaneRepository(bootstrap_default=True)
    workspaces = await repo.list_workspaces()
    assert any(w.id == "default" for w in workspaces)
    assert len(await repo.list_semantic_models("default")) >= 10
    assert len(await repo.list_metrics("default")) >= 5

    box = SecretBox("k")
    new_ds = DataSourceConfig(
        id="mysql-bi",
        workspace_id="default",
        name="MySQL 业务备库",
        dialect="mysql",
        encrypted_dsn=box.encrypt("mysql://ro:pwd@127.0.0.1:3306/shop"),
        is_default=True,
    )
    await repo.upsert_datasource(new_ds)
    default_ds = await repo.get_default_datasource("default")
    assert default_ds is not None and default_ds.id == "mysql-bi"


# ---- 3. 连接器抽象、DSN 解析与 EXPLAIN 成本熔断 ----


def test_mysql_dsn_parsing_and_connector_registry() -> None:
    parsed = parse_mysql_dsn("doris://bi_ro:s%40cret@10.1.2.3:9030/ods_sales")
    assert parsed["host"] == "10.1.2.3"
    assert parsed["port"] == 9030
    assert parsed["user"] == "bi_ro"
    assert parsed["password"] == "s@cret"
    assert parsed["db"] == "ods_sales"

    with pytest.raises(ConnectorError):
        parse_mysql_dsn("http://invalid")


async def test_postgres_connector_explain_cost_blocks_expensive_query() -> None:
    conn = PostgresConnector("postgresql://u:p@localhost:5432/db", max_explain_cost=1000.0)
    plan_json = '[{"Plan": {"Node Type": "Seq Scan", "Total Cost": 25000.5}}]'
    assert PostgresConnector._extract_explain_total_cost(plan_json) == 25000.5

    with patch.object(conn, "explain_cost", new=AsyncMock(return_value=25000.5)):
        with pytest.raises(QueryCostError, match="超过安全上限"):
            await conn.execute_readonly("SELECT * FROM orders")


async def test_connector_registry_caches_and_invalidates() -> None:
    box = SecretBox("reg-key")
    registry = ConnectorRegistry(secret_box=box)
    cfg = DataSourceConfig(
        id="pg-1",
        workspace_id="default",
        name="PG",
        dialect="postgres",
        encrypted_dsn=box.encrypt("postgresql://u:p@localhost:5432/db"),
    )
    c1 = await registry.get(cfg)
    c2 = await registry.get(cfg)
    assert c1 is c2
    assert isinstance(c1, PostgresConnector)

    cfg_mysql = DataSourceConfig(
        id="mysql-1",
        workspace_id="default",
        name="MySQL",
        dialect="mysql",
        encrypted_dsn=box.encrypt("mysql://u:p@localhost:3306/db"),
    )
    cm = await registry.get(cfg_mysql)
    assert isinstance(cm, MySQLConnector)

    cfg_duck = DataSourceConfig(
        id="duck-1",
        workspace_id="default",
        name="Duck",
        dialect="duckdb",
        encrypted_dsn=box.encrypt("duckdb:///:memory:"),
    )
    cd = await registry.get(cfg_duck)
    assert isinstance(cd, DuckDBConnector)
    await registry.close_all()


# ---- 4. Redis 生产级会话存储 ----


class _FakeRedisPipeline:
    def __init__(self, backend: _FakeRedis) -> None:
        self._backend = backend
        self._ops: list = []

    def rpush(self, key: str, value: str) -> None:
        self._ops.append(("rpush", key, value))

    def ltrim(self, key: str, start: int, end: int) -> None:
        self._ops.append(("ltrim", key, start, end))

    def expire(self, key: str, ttl: int) -> None:
        self._ops.append(("expire", key, ttl))

    async def execute(self) -> list:
        for op in self._ops:
            kind = op[0]
            if kind == "rpush":
                self._backend.lists.setdefault(op[1], []).append(op[2])
            elif kind == "ltrim":
                _, key, start, end = op
                items = self._backend.lists.get(key, [])
                if end == -1:
                    self._backend.lists[key] = items[start:]
                else:
                    self._backend.lists[key] = items[start : end + 1]
            elif kind == "expire":
                self._backend.ttls[op[1]] = op[2]
        self._ops.clear()
        return []


class _FakeRedis:
    def __init__(self) -> None:
        self.lists: dict[str, list[str]] = {}
        self.ttls: dict[str, int] = {}

    def pipeline(self, transaction: bool = True) -> _FakeRedisPipeline:
        return _FakeRedisPipeline(self)

    async def lrange(self, key: str, start: int, end: int) -> list[str]:
        items = self.lists.get(key, [])
        return items[start:] if end == -1 else items[start : end + 1]

    async def expire(self, key: str, ttl: int) -> bool:
        self.ttls[key] = ttl
        return True

    async def delete(self, key: str) -> int:
        self.lists.pop(key, None)
        self.ttls.pop(key, None)
        return 1

    async def scan_iter(self, match: str = "*", count: int = 200):
        prefix = match.rstrip("*")
        for k in list(self.lists):
            if k.startswith(prefix):
                yield k


async def test_redis_session_store_appends_trims_and_reads() -> None:
    fake = _FakeRedis()
    store = RedisSessionStore(client=fake, max_turns=2, ttl_seconds=600)
    await store.append("s-1", SessionTurn(question="q1", answer="a1", sql="SELECT 1"))
    await store.append("s-1", SessionTurn(question="q2", answer="a2", sql="SELECT 2"))
    await store.append("s-1", SessionTurn(question="q3", answer="a3", sql="SELECT 3"))

    history = await store.history("s-1")
    assert [t.question for t in history] == ["q2", "q3"]
    assert fake.ttls["datapilot:session:s-1"] == 600

    stats = await store.stats()
    assert stats["backend"] == "redis"
    assert stats["active_sessions"] == 1

    await store.clear("s-1")
    assert await store.history("s-1") == []


# ---- 5. 强权限 + 严格隐私模式端到端主链路 ----


async def test_pipeline_enforces_row_policy_and_strict_privacy_mode(monkeypatch) -> None:
    monkeypatch.setattr(settings, "llm_api_key", "test-key")
    fake_retrieval = SimpleNamespace(
        tables=["orders"],
        metrics=["GMV"],
        context="表 orders",
        scores={"orders": 1.0},
    )
    executed_sqls: list[str] = []

    async def fake_execute(sql: str):
        executed_sqls.append(sql)
        return (["gmv"], [[12345.67]])

    summarize_mock = AsyncMock(return_value="不应被调用")
    policy = compile_tenant_region_policy(["华东"])

    with (
        patch("app.agent.nodes.schema_retrieve.retrieve", new=AsyncMock(return_value=fake_retrieval)),
        patch(
            "app.agent.nodes.generate_sql.generate_sql",
            new=AsyncMock(return_value="SELECT SUM(total_amount) AS gmv FROM orders"),
        ),
        patch("app.agent.nodes.execute_sql.execute_query", new=fake_execute),
        patch("app.agent.nodes.answer.summarize_answer", new=summarize_mock),
    ):
        result = await run_pipeline(
            "查询 GMV",
            access_policy=policy,
            strict_privacy_mode=True,
        )

    assert len(executed_sqls) == 1
    assert "'华东'" in executed_sqls[0]
    assert result["policy_applied"] is True
    assert result["enforced_tables"] == ["orders"]
    # 严格隐私模式：绝不将结果行发回外部 LLM
    summarize_mock.assert_not_awaited()
    assert "严格隐私模式" in result["answer"]
    assert "12345.67" in result["answer"]


# ---- 6. 控制面管理 API 鉴权与功能测试 ----


def test_admin_api_auth_and_datasource_policy_lifecycle(monkeypatch) -> None:
    repo = InMemoryControlPlaneRepository(bootstrap_default=True)
    configure_control_plane_repo(repo)
    monkeypatch.setattr(settings, "admin_api_key", "admin-secret")
    monkeypatch.setattr("app.api.control_plane.get_session_store", lambda: SessionStore())

    try:
        with TestClient(app) as client:
            # 缺少管理密钥应返回 401
            unauth = client.get("/api/admin/workspaces")
            assert unauth.status_code == 401

            headers = {"X-Admin-Key": "admin-secret"}
            status = client.get("/api/admin/system/status", headers=headers)
            assert status.status_code == 200
            assert "postgres" in status.json()["supported_dialects"]

            # 创建加密数据源，响应必须脱敏
            ds_resp = client.post(
                "/api/admin/datasources",
                headers=headers,
                json={
                    "id": "customer-mysql",
                    "name": "客户 MySQL 备库",
                    "dialect": "mysql",
                    "dsn": "mysql://ro_user:TopSecret99@10.0.0.9:3306/erp",
                },
            )
            assert ds_resp.status_code == 200
            body = ds_resp.json()
            assert "TopSecret99" not in body["dsn_masked"]
            assert "***" in body["dsn_masked"]

            # 创建强权限策略
            pol_resp = client.post(
                "/api/admin/policies",
                headers=headers,
                json={
                    "id": "pol-east",
                    "subject_type": "tenant",
                    "subject_id": "east_branch",
                    "allowed_tables": ["orders", "regions"],
                    "row_filters": {"orders": "region_id = 1"},
                    "blocked_columns": {"orders": ["cost_price"]},
                },
            )
            assert pol_resp.status_code == 200
            policies = client.get("/api/admin/policies", headers=headers).json()
            assert any(p["id"] == "pol-east" for p in policies)
    finally:
        configure_control_plane_repo(None)
