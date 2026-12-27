"""Schemas Pydantic v2 da API FastAPI do Data Canary."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, field_validator

from canary.checks.schemas import CheckSpec, NonEmptyStr

CheckTypeLiteral = Literal[
    "freshness",
    "row_count",
    "null_rate",
    "uniqueness",
    "schema",
    "sql",
]

_CHECK_SPEC_ADAPTER = TypeAdapter(CheckSpec)


def _reject_raw_credentials_in_ref(value: str | None) -> str | None:
    """Impede o envio de URLs/DSNs com credenciais em texto puro no campo connection_ref."""
    if value is not None and ("://" in value or "@" in value):
        raise ValueError(
            "connection_ref deve ser uma referência lógica (ex.: TARGET_DB_RO_URL), "
            "nunca uma URL com credenciais em texto puro"
        )
    return value


def build_check_spec(
    *,
    name: str,
    check_type: str,
    schema_name: str,
    table_name: str,
    column_name: str | None,
    params: dict[str, Any],
) -> CheckSpec:
    """Valida e reconstrói o CheckSpec Pydantic a partir dos campos persistidos."""
    payload: dict[str, Any] = {
        "name": name,
        "type": check_type,
        "schema_name": schema_name,
        "table_name": table_name,
        **params,
    }
    if column_name is not None:
        payload["column"] = column_name
    return _CHECK_SPEC_ADAPTER.validate_python(payload)


# --- Health ---


class HealthResponse(BaseModel):
    status: Literal["ok", "degraded"]
    canary_db: bool
    target_db: bool


# --- Sources ---


class SourceCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: NonEmptyStr
    source_type: NonEmptyStr = "postgres"
    connection_ref: NonEmptyStr = "TARGET_DB_RO_URL"
    is_active: bool = True

    @field_validator("connection_ref")
    @classmethod
    def _validate_connection_ref(cls, value: str) -> str:
        validated = _reject_raw_credentials_in_ref(value)
        assert validated is not None
        return validated


class SourceUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: NonEmptyStr | None = None
    source_type: NonEmptyStr | None = None
    connection_ref: NonEmptyStr | None = None
    is_active: bool | None = None

    @field_validator("connection_ref")
    @classmethod
    def _validate_connection_ref(cls, value: str | None) -> str | None:
        return _reject_raw_credentials_in_ref(value)


class SourceRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    source_type: str
    connection_ref: str
    is_active: bool
    created_at: datetime


# --- Monitored Assets ---


class AssetCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_id: int = Field(gt=0)
    schema_name: NonEmptyStr
    table_name: NonEmptyStr
    owner: NonEmptyStr = "unassigned"
    is_active: bool = True


class AssetUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_name: NonEmptyStr | None = None
    table_name: NonEmptyStr | None = None
    owner: NonEmptyStr | None = None
    is_active: bool | None = None


class AssetRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    source_id: int
    schema_name: str
    table_name: str
    owner: str
    is_active: bool
    created_at: datetime


# --- Checks ---


class CheckCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    asset_id: int = Field(gt=0)
    name: NonEmptyStr
    check_type: CheckTypeLiteral
    column_name: NonEmptyStr | None = None
    params: dict[str, Any] = Field(default_factory=dict)
    schedule: NonEmptyStr = "manual"
    is_active: bool = True


class CheckUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: NonEmptyStr | None = None
    check_type: CheckTypeLiteral | None = None
    column_name: NonEmptyStr | None = None
    params: dict[str, Any] | None = None
    schedule: NonEmptyStr | None = None
    is_active: bool | None = None


class CheckRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    asset_id: int
    name: str
    check_type: str
    column_name: str | None
    params: dict[str, Any]
    schedule: str
    is_active: bool
    created_at: datetime


# --- Check Runs ---


class CheckRunRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    check_id: int
    executed_at: datetime
    status: str
    metric_value: float | None
    baseline_value: float | None
    duration_ms: int
    details: dict[str, Any] | None


class CheckRunListResponse(BaseModel):
    items: list[CheckRunRead]
    total: int
    limit: int
    offset: int
