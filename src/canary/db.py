"""Conexão SQLAlchemy (v2 + psycopg v3) com canary-db e target-db."""

from sqlalchemy import Engine, create_engine, text

from canary.config import Settings


def create_canary_engine(settings: Settings) -> Engine:
    """Cria o engine SQLAlchemy para o banco interno do Canary (leitura e escrita)."""
    return create_engine(
        settings.canary_db_url.get_secret_value(),
        pool_pre_ping=True,
    )


def create_target_engine(settings: Settings) -> Engine:
    """Cria o engine SQLAlchemy para o target-db usando obrigatoriamente o usuário RO."""
    return create_engine(
        settings.target_db_ro_url.get_secret_value(),
        pool_pre_ping=True,
    )


def _check_engine(engine: Engine) -> bool:
    """Executa SELECT 1 para validar conectividade no engine informado sem propagar erro."""
    try:
        with engine.connect() as conn:
            return conn.execute(text("SELECT 1")).scalar_one() == 1
    except Exception:
        return False


def check_engines_health(
    canary_engine: Engine,
    target_engine: Engine,
) -> dict[str, bool]:
    """Executa SELECT 1 em engines já abertos e retorna o status individual de cada banco."""
    return {
        "canary_db": _check_engine(canary_engine),
        "target_db": _check_engine(target_engine),
    }


def check_databases_health(settings: Settings) -> dict[str, bool]:
    """Executa SELECT 1 no canary-db e no target-db (RO) e retorna o resultado."""
    canary_engine = create_canary_engine(settings)
    target_engine = create_target_engine(settings)
    try:
        return check_engines_health(canary_engine, target_engine)
    finally:
        canary_engine.dispose()
        target_engine.dispose()
