"""Testes unitários em memória para o contrato Connector e seus value objects."""

from dataclasses import FrozenInstanceError

import pytest

from canary.connectors.base import ColumnInfo, Connector, TableRef


def test_cannot_instantiate_abstract_connector() -> None:
    with pytest.raises(TypeError):
        Connector()  # type: ignore[abstract]


def test_cannot_instantiate_incomplete_connector_subclass() -> None:
    class IncompleteConnector(Connector):
        def list_tables(self, schema: str | None = None) -> list[TableRef]:
            return []

        def get_table_schema(
            self, schema_name: str, table_name: str
        ) -> list[ColumnInfo]:
            return []

    with pytest.raises(TypeError):
        IncompleteConnector()  # type: ignore[abstract]


def test_table_ref_equality_immutability_and_hashability() -> None:
    ref_a = TableRef(schema_name="raw", table_name="processos_raw")
    ref_b = TableRef(schema_name="raw", table_name="processos_raw")
    ref_c = TableRef(schema_name="staging", table_name="processos_stg")

    assert ref_a == ref_b
    assert ref_a != ref_c
    assert {ref_a, ref_b, ref_c} == {ref_a, ref_c}

    with pytest.raises(FrozenInstanceError):
        ref_a.table_name = "outro"  # type: ignore[misc]


def test_column_info_equality_immutability_and_hashability() -> None:
    col_a = ColumnInfo(name="ingestion_id", data_type="bigint", is_nullable=False)
    col_b = ColumnInfo(name="ingestion_id", data_type="bigint", is_nullable=False)
    col_c = ColumnInfo(name="tribunal", data_type="text", is_nullable=True)

    assert col_a == col_b
    assert col_a != col_c
    assert {col_a, col_b, col_c} == {col_a, col_c}

    with pytest.raises(FrozenInstanceError):
        col_a.is_nullable = True  # type: ignore[misc]
