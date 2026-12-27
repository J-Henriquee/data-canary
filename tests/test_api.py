"""Testes unitários em memória da API FastAPI usando TestClient e dependency_overrides."""

import importlib
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import BigInteger, MetaData, create_engine, event
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import Engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

api_app_module = importlib.import_module("canary.api.app")
from canary.api import create_app
from canary.api.deps import get_db, get_settings, get_target_connector
from canary.checks import CheckResult
from canary.connectors.base import ColumnInfo, Connector, TableRef
from canary.models import Base, Check
from canary.service import record_check_result


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type: Any, _compiler: Any, **_kw: Any) -> str:
    return "JSON"


@compiles(BigInteger, "sqlite")
def _compile_bigint_sqlite(_type: Any, _compiler: Any, **_kw: Any) -> str:
    return "INTEGER"


def _create_sqlite_engine() -> Engine:
    """Cria engine SQLite em memória compartilhado entre threads para TestClient."""
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def _enable_fk(dbapi_conn: Any, _record: Any) -> None:
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    sqlite_meta = MetaData()
    for table in Base.metadata.sorted_tables:
        cloned = table.to_metadata(sqlite_meta)
        for col in cloned.columns:
            col.server_default = None

    sqlite_meta.create_all(engine)
    return engine


class FakeConnector(Connector):
    """Conector em memória configurável para testes da API sem banco alvo."""

    def __init__(
        self,
        *,
        scalar_value: Any = 308,
        scalar_error: Exception | None = None,
        schema_columns: list[ColumnInfo] | None = None,
    ) -> None:
        self.scalar_value = scalar_value
        self.scalar_error = scalar_error
        self.schema_columns = schema_columns or []

    def list_tables(self, schema: str | None = None) -> list[TableRef]:
        return []

    def get_table_schema(self, schema_name: str, table_name: str) -> list[ColumnInfo]:
        return list(self.schema_columns)

    def execute_scalar(
        self, query: str, params: dict[str, Any] | None = None
    ) -> Any:
        if self.scalar_error is not None:
            raise self.scalar_error
        return self.scalar_value


API_KEY = "test-secret-api-key"
AUTH_HEADERS = {"X-API-Key": API_KEY}


@pytest.fixture
def api_ctx() -> Iterator[dict[str, Any]]:
    """Monta FastAPI + SQLite em memória + dependency_overrides (sem rodar lifespan)."""
    engine = _create_sqlite_engine()
    fake_connector = FakeConnector(scalar_value=308)
    fake_settings = SimpleNamespace(canary_api_key=SecretStr(API_KEY))

    app = create_app()
    app.state.canary_engine = engine
    app.state.target_engine = engine
    app.state.settings = fake_settings

    def _override_db() -> Iterator[Session]:
        with Session(engine) as session:
            yield session

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_settings] = lambda: fake_settings
    app.dependency_overrides[get_target_connector] = lambda: fake_connector

    client = TestClient(app)
    try:
        yield {
            "app": app,
            "client": client,
            "engine": engine,
            "connector": fake_connector,
            "settings": fake_settings,
        }
    finally:
        client.close()
        app.dependency_overrides.clear()
        engine.dispose()


def _create_source_and_asset(
    client: TestClient,
    *,
    source_name: str = "target_db",
    connection_ref: str = "TARGET_DB_RO_URL",
    schema_name: str = "raw",
    table_name: str = "processos_raw",
) -> tuple[dict[str, Any], dict[str, Any]]:
    src = client.post(
        "/sources",
        json={
            "name": source_name,
            "source_type": "postgres",
            "connection_ref": connection_ref,
        },
        headers=AUTH_HEADERS,
    )
    assert src.status_code == 201
    source = src.json()

    ast = client.post(
        "/assets",
        json={
            "source_id": source["id"],
            "schema_name": schema_name,
            "table_name": table_name,
            "owner": "time-dados",
        },
        headers=AUTH_HEADERS,
    )
    assert ast.status_code == 201
    return source, ast.json()


# --- Health (público) ---


def test_health_returns_200_when_both_databases_are_up(
    api_ctx: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        api_app_module,
        "check_engines_health",
        lambda _c, _t: {"canary_db": True, "target_db": True},
    )

    resp = api_ctx["client"].get("/health")

    assert resp.status_code == 200
    assert resp.json() == {
        "status": "ok",
        "canary_db": True,
        "target_db": True,
    }


def test_health_returns_503_when_any_database_is_down(
    api_ctx: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        api_app_module,
        "check_engines_health",
        lambda _c, _t: {"canary_db": True, "target_db": False},
    )

    resp = api_ctx["client"].get("/health")

    assert resp.status_code == 503
    assert resp.json() == {
        "status": "degraded",
        "canary_db": True,
        "target_db": False,
    }


# --- Autenticação X-API-Key ---


def test_api_key_authentication_rules(api_ctx: dict[str, Any]) -> None:
    client: TestClient = api_ctx["client"]

    # Sem header -> 401
    assert client.get("/sources").status_code == 401

    # Chave inválida -> 401
    assert (
        client.get("/sources", headers={"X-API-Key": "chave-errada"}).status_code == 401
    )

    # Chave correta -> 200
    assert client.get("/sources", headers=AUTH_HEADERS).status_code == 200

    # Servidor sem CANARY_API_KEY configurada -> 503
    api_ctx["settings"].canary_api_key = None
    assert client.get("/sources", headers=AUTH_HEADERS).status_code == 503


# --- CRUD /sources ---


def test_sources_crud_and_security_validations(api_ctx: dict[str, Any]) -> None:
    client: TestClient = api_ctx["client"]

    # Rejeita credenciais em texto puro em connection_ref
    bad = client.post(
        "/sources",
        json={
            "name": "src_insegura",
            "connection_ref": "postgresql://user:senha@localhost:5433/target",
        },
        headers=AUTH_HEADERS,
    )
    assert bad.status_code == 422

    # Create
    created = client.post(
        "/sources",
        json={
            "name": "target_db",
            "source_type": "postgres",
            "connection_ref": "TARGET_DB_RO_URL",
        },
        headers=AUTH_HEADERS,
    )
    assert created.status_code == 201
    src = created.json()
    assert src["name"] == "target_db"
    assert src["connection_ref"] == "TARGET_DB_RO_URL"

    # Nome duplicado -> 409
    dup = client.post(
        "/sources",
        json={"name": "target_db", "connection_ref": "TARGET_DB_RO_URL"},
        headers=AUTH_HEADERS,
    )
    assert dup.status_code == 409

    # List & Get
    assert len(client.get("/sources", headers=AUTH_HEADERS).json()) == 1
    assert client.get(f"/sources/{src['id']}", headers=AUTH_HEADERS).status_code == 200
    assert client.get("/sources/9999", headers=AUTH_HEADERS).status_code == 404

    # Patch
    patched = client.patch(
        f"/sources/{src['id']}",
        json={"is_active": False},
        headers=AUTH_HEADERS,
    )
    assert patched.status_code == 200
    assert patched.json()["is_active"] is False

    # Delete
    assert client.delete(f"/sources/{src['id']}", headers=AUTH_HEADERS).status_code == 204
    assert client.get(f"/sources/{src['id']}", headers=AUTH_HEADERS).status_code == 404


# --- CRUD /assets ---


def test_assets_crud_and_filters(api_ctx: dict[str, Any]) -> None:
    client: TestClient = api_ctx["client"]

    # Fonte inexistente -> 404
    missing_src = client.post(
        "/assets",
        json={"source_id": 9999, "schema_name": "raw", "table_name": "x"},
        headers=AUTH_HEADERS,
    )
    assert missing_src.status_code == 404

    s1, a1 = _create_source_and_asset(
        client, source_name="src_1", schema_name="raw", table_name="processos_raw"
    )
    s2, a2 = _create_source_and_asset(
        client, source_name="src_2", schema_name="staging", table_name="processos_stg"
    )

    # Filtro por source_id
    filtered = client.get(
        "/assets", params={"source_id": s1["id"]}, headers=AUTH_HEADERS
    )
    assert filtered.status_code == 200
    assert [item["id"] for item in filtered.json()] == [a1["id"]]

    # Get & 404
    assert client.get(f"/assets/{a2['id']}", headers=AUTH_HEADERS).status_code == 200
    assert client.get("/assets/9999", headers=AUTH_HEADERS).status_code == 404

    # Patch
    updated = client.patch(
        f"/assets/{a1['id']}",
        json={"owner": "juridico"},
        headers=AUTH_HEADERS,
    )
    assert updated.status_code == 200
    assert updated.json()["owner"] == "juridico"

    # Delete
    assert client.delete(f"/assets/{a2['id']}", headers=AUTH_HEADERS).status_code == 204
    assert client.get(f"/assets/{a2['id']}", headers=AUTH_HEADERS).status_code == 404
    assert s2["id"] != s1["id"]


# --- CRUD /checks ---


def test_checks_crud_validation_and_filters(api_ctx: dict[str, Any]) -> None:
    client: TestClient = api_ctx["client"]
    _, asset1 = _create_source_and_asset(
        client, source_name="src_a", schema_name="raw", table_name="processos_raw"
    )
    _, asset2 = _create_source_and_asset(
        client, source_name="src_b", schema_name="mart", table_name="processos_diario"
    )

    # CheckSpec inválido (row_count sem min_rows/max_rows) -> 422
    invalid = client.post(
        "/checks",
        json={
            "asset_id": asset1["id"],
            "name": "chk_invalido",
            "check_type": "row_count",
            "params": {},
        },
        headers=AUTH_HEADERS,
    )
    assert invalid.status_code == 422

    # Check válido 1 (row_count)
    c1 = client.post(
        "/checks",
        json={
            "asset_id": asset1["id"],
            "name": "chk_volume",
            "check_type": "row_count",
            "params": {"min_rows": 100},
        },
        headers=AUTH_HEADERS,
    )
    assert c1.status_code == 201
    chk1 = c1.json()

    # Check válido 2 (null_rate em outro asset)
    c2 = client.post(
        "/checks",
        json={
            "asset_id": asset2["id"],
            "name": "chk_nulos",
            "check_type": "null_rate",
            "column_name": "tribunal",
            "params": {"max_null_pct": 5.0},
        },
        headers=AUTH_HEADERS,
    )
    assert c2.status_code == 201
    chk2 = c2.json()

    # Filtros asset_id e check_type
    by_asset = client.get(
        "/checks", params={"asset_id": asset1["id"]}, headers=AUTH_HEADERS
    )
    assert [c["id"] for c in by_asset.json()] == [chk1["id"]]

    by_type = client.get(
        "/checks", params={"check_type": "null_rate"}, headers=AUTH_HEADERS
    )
    assert [c["id"] for c in by_type.json()] == [chk2["id"]]

    # Get & 404
    assert client.get(f"/checks/{chk1['id']}", headers=AUTH_HEADERS).status_code == 200
    assert client.get("/checks/9999", headers=AUTH_HEADERS).status_code == 404

    # Patch válido e Patch inválido -> 422
    ok_patch = client.patch(
        f"/checks/{chk1['id']}",
        json={"params": {"min_rows": 200, "max_rows": 1000}},
        headers=AUTH_HEADERS,
    )
    assert ok_patch.status_code == 200
    assert ok_patch.json()["params"] == {"min_rows": 200, "max_rows": 1000}

    bad_patch = client.patch(
        f"/checks/{chk1['id']}",
        json={"params": {"min_rows": 500, "max_rows": 100}},
        headers=AUTH_HEADERS,
    )
    assert bad_patch.status_code == 422

    # Delete
    assert client.delete(f"/checks/{chk2['id']}", headers=AUTH_HEADERS).status_code == 204
    assert client.get(f"/checks/{chk2['id']}", headers=AUTH_HEADERS).status_code == 404


# --- POST /checks/{id}/run ---


def test_run_single_check_executes_and_persists_run(api_ctx: dict[str, Any]) -> None:
    client: TestClient = api_ctx["client"]
    _, asset = _create_source_and_asset(client)

    chk = client.post(
        "/checks",
        json={
            "asset_id": asset["id"],
            "name": "chk_volume_run",
            "check_type": "row_count",
            "params": {"min_rows": 100},
        },
        headers=AUTH_HEADERS,
    ).json()

    api_ctx["connector"].scalar_value = 308
    run_resp = client.post(f"/checks/{chk['id']}/run", headers=AUTH_HEADERS)

    assert run_resp.status_code == 201
    run_data = run_resp.json()
    assert run_data["check_id"] == chk["id"]
    assert run_data["status"] == "pass"
    assert run_data["metric_value"] == 308.0
    assert run_data["details"]["measured_value"] == 308


def test_run_single_check_rejects_disallowed_connection_ref(
    api_ctx: dict[str, Any]
) -> None:
    client: TestClient = api_ctx["client"]
    _, asset = _create_source_and_asset(
        client,
        source_name="outra_fonte",
        connection_ref="ARBITRARY_ENV_VAR",
    )

    chk = client.post(
        "/checks",
        json={
            "asset_id": asset["id"],
            "name": "chk_bloqueado",
            "check_type": "row_count",
            "params": {"min_rows": 1},
        },
        headers=AUTH_HEADERS,
    ).json()

    resp = client.post(f"/checks/{chk['id']}/run", headers=AUTH_HEADERS)

    assert resp.status_code == 400
    assert "não permitida" in resp.json()["detail"]


# --- GET /runs (filtros, ordenação DESC e paginação) ---


def test_list_runs_filters_order_and_pagination(api_ctx: dict[str, Any]) -> None:
    client: TestClient = api_ctx["client"]
    engine: Engine = api_ctx["engine"]

    _, asset1 = _create_source_and_asset(
        client, source_name="src_runs_1", schema_name="raw", table_name="t1"
    )
    _, asset2 = _create_source_and_asset(
        client, source_name="src_runs_2", schema_name="raw", table_name="t2"
    )

    chk1 = client.post(
        "/checks",
        json={
            "asset_id": asset1["id"],
            "name": "chk_1",
            "check_type": "row_count",
            "params": {"min_rows": 10},
        },
        headers=AUTH_HEADERS,
    ).json()
    chk2 = client.post(
        "/checks",
        json={
            "asset_id": asset2["id"],
            "name": "chk_2",
            "check_type": "row_count",
            "params": {"min_rows": 10},
        },
        headers=AUTH_HEADERS,
    ).json()

    base_ts = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)
    with Session(engine) as session:
        c1 = session.get(Check, chk1["id"])
        c2 = session.get(Check, chk2["id"])
        assert c1 is not None and c2 is not None

        record_check_result(
            session,
            c1,
            CheckResult("chk_1", "row_count", "pass", 100, 5.0, "ok 1"),
            now=base_ts,
        )
        record_check_result(
            session,
            c1,
            CheckResult("chk_1", "row_count", "fail", 2, 6.0, "fail 2"),
            now=base_ts + timedelta(minutes=10),
        )
        record_check_result(
            session,
            c2,
            CheckResult("chk_2", "row_count", "pass", 200, 4.0, "ok 3"),
            now=base_ts + timedelta(minutes=20),
        )
        session.commit()

    # Ordenação executed_at DESC + paginação
    page1 = client.get(
        "/runs", params={"limit": 2, "offset": 0}, headers=AUTH_HEADERS
    )
    assert page1.status_code == 200
    body1 = page1.json()
    assert body1["total"] == 3
    assert body1["limit"] == 2
    assert body1["offset"] == 0
    assert [item["metric_value"] for item in body1["items"]] == [200.0, 2.0]

    page2 = client.get(
        "/runs", params={"limit": 2, "offset": 2}, headers=AUTH_HEADERS
    )
    assert [item["metric_value"] for item in page2.json()["items"]] == [100.0]

    # Filtros: check_id, asset_id, status
    by_check = client.get(
        "/runs", params={"check_id": chk1["id"]}, headers=AUTH_HEADERS
    ).json()
    assert by_check["total"] == 2

    by_asset = client.get(
        "/runs", params={"asset_id": asset2["id"]}, headers=AUTH_HEADERS
    ).json()
    assert by_asset["total"] == 1
    assert by_asset["items"][0]["check_id"] == chk2["id"]

    by_status = client.get(
        "/runs", params={"status": "fail"}, headers=AUTH_HEADERS
    ).json()
    assert by_status["total"] == 1
    assert by_status["items"][0]["status"] == "fail"

    # Rejeita limit > 100
    too_many = client.get("/runs", params={"limit": 101}, headers=AUTH_HEADERS)
    assert too_many.status_code == 422
