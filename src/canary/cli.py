"""CLI do Data Canary construída com Typer."""

from pathlib import Path

import typer
from sqlalchemy.orm import Session

from canary.checks.executor import CheckResult
from canary.checks.loader import load_checks_config
from canary.config import Settings
from canary.connectors.postgres import PostgresConnector
from canary.db import create_canary_engine, create_target_engine
from canary.service import run_config_and_persist

app = typer.Typer(help="Data Canary — observabilidade e qualidade de dados.")


@app.callback()
def main() -> None:
    """Comandos de linha de comando do Data Canary."""


def _print_summary(results: list[CheckResult]) -> tuple[int, int, int]:
    """Imprime cada resultado e o resumo final, retornando (pass, fail, error)."""
    pass_count = 0
    fail_count = 0
    error_count = 0

    for res in results:
        if res.status == "pass":
            pass_count += 1
        elif res.status == "fail":
            fail_count += 1
        else:
            error_count += 1

        typer.echo(
            f"[{res.status.upper():5}] {res.check_name} ({res.check_type}) | "
            f"val={res.measured_value} | {res.duration_ms:.2f}ms | {res.message}"
        )

    typer.echo(
        f"\nResumo: {len(results)} checks | "
        f"pass={pass_count} | fail={fail_count} | error={error_count}"
    )
    return pass_count, fail_count, error_count


@app.command("run")
def run(
    config: Path = typer.Option(
        ...,
        "--config",
        "-c",
        help="Caminho do arquivo YAML com a definição dos checks.",
    ),
    source_name: str = typer.Option(
        "target_db",
        "--source-name",
        help="Nome lógico da fonte no canary-db.",
    ),
    max_concurrency: int = typer.Option(
        3,
        "--max-concurrency",
        min=1,
        help="Máximo de checks simultâneos por fonte.",
    ),
    timeout: float = typer.Option(
        10.0,
        "--timeout",
        help="Timeout em segundos por check.",
    ),
) -> None:
    """Executa os checks do YAML contra o target-db e persiste os resultados no canary-db."""
    if timeout <= 0:
        typer.echo("Erro: --timeout deve ser maior que 0.", err=True)
        raise typer.Exit(code=1)

    try:
        checks_config = load_checks_config(config)
    except (FileNotFoundError, ValueError) as exc:
        typer.echo(f"Erro ao carregar configuração: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    settings = Settings()
    canary_engine = create_canary_engine(settings)
    target_engine = create_target_engine(settings)

    try:
        connector = PostgresConnector(target_engine)
        with Session(canary_engine) as session:
            results = run_config_and_persist(
                session=session,
                config=checks_config,
                connector=connector,
                source_name=source_name,
                max_concurrency_per_source=max_concurrency,
                timeout_seconds=timeout,
            )
    finally:
        canary_engine.dispose()
        target_engine.dispose()

    _, fail_count, error_count = _print_summary(results)
    if fail_count > 0 or error_count > 0:
        raise typer.Exit(code=1)
