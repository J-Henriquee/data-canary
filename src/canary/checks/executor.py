"""Executor síncrono para os 6 tipos de check do Data Canary."""

import math
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Literal

from canary.checks.schemas import (
    CheckSpec,
    FreshnessCheck,
    NullRateCheck,
    RowCountCheck,
    SchemaCheck,
    SqlCheck,
    UniquenessCheck,
)
from canary.connectors.base import Connector

CheckStatus = Literal["pass", "fail", "error"]


@dataclass(frozen=True)
class CheckResult:
    """Resultado imutável da execução de um único check."""

    check_name: str
    check_type: str
    status: CheckStatus
    measured_value: int | float | str | None
    duration_ms: float
    message: str


def _quote_ident(ident: str) -> str:
    """Protege nomes de schema, tabela e coluna com aspas duplas (padrão Postgres)."""
    if not ident or "\x00" in ident:
        raise ValueError(f"Identificador SQL inválido: {ident!r}")
    return '"' + ident.replace('"', '""') + '"'


def _qualified_table(schema_name: str, table_name: str) -> str:
    return f"{_quote_ident(schema_name)}.{_quote_ident(table_name)}"


def _to_float(value: Any, label: str) -> float:
    """Converte Decimal/int/float finito para float e barra None, bool ou texto."""
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        raise ValueError(f"Esperado valor numérico em {label}, recebido: {value!r}")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"Valor numérico não finito em {label}: {value!r}")
    return result


def _normalize_utc(dt: datetime) -> datetime:
    """Normaliza um datetime (naive ou aware) para UTC."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _eval_row_count(
    check: RowCountCheck, connector: Connector
) -> tuple[CheckStatus, int, str]:
    table = _qualified_table(check.schema_name, check.table_name)
    raw = connector.execute_scalar(f"SELECT COUNT(*) FROM {table}")

    if isinstance(raw, bool) or not isinstance(raw, int):
        raise ValueError(f"COUNT(*) retornou valor inesperado: {raw!r}")

    if check.min_rows is not None and raw < check.min_rows:
        return ("fail", raw, f"{raw} linhas abaixo do mínimo {check.min_rows}")
    if check.max_rows is not None and raw > check.max_rows:
        return ("fail", raw, f"{raw} linhas acima do máximo {check.max_rows}")

    return ("pass", raw, f"{raw} linhas dentro do esperado")


def _eval_null_rate(
    check: NullRateCheck, connector: Connector
) -> tuple[CheckStatus, float, str]:
    """Avalia a taxa de nulos (%) na coluna.

    Quando a tabela está vazia, `NULLIF(COUNT(*), 0)` faz a query retornar `None`.
    Esse caso levanta `ValueError` (vira `status="error"`), pois a razão 0/0 é
    indefinida e não deve ser mascarada como 0% de nulos.
    """
    table = _qualified_table(check.schema_name, check.table_name)
    col = _quote_ident(check.column)
    query = (
        f"SELECT 100.0 * COUNT(*) FILTER (WHERE {col} IS NULL) / NULLIF(COUNT(*), 0) "
        f"FROM {table}"
    )
    raw = connector.execute_scalar(query)

    if raw is None:
        raise ValueError(
            f"Tabela {check.schema_name}.{check.table_name} vazia: "
            "não é possível calcular null_rate sem linhas"
        )

    pct = _to_float(raw, "null_rate")
    measured = round(pct, 4)

    if pct > check.max_null_pct:
        return (
            "fail",
            measured,
            f"{pct:.2f}% de nulos em {check.column} acima do limite {check.max_null_pct:.2f}%",
        )
    return (
        "pass",
        measured,
        f"{pct:.2f}% de nulos em {check.column} dentro do limite {check.max_null_pct:.2f}%",
    )


def _eval_uniqueness(
    check: UniquenessCheck, connector: Connector
) -> tuple[CheckStatus, int, str]:
    table = _qualified_table(check.schema_name, check.table_name)
    col = _quote_ident(check.column)
    query = f"SELECT COUNT({col}) - COUNT(DISTINCT {col}) FROM {table}"
    raw = connector.execute_scalar(query)

    if isinstance(raw, bool) or not isinstance(raw, int):
        raise ValueError(f"Uniqueness retornou valor inesperado: {raw!r}")

    if raw > check.max_duplicates:
        return (
            "fail",
            raw,
            f"{raw} duplicados em {check.column} acima do máximo {check.max_duplicates}",
        )
    return (
        "pass",
        raw,
        f"{raw} duplicados em {check.column} dentro do máximo {check.max_duplicates}",
    )


def _eval_freshness(
    check: FreshnessCheck, connector: Connector, now: datetime
) -> tuple[CheckStatus, float | None, str]:
    """Avalia a idade em horas do registro mais recente na coluna de timestamp.

    Quando a tabela está vazia ou todos os timestamps são nulos, `MAX(col)`
    retorna `None` e o check retorna `status="fail"` (`measured_value=None`),
    pois não há dado recente dentro do SLA. Retornos que não sejam `datetime`
    levantam `ValueError` (`status="error"`). Timestamps naive são normalizados
    para UTC.
    """
    table = _qualified_table(check.schema_name, check.table_name)
    col = _quote_ident(check.column)
    raw = connector.execute_scalar(f"SELECT MAX({col}) FROM {table}")

    if raw is None:
        return (
            "fail",
            None,
            f"Nenhum timestamp em {check.schema_name}.{check.table_name}.{check.column} "
            "(tabela vazia ou coluna toda nula)",
        )
    if not isinstance(raw, datetime):
        raise ValueError(
            f"MAX({check.column}) retornou valor inesperado (esperado datetime): {raw!r}"
        )

    latest_utc = _normalize_utc(raw)
    now_utc = _normalize_utc(now)
    age_hours = (now_utc - latest_utc).total_seconds() / 3600.0
    measured = round(age_hours, 4)

    if age_hours > check.max_age_hours:
        return (
            "fail",
            measured,
            f"Dado desatualizado há {age_hours:.2f}h (limite {check.max_age_hours:.2f}h)",
        )
    return (
        "pass",
        measured,
        f"Dado atualizado há {age_hours:.2f}h (limite {check.max_age_hours:.2f}h)",
    )


def _eval_schema(
    check: SchemaCheck, connector: Connector
) -> tuple[CheckStatus, str, str]:
    columns = connector.get_table_schema(check.schema_name, check.table_name)
    if not columns:
        raise ValueError(
            f"Tabela {check.schema_name}.{check.table_name} não encontrada ou sem colunas"
        )

    actual = {col.name: col.data_type for col in columns}
    issues: list[str] = []

    for col_name, expected_type in check.expected_columns.items():
        if col_name not in actual:
            issues.append(f"coluna ausente: {col_name}")
        elif actual[col_name].lower() != expected_type.lower():
            issues.append(
                f"tipo divergente em {col_name}: "
                f"esperado '{expected_type}', atual '{actual[col_name]}'"
            )

    if not check.allow_extra_columns:
        extra_cols = [name for name in actual if name not in check.expected_columns]
        if extra_cols:
            issues.append(f"colunas extras não permitidas: {', '.join(extra_cols)}")

    if issues:
        count = len(issues)
        summary = "1 divergência" if count == 1 else f"{count} divergências"
        return ("fail", summary, "; ".join(issues))

    return (
        "pass",
        "ok",
        f"Schema compatível ({len(check.expected_columns)} colunas verificadas)",
    )


def _eval_sql(
    check: SqlCheck, connector: Connector
) -> tuple[CheckStatus, float, str]:
    raw = connector.execute_scalar(check.query)
    value = _to_float(raw, "sql")

    if check.min_value is not None and value < check.min_value:
        return ("fail", value, f"Valor {value} abaixo do mínimo {check.min_value}")
    if check.max_value is not None and value > check.max_value:
        return ("fail", value, f"Valor {value} acima do máximo {check.max_value}")

    return ("pass", value, f"Valor {value} dentro do esperado")


def _dispatch(
    check: CheckSpec, connector: Connector, now: datetime
) -> tuple[CheckStatus, int | float | str | None, str]:
    if isinstance(check, RowCountCheck):
        return _eval_row_count(check, connector)
    if isinstance(check, NullRateCheck):
        return _eval_null_rate(check, connector)
    if isinstance(check, UniquenessCheck):
        return _eval_uniqueness(check, connector)
    if isinstance(check, FreshnessCheck):
        return _eval_freshness(check, connector, now)
    if isinstance(check, SchemaCheck):
        return _eval_schema(check, connector)
    if isinstance(check, SqlCheck):
        return _eval_sql(check, connector)
    raise ValueError(f"Tipo de check não suportado: {type(check).__name__}")


def run_check(
    check: CheckSpec,
    connector: Connector,
    now: datetime | None = None,
) -> CheckResult:
    """Executa um check e retorna `CheckResult` sem propagar exceções.

    Convenção de status:
    - `pass`: regra de qualidade atendida.
    - `fail`: dado violou a regra (inclui tabela vazia/toda nula em `freshness`).
    - `error`: falha técnica, tabela/coluna ausente, SQL inválido, retorno
      inesperado ou tabela vazia em `null_rate` (razão 0/0 indefinida).
    """
    reference_time = _normalize_utc(now) if now is not None else datetime.now(timezone.utc)
    start = time.perf_counter()

    try:
        status, measured, message = _dispatch(check, connector, reference_time)
    except Exception as exc:
        duration_ms = round((time.perf_counter() - start) * 1000, 2)
        return CheckResult(
            check_name=check.name,
            check_type=check.type,
            status="error",
            measured_value=None,
            duration_ms=duration_ms,
            message=f"{type(exc).__name__}: {exc}",
        )

    duration_ms = round((time.perf_counter() - start) * 1000, 2)
    return CheckResult(
        check_name=check.name,
        check_type=check.type,
        status=status,
        measured_value=measured,
        duration_ms=duration_ms,
        message=message,
    )
