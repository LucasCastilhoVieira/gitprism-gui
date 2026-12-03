"""Graph tab logic: loads the log in a thread and feeds `CommitGraphPanel`."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QObject

from gitprism.git.history_tools import Divergence, HistoryTools
from gitprism.git.models import Commit, FileStat
from gitprism.git.service import GitService
from gitprism.gui.commit_diff import build_all_segments
from gitprism.gui.commit_graph_detail import MSG_LOADING as MSG_LOADING_COMMIT
from gitprism.gui.commit_graph_panel import MSG_LOADING, CommitGraphPanel
from gitprism.gui.state import error_text
from gitprism.gui.tasks import TaskRunner

GRAPH_PAGE = 200
KIND_GRAPH = "commit_graph"
KIND_LOCAL = "graph_local"
KIND_COMPARE = "graph_compare"
KIND_REFS = "graph_refs"
KIND_FILES = "graph_files"
KIND_DIFF = "graph_diff"


class CommitGraphController(QObject):
    def __init__(
        self,
        service: GitService,
        tasks: TaskRunner,
        panel: CommitGraphPanel,
        report_error: Callable[[str, BaseException], None],
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._service = service
        self._tasks = tasks
        self._panel = panel
        self._report_error = report_error
        self._limit = GRAPH_PAGE
        self._stale = True
        panel.options_changed.connect(self._restart)
        panel.refresh_requested.connect(self.reload)
        panel.more_requested.connect(self._more)
        panel.commit_selected.connect(self._load_files)
        panel.detail.file_chosen.connect(self._load_diff)
        panel.compare_requested.connect(self.compare)
        panel.compare_refs_needed.connect(self._load_refs)
        self._tools = HistoryTools(service.runner)
        self._last_compare: tuple[str, str] | None = None
        self._hash: str | None = None
        self._files: list[FileStat] = []

    @property
    def stale(self) -> bool:
        return self._stale

    def mark_stale(self) -> None:
        self._stale = True

    def _restart(self) -> None:
        self._limit = GRAPH_PAGE
        self.reload()

    def _more(self) -> None:
        self._limit += GRAPH_PAGE
        self.reload()

    def reload(self) -> None:
        self._stale = False
        limit = self._limit
        every = self._panel.all_branches.isChecked()
        if self._panel.layout_data is None:
            self._panel.show_message(MSG_LOADING)
        self._tasks.read(
            KIND_GRAPH,
            lambda: self._service.log(0, limit, all_branches=every),
            lambda commits: self._after_load(commits, limit),
            self._on_error,
        )

        self._tasks.read(
            KIND_LOCAL,
            lambda: self._service.local_commits(all_branches=every),
            self._panel.set_local,
            lambda _exc: None,
        )

    def _on_error(self, exc: Exception) -> None:
        self._panel.show_message(error_text(exc))
        self._report_error("Falha ao carregar o gráfico", exc)

    def _load_files(self, commit_hash: str) -> None:
        self._hash = commit_hash
        self._files = []
        self._tasks.invalidate(KIND_DIFF)
        self._tasks.read(
            KIND_FILES,
            lambda: self._service.commit_files(commit_hash),
            lambda files: self._on_files(commit_hash, files),
            self._on_detail_error,
        )

    def _on_files(self, commit_hash: str, files: list[FileStat]) -> None:
        if commit_hash != self._hash:
            return
        self._files = files
        self._panel.detail.set_files(files)

    def _load_diff(self, row: int) -> None:
        commit_hash = self._hash
        files = self._files
        if commit_hash is None or not 0 <= row <= len(files):
            return
        view = self._panel.detail.diff
        view.show_info(MSG_LOADING_COMMIT)
        if row == 0:
            self._tasks.read(
                KIND_DIFF,
                lambda: self._service.commit_full_diff(commit_hash),
                lambda result: view.set_segments(build_all_segments(files, result)),
                self._on_detail_error,
            )
            return
        stat = files[row - 1]
        self._tasks.read(
            KIND_DIFF,
            lambda: self._service.commit_file_diff(commit_hash, stat),
            lambda result: view.show_diff(result),
            self._on_detail_error,
        )

    def _on_detail_error(self, exc: Exception) -> None:
        self._panel.detail.diff.show_error(error_text(exc))
        self._report_error("Falha ao obter o commit", exc)

    def _load_refs(self) -> None:
        self._tasks.read(
            KIND_REFS,
            self._tools.list_refs,
            lambda refs: self._panel.set_ref_choices(
                [r.name for r in refs if not r.name.endswith("/HEAD")]
            ),
            lambda _exc: None,
        )

    def compare(self, left: str, right: str) -> None:
        self._last_compare = (left, right)
        self._tasks.read(
            KIND_COMPARE,
            lambda: self._tools.divergence(left, right),
            lambda result: self._on_compare(result, left, right),
            lambda exc: self._panel.show_compare_error(error_text(exc)),
        )

    def _on_compare(self, result: Divergence, left: str, right: str) -> None:
        if self._last_compare == (left, right):
            self._panel.set_comparison(result, left, right)

    def _after_load(self, commits: list[Commit], limit: int) -> None:
        self._panel.set_commits(commits, more=len(commits) >= limit)
        if self._panel.comparison is not None and self._last_compare is not None:
            self.compare(*self._last_compare)  # branches may have moved
