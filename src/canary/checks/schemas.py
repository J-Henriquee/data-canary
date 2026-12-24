"""Schemas Pydantic v2 (discriminated union) para definição declarativa de checks."""

from typing import Annotated, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

NonEmptyStr = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class BaseCheck(BaseModel):
    """Campos comuns a todos os tipos de check."""

    model_config = ConfigDict(extra="forbid")

    name: NonEmptyStr
    schema_name: NonEmptyStr
    table_name: NonEmptyStr


class FreshnessCheck(BaseCheck):
    """Verifica se o registro mais recente da coluna de timestamp está dentro do SLA."""

    type: Literal["freshness"] = "freshness"
    column: NonEmptyStr
    max_age_hours: float = Field(gt=0)


class RowCountCheck(BaseCheck):
    """Verifica se a contagem de linhas está dentro dos limites esperados."""

    type: Literal["row_count"] = "row_count"
    min_rows: int | None = Field(default=None, ge=0)
    max_rows: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def _validate_bounds(self) -> "RowCountCheck":
        if self.min_rows is None and self.max_rows is None:
            raise ValueError("informe pelo menos min_rows ou max_rows")
        if (
            self.min_rows is not None
            and self.max_rows is not None
            and self.max_rows < self.min_rows
        ):
            raise ValueError("max_rows deve ser maior ou igual a min_rows")
        return self


class NullRateCheck(BaseCheck):
    """Verifica se a porcentagem de valores nulos em uma coluna não excede o limite."""

    type: Literal["null_rate"] = "null_rate"
    column: NonEmptyStr
    max_null_pct: float = Field(ge=0.0, le=100.0)


class UniquenessCheck(BaseCheck):
    """Verifica a quantidade máxima tolerada de registros duplicados em uma coluna."""

    type: Literal["uniqueness"] = "uniqueness"
    column: NonEmptyStr
    max_duplicates: int = Field(default=0, ge=0)


class SchemaCheck(BaseCheck):
    """Verifica se as colunas esperadas existem com os tipos informados."""

    type: Literal["schema"] = "schema"
    expected_columns: dict[NonEmptyStr, NonEmptyStr] = Field(min_length=1)
    allow_extra_columns: bool = True


class SqlCheck(BaseCheck):
    """Executa uma consulta SQL escalar e compara o valor com limites definidos."""

    type: Literal["sql"] = "sql"
    query: NonEmptyStr
    min_value: float | None = None
    max_value: float | None = None

    @model_validator(mode="after")
    def _validate_bounds(self) -> "SqlCheck":
        if self.min_value is None and self.max_value is None:
            raise ValueError("informe pelo menos min_value ou max_value")
        if (
            self.min_value is not None
            and self.max_value is not None
            and self.max_value < self.min_value
        ):
            raise ValueError("max_value deve ser maior ou igual a min_value")
        return self


CheckSpec = Annotated[
    Union[
        FreshnessCheck,
        RowCountCheck,
        NullRateCheck,
        UniquenessCheck,
        SchemaCheck,
        SqlCheck,
    ],
    Field(discriminator="type"),
]


class ChecksConfig(BaseModel):
    """Configuração raiz carregada de um arquivo YAML de checks."""

    model_config = ConfigDict(extra="forbid")

    checks: list[CheckSpec] = Field(min_length=1)

    @model_validator(mode="after")
    def _validate_unique_names(self) -> "ChecksConfig":
        seen: set[str] = set()
        duplicates: list[str] = []
        for check in self.checks:
            if check.name in seen and check.name not in duplicates:
                duplicates.append(check.name)
            seen.add(check.name)
        if duplicates:
            raise ValueError(f"nomes de checks duplicados: {', '.join(duplicates)}")
        return self
