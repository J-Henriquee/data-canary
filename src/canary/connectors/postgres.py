"""Implementação PostgreSQL do contrato Connector."""

from typing import Any

from sqlalchemy import Engine, text

from canary.connectors.base import ColumnInfo, Connector, TableRef


class PostgresConnector(Connector):
    """Conector somente leitura para bancos PostgreSQL via SQLAlchemy Engine."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def list_tables(self, schema: str | None = None) -> list[TableRef]:
        """Lista tabelas e views de usuário, opcionalmente filtrando por schema."""
        if schema is not None:
            stmt = text(
                """
                SELECT table_schema, table_name
                FROM information_schema.tables
                WHERE table_type IN ('BASE TABLE', 'VIEW')
                  AND table_schema NOT IN ('pg_catalog', 'information_schema')
                  AND table_schema = :schema
                ORDER BY table_schema, table_name
                """
            )
            params: dict[str, Any] = {"schema": schema}
        else:
            stmt = text(
                """
                SELECT table_schema, table_name
                FROM information_schema.tables
                WHERE table_type IN ('BASE TABLE', 'VIEW')
                  AND table_schema NOT IN ('pg_catalog', 'information_schema')
                ORDER BY table_schema, table_name
                """
            )
            params = {}

        with self._engine.connect() as conn:
            rows = conn.execute(stmt, params).all()

        return [
            TableRef(schema_name=row.table_schema, table_name=row.table_name)
            for row in rows
        ]

    def get_table_schema(self, schema_name: str, table_name: str) -> list[ColumnInfo]:
        """Retorna as colunas da tabela ordenadas por ordinal_position."""
        stmt = text(
            """
            SELECT column_name, data_type, is_nullable
            FROM information_schema.columns
            WHERE table_schema = :schema_name
              AND table_name = :table_name
            ORDER BY ordinal_position
            """
        )
        params = {"schema_name": schema_name, "table_name": table_name}

        with self._engine.connect() as conn:
            rows = conn.execute(stmt, params).all()

        return [
            ColumnInfo(
                name=row.column_name,
                data_type=row.data_type,
                is_nullable=row.is_nullable == "YES",
            )
            for row in rows
        ]

    def execute_scalar(
        self, query: str, params: dict[str, Any] | None = None
    ) -> Any:
        """Executa uma consulta parametrizada que retorna um único valor escalar."""
        with self._engine.connect() as conn:
            return conn.execute(text(query), params or {}).scalar_one_or_none()
