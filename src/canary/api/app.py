"""Aplicação FastAPI do Data Canary."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response, status
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from canary import __version__
from canary.api.deps import (
    ALLOWED_CONNECTION_REFS,
    get_db,
    get_target_connector,
    require_api_key,
)
from canary.api.schemas import (
    AssetCreate,
    AssetRead,
    AssetUpdate,
    CheckCreate,
    CheckRead,
    CheckRunListResponse,
    CheckRunRead,
    CheckUpdate,
    HealthResponse,
    SourceCreate,
    SourceRead,
    SourceUpdate,
    build_check_spec,
)
from canary.checks.executor import run_check
from canary.config import Settings
from canary.connectors.base import Connector
from canary.db import check_engines_health, create_canary_engine, create_target_engine
from canary.models import Check, CheckRun, MonitoredAsset, Source
from canary.service import record_check_result


def _commit_or_conflict(db: Session, detail: str) -> None:
    """Executa commit na sessão ou devolve HTTP 409 em violação de integridade."""
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=detail,
        ) from exc


def _validate_check_or_422(
    *,
    name: str,
    check_type: str,
    schema_name: str,
    table_name: str,
    column_name: str | None,
    params: dict,
):
    """Valida a configuração de check contra CheckSpec ou retorna HTTP 422."""
    try:
        return build_check_spec(
            name=name,
            check_type=check_type,
            schema_name=schema_name,
            table_name=table_name,
            column_name=column_name,
            params=params,
        )
    except ValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=jsonable_encoder(exc.errors()),
        ) from exc


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Cria os engines uma única vez no startup e libera os pools no shutdown."""
    settings: Settings = getattr(app.state, "settings", None) or Settings()
    canary_engine = create_canary_engine(settings)
    target_engine = create_target_engine(settings)

    app.state.settings = settings
    app.state.canary_engine = canary_engine
    app.state.target_engine = target_engine

    try:
        yield
    finally:
        canary_engine.dispose()
        target_engine.dispose()


def create_app() -> FastAPI:
    """Cria e configura a instância da aplicação FastAPI."""
    app = FastAPI(
        title="Data Canary API",
        version=__version__,
        description="API de observabilidade e qualidade de dados do Data Canary.",
        lifespan=_lifespan,
    )

    # --- Health (público) ---

    @app.get(
        "/health",
        response_model=HealthResponse,
        responses={503: {"model": HealthResponse}},
        tags=["health"],
    )
    def health(request: Request) -> HealthResponse | JSONResponse:
        result = check_engines_health(
            request.app.state.canary_engine,
            request.app.state.target_engine,
        )
        all_ok = result["canary_db"] and result["target_db"]
        payload = HealthResponse(
            status="ok" if all_ok else "degraded",
            canary_db=result["canary_db"],
            target_db=result["target_db"],
        )
        if not all_ok:
            return JSONResponse(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                content=payload.model_dump(),
            )
        return payload

    # --- Sources ---

    @app.post(
        "/sources",
        response_model=SourceRead,
        status_code=status.HTTP_201_CREATED,
        dependencies=[Depends(require_api_key)],
        tags=["sources"],
    )
    def create_source(
        payload: SourceCreate,
        db: Session = Depends(get_db),
    ) -> Source:
        source = Source(
            name=payload.name,
            source_type=payload.source_type,
            connection_ref=payload.connection_ref,
            is_active=payload.is_active,
        )
        db.add(source)
        _commit_or_conflict(db, "Já existe uma fonte com esse nome.")
        db.refresh(source)
        return source

    @app.get(
        "/sources",
        response_model=list[SourceRead],
        dependencies=[Depends(require_api_key)],
        tags=["sources"],
    )
    def list_sources(db: Session = Depends(get_db)) -> list[Source]:
        return list(db.scalars(select(Source).order_by(Source.id)))

    @app.get(
        "/sources/{source_id}",
        response_model=SourceRead,
        dependencies=[Depends(require_api_key)],
        tags=["sources"],
    )
    def get_source(source_id: int, db: Session = Depends(get_db)) -> Source:
        source = db.get(Source, source_id)
        if source is None:
            raise HTTPException(status_code=404, detail="Fonte não encontrada.")
        return source

    @app.patch(
        "/sources/{source_id}",
        response_model=SourceRead,
        dependencies=[Depends(require_api_key)],
        tags=["sources"],
    )
    def update_source(
        source_id: int,
        payload: SourceUpdate,
        db: Session = Depends(get_db),
    ) -> Source:
        source = db.get(Source, source_id)
        if source is None:
            raise HTTPException(status_code=404, detail="Fonte não encontrada.")
        for field, value in payload.model_dump(exclude_unset=True).items():
            setattr(source, field, value)
        _commit_or_conflict(db, "Conflito ao atualizar fonte (nome já existente).")
        db.refresh(source)
        return source

    @app.delete(
        "/sources/{source_id}",
        status_code=status.HTTP_204_NO_CONTENT,
        dependencies=[Depends(require_api_key)],
        tags=["sources"],
    )
    def delete_source(source_id: int, db: Session = Depends(get_db)) -> Response:
        source = db.get(Source, source_id)
        if source is None:
            raise HTTPException(status_code=404, detail="Fonte não encontrada.")
        db.delete(source)
        _commit_or_conflict(
            db,
            "Não é possível remover a fonte pois há ativos vinculados.",
        )
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    # --- Assets ---

    @app.post(
        "/assets",
        response_model=AssetRead,
        status_code=status.HTTP_201_CREATED,
        dependencies=[Depends(require_api_key)],
        tags=["assets"],
    )
    def create_asset(
        payload: AssetCreate,
        db: Session = Depends(get_db),
    ) -> MonitoredAsset:
        if db.get(Source, payload.source_id) is None:
            raise HTTPException(status_code=404, detail="Fonte informada não existe.")
        asset = MonitoredAsset(
            source_id=payload.source_id,
            schema_name=payload.schema_name,
            table_name=payload.table_name,
            owner=payload.owner,
            is_active=payload.is_active,
        )
        db.add(asset)
        _commit_or_conflict(
            db,
            "Já existe um ativo com essa combinação de fonte, schema e tabela.",
        )
        db.refresh(asset)
        return asset

    @app.get(
        "/assets",
        response_model=list[AssetRead],
        dependencies=[Depends(require_api_key)],
        tags=["assets"],
    )
    def list_assets(
        source_id: int | None = None,
        db: Session = Depends(get_db),
    ) -> list[MonitoredAsset]:
        stmt = select(MonitoredAsset).order_by(MonitoredAsset.id)
        if source_id is not None:
            stmt = stmt.where(MonitoredAsset.source_id == source_id)
        return list(db.scalars(stmt))

    @app.get(
        "/assets/{asset_id}",
        response_model=AssetRead,
        dependencies=[Depends(require_api_key)],
        tags=["assets"],
    )
    def get_asset(asset_id: int, db: Session = Depends(get_db)) -> MonitoredAsset:
        asset = db.get(MonitoredAsset, asset_id)
        if asset is None:
            raise HTTPException(status_code=404, detail="Ativo não encontrado.")
        return asset

    @app.patch(
        "/assets/{asset_id}",
        response_model=AssetRead,
        dependencies=[Depends(require_api_key)],
        tags=["assets"],
    )
    def update_asset(
        asset_id: int,
        payload: AssetUpdate,
        db: Session = Depends(get_db),
    ) -> MonitoredAsset:
        asset = db.get(MonitoredAsset, asset_id)
        if asset is None:
            raise HTTPException(status_code=404, detail="Ativo não encontrado.")
        for field, value in payload.model_dump(exclude_unset=True).items():
            setattr(asset, field, value)
        _commit_or_conflict(
            db,
            "Conflito ao atualizar ativo (schema e tabela já cadastrados nesta fonte).",
        )
        db.refresh(asset)
        return asset

    @app.delete(
        "/assets/{asset_id}",
        status_code=status.HTTP_204_NO_CONTENT,
        dependencies=[Depends(require_api_key)],
        tags=["assets"],
    )
    def delete_asset(asset_id: int, db: Session = Depends(get_db)) -> Response:
        asset = db.get(MonitoredAsset, asset_id)
        if asset is None:
            raise HTTPException(status_code=404, detail="Ativo não encontrado.")
        db.delete(asset)
        _commit_or_conflict(
            db,
            "Não é possível remover o ativo pois há incidentes vinculados.",
        )
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    # --- Checks ---

    @app.post(
        "/checks",
        response_model=CheckRead,
        status_code=status.HTTP_201_CREATED,
        dependencies=[Depends(require_api_key)],
        tags=["checks"],
    )
    def create_check(
        payload: CheckCreate,
        db: Session = Depends(get_db),
    ) -> Check:
        asset = db.get(MonitoredAsset, payload.asset_id)
        if asset is None:
            raise HTTPException(status_code=404, detail="Ativo informado não existe.")

        _validate_check_or_422(
            name=payload.name,
            check_type=payload.check_type,
            schema_name=asset.schema_name,
            table_name=asset.table_name,
            column_name=payload.column_name,
            params=payload.params,
        )

        check = Check(
            asset_id=payload.asset_id,
            name=payload.name,
            check_type=payload.check_type,
            column_name=payload.column_name,
            params=payload.params,
            schedule=payload.schedule,
            is_active=payload.is_active,
        )
        db.add(check)
        _commit_or_conflict(db, "Já existe um check com esse nome nesse ativo.")
        db.refresh(check)
        return check

    @app.get(
        "/checks",
        response_model=list[CheckRead],
        dependencies=[Depends(require_api_key)],
        tags=["checks"],
    )
    def list_checks(
        asset_id: int | None = None,
        check_type: str | None = None,
        db: Session = Depends(get_db),
    ) -> list[Check]:
        stmt = select(Check).order_by(Check.id)
        if asset_id is not None:
            stmt = stmt.where(Check.asset_id == asset_id)
        if check_type is not None:
            stmt = stmt.where(Check.check_type == check_type)
        return list(db.scalars(stmt))

    @app.get(
        "/checks/{check_id}",
        response_model=CheckRead,
        dependencies=[Depends(require_api_key)],
        tags=["checks"],
    )
    def get_check(check_id: int, db: Session = Depends(get_db)) -> Check:
        check = db.get(Check, check_id)
        if check is None:
            raise HTTPException(status_code=404, detail="Check não encontrado.")
        return check

    @app.patch(
        "/checks/{check_id}",
        response_model=CheckRead,
        dependencies=[Depends(require_api_key)],
        tags=["checks"],
    )
    def update_check(
        check_id: int,
        payload: CheckUpdate,
        db: Session = Depends(get_db),
    ) -> Check:
        check = db.get(Check, check_id)
        if check is None:
            raise HTTPException(status_code=404, detail="Check não encontrado.")
        asset = db.get(MonitoredAsset, check.asset_id)
        if asset is None:
            raise HTTPException(status_code=404, detail="Ativo do check não encontrado.")

        updates = payload.model_dump(exclude_unset=True)
        for field, value in updates.items():
            setattr(check, field, value)

        _validate_check_or_422(
            name=check.name,
            check_type=check.check_type,
            schema_name=asset.schema_name,
            table_name=asset.table_name,
            column_name=check.column_name,
            params=check.params,
        )

        _commit_or_conflict(db, "Conflito ao atualizar check (nome já existente no ativo).")
        db.refresh(check)
        return check

    @app.delete(
        "/checks/{check_id}",
        status_code=status.HTTP_204_NO_CONTENT,
        dependencies=[Depends(require_api_key)],
        tags=["checks"],
    )
    def delete_check(check_id: int, db: Session = Depends(get_db)) -> Response:
        check = db.get(Check, check_id)
        if check is None:
            raise HTTPException(status_code=404, detail="Check não encontrado.")
        db.delete(check)
        _commit_or_conflict(
            db,
            "Não é possível remover o check pois há incidentes vinculados.",
        )
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    @app.post(
        "/checks/{check_id}/run",
        response_model=CheckRunRead,
        status_code=status.HTTP_201_CREATED,
        dependencies=[Depends(require_api_key)],
        tags=["checks"],
    )
    def run_single_check(
        check_id: int,
        db: Session = Depends(get_db),
        connector: Connector = Depends(get_target_connector),
    ) -> CheckRun:
        check = db.get(Check, check_id)
        if check is None:
            raise HTTPException(status_code=404, detail="Check não encontrado.")

        asset = db.get(MonitoredAsset, check.asset_id)
        if asset is None:
            raise HTTPException(status_code=404, detail="Ativo do check não encontrado.")

        source = db.get(Source, asset.source_id)
        if source is None:
            raise HTTPException(status_code=404, detail="Fonte do check não encontrada.")

        if source.connection_ref not in ALLOWED_CONNECTION_REFS:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"connection_ref '{source.connection_ref}' não permitida para execução. "
                    f"Permitidas: {', '.join(sorted(ALLOWED_CONNECTION_REFS))}."
                ),
            )

        spec = _validate_check_or_422(
            name=check.name,
            check_type=check.check_type,
            schema_name=asset.schema_name,
            table_name=asset.table_name,
            column_name=check.column_name,
            params=check.params,
        )

        result = run_check(spec, connector)
        run_record, _ = record_check_result(db, check, result)
        db.commit()
        db.refresh(run_record)
        return run_record

    # --- Runs ---

    @app.get(
        "/runs",
        response_model=CheckRunListResponse,
        dependencies=[Depends(require_api_key)],
        tags=["runs"],
    )
    def list_runs(
        check_id: int | None = None,
        asset_id: int | None = None,
        run_status: Literal["pass", "fail", "error"] | None = Query(
            default=None, alias="status"
        ),
        since: datetime | None = None,
        until: datetime | None = None,
        limit: int = Query(default=20, ge=1, le=100),
        offset: int = Query(default=0, ge=0),
        db: Session = Depends(get_db),
    ) -> CheckRunListResponse:
        base_stmt = select(CheckRun)
        if asset_id is not None:
            base_stmt = base_stmt.join(Check, CheckRun.check_id == Check.id).where(
                Check.asset_id == asset_id
            )
        if check_id is not None:
            base_stmt = base_stmt.where(CheckRun.check_id == check_id)
        if run_status is not None:
            base_stmt = base_stmt.where(CheckRun.status == run_status)
        if since is not None:
            base_stmt = base_stmt.where(CheckRun.executed_at >= since)
        if until is not None:
            base_stmt = base_stmt.where(CheckRun.executed_at <= until)

        total = db.scalar(select(func.count()).select_from(base_stmt.subquery())) or 0
        items = list(
            db.scalars(
                base_stmt.order_by(
                    CheckRun.executed_at.desc(),
                    CheckRun.id.desc(),
                )
                .limit(limit)
                .offset(offset)
            )
        )
        return CheckRunListResponse(
            items=[CheckRunRead.model_validate(item) for item in items],
            total=total,
            limit=limit,
            offset=offset,
        )

    return app


app = create_app()
