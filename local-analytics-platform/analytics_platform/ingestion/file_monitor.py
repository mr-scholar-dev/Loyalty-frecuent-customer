"""Scheduled folder scanning.

Uses the notebook's asyncio event loop instead of threads or OS file-system
events, because:

* JupyterLite (Pyodide) has no threads and no OS file-watch API;
* polling is more dependable than file-system events on network/synced drives;
* one code path works in JupyterLite, Jupyter Notebook/Lab and plain Python.

The monitor only *triggers* scans; duplicate prevention, settle time and
transactions are handled by :class:`IngestionManager`.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from datetime import datetime

from .ingestion_manager import FileResult, IngestionManager

log = logging.getLogger("analytics_platform.monitor")


def _loop() -> asyncio.AbstractEventLoop:
    try:
        return asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.get_event_loop()


class FolderMonitor:
    def __init__(
        self,
        manager: IngestionManager,
        interval_seconds: float,
        on_results: Callable[[list[FileResult]], None] | None = None,
    ) -> None:
        if interval_seconds < 1:
            raise ValueError("interval_seconds must be >= 1")
        self.manager = manager
        self.interval = float(interval_seconds)
        self.on_results = on_results
        self.last_scan_at: datetime | None = None
        self.last_results: list[FileResult] = []
        self.last_error: str | None = None
        self.scan_count = 0
        self._task: asyncio.Task[None] | None = None
        self._stop = False

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    def scan_now(self) -> list[FileResult]:
        try:
            results = self.manager.scan()
            self.last_error = None
        except Exception as exc:  # noqa: BLE001 - keep monitoring after an error
            log.exception("Scan failed")
            self.last_error = f"{type(exc).__name__}: {exc}"
            results = []
        self.last_scan_at = datetime.now()
        self.last_results = results
        self.scan_count += 1
        if self.on_results is not None:
            try:
                self.on_results(results)
            except Exception:  # noqa: BLE001 - a UI callback must not stop the monitor
                log.exception("on_results callback failed")
        return results

    async def _run(self) -> None:
        while not self._stop:
            self.scan_now()
            await asyncio.sleep(self.interval)

    def start(self) -> None:
        if self.running:
            return
        self._stop = False
        self._task = _loop().create_task(self._run())
        log.info("Folder monitor started (every %.0f s)", self.interval)

    def stop(self) -> None:
        self._stop = True
        if self._task is not None:
            self._task.cancel()
            self._task = None
        log.info("Folder monitor stopped")
