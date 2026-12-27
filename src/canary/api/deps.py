"""Dependências FastAPI: Settings, sessão do canary-db, conector RO e API key."""

import secrets
from collections.abc import Iterator

from fastapi import Depends, HTTPException, Request, Security, status
from fastapi.security import APIKeyHeader
from sqlalchemy.orm import Session

from canary.config import Settings
from canary.connectors.base import Connector
from canary.connectors.postgres import PostgresConnector

ALLOWED_CONNECTION_REFS = frozenset({"TARGET_DB_RO_URL"})

_API_KEY_HEADER = APIKeyHeader(name="X-API-Key", auto_error=False)


def get_settings(request: Request) -> Settings:
    """Retorna as configurações carregadas no lifespan da aplicação."""
    settings: Settings | None = getattr(request.app.state, "settings", None)
    if settings is None:
        settings = Settings()
        request.app.state.settings = settings
    return settings


def get_db(request: Request) -> Iterator[Session]:
    """Fornece uma sessão SQLAlchemy do canary-db a partir do engine do lifespan."""
    with Session(request.app.state.canary_engine) as session:
        yield session


def get_target_connector(request: Request) -> Connector:
    """Retorna um PostgresConnector sobre o engine somente leitura mantido no lifespan."""
    return PostgresConnector(request.app.state.target_engine)


def require_api_key(
    api_key: str | None = Security(_API_KEY_HEADER),
    settings: Settings = Depends(get_settings),
) -> None:
    """Valida o header X-API-Key com comparação em tempo constante."""
    if settings.canary_api_key is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="CANARY_API_KEY não configurada no servidor.",
        )

    expected = settings.canary_api_key.get_secret_value()
    if not api_key or not secrets.compare_digest(api_key, expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="API key ausente ou inválida.",
        )
