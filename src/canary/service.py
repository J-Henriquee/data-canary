"""Camada de serviço: sincronização de configuração, persistência de runs e ciclo de incidentes."""

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from canary.checks.executor import CheckResult
from canary.checks.runner import CheckJob, run_checks_sync
from canary.checks.schemas import ChecksConfig, CheckSpec
from canary.connectors.base import Connector
from canary.models import Check, CheckRun, Incident, MonitoredAsset, Source


def _normalize_utc(dt: datetime | None) -> datetime:
    if dt is None:
        return datetime.now(UTC)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _extract_check_params(spec: CheckSpec) -> dict[str, Any]:
    """Extrai apenas os parâmetros específicos da regra para persistir em JSONB."""
    return spec.model_dump(
        exclude={"name", "type", "schema_name", "table_name", "column"},
        exclude_none=True,
    )


def _to_numeric_metric(value: int | float | str | None) -> float | None:
    """Converte measured_value numérico para float (valores textuais ficam apenas em details)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def sync_config_to_db(
    session: Session,
    config: ChecksConfig,
    source_name: str = "target_db",
    source_type: str = "postgres",
    connection_ref: str = "TARGET_DB_RO_URL",
    default_owner: str = "unassigned",
    default_schedule: str = "manual",
) -> dict[str, Check]:
    """Sincroniza Source, MonitoredAsset e Check de forma idempotente no canary-db.

    Não grava credenciais em texto puro (apenas `connection_ref`) e respeita as
    constraints únicas existentes em `sources`, `monitored_assets` e `checks`.
    Retorna um dicionário mapeando `check.name -> Check` (ORM).
    """
    source = session.scalar(select(Source).where(Source.name == source_name))
    if source is None:
        source = Source(
            name=source_name,
            source_type=source_type,
            connection_ref=connection_ref,
            is_active=True,
        )
        session.add(source)
        session.flush()
    else:
        source.source_type = source_type
        source.connection_ref = connection_ref
        source.is_active = True

    assets_cache: dict[tuple[str, str], MonitoredAsset] = {}
    synced_checks: dict[str, Check] = {}

    for spec in config.checks:
        asset_key = (spec.schema_name, spec.table_name)
        asset = assets_cache.get(asset_key)
        if asset is None:
            asset = session.scalar(
                select(MonitoredAsset).where(
                    MonitoredAsset.source_id == source.id,
                    MonitoredAsset.schema_name == spec.schema_name,
                    MonitoredAsset.table_name == spec.table_name,
                )
            )
            if asset is None:
                asset = MonitoredAsset(
                    source_id=source.id,
                    schema_name=spec.schema_name,
                    table_name=spec.table_name,
                    owner=default_owner,
                    is_active=True,
                )
                session.add(asset)
                session.flush()
            else:
                asset.is_active = True
            assets_cache[asset_key] = asset

        column_name: str | None = getattr(spec, "column", None)
        params = _extract_check_params(spec)

        check_record = session.scalar(
            select(Check).where(
                Check.asset_id == asset.id,
                Check.name == spec.name,
            )
        )
        if check_record is None:
            check_record = Check(
                asset_id=asset.id,
                name=spec.name,
                check_type=spec.type,
                column_name=column_name,
                params=params,
                schedule=default_schedule,
                is_active=True,
            )
            session.add(check_record)
            session.flush()
        else:
            check_record.check_type = spec.type
            check_record.column_name = column_name
            check_record.params = params
            check_record.is_active = True

        synced_checks[spec.name] = check_record

    return synced_checks


def record_check_result(
    session: Session,
    check_record: Check,
    result: CheckResult,
    now: datetime | None = None,
    severity: str = "critical",
) -> tuple[CheckRun, Incident | None]:
    """Persiste uma nova linha em `check_runs` e atualiza o ciclo de vida em `incidents`.

    Regras de incidente:
    - `fail`: abre um único incidente (`status="open"`) caso ainda não exista um aberto.
    - `pass`: resolve (`status="resolved"`, preenche `resolved_at`) o incidente aberto, se houver.
    - `error`: registra apenas em `check_runs`, sem abrir incidente de dado ruim.
    """
    executed_at = _normalize_utc(now)

    run_record = CheckRun(
        check_id=check_record.id,
        executed_at=executed_at,
        status=result.status,
        metric_value=_to_numeric_metric(result.measured_value),
        baseline_value=None,
        duration_ms=int(round(result.duration_ms)),
        details={
            "message": result.message,
            "measured_value": result.measured_value,
        },
    )
    session.add(run_record)
    session.flush()

    open_incident = session.scalar(
        select(Incident).where(
            Incident.check_id == check_record.id,
            Incident.status == "open",
        )
    )

    if result.status == "fail":
        if open_incident is None:
            incident = Incident(
                asset_id=check_record.asset_id,
                check_id=check_record.id,
                trigger_run_id=run_record.id,
                status="open",
                severity=severity,
                summary=f"{check_record.name}: {result.message}",
                opened_at=executed_at,
                resolved_at=None,
            )
            session.add(incident)
            session.flush()
            return run_record, incident
        return run_record, open_incident

    if result.status == "pass" and open_incident is not None:
        open_incident.status = "resolved"
        open_incident.resolved_at = executed_at
        session.flush()
        return run_record, open_incident

    return run_record, None


def reserve_scheduled_run(
    session: Session,
    check_id: int,
    scheduled_for: datetime,
    *,
    now: datetime | None = None,
    status: str = "running",
) -> CheckRun | None:
    """Reserva de forma idempotente uma execução para a janela `(check_id, scheduled_for)`.

    Usa `INSERT ... ON CONFLICT (check_id, scheduled_for) DO NOTHING RETURNING id`
    para que o banco de dados decida atomicamente qual instância venceu a disputa.
    Retorna o `CheckRun` criado se esta instância reservou a janela, ou `None` se
    a janela já existia.
    """
    scheduled_utc = _normalize_utc(scheduled_for)
    executed_at = _normalize_utc(now)

    bind = session.get_bind()
    dialect_name = bind.dialect.name if bind is not None else "postgresql"
    insert_fn = sqlite_insert if dialect_name == "sqlite" else pg_insert

    stmt = (
        insert_fn(CheckRun)
        .values(
            check_id=check_id,
            scheduled_for=scheduled_utc,
            executed_at=executed_at,
            status=status,
            metric_value=None,
            baseline_value=None,
            duration_ms=0,
            details=None,
        )
        .on_conflict_do_nothing(index_elements=["check_id", "scheduled_for"])
        .returning(CheckRun.id)
    )

    run_id = session.execute(stmt).scalar_one_or_none()
    if run_id is None:
        return None
    return session.get(CheckRun, run_id)


def run_config_and_persist(
    session: Session,
    config: ChecksConfig,
    connector: Connector,
    source_name: str = "target_db",
    source_type: str = "postgres",
    connection_ref: str = "TARGET_DB_RO_URL",
    max_concurrency_per_source: int = 3,
    timeout_seconds: float = 10.0,
    now: datetime | None = None,
) -> list[CheckResult]:
    """Sincroniza o YAML, executa os checks concorrentemente e persiste runs e incidentes."""
    check_records = sync_config_to_db(
        session=session,
        config=config,
        source_name=source_name,
        source_type=source_type,
        connection_ref=connection_ref,
    )

    jobs = [
        CheckJob(source_key=source_name, check=spec, connector=connector)
        for spec in config.checks
    ]

    results = run_checks_sync(
        jobs,
        max_concurrency_per_source=max_concurrency_per_source,
        timeout_seconds=timeout_seconds,
        now=now,
    )

    for result in results:
        record_check_result(
            session=session,
            check_record=check_records[result.check_name],
            result=result,
            now=now,
        )

    session.commit()
    return results
