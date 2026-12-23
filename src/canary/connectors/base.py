from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class TableRef:
    """Identifica uma tabela ou view encontrada na fonte."""

    schema_name: str
    table_name: str


@dataclass(frozen=True)
class ColumnInfo:
    """Descreve uma coluna de uma tabela."""

    name: str
    data_type: str
    is_nullable: bool


class Connector(ABC):
    """Contrato que todo conector do Data Canary deve implementar."""

    @abstractmethod
    def list_tables(self, schema: str | None = None) -> list[TableRef]:
        """Lista tabelas/views da fonte, opcionalmente filtrando por schema."""

    @abstractmethod
    def get_table_schema(self, schema_name: str, table_name: str) -> list[ColumnInfo]:
        """Retorna as colunas de uma tabela na ordem em que existem."""

    @abstractmethod
    def execute_scalar(
        self, query: str, params: dict[str, Any] | None = None
    ) -> Any:
        """Executa uma consulta que retorna um único valor (1 linha, 1 coluna)."""