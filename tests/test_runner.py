"""Testes unitários em memória para o runner concorrente (Semaphore por fonte e timeout)."""

import asyncio
import threading
import time
from typing import Any

import pytest

from canary.checks import (
    CheckJob,
    RowCountCheck,
    run_checks_concurrent,
    run_checks_sync,
)
from canary.connectors.base import ColumnInfo, Connector, TableRef


def _make_row_count_check(name: str) -> RowCountCheck:
    return RowCountCheck(
        name=name,
        schema_name="raw",
        table_name="processos_raw",
        min_rows=1,
    )


class FakeThreadedConnector(Connector):
    """Conector em memória thread-safe para medir concorrência, isolamento e timeout."""

    def __init__(
        self,
        *,
        value: int = 100,
        delay_seconds: float = 0.0,
        wait_event: threading.Event | None = None,
        signal_event: threading.Event | None = None,
        tracker: dict[str, Any] | None = None,
        completion_log: list[str] | None = None,
        label: str = "",
    ) -> None:
        self._value = value
        self._delay_seconds = delay_seconds
        self._wait_event = wait_event
        self._signal_event = signal_event
        self._tracker = tracker
        self._completion_log = completion_log
        self._label = label

    def list_tables(self, schema: str | None = None) -> list[TableRef]:
        return []

    def get_table_schema(self, schema_name: str, table_name: str) -> list[ColumnInfo]:
        return []

    def execute_scalar(
        self, query: str, params: dict[str, Any] | None = None
    ) -> Any:
        if self._tracker is not None:
            with self._tracker["lock"]:
                self._tracker["active"] += 1
                self._tracker["peak"] = max(
                    self._tracker["peak"], self._tracker["active"]
                )
        try:
            if self._wait_event is not None:
                self._wait_event.wait(timeout=2.0)
            if self._delay_seconds > 0:
                time.sleep(self._delay_seconds)
            if self._signal_event is not None:
                self._signal_event.set()
            if self._completion_log is not None:
                self._completion_log.append(self._label)
            return self._value
        finally:
            if self._tracker is not None:
                with self._tracker["lock"]:
                    self._tracker["active"] -= 1


def test_empty_jobs_returns_empty_list() -> None:
    assert asyncio.run(run_checks_concurrent([])) == []
    assert run_checks_sync([]) == []


def test_respects_max_concurrency_per_source() -> None:
    tracker: dict[str, Any] = {"lock": threading.Lock(), "active": 0, "peak": 0}
    connector = FakeThreadedConnector(delay_seconds=0.05, tracker=tracker)
    jobs = [
        CheckJob(
            source_key="target_db",
            check=_make_row_count_check(f"chk_{i}"),
            connector=connector,
        )
        for i in range(6)
    ]

    results = asyncio.run(
        run_checks_concurrent(jobs, max_concurrency_per_source=2, timeout_seconds=5.0)
    )

    assert len(results) == 6
    assert all(r.status == "pass" for r in results)
    assert tracker["active"] == 0
    assert tracker["peak"] <= 2
    assert tracker["peak"] == 2


def test_isolates_concurrency_between_different_sources() -> None:
    source_b_done = threading.Event()

    # Source A só consegue terminar depois que Source B executar em paralelo
    slow_source_a = FakeThreadedConnector(wait_event=source_b_done)
    fast_source_b = FakeThreadedConnector(signal_event=source_b_done)

    jobs = [
        CheckJob(
            source_key="source_a",
            check=_make_row_count_check("chk_a"),
            connector=slow_source_a,
        ),
        CheckJob(
            source_key="source_b",
            check=_make_row_count_check("chk_b"),
            connector=fast_source_b,
        ),
    ]

    results = asyncio.run(
        run_checks_concurrent(jobs, max_concurrency_per_source=1, timeout_seconds=1.0)
    )

    assert source_b_done.is_set()
    assert [r.status for r in results] == ["pass", "pass"]
    assert [r.check_name for r in results] == ["chk_a", "chk_b"]


def test_timeout_returns_error_without_affecting_fast_checks() -> None:
    release_slow = threading.Event()
    slow_connector = FakeThreadedConnector(wait_event=release_slow)
    fast_connector = FakeThreadedConnector(value=250)

    jobs = [
        CheckJob(
            source_key="slow_source",
            check=_make_row_count_check("chk_slow"),
            connector=slow_connector,
        ),
        CheckJob(
            source_key="fast_source",
            check=_make_row_count_check("chk_fast_1"),
            connector=fast_connector,
        ),
        CheckJob(
            source_key="fast_source",
            check=_make_row_count_check("chk_fast_2"),
            connector=fast_connector,
        ),
    ]

    async def _run() -> list[Any]:
        try:
            return await run_checks_concurrent(
                jobs,
                max_concurrency_per_source=2,
                timeout_seconds=0.05,
            )
        finally:
            release_slow.set()

    results = asyncio.run(_run())

    assert [r.check_name for r in results] == ["chk_slow", "chk_fast_1", "chk_fast_2"]
    assert results[0].status == "error"
    assert results[0].measured_value is None
    assert results[0].duration_ms >= 0
    assert "timeout" in results[0].message.lower()

    assert results[1].status == "pass"
    assert results[1].measured_value == 250
    assert results[2].status == "pass"
    assert results[2].measured_value == 250


def test_preserves_input_order_regardless_of_completion_order() -> None:
    completion_log: list[str] = []
    jobs = [
        CheckJob(
            source_key="target_db",
            check=_make_row_count_check("chk_first_slow"),
            connector=FakeThreadedConnector(
                delay_seconds=0.08,
                completion_log=completion_log,
                label="chk_first_slow",
            ),
        ),
        CheckJob(
            source_key="target_db",
            check=_make_row_count_check("chk_second_mid"),
            connector=FakeThreadedConnector(
                delay_seconds=0.04,
                completion_log=completion_log,
                label="chk_second_mid",
            ),
        ),
        CheckJob(
            source_key="target_db",
            check=_make_row_count_check("chk_third_fast"),
            connector=FakeThreadedConnector(
                delay_seconds=0.0,
                completion_log=completion_log,
                label="chk_third_fast",
            ),
        ),
    ]

    results = run_checks_sync(jobs, max_concurrency_per_source=3, timeout_seconds=5.0)

    assert [r.check_name for r in results] == [
        "chk_first_slow",
        "chk_second_mid",
        "chk_third_fast",
    ]
    assert completion_log[0] == "chk_third_fast"


@pytest.mark.parametrize("max_concurrency", [0, -1, True])
def test_rejects_invalid_max_concurrency(max_concurrency: int) -> None:
    with pytest.raises(ValueError, match="max_concurrency_per_source"):
        asyncio.run(
            run_checks_concurrent([], max_concurrency_per_source=max_concurrency)
        )


@pytest.mark.parametrize("timeout", [0, -0.5, float("nan"), float("inf"), False])
def test_rejects_invalid_timeout(timeout: float) -> None:
    with pytest.raises(ValueError, match="timeout_seconds"):
        asyncio.run(run_checks_concurrent([], timeout_seconds=timeout))


def test_rejects_empty_source_key() -> None:
    with pytest.raises(ValueError, match="source_key"):
        CheckJob(
            source_key="   ",
            check=_make_row_count_check("chk_bad_source"),
            connector=FakeThreadedConnector(),
        )
