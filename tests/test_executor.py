"""Testes unitários em memória para o Executor síncrono usando FakeConnector."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import pytest

from canary.checks import (
    CheckResult,
    FreshnessCheck,
    NullRateCheck,
    RowCountCheck,
    SchemaCheck,
    SqlCheck,
    UniquenessCheck,
    run_check,
)
from canary.connectors.base import ColumnInfo, Connector, TableRef


class FakeConnector(Connector):
    """Conector em memória para testes unitários sem banco de dados."""

    def __init__(
        self,
        *,
        scalar_value: Any = None,
        scalar_error: Exception | None = None,
        schema_columns: list[ColumnInfo] | None = None,
        schema_error: Exception | None = None,
    ) -> None:
        self.scalar_value = scalar_value
        self.scalar_error = scalar_error
        self.schema_columns = schema_columns if schema_columns is not None else []
        self.schema_error = schema_error
        self.executed_queries: list[str] = []

    def list_tables(self, schema: str | None = None) -> list[TableRef]:
        return []

    def get_table_schema(self, schema_name: str, table_name: str) -> list[ColumnInfo]:
        if self.schema_error is not None:
            raise self.schema_error
        return list(self.schema_columns)

    def execute_scalar(
        self, query: str, params: dict[str, Any] | None = None
    ) -> Any:
        self.executed_queries.append(query)
        if self.scalar_error is not None:
            raise self.scalar_error
        return self.scalar_value


NOW = datetime(2026, 12, 26, 15, 0, tzinfo=timezone.utc)


# --- row_count ---


def test_row_count_pass() -> None:
    check = RowCountCheck(
        name="chk_rows",
        schema_name="raw",
        table_name="processos_raw",
        min_rows=100,
        max_rows=500,
    )
    connector = FakeConnector(scalar_value=308)

    result = run_check(check, connector)

    assert isinstance(result, CheckResult)
    assert result.status == "pass"
    assert result.measured_value == 308
    assert result.duration_ms >= 0
    assert connector.executed_queries == ['SELECT COUNT(*) FROM "raw"."processos_raw"']


@pytest.mark.parametrize("count", [50, 600])
def test_row_count_fail(count: int) -> None:
    check = RowCountCheck(
        name="chk_rows",
        schema_name="raw",
        table_name="processos_raw",
        min_rows=100,
        max_rows=500,
    )
    result = run_check(check, FakeConnector(scalar_value=count))

    assert result.status == "fail"
    assert result.measured_value == count


@pytest.mark.parametrize("bad_value", [None, True, "308", 308.5])
def test_row_count_error_on_unexpected_return(bad_value: Any) -> None:
    check = RowCountCheck(
        name="chk_rows",
        schema_name="raw",
        table_name="processos_raw",
        min_rows=100,
    )
    result = run_check(check, FakeConnector(scalar_value=bad_value))

    assert result.status == "error"
    assert result.measured_value is None
    assert "ValueError" in result.message


# --- null_rate ---


def test_null_rate_pass_with_decimal() -> None:
    check = NullRateCheck(
        name="chk_nulls",
        schema_name="raw",
        table_name="processos_raw",
        column="tribunal",
        max_null_pct=5.0,
    )
    result = run_check(check, FakeConnector(scalar_value=Decimal("0.974025")))

    assert result.status == "pass"
    assert result.measured_value == pytest.approx(0.974)


def test_null_rate_fail() -> None:
    check = NullRateCheck(
        name="chk_nulls",
        schema_name="raw",
        table_name="processos_raw",
        column="tribunal",
        max_null_pct=5.0,
    )
    result = run_check(check, FakeConnector(scalar_value=Decimal("12.5")))

    assert result.status == "fail"
    assert result.measured_value == 12.5


@pytest.mark.parametrize("bad_value", [None, False, "5.0", float("nan")])
def test_null_rate_error_on_empty_table_or_unexpected_return(bad_value: Any) -> None:
    check = NullRateCheck(
        name="chk_nulls",
        schema_name="raw",
        table_name="processos_raw",
        column="tribunal",
        max_null_pct=5.0,
    )
    result = run_check(check, FakeConnector(scalar_value=bad_value))

    assert result.status == "error"
    assert result.measured_value is None


# --- uniqueness ---


def test_uniqueness_pass() -> None:
    check = UniquenessCheck(
        name="chk_uniq",
        schema_name="staging",
        table_name="processos_stg",
        column="numero_processo",
        max_duplicates=0,
    )
    result = run_check(check, FakeConnector(scalar_value=0))

    assert result.status == "pass"
    assert result.measured_value == 0


def test_uniqueness_fail() -> None:
    check = UniquenessCheck(
        name="chk_uniq",
        schema_name="raw",
        table_name="processos_raw",
        column="numero_processo",
        max_duplicates=0,
    )
    result = run_check(check, FakeConnector(scalar_value=8))

    assert result.status == "fail"
    assert result.measured_value == 8


@pytest.mark.parametrize("bad_value", [None, True, "8"])
def test_uniqueness_error_on_unexpected_return(bad_value: Any) -> None:
    check = UniquenessCheck(
        name="chk_uniq",
        schema_name="raw",
        table_name="processos_raw",
        column="numero_processo",
    )
    result = run_check(check, FakeConnector(scalar_value=bad_value))

    assert result.status == "error"
    assert result.measured_value is None


# --- freshness ---


@pytest.mark.parametrize(
    "latest",
    [
        NOW - timedelta(hours=2),
        (NOW - timedelta(hours=2)).replace(tzinfo=None),  # naive -> UTC
        (NOW - timedelta(hours=2)).astimezone(timezone(timedelta(hours=-3))),
    ],
)
def test_freshness_pass_normalizing_timezone(latest: datetime) -> None:
    check = FreshnessCheck(
        name="chk_fresh",
        schema_name="raw",
        table_name="processos_raw",
        column="ingested_at",
        max_age_hours=24,
    )
    result = run_check(check, FakeConnector(scalar_value=latest), now=NOW)

    assert result.status == "pass"
    assert result.measured_value == pytest.approx(2.0)


def test_freshness_fail_when_stale() -> None:
    check = FreshnessCheck(
        name="chk_fresh",
        schema_name="raw",
        table_name="processos_raw",
        column="ingested_at",
        max_age_hours=24,
    )
    stale = NOW - timedelta(hours=30)
    result = run_check(check, FakeConnector(scalar_value=stale), now=NOW)

    assert result.status == "fail"
    assert result.measured_value == pytest.approx(30.0)


def test_freshness_fail_when_table_is_empty() -> None:
    check = FreshnessCheck(
        name="chk_fresh",
        schema_name="raw",
        table_name="processos_raw",
        column="ingested_at",
        max_age_hours=24,
    )
    result = run_check(check, FakeConnector(scalar_value=None), now=NOW)

    assert result.status == "fail"
    assert result.measured_value is None
    assert "vazia" in result.message


@pytest.mark.parametrize("bad_value", ["2026-12-26", 12345, True])
def test_freshness_error_on_unexpected_return(bad_value: Any) -> None:
    check = FreshnessCheck(
        name="chk_fresh",
        schema_name="raw",
        table_name="processos_raw",
        column="ingested_at",
        max_age_hours=24,
    )
    result = run_check(check, FakeConnector(scalar_value=bad_value), now=NOW)

    assert result.status == "error"
    assert result.measured_value is None


# --- schema ---


def test_schema_pass_allowing_extra_columns() -> None:
    check = SchemaCheck(
        name="chk_schema",
        schema_name="raw",
        table_name="processos_raw",
        expected_columns={"ingestion_id": "bigint", "tribunal": "text"},
        allow_extra_columns=True,
    )
    columns = [
        ColumnInfo(name="ingestion_id", data_type="bigint", is_nullable=False),
        ColumnInfo(name="tribunal", data_type="text", is_nullable=True),
        ColumnInfo(name="extra_col", data_type="jsonb", is_nullable=True),
    ]
    result = run_check(check, FakeConnector(schema_columns=columns))

    assert result.status == "pass"
    assert result.measured_value == "ok"


def test_schema_fail_on_missing_type_mismatch_and_extra_column() -> None:
    check = SchemaCheck(
        name="chk_schema",
        schema_name="raw",
        table_name="processos_raw",
        expected_columns={
            "ingestion_id": "bigint",
            "tribunal": "text",
            "ingested_at": "timestamp with time zone",
        },
        allow_extra_columns=False,
    )
    columns = [
        ColumnInfo(name="ingestion_id", data_type="integer", is_nullable=False),
        ColumnInfo(name="tribunal", data_type="text", is_nullable=True),
        ColumnInfo(name="coluna_extra", data_type="text", is_nullable=True),
    ]
    result = run_check(check, FakeConnector(schema_columns=columns))

    assert result.status == "fail"
    assert result.measured_value == "3 divergências"
    assert "tipo divergente em ingestion_id" in result.message
    assert "coluna ausente: ingested_at" in result.message
    assert "coluna_extra" in result.message


def test_schema_error_when_table_not_found() -> None:
    check = SchemaCheck(
        name="chk_schema",
        schema_name="raw",
        table_name="tabela_inexistente",
        expected_columns={"id": "bigint"},
    )
    result = run_check(check, FakeConnector(schema_columns=[]))

    assert result.status == "error"
    assert result.measured_value is None


# --- sql ---


def test_sql_pass_with_decimal() -> None:
    check = SqlCheck(
        name="chk_sql",
        schema_name="raw",
        table_name="processos_raw",
        query="SELECT COUNT(*) FROM raw.processos_raw WHERE tribunal IS NULL",
        min_value=0,
        max_value=5,
    )
    result = run_check(check, FakeConnector(scalar_value=Decimal("3")))

    assert result.status == "pass"
    assert result.measured_value == 3.0


@pytest.mark.parametrize("value", [-1, 10])
def test_sql_fail_out_of_bounds(value: int) -> None:
    check = SqlCheck(
        name="chk_sql",
        schema_name="raw",
        table_name="processos_raw",
        query="SELECT 10",
        min_value=0,
        max_value=5,
    )
    result = run_check(check, FakeConnector(scalar_value=value))

    assert result.status == "fail"
    assert result.measured_value == float(value)


@pytest.mark.parametrize("bad_value", [None, False, "erro", float("inf")])
def test_sql_error_on_unexpected_return(bad_value: Any) -> None:
    check = SqlCheck(
        name="chk_sql",
        schema_name="raw",
        table_name="processos_raw",
        query="SELECT 'erro'",
        max_value=0,
    )
    result = run_check(check, FakeConnector(scalar_value=bad_value))

    assert result.status == "error"
    assert result.measured_value is None


# --- exceções do connector e proteção de identificadores ---


def test_connector_exception_never_propagates() -> None:
    check = SqlCheck(
        name="chk_boom",
        schema_name="raw",
        table_name="processos_raw",
        query="SELECT * FROM tabela_que_nao_existe",
        max_value=0,
    )
    connector = FakeConnector(scalar_error=RuntimeError("relation does not exist"))

    result = run_check(check, connector)

    assert result.status == "error"
    assert result.measured_value is None
    assert result.duration_ms >= 0
    assert "RuntimeError: relation does not exist" in result.message


def test_schema_connector_exception_never_propagates() -> None:
    check = SchemaCheck(
        name="chk_schema_boom",
        schema_name="raw",
        table_name="processos_raw",
        expected_columns={"id": "bigint"},
    )
    connector = FakeConnector(schema_error=RuntimeError("connection lost"))

    result = run_check(check, connector)

    assert result.status == "error"
    assert result.measured_value is None
    assert "RuntimeError: connection lost" in result.message


def test_identifier_quoting_escapes_double_quotes() -> None:
    check = RowCountCheck(
        name="chk_quote",
        schema_name='raw"x',
        table_name='proc"y',
        min_rows=1,
    )
    connector = FakeConnector(scalar_value=10)

    result = run_check(check, connector)

    assert result.status == "pass"
    assert connector.executed_queries == ['SELECT COUNT(*) FROM "raw""x"."proc""y"']
