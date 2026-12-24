"""Testes unitários em memória para os schemas de checks e carregamento de YAML."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from canary.checks import (
    ChecksConfig,
    FreshnessCheck,
    NullRateCheck,
    RowCountCheck,
    SchemaCheck,
    SqlCheck,
    UniquenessCheck,
    load_checks_config,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_validates_all_six_check_types() -> None:
    config = ChecksConfig.model_validate(
        {
            "checks": [
                {
                    "name": "chk_freshness",
                    "type": "freshness",
                    "schema_name": "raw",
                    "table_name": "processos_raw",
                    "column": "ingested_at",
                    "max_age_hours": 12.5,
                },
                {
                    "name": "chk_row_count",
                    "type": "row_count",
                    "schema_name": "raw",
                    "table_name": "processos_raw",
                    "min_rows": 10,
                    "max_rows": 500,
                },
                {
                    "name": "chk_null_rate",
                    "type": "null_rate",
                    "schema_name": "raw",
                    "table_name": "processos_raw",
                    "column": "tribunal",
                    "max_null_pct": 5.0,
                },
                {
                    "name": "chk_uniqueness",
                    "type": "uniqueness",
                    "schema_name": "raw",
                    "table_name": "processos_raw",
                    "column": "numero_processo",
                },
                {
                    "name": "chk_schema",
                    "type": "schema",
                    "schema_name": "raw",
                    "table_name": "processos_raw",
                    "expected_columns": {"ingestion_id": "bigint", "tribunal": "text"},
                },
                {
                    "name": "chk_sql",
                    "type": "sql",
                    "schema_name": "raw",
                    "table_name": "processos_raw",
                    "query": "  SELECT COUNT(*) FROM raw.processos_raw  ",
                    "min_value": 0,
                    "max_value": 1000,
                },
            ]
        }
    )

    assert len(config.checks) == 6
    assert isinstance(config.checks[0], FreshnessCheck)
    assert isinstance(config.checks[1], RowCountCheck)
    assert isinstance(config.checks[2], NullRateCheck)
    assert isinstance(config.checks[3], UniquenessCheck)
    assert config.checks[3].max_duplicates == 0
    assert isinstance(config.checks[4], SchemaCheck)
    assert config.checks[4].allow_extra_columns is True
    assert isinstance(config.checks[5], SqlCheck)
    assert config.checks[5].query == "SELECT COUNT(*) FROM raw.processos_raw"


def test_loads_real_checks_yml_from_repo_root() -> None:
    config = load_checks_config(REPO_ROOT / "checks.yml")

    assert len(config.checks) == 6
    assert [c.type for c in config.checks] == [
        "freshness",
        "row_count",
        "null_rate",
        "uniqueness",
        "schema",
        "sql",
    ]


def test_rejects_unknown_check_type() -> None:
    with pytest.raises(ValidationError):
        ChecksConfig.model_validate(
            {
                "checks": [
                    {
                        "name": "chk_invalid",
                        "type": "unknown_type",
                        "schema_name": "raw",
                        "table_name": "processos_raw",
                    }
                ]
            }
        )


def test_rejects_unknown_field_typo() -> None:
    with pytest.raises(ValidationError):
        ChecksConfig.model_validate(
            {
                "checks": [
                    {
                        "name": "chk_typo",
                        "type": "row_count",
                        "schema_name": "raw",
                        "table_name": "processos_raw",
                        "min_row": 10,  # typo intencional
                    }
                ]
            }
        )


def test_rejects_duplicate_check_names() -> None:
    with pytest.raises(ValidationError, match="duplicados"):
        ChecksConfig.model_validate(
            {
                "checks": [
                    {
                        "name": "mesmo_nome",
                        "type": "row_count",
                        "schema_name": "raw",
                        "table_name": "processos_raw",
                        "min_rows": 1,
                    },
                    {
                        "name": "mesmo_nome",
                        "type": "uniqueness",
                        "schema_name": "raw",
                        "table_name": "processos_raw",
                        "column": "numero_processo",
                    },
                ]
            }
        )


@pytest.mark.parametrize(
    "bounds",
    [
        {},
        {"min_rows": 200, "max_rows": 100},
        {"min_rows": -1},
    ],
)
def test_rejects_invalid_row_count_bounds(bounds: dict[str, int]) -> None:
    with pytest.raises(ValidationError):
        RowCountCheck.model_validate(
            {
                "name": "chk_rows",
                "type": "row_count",
                "schema_name": "raw",
                "table_name": "processos_raw",
                **bounds,
            }
        )


@pytest.mark.parametrize(
    "extra",
    [
        {"query": "SELECT 1"},
        {"query": "SELECT 1", "min_value": 10, "max_value": 5},
        {"query": "   ", "max_value": 0},
    ],
)
def test_rejects_invalid_sql_check(extra: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        SqlCheck.model_validate(
            {
                "name": "chk_sql",
                "type": "sql",
                "schema_name": "raw",
                "table_name": "processos_raw",
                **extra,
            }
        )


@pytest.mark.parametrize("max_null_pct", [-0.1, 100.1])
def test_rejects_null_rate_out_of_range(max_null_pct: float) -> None:
    with pytest.raises(ValidationError):
        NullRateCheck.model_validate(
            {
                "name": "chk_nulls",
                "type": "null_rate",
                "schema_name": "raw",
                "table_name": "processos_raw",
                "column": "tribunal",
                "max_null_pct": max_null_pct,
            }
        )


@pytest.mark.parametrize(
    "expected_columns",
    [
        {},
        {"": "text"},
        {"tribunal": "   "},
    ],
)
def test_rejects_invalid_schema_expected_columns(
    expected_columns: dict[str, str],
) -> None:
    with pytest.raises(ValidationError):
        SchemaCheck.model_validate(
            {
                "name": "chk_schema",
                "type": "schema",
                "schema_name": "raw",
                "table_name": "processos_raw",
                "expected_columns": expected_columns,
            }
        )


def test_loader_rejects_missing_file(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        load_checks_config(tmp_path / "nao_existe.yml")


def test_loader_rejects_invalid_yaml(tmp_path: Path) -> None:
    bad_file = tmp_path / "bad.yml"
    bad_file.write_text("checks: [\n  unclosed", encoding="utf-8")

    with pytest.raises(ValueError, match="YAML inválido"):
        load_checks_config(bad_file)


def test_loader_rejects_non_mapping_root(tmp_path: Path) -> None:
    list_file = tmp_path / "list.yml"
    list_file.write_text("- item1\n- item2\n", encoding="utf-8")

    with pytest.raises(ValueError, match="dicionário YAML"):
        load_checks_config(list_file)
