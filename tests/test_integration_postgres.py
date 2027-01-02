"""Testes de integração opcionais contra os containers PostgreSQL reais (canary-db e target-db).

Não rodam no `pytest -v` padrão (filtrado por `addopts = "-m 'not integration'"`).
Para executar com os containers no ar e seed/alembic aplicados:
    .venv/bin/pytest -v -m integration
"""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError, ProgrammingError
from sqlalchemy.orm import Session

from canary.checks import CheckResult
from canary.config import Settings
from canary.connectors.base import TableRef
from canary.connectors.postgres import PostgresConnector
from canary.db import create_canary_engine, create_target_engine
from canary.models import Check, CheckRun, Incident, MonitoredAsset, Source
from canary.service import record_check_result, reserve_scheduled_run

pytestmark = pytest.mark.integration


def test_target_db_connector_reads_seed_and_blocks_writes() -> None:
    """Valida PostgresConnector RO no target-db: 3 tabelas, count == 308 e escrita bloqueada."""
    engine = create_target_engine(Settings())
    try:
        connector = PostgresConnector(engine)

        tables = connector.list_tables()
        expected_tables = {
            TableRef(schema_name="raw", table_name="processos_raw"),
            TableRef(schema_name="staging", table_name="processos_stg"),
            TableRef(schema_name="mart", table_name="processos_diario_tribunal"),
        }
        assert expected_tables.issubset(set(tables))

        count = connector.execute_scalar("SELECT COUNT(*) FROM raw.processos_raw")
        assert count == 308

        # Usuário somente leitura deve receber erro de permissão em INSERT e DELETE
        with pytest.raises(ProgrammingError):
            with engine.begin() as conn:
                conn.execute(
                    text(
                        "INSERT INTO raw.processos_raw (numero_processo) "
                        "VALUES ('teste-ro-integracao')"
                    )
                )

        with pytest.raises(ProgrammingError):
            with engine.begin() as conn:
                conn.execute(
                    text("DELETE FROM mart.processos_diario_tribunal WHERE FALSE")
                )
    finally:
        engine.dispose()


def test_canary_db_record_check_result_and_unique_open_incident_index() -> None:
    """Valida record_check_result com JSONB real e unicidade de incidente aberto no Postgres.

    Tudo roda dentro de uma transação com `rollback()` no `finally`, sem sujar o
    histórico existente no canary-db.
    """
    engine = create_canary_engine(Settings())
    try:
        with engine.connect() as conn:
            tx = conn.begin()
            try:
                with Session(bind=conn) as session:
                    suffix = uuid4().hex[:8]
                    source = Source(
                        name=f"it_source_{suffix}",
                        source_type="postgres",
                        connection_ref="TARGET_DB_RO_URL",
                    )
                    session.add(source)
                    session.flush()

                    asset = MonitoredAsset(
                        source_id=source.id,
                        schema_name="raw",
                        table_name=f"it_table_{suffix}",
                        owner="it-test",
                    )
                    session.add(asset)
                    session.flush()

                    check = Check(
                        asset_id=asset.id,
                        name=f"it_check_{suffix}",
                        check_type="row_count",
                        column_name=None,
                        params={"min_rows": 100},
                        schedule="manual",
                    )
                    session.add(check)
                    session.flush()

                    # 1. record_check_result ponta a ponta com JSONB real do Postgres
                    now = datetime.now(UTC)
                    run1, inc1 = record_check_result(
                        session,
                        check,
                        CheckResult(
                            check_name=check.name,
                            check_type="row_count",
                            status="fail",
                            measured_value=10,
                            duration_ms=12.4,
                            message="10 linhas abaixo do mínimo 100",
                        ),
                        now=now,
                    )
                    assert run1.id is not None
                    assert run1.details == {
                        "message": "10 linhas abaixo do mínimo 100",
                        "measured_value": 10,
                    }
                    assert inc1 is not None
                    assert inc1.status == "open"

                    # 2. O índice parcial de incidentes abertos deve impedir um 2º incidente
                    #    aberto para o mesmo check_id diretamente no Postgres (savepoint)
                    with pytest.raises(IntegrityError):
                        with session.begin_nested():
                            dup_incident = Incident(
                                asset_id=asset.id,
                                check_id=check.id,
                                trigger_run_id=run1.id,
                                status="open",
                                severity="critical",
                                summary="incidente duplicado de teste",
                                opened_at=now,
                                resolved_at=None,
                            )
                            session.add(dup_incident)
                            session.flush()

                    # 3. Pass seguinte resolve o incidente aberto
                    _, resolved = record_check_result(
                        session,
                        check,
                        CheckResult(
                            check_name=check.name,
                            check_type="row_count",
                            status="pass",
                            measured_value=308,
                            duration_ms=8.1,
                            message="308 linhas dentro do esperado",
                        ),
                        now=now,
                    )
                    assert resolved is not None
                    assert resolved.status == "resolved"
                    assert resolved.resolved_at is not None
            finally:
                tx.rollback()
    finally:
        engine.dispose()


def test_canary_db_reserve_scheduled_run_on_conflict_do_nothing() -> None:
    """Valida INSERT ... ON CONFLICT DO NOTHING real no Postgres para (check_id, scheduled_for)."""
    engine = create_canary_engine(Settings())
    try:
        with engine.connect() as conn:
            tx = conn.begin()
            try:
                with Session(bind=conn) as session:
                    suffix = uuid4().hex[:8]
                    source = Source(
                        name=f"it_sched_src_{suffix}",
                        source_type="postgres",
                        connection_ref="TARGET_DB_RO_URL",
                    )
                    session.add(source)
                    session.flush()

                    asset = MonitoredAsset(
                        source_id=source.id,
                        schema_name="raw",
                        table_name=f"it_sched_tbl_{suffix}",
                        owner="it-test",
                    )
                    session.add(asset)
                    session.flush()

                    check = Check(
                        asset_id=asset.id,
                        name=f"it_sched_chk_{suffix}",
                        check_type="row_count",
                        column_name=None,
                        params={"min_rows": 100},
                        schedule="0 * * * *",
                    )
                    session.add(check)
                    session.flush()

                    window_1 = datetime(2027, 1, 1, 21, 0, tzinfo=UTC)
                    window_2 = window_1 + timedelta(hours=1)

                    first = reserve_scheduled_run(session, check.id, window_1)
                    assert first is not None
                    assert first.id is not None

                    # Segunda tentativa na mesma janela retorna None sem levantar erro
                    duplicate = reserve_scheduled_run(session, check.id, window_1)
                    assert duplicate is None

                    # Janela distinta cria normalmente
                    second = reserve_scheduled_run(session, check.id, window_2)
                    assert second is not None
                    assert second.id != first.id

                    total = session.scalar(
                        select(func.count())
                        .select_from(CheckRun)
                        .where(CheckRun.check_id == check.id)
                    )
                    assert total == 2
            finally:
                tx.rollback()
    finally:
        engine.dispose()
