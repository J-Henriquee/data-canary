"""Modelos SQLAlchemy 2.0 do banco interno do Canary (canary-db)."""

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Double,
    ForeignKey,
    Identity,
    Index,
    Integer,
    MetaData,
    Text,
    UniqueConstraint,
    desc,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_N_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


def _utcnow() -> datetime:
    """Retorna o timestamp atual em UTC."""
    return datetime.now(UTC)


class Base(DeclarativeBase):
    """Base declarativa dos modelos do canary-db."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class Source(Base):
    """Fonte de dados monitorada (referência de conexão sem credenciais em texto puro)."""

    __tablename__ = "sources"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    source_type: Mapped[str] = mapped_column(Text, nullable=False)
    connection_ref: Mapped[str] = mapped_column(Text, nullable=False)
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        server_default=text("now()"),
    )

    assets: Mapped[list["MonitoredAsset"]] = relationship(back_populates="source")


class MonitoredAsset(Base):
    """Tabela monitorada pelo Canary vinculada a uma fonte (sources 1:N)."""

    __tablename__ = "monitored_assets"
    __table_args__ = (
        UniqueConstraint(
            "source_id",
            "schema_name",
            "table_name",
            name="uq_monitored_assets_source_schema_table",
        ),
        Index("ix_monitored_assets_source_id", "source_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    source_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("sources.id", ondelete="RESTRICT"),
        nullable=False,
    )
    schema_name: Mapped[str] = mapped_column(Text, nullable=False)
    table_name: Mapped[str] = mapped_column(Text, nullable=False)
    owner: Mapped[str] = mapped_column(Text, nullable=False)
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        server_default=text("now()"),
    )

    source: Mapped["Source"] = relationship(back_populates="assets")
    checks: Mapped[list["Check"]] = relationship(back_populates="asset")
    incidents: Mapped[list["Incident"]] = relationship(back_populates="asset")


class Check(Base):
    """Regra de qualidade configurada para um ativo monitorado."""

    __tablename__ = "checks"
    __table_args__ = (
        UniqueConstraint("asset_id", "name", name="uq_checks_asset_name"),
        Index("ix_checks_asset_id", "asset_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    asset_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("monitored_assets.id", ondelete="CASCADE"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    check_type: Mapped[str] = mapped_column(Text, nullable=False)
    column_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    params: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default=text("'{}'::jsonb"),
    )
    schedule: Mapped[str] = mapped_column(Text, nullable=False)
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        server_default=text("now()"),
    )

    asset: Mapped["MonitoredAsset"] = relationship(back_populates="checks")
    runs: Mapped[list["CheckRun"]] = relationship(back_populates="check")
    incidents: Mapped[list["Incident"]] = relationship(back_populates="check")


class CheckRun(Base):
    """Execução individual de um check (série temporal de métricas e status)."""

    __tablename__ = "check_runs"
    __table_args__ = (
        UniqueConstraint(
            "check_id",
            "scheduled_for",
            name="uq_check_runs_check_id_scheduled_for",
        ),
        Index("ix_check_runs_check_id_executed_at_desc", "check_id", desc("executed_at")),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    check_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("checks.id", ondelete="CASCADE"),
        nullable=False,
    )
    executed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        server_default=text("now()"),
    )
    scheduled_for: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    status: Mapped[str] = mapped_column(Text, nullable=False)
    metric_value: Mapped[float | None] = mapped_column(Double, nullable=True)
    baseline_value: Mapped[float | None] = mapped_column(Double, nullable=True)
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    details: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)

    check: Mapped["Check"] = relationship(back_populates="runs")


class Incident(Base):
    """Incidente aberto a partir de falhas detectadas em execuções de checks."""

    __tablename__ = "incidents"
    __table_args__ = (
        Index("ix_incidents_asset_id", "asset_id"),
        Index(
            "ix_incidents_open_check_id",
            "check_id",
            unique=True,
            postgresql_where=text("status = 'open'"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    asset_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("monitored_assets.id", ondelete="RESTRICT"),
        nullable=False,
    )
    check_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("checks.id", ondelete="RESTRICT"),
        nullable=False,
    )
    trigger_run_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("check_runs.id", ondelete="RESTRICT"),
        nullable=False,
    )
    status: Mapped[str] = mapped_column(Text, nullable=False)
    severity: Mapped[str] = mapped_column(Text, nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    opened_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        server_default=text("now()"),
    )
    resolved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    asset: Mapped["MonitoredAsset"] = relationship(back_populates="incidents")
    check: Mapped["Check"] = relationship(back_populates="incidents")
    trigger_run: Mapped["CheckRun"] = relationship()
