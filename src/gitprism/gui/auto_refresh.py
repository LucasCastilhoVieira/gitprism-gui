"""Refresh the window when files change on disk (no need to press F5).

Watches the worktree folders listed by git (ignored ones are skipped) and the
git dir. Bursts of events are merged by a short debounce.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QFileSystemWatcher, QObject, QTimer, Signal

from gitprism.git.service import GitService
from gitprism.gui.tasks import TaskRunner

DEBOUNCE_MS = 400
MAX_WATCHED_FOLDERS = 3000
KIND = "watch_paths"


class AutoRefresher(QObject):
    worktree_changed = Signal()  # a file of the project changed
    repo_changed = Signal()  # HEAD, branches, index or refs changed

    def __init__(
        self, service: GitService, tasks: TaskRunner, parent: QObject | None = None
    ) -> None:
        super().__init__(parent)
        self._service = service
        self._tasks = tasks
        self._enabled = True
        self._git_dir: Path | None = None
        self._repo_event = False
        self.watcher = QFileSystemWatcher(self)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(DEBOUNCE_MS)
        self._timer.timeout.connect(self._fire)
        self.watcher.directoryChanged.connect(self._on_event)
        self.watcher.fileChanged.connect(self._on_event)

    @property
    def enabled(self) -> bool:
        return self._enabled

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = enabled
        if enabled:
            self.rescan()
        else:
            self._timer.stop()
            self._unwatch(self.watcher.directories() + self.watcher.files())

    def watched(self) -> list[str]:
        return self.watcher.directories() + self.watcher.files()

    def rescan(self) -> None:
        """Recompute the watched folders (new folders appear after each change)."""
        if not self._enabled:
            return
        self._tasks.read(
            KIND,
            lambda: self._service.watch_paths(MAX_WATCHED_FOLDERS),
            self._apply,
            lambda _exc: None,
        )

    def _apply(self, value: tuple[Path, list[Path]]) -> None:
        if not self._enabled:
            return
        git_dir, folders = value
        self._git_dir = git_dir
        wanted = {str(folder) for folder in folders if folder.is_dir()}
        for extra in (git_dir, git_dir / "refs" / "heads"):
            if extra.is_dir():
                wanted.add(str(extra))
        current = set(self.watcher.directories())
        self._unwatch(sorted(current - wanted))
        new = sorted(wanted - current)
        if new:
            self.watcher.addPaths(new)

    def _unwatch(self, paths: list[str]) -> None:
        if paths:
            self.watcher.removePaths(paths)

    def _on_event(self, path: str) -> None:
        if not self._enabled:
            return
        git_dir = self._git_dir
        if git_dir is not None and Path(path).is_relative_to(git_dir):
            self._repo_event = True
        self._timer.start()

    def _fire(self) -> None:
        repo, self._repo_event = self._repo_event, False
        if repo:
            self.repo_changed.emit()
        else:
            self.worktree_changed.emit()
        self.rescan()
