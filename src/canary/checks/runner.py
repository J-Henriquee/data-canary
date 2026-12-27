"""Runner assíncrono para execução concorrente de checks com limite por fonte e timeout."""

import asyncio
import math
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from canary.checks.executor import CheckResult, run_check
from canary.checks.schemas import CheckSpec
from canary.connectors.base import Connector


@dataclass(frozen=True)
class CheckJob:
    """Unidade de execução: associa um check a uma fonte lógica e ao seu conector."""

    source_key: str
    check: CheckSpec
    connector: Connector

    def __post_init__(self) -> None:
        if not self.source_key or not self.source_key.strip():
            raise ValueError("source_key não pode ser vazia")


async def run_checks_concurrent(
    jobs: Sequence[CheckJob],
    max_concurrency_per_source: int = 3,
    timeout_seconds: float = 10.0,
    now: datetime | None = None,
) -> list[CheckResult]:
    """Executa uma lista de `CheckJob` de forma concorrente com isolamento por fonte.

    Cada `source_key` recebe seu próprio `asyncio.Semaphore(max_concurrency_per_source)`,
    evitando sobrecarregar uma fonte enquanto outras fontes continuam executando em
    paralelo. A ordem da lista retornada corresponde exatamente à ordem de `jobs`.

    Limitação conhecida: como `Connector` (e `PostgresConnector`) é síncrono, cada check
    roda em thread via `asyncio.to_thread`. Quando ocorre `TimeoutError`, o runner para
    de aguardar o resultado e devolve `CheckResult(status="error")` imediatamente, mas o
    Python não interrompe à força uma thread bloqueada em I/O — a consulta continua até
    terminar ou ser cancelada pelo banco. Para cancelamento real no servidor PostgreSQL,
    configure `statement_timeout` na conexão ou na role somente leitura.
    """
    if isinstance(max_concurrency_per_source, bool) or max_concurrency_per_source < 1:
        raise ValueError("max_concurrency_per_source deve ser um inteiro >= 1")
    if (
        isinstance(timeout_seconds, bool)
        or not math.isfinite(timeout_seconds)
        or timeout_seconds <= 0
    ):
        raise ValueError("timeout_seconds deve ser um número finito > 0")

    if not jobs:
        return []

    semaphores: dict[str, asyncio.Semaphore] = {}
    for job in jobs:
        if job.source_key not in semaphores:
            semaphores[job.source_key] = asyncio.Semaphore(max_concurrency_per_source)

    async def _run_one(job: CheckJob) -> CheckResult:
        semaphore = semaphores[job.source_key]
        async with semaphore:
            start = time.perf_counter()
            try:
                return await asyncio.wait_for(
                    asyncio.to_thread(run_check, job.check, job.connector, now),
                    timeout=timeout_seconds,
                )
            except TimeoutError:
                duration_ms = round((time.perf_counter() - start) * 1000, 2)
                return CheckResult(
                    check_name=job.check.name,
                    check_type=job.check.type,
                    status="error",
                    measured_value=None,
                    duration_ms=duration_ms,
                    message=(
                        f"TimeoutError: check excedeu o limite de "
                        f"{timeout_seconds:g}s na fonte '{job.source_key}'"
                    ),
                )

    results = await asyncio.gather(*(_run_one(job) for job in jobs))
    return list(results)


def run_checks_sync(
    jobs: Sequence[CheckJob],
    max_concurrency_per_source: int = 3,
    timeout_seconds: float = 10.0,
    now: datetime | None = None,
) -> list[CheckResult]:
    """Atalho síncrono que executa `run_checks_concurrent` via `asyncio.run`."""
    return asyncio.run(
        run_checks_concurrent(
            jobs,
            max_concurrency_per_source=max_concurrency_per_source,
            timeout_seconds=timeout_seconds,
            now=now,
        )
    )
