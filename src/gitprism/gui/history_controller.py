"""History tab logic: paged/filtered log, commit files and per-file diff.

All git reads run in threads (`TaskRunner`); callbacks come back on the main
thread, the only one that touches widgets.
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QObject, QTimer, Signal

from gitprism.git.errors import AmbiguousHashError, InvalidSearchError
from gitprism.git.history_tools import FileContent, HistoryTools
from gitprism.git.models import Commit, DiffResult, FileStat, LocalCommits, LogFilter
from gitprism.git.service import LOG_PAGE_SIZE, GitService, is_valid_commit_hash
from gitprism.gui.commit_diff import (
    MSG_FILE_BINARY,
    MSG_FILE_TRUNCATED,
    MSG_FIRST_FILE,
    MSG_LAST_FILE,
    MSG_LOADING_FILE,
    MSG_NO_FILES,
    ViewMode,
    build_all_segments,
    default_selection,
    version_target,
)
from gitprism.gui.diff_format import MSG_LOADING, MSG_NO_COMMIT
from gitprism.gui.history_panel import HistoryPanel
from gitprism.gui.history_search import MSG_SEARCHING
from gitprism.gui.state import Paginator, error_text
from gitprism.gui.tasks import TaskRunner

DIFF_LOADING_DELAY_MS = 300
HASH_REJECTED = "Hash de commit inválido"
KIND_LOG = "log"
KIND_FILES = "commit_files"
KIND_DIFF = "commit_diff"
KIND_LOCAL = "local_commits"

ErrorReporter = Callable[[str, BaseException], None]
StatusSetter = Callable[[str], None]


class HistoryController(QObject):
    """Connect `HistoryPanel` to `GitService` without bloating the main window."""

    loading_changed = Signal()

    def __init__(
        self,
        service: GitService,
        tasks: TaskRunner,
        panel: HistoryPanel,
        report_error: ErrorReporter,
        set_status: StatusSetter,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._service = service
        self._tasks = tasks
        self._panel = panel
        self._report_error = report_error
        self._set_status = set_status
        self._pager = Paginator(LOG_PAGE_SIZE)
        self._filter: LogFilter | None = None
        self._all_branches = False
        self._only_local = False
        self._stale = True
        self._hash: str | None = None
        self._files: list[FileStat] = []
        self._parents: tuple[str, ...] = ()
        self._last_file_row = 1
        self._tools = HistoryTools(service.runner)

        self._diff_timer = QTimer(self)
        self._diff_timer.setSingleShot(True)
        self._diff_timer.setInterval(DIFF_LOADING_DELAY_MS)
        self._diff_timer.timeout.connect(lambda: panel.diff_view.show_info(MSG_LOADING))

        panel.commit_selected.connect(self._on_commit_selected)
        panel.more_requested.connect(self.load_more)
        panel.search_bar.filter_changed.connect(self._on_filter_changed)
        panel.search_bar.escape_pressed.connect(lambda: panel.table.setFocus())
        panel.search_bar.all_branches_changed.connect(self._on_all_branches)
        panel.search_bar.only_local_changed.connect(self._on_only_local)
        panel.commit_files.row_selected.connect(self._show_row)
        panel.nav_bar.next_requested.connect(self.next_file)
        panel.nav_bar.previous_requested.connect(self.previous_file)
        panel.nav_bar.mode_changed.connect(lambda _m: self._reshow())

    @property
    def loading(self) -> bool:
        return self._pager.loading

    @property
    def stale(self) -> bool:
        return self._stale

    def mark_stale(self) -> None:
        self._stale = True

    def reset_filter(self) -> None:
        """Drop the filter (branch switch); the caller does the reload."""
        self._filter = None
        self._panel.set_query("")
        self._panel.search_bar.reset()

    def reload(self) -> None:
        """Reload the first page with the current filter."""
        self._stale = False
        self._pager.begin_reload()
        self.loading_changed.emit()
        log_filter = self._filter
        every, local = self._all_branches, self._only_local
        if log_filter is not None:
            self._panel.search_bar.set_result(MSG_SEARCHING)
        self._tasks.read(
            KIND_LOG,
            lambda: self._service.log(
                0, LOG_PAGE_SIZE, log_filter, all_branches=every, only_local=local
            ),
            self._on_first_page,
            self._on_log_error,
        )
        self.reload_local()

    def reload_local(self) -> None:
        """Which commits are local (not pushed yet): drives the ↑ mark and the footer."""
        every = self._all_branches

        def show(local: LocalCommits) -> None:
            self._panel.search_bar.set_local_available(local.has_remote)
            self._panel.set_local(local)

        self._tasks.read(
            KIND_LOCAL,
            lambda: self._service.local_commits(all_branches=every),
            show,
            lambda _exc: None,
        )

    def load_more(self) -> None:
        skip = self._pager.begin_next()
        if skip is None:
            return
        self.loading_changed.emit()
        log_filter = self._filter
        every, local = self._all_branches, self._only_local
        self._tasks.read(
            KIND_LOG,
            lambda: self._service.log(
                skip, LOG_PAGE_SIZE, log_filter, all_branches=every, only_local=local
            ),
            self._on_next_page,
            self._on_log_error,
        )

    def _on_all_branches(self, enabled: bool) -> None:
        self._all_branches = enabled
        self.reload()

    def _on_only_local(self, enabled: bool) -> None:
        self._only_local = enabled
        self._panel.set_only_local(enabled)
        self.reload()

    def _on_filter_changed(self, log_filter: object) -> None:
        self._filter = log_filter if isinstance(log_filter, LogFilter) else None
        self._panel.set_query(self._filter.text if self._filter else "")
        self.reload()

    def _on_first_page(self, commits: list[Commit]) -> None:
        self._pager.finish(len(commits))
        self._panel.search_bar.set_result("")
        self._panel.set_commits(commits, end_reached=self._pager.end_reached)
        self.loading_changed.emit()

    def _on_next_page(self, commits: list[Commit]) -> None:
        self._pager.finish(len(commits))
        self._panel.append_commits(commits, end_reached=self._pager.end_reached)
        self.loading_changed.emit()

    def _on_log_error(self, exc: Exception) -> None:
        self._pager.fail()
        self.loading_changed.emit()
        if isinstance(exc, (InvalidSearchError, AmbiguousHashError)):
            self._panel.search_bar.set_result(error_text(exc))
            return
        self._panel.search_bar.set_result("")
        self._panel.footer.setText(f"Falha ao carregar o histórico: {error_text(exc)}")
        self._report_error("Falha ao carregar o histórico", exc)

    def _clear_commit(self, message: str) -> None:
        self._diff_timer.stop()
        self._hash = None
        self._files = []
        self._tasks.invalidate(KIND_FILES)
        self._tasks.invalidate(KIND_DIFF)
        self._panel.commit_files.clear()
        self._panel.nav_bar.set_state(None, 0, 0)
        self._panel.diff_view.show_info(message)

    def _on_commit_selected(self, commit: object) -> None:
        if not isinstance(commit, Commit):
            self._clear_commit(MSG_NO_COMMIT)
            return
        if not is_valid_commit_hash(commit.full_hash):
            self._clear_commit(HASH_REJECTED)
            self._panel.diff_view.show_error(HASH_REJECTED)
            self._report_error("Falha ao obter o diff do commit", ValueError(HASH_REJECTED))
            return
        full_hash = commit.full_hash
        self._parents = commit.parents
        row = self._panel.commit_files.current_row()
        keep_path = None
        if row and 0 < row <= len(self._files):
            keep_path = self._files[row - 1].path
        self._hash = full_hash
        self._tasks.invalidate(KIND_DIFF)
        self._panel.commit_files.set_loading()
        self._panel.nav_bar.set_state(None, 0, 0)
        self._diff_timer.start()

        def load() -> tuple[list[FileStat], bool]:
            files = self._service.commit_files(full_hash)
            return files, self._service.parent_count(full_hash) > 1

        self._tasks.read(
            KIND_FILES,
            load,
            lambda result: self._on_files_ready(full_hash, keep_path, result),
            self._on_commit_error,
        )

    def _on_files_ready(
        self, full_hash: str, keep_path: str | None, result: tuple[list[FileStat], bool]
    ) -> None:
        if full_hash != self._hash:
            return
        files, merge = result
        self._files = files
        row = default_selection(files, keep_path)
        self._panel.commit_files.set_files(files, merge=merge, select_row=row if files else None)
        self._show_row(row)

    def _on_commit_error(self, exc: Exception) -> None:
        self._diff_timer.stop()
        self._panel.diff_view.show_error(error_text(exc))
        self._report_error("Falha ao obter o diff do commit", exc)

    def _show_row(self, row: int) -> None:
        full_hash = self._hash
        if full_hash is None:
            return
        files = self._files
        listed = self._panel.commit_files.listed_count()
        self._panel.nav_bar.set_state(row or None, listed, row)
        if row:
            self._last_file_row = row
        self._tasks.invalidate(KIND_DIFF)
        if not files:
            self._diff_timer.stop()
            self._panel.diff_view.show_info(MSG_NO_FILES)
            return
        self._diff_timer.start()
        if row == 0:
            self._tasks.read(
                KIND_DIFF,
                lambda: self._service.commit_full_diff(full_hash),
                lambda result: self._on_all_diff(full_hash, result),
                self._on_commit_error,
            )
            return
        stat = files[row - 1]
        mode = self._panel.nav_bar.mode
        if mode is not ViewMode.DIFF:
            self._show_version(full_hash, stat, mode)
            return
        self._tasks.read(
            KIND_DIFF,
            lambda: self._service.commit_file_diff(full_hash, stat),
            lambda result: self._on_file_diff(full_hash, result),
            self._on_commit_error,
        )

    def _reshow(self) -> None:
        row = self._panel.commit_files.current_row()
        if row is not None and self._hash is not None:
            self._show_row(row)

    def _show_version(self, full_hash: str, stat: FileStat, mode: ViewMode) -> None:
        """Whole file before or after the commit, in the same panel as the diff."""
        target = version_target(full_hash, self._parents, stat, mode)
        view = self._panel.diff_view
        revision = target.revision
        if revision is None:
            self._diff_timer.stop()
            view.show_info(target.missing)
            return
        self._diff_timer.stop()
        view.show_info(MSG_LOADING_FILE)
        path = target.path

        def show(content: FileContent) -> None:
            if full_hash != self._hash:
                return
            if content.binary:
                view.show_info(MSG_FILE_BINARY)
                return
            note = MSG_FILE_TRUNCATED if content.truncated else ""
            view.show_file(path, content.text, target.title, note=note)

        self._tasks.read(
            KIND_DIFF,
            lambda: self._tools.file_at(revision, path),
            show,
            self._on_commit_error,
        )

    def _on_all_diff(self, full_hash: str, result: DiffResult) -> None:
        if full_hash != self._hash:
            return
        self._diff_timer.stop()
        self._panel.diff_view.set_segments(build_all_segments(self._files, result))

    def _on_file_diff(self, full_hash: str, result: DiffResult) -> None:
        if full_hash != self._hash:
            return
        self._diff_timer.stop()
        self._panel.diff_view.show_diff(result)

    def next_file(self) -> None:
        self._step(1)

    def previous_file(self) -> None:
        self._step(-1)

    def _step(self, delta: int) -> None:
        panel = self._panel.commit_files
        current = panel.current_row()
        total = panel.listed_count()
        if current is None or total == 0:
            return
        target = current + delta
        if target > total:
            self._set_status(MSG_LAST_FILE)
        elif target < 0:
            self._set_status(MSG_FIRST_FILE)
        else:
            panel.select_row(target)

    def toggle_all(self) -> None:
        """`All` ↔ last selected file."""
        panel = self._panel.commit_files
        total = panel.listed_count()
        if total == 0:
            return
        if panel.current_row() == 0:
            panel.select_row(min(self._last_file_row, total))
        else:
            panel.select_row(0)
