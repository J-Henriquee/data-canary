"""Testes unitários em memória para a camada de serviço (canary-db) e a CLI Typer."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import BigInteger, MetaData, create_engine, event, func, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import Engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session
from typer.testing import CliRunner

import canary.cli as cli_module
from canary.checks import (
    CheckResult,
    ChecksConfig,
    RowCountCheck,
    SchemaCheck,
    UniquenessCheck,
)
from canary.connectors.base import ColumnInfo, Connector, TableRef
from canary.models import Base, Check, CheckRun, Incident, MonitoredAsset, Source
from canary.service import (
    record_check_result,
    reserve_scheduled_run,
    run_config_and_persist,
    sync_config_to_db,
)


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type: Any, _compiler: Any, **_kw: Any) -> str:
    return "JSON"


@compiles(BigInteger, "sqlite")
def _compile_bigint_sqlite(_type: Any, _compiler: Any, **_kw: Any) -> str:
    return "INTEGER"


def _create_sqlite_canary_engine() -> Engine:
    """Cria engine SQLite em memória adaptando apenas DDL específica do Postgres.

    `Base.metadata` não é alterado: clonamos as tabelas para um `MetaData` temporário
    removendo `server_default` específicos do Postgres (`now()`, `'{}'::jsonb`), enquanto
    mantemos chaves estrangeiras (`PRAGMA foreign_keys = ON`), constraints únicas e
    defaults Python dos modelos ORM reais.
    """
    engine = create_engine("sqlite:///:memory:")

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


@pytest.fixture
def db_session() -> Session:
    engine = _create_sqlite_canary_engine()
    try:
        with Session(engine) as session:
            yield session
    finally:
        engine.dispose()


class FakeConnector(Connector):
    """Conector em memória para testes de serviço e CLI sem banco externo."""

    def __init__(
        self,
        *,
        scalar_value: Any = 300,
        scalar_error: Exception | None = None,
        schema_columns: list[ColumnInfo] | None = None,
    ) -> None:
        self._scalar_value = scalar_value
        self._scalar_error = scalar_error
        self._schema_columns = schema_columns or []

    def list_tables(self, schema: str | None = None) -> list[TableRef]:
        return []

    def get_table_schema(self, schema_name: str, table_name: str) -> list[ColumnInfo]:
        return list(self._schema_columns)

    def execute_scalar(
        self, query: str, params: dict[str, Any] | None = None
    ) -> Any:
        if self._scalar_error is not None:
            raise self._scalar_error
        return self._scalar_value


def _sample_config(min_rows: int = 100) -> ChecksConfig:
    return ChecksConfig(
        checks=[
            RowCountCheck(
                name="raw_processos_row_count",
                schema_name="raw",
                table_name="processos_raw",
                min_rows=min_rows,
            ),
            UniquenessCheck(
                name="raw_processos_numero_uniqueness",
                schema_name="raw",
                table_name="processos_raw",
                column="numero_processo",
            ),
        ]
    )


# --- Testes da camada de persistência (service.py) ---


def test_sync_config_to_db_is_idempotent(db_session: Session) -> None:
    first = sync_config_to_db(db_session, _sample_config(min_rows=100))
    db_session.commit()

    second = sync_config_to_db(db_session, _sample_config(min_rows=200))
    db_session.commit()

    assert db_session.scalar(select(func.count()).select_from(Source)) == 1
    assert db_session.scalar(select(func.count()).select_from(MonitoredAsset)) == 1
    assert db_session.scalar(select(func.count()).select_from(Check)) == 2

    assert first["raw_processos_row_count"].id == second["raw_processos_row_count"].id
    assert second["raw_processos_row_count"].params == {"min_rows": 200}
    assert second["raw_processos_numero_uniqueness"].column_name == "numero_processo"

    source = db_session.scalar(select(Source))
    assert source is not None
    assert source.name == "target_db"
    assert source.connection_ref == "TARGET_DB_RO_URL"


def test_record_check_result_incident_lifecycle(db_session: Session) -> None:
    synced = sync_config_to_db(db_session, _sample_config())
    check_record = synced["raw_processos_numero_uniqueness"]
    t0 = datetime(2026, 12, 26, 18, 0, tzinfo=UTC)

    # 1º fail -> abre 1 incidente
    run1, inc1 = record_check_result(
        db_session,
        check_record,
        CheckResult(
            check_name=check_record.name,
            check_type="uniqueness",
            status="fail",
            measured_value=8,
            duration_ms=14.4,
            message="8 duplicados",
        ),
        now=t0,
    )
    assert run1.status == "fail"
    assert run1.metric_value == 8.0
    assert run1.duration_ms == 14
    assert inc1 is not None
    assert inc1.status == "open"
    assert inc1.trigger_run_id == run1.id
    assert inc1.resolved_at is None

    # 2º fail seguido -> NÃO duplica incidente aberto
    run2, inc2 = record_check_result(
        db_session,
        check_record,
        CheckResult(
            check_name=check_record.name,
            check_type="uniqueness",
            status="fail",
            measured_value=10,
            duration_ms=11.2,
            message="10 duplicados",
        ),
        now=t0 + timedelta(minutes=5),
    )
    assert inc2 is not None
    assert inc2.id == inc1.id
    assert db_session.scalar(select(func.count()).select_from(Incident)) == 1

    # error técnico no meio -> registra em check_runs sem abrir novo nem fechar o aberto
    run3, inc3 = record_check_result(
        db_session,
        check_record,
        CheckResult(
            check_name=check_record.name,
            check_type="uniqueness",
            status="error",
            measured_value=None,
            duration_ms=50.0,
            message="TimeoutError: timeout",
        ),
        now=t0 + timedelta(minutes=10),
    )
    assert run3.status == "error"
    assert inc3 is None
    assert db_session.scalar(select(func.count()).select_from(Incident)) == 1

    # pass seguinte -> resolve o incidente aberto
    t_resolve = t0 + timedelta(minutes=15)
    run4, inc4 = record_check_result(
        db_session,
        check_record,
        CheckResult(
            check_name=check_record.name,
            check_type="uniqueness",
            status="pass",
            measured_value=0,
            duration_ms=9.8,
            message="0 duplicados",
        ),
        now=t_resolve,
    )
    db_session.commit()

    assert run4.status == "pass"
    assert inc4 is not None
    assert inc4.id == inc1.id
    assert inc4.status == "resolved"
    assert inc4.resolved_at is not None
    assert db_session.scalar(select(func.count()).select_from(CheckRun)) == 4
    assert db_session.scalar(select(func.count()).select_from(Incident)) == 1


def test_record_check_result_error_does_not_open_incident(db_session: Session) -> None:
    synced = sync_config_to_db(db_session, _sample_config())
    check_record = synced["raw_processos_row_count"]

    run_record, incident = record_check_result(
        db_session,
        check_record,
        CheckResult(
            check_name=check_record.name,
            check_type="row_count",
            status="error",
            measured_value=None,
            duration_ms=3.1,
            message="RuntimeError: connection refused",
        ),
    )
    db_session.commit()

    assert run_record.status == "error"
    assert run_record.metric_value is None
    assert incident is None
    assert db_session.scalar(select(func.count()).select_from(Incident)) == 0


def test_record_check_result_stores_non_numeric_measured_value_in_details(
    db_session: Session,
) -> None:
    config = ChecksConfig(
        checks=[
            SchemaCheck(
                name="raw_processos_schema",
                schema_name="raw",
                table_name="processos_raw",
                expected_columns={"id": "bigint"},
            )
        ]
    )
    synced = sync_config_to_db(db_session, config)
    check_record = synced["raw_processos_schema"]

    run_record, _ = record_check_result(
        db_session,
        check_record,
        CheckResult(
            check_name=check_record.name,
            check_type="schema",
            status="pass",
            measured_value="ok",
            duration_ms=7.6,
            message="Schema compatível",
        ),
    )
    db_session.commit()

    assert run_record.metric_value is None
    assert run_record.duration_ms == 8
    assert run_record.details == {
        "message": "Schema compatível",
        "measured_value": "ok",
    }


def test_run_config_and_persist_executes_and_commits(db_session: Session) -> None:
    connector = FakeConnector(scalar_value=50)  # falha row_count (min 100) e uniqueness (>0)

    results = run_config_and_persist(
        session=db_session,
        config=_sample_config(min_rows=100),
        connector=connector,
    )

    assert len(results) == 2
    assert all(r.status == "fail" for r in results)
    assert db_session.scalar(select(func.count()).select_from(CheckRun)) == 2
    assert db_session.scalar(select(func.count()).select_from(Incident)) == 2


def test_reserve_scheduled_run_is_idempotent(db_session: Session) -> None:
    synced = sync_config_to_db(db_session, _sample_config())
    check_record = synced["raw_processos_row_count"]

    window_1 = datetime(2027, 1, 1, 21, 0, tzinfo=UTC)
    window_2 = datetime(2027, 1, 1, 22, 0, tzinfo=UTC)

    # 1ª reserva na window_1 vence e cria 1 linha
    first = reserve_scheduled_run(db_session, check_record.id, window_1)
    assert first is not None
    assert first.check_id == check_record.id
    assert first.status == "running"

    # 2ª reserva na mesma window_1 sofre ON CONFLICT DO NOTHING -> None
    duplicate = reserve_scheduled_run(db_session, check_record.id, window_1)
    assert duplicate is None

    # Janela diferente cria nova linha normalmente
    second = reserve_scheduled_run(db_session, check_record.id, window_2)
    assert second is not None
    assert second.id != first.id

    db_session.commit()
    total = db_session.scalar(
        select(func.count())
        .select_from(CheckRun)
        .where(CheckRun.check_id == check_record.id)
    )
    assert total == 2


# --- Testes da CLI Typer (cli.py) ---


def _write_yaml(tmp_path: Path, content: str) -> Path:
    path = tmp_path / "checks.yml"
    path.write_text(content, encoding="utf-8")
    return path


class _DisposableDummyEngine:
    def __init__(self) -> None:
        self.disposed = False

    def dispose(self) -> None:
        self.disposed = True


def _patch_cli_dependencies(
    monkeypatch: pytest.MonkeyPatch,
    connector: FakeConnector,
) -> tuple[Engine, _DisposableDummyEngine]:
    canary_engine = _create_sqlite_canary_engine()
    target_engine = _DisposableDummyEngine()

    monkeypatch.setattr(cli_module, "Settings", lambda: object())
    monkeypatch.setattr(cli_module, "create_canary_engine", lambda _s: canary_engine)
    monkeypatch.setattr(cli_module, "create_target_engine", lambda _s: target_engine)
    monkeypatch.setattr(cli_module, "PostgresConnector", lambda _e: connector)
    return canary_engine, target_engine


def test_cli_run_exits_zero_when_all_checks_pass(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    yaml_path = _write_yaml(
        tmp_path,
        """
checks:
  - name: chk_rows_ok
    type: row_count
    schema_name: raw
    table_name: processos_raw
    min_rows: 10
""",
    )
    _, target_engine = _patch_cli_dependencies(
        monkeypatch, FakeConnector(scalar_value=308)
    )

    runner = CliRunner()
    result = runner.invoke(cli_module.app, ["run", "--config", str(yaml_path)])

    assert result.exit_code == 0
    assert "[PASS ]" in result.output
    assert "chk_rows_ok" in result.output
    assert "pass=1 | fail=0 | error=0" in result.output
    assert target_engine.disposed is True


def test_cli_run_exits_one_when_check_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    yaml_path = _write_yaml(
        tmp_path,
        """
checks:
  - name: chk_rows_fail
    type: row_count
    schema_name: raw
    table_name: processos_raw
    min_rows: 500
""",
    )
    _, target_engine = _patch_cli_dependencies(
        monkeypatch, FakeConnector(scalar_value=10)
    )

    runner = CliRunner()
    result = runner.invoke(cli_module.app, ["run", "--config", str(yaml_path)])

    assert result.exit_code == 1
    assert "[FAIL ]" in result.output
    assert "pass=0 | fail=1 | error=0" in result.output
    assert target_engine.disposed is True


def test_cli_run_exits_one_when_check_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    yaml_path = _write_yaml(
        tmp_path,
        """
checks:
  - name: chk_sql_error
    type: sql
    schema_name: raw
    table_name: processos_raw
    query: SELECT COUNT(*) FROM raw.inexistente
    max_value: 0
""",
    )
    _, target_engine = _patch_cli_dependencies(
        monkeypatch,
        FakeConnector(scalar_error=RuntimeError("relation does not exist")),
    )

    runner = CliRunner()
    result = runner.invoke(cli_module.app, ["run", "--config", str(yaml_path)])

    assert result.exit_code == 1
    assert "[ERROR]" in result.output
    assert "pass=0 | fail=0 | error=1" in result.output
    assert target_engine.disposed is True


def test_cli_run_exits_one_on_missing_or_invalid_yaml(tmp_path: Path) -> None:
    runner = CliRunner()

    missing = runner.invoke(
        cli_module.app, ["run", "--config", str(tmp_path / "missing.yml")]
    )
    assert missing.exit_code == 1
    assert "Erro ao carregar configuração" in missing.output

    bad_yaml = _write_yaml(tmp_path, "checks: [\ninvalid")
    invalid = runner.invoke(cli_module.app, ["run", "--config", str(bad_yaml)])
    assert invalid.exit_code == 1
    assert "Erro ao carregar configuração" in invalid.output
