"""Running git operations off the GUI thread.

Workers never touch widgets: they send back a result or an exception through a
Qt signal, delivered on the main thread. Writes are serialized; reads of the
same kind drop results from older generations.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TypeVar, cast

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, Signal

T = TypeVar("T")

MAX_THREADS = 4


class _Bridge(QObject):
    done = Signal(int, bool, object)


class _Job(QRunnable):
    def __init__(self, job_id: int, fn: Callable[[], object], bridge: _Bridge) -> None:
        super().__init__()
        self._job_id = job_id
        self._fn = fn
        self._bridge = bridge

    def run(self) -> None:
        try:
            value = self._fn()
        except Exception as exc:  # any failure comes back as data to the GUI thread
            self._bridge.done.emit(self._job_id, False, exc)
        else:
            self._bridge.done.emit(self._job_id, True, value)


@dataclass
class _Pending:
    kind: str | None
    generation: int
    write: bool
    on_ok: Callable[[object], None]
    on_err: Callable[[Exception], None]


class TaskRunner(QObject):
    """Schedule functions on a `QThreadPool` and deliver results on the GUI thread."""

    write_changed = Signal(bool)

    def __init__(self, pool: QThreadPool, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._pool = pool
        self._pool.setMaxThreadCount(MAX_THREADS)
        self._bridge = _Bridge(self)
        self._bridge.done.connect(self._deliver, Qt.ConnectionType.QueuedConnection)
        self._pending: dict[int, _Pending] = {}
        self._latest: dict[str, int] = {}
        self._next_id = 0
        self._write_name: str | None = None
        self._stopped = False

    @property
    def write_busy(self) -> bool:
        return self._write_name is not None

    @property
    def write_name(self) -> str | None:
        return self._write_name

    @property
    def pending_count(self) -> int:
        return len(self._pending)

    def invalidate(self, kind: str) -> None:
        """Drop still-pending results of kind `kind`."""
        self._latest[kind] = self._latest.get(kind, 0) + 1

    def read(
        self,
        kind: str,
        fn: Callable[[], T],
        on_ok: Callable[[T], None],
        on_err: Callable[[Exception], None],
    ) -> None:
        """Read; only the result of the latest request of `kind` is delivered."""
        self.invalidate(kind)
        self._submit(kind, self._latest[kind], False, fn, on_ok, on_err)

    def write(
        self,
        name: str,
        fn: Callable[[], T],
        on_ok: Callable[[T], None],
        on_err: Callable[[Exception], None],
    ) -> bool:
        """Serialized write. Returns False (without running) if one is already in progress."""
        if self._write_name is not None or self._stopped:
            return False
        self._write_name = name
        self.write_changed.emit(True)
        self._submit(None, 0, True, fn, on_ok, on_err)
        return True

    def shutdown(self, wait_ms: int) -> bool:
        """Ignore future deliveries and wait up to `wait_ms` for threads to finish."""
        self._stopped = True
        self._pool.clear()
        return bool(self._pool.waitForDone(wait_ms))

    def _submit(
        self,
        kind: str | None,
        generation: int,
        write: bool,
        fn: Callable[[], T],
        on_ok: Callable[[T], None],
        on_err: Callable[[Exception], None],
    ) -> None:
        self._next_id += 1
        job_id = self._next_id
        self._pending[job_id] = _Pending(
            kind, generation, write, cast(Callable[[object], None], on_ok), on_err
        )
        self._pool.start(_Job(job_id, fn, self._bridge))

    def _deliver(self, job_id: int, ok: bool, payload: object) -> None:
        entry = self._pending.pop(job_id, None)
        if entry is None:
            return
        if entry.write:
            self._write_name = None
            self.write_changed.emit(False)
        if self._stopped:
            return
        if entry.kind is not None and entry.generation != self._latest.get(entry.kind):
            return
        if ok:
            entry.on_ok(payload)
        else:
            entry.on_err(cast(Exception, payload))
