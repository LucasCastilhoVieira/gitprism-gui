"""Everyday actions: copy hash/path, discard, open file and folder.

Keeps `MainWindow` small. Git writes still go through `TaskRunner` (via the
window's `write`); only the main thread touches widgets.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QObject, QUrl
from PySide6.QtGui import QAction, QDesktopServices, QGuiApplication
from PySide6.QtWidgets import QTabWidget, QWidget

from gitprism.git.models import FileChange
from gitprism.git.service import GitService, discard_block_reason
from gitprism.gui import shortcuts
from gitprism.gui.action_bars import label_action
from gitprism.gui.files_panel import FilesPanel
from gitprism.gui.history_panel import HistoryPanel
from gitprism.gui.state import TAB_CHANGES
from gitprism.gui.tasks import TaskRunner

MSG_NO_FILE = "Nenhum arquivo selecionado"
MSG_FILE_MISSING = "O arquivo não existe no disco"
MSG_FILE_OUTSIDE = "O arquivo está fora do repositório"
MSG_OPEN_FAILED = "Não foi possível abrir no aplicativo padrão"
MSG_DISCARD_CANCELLED = "Descarte cancelado"

StatusSetter = Callable[[str], None]
Confirmer = Callable[[str, str, str], bool]
UrlOpener = Callable[[QUrl], bool]
Writer = Callable[..., bool]


def resolve_repo_file(root: Path, relative: str) -> Path | None:
    """Absolute path of the file if it exists and is inside `root` (after resolve())."""
    base = root.resolve()
    target = (base / relative).resolve()
    if target == base or not target.is_relative_to(base):
        return None
    return target if target.exists() else None


def discard_question(change: FileChange) -> str:
    return f"Descartar alterações de {change.label}? Isso não pode ser desfeito."


class DailyActions(QObject):
    """Create and maintain the copy, discard and open actions."""

    def __init__(
        self,
        parent: QWidget,
        *,
        service: GitService,
        tasks: TaskRunner,
        tabs: QTabWidget,
        files: FilesPanel,
        history: HistoryPanel,
        set_status: StatusSetter,
        write: Writer,
        confirm: Confirmer,
    ) -> None:
        super().__init__(parent)
        self._service = service
        self._tasks = tasks
        self._tabs = tabs
        self._files = files
        self._history = history
        self._set_status = set_status
        self._write = write
        self._confirm = confirm
        self.open_url: UrlOpener = QDesktopServices.openUrl

        make = shortcuts.make_action
        self.copy_hash_action = make(parent, "copy_hash", "Copiar hash", self.copy_hash)
        self.copy_short_hash_action = QAction("Copiar hash curto", parent)
        self.copy_short_hash_action.setToolTip(shortcuts.tooltip("copy_short_hash"))
        label_action(self.copy_short_hash_action, "copy_short_hash")
        self.copy_short_hash_action.triggered.connect(lambda _c=False: self.copy_short_hash())
        self.copy_path_action = make(parent, "copy_path", "Copiar caminho", self.copy_path)
        self.discard_action = make(parent, "discard", "Descartar alterações…", self.discard)
        self.open_file_action = make(parent, "open_file", "Abrir arquivo", self.open_file)
        self.open_folder_action = make(parent, "open_folder", "Abrir pasta", self.open_folder)
        self.actions = (
            self.copy_hash_action,
            self.copy_path_action,
            self.discard_action,
            self.open_file_action,
            self.open_folder_action,
        )
        files.set_context_actions(
            (self.copy_path_action, self.open_file_action, self.discard_action)
        )
        history.set_context_actions((self.copy_hash_action, self.copy_short_hash_action))

        tabs.currentChanged.connect(lambda _i: self.refresh_state())
        files.selection_changed.connect(lambda _c: self.refresh_state())
        history.commit_selected.connect(lambda _c: self.refresh_state())
        history.commit_files.row_selected.connect(lambda _r: self.refresh_state())
        self.refresh_state()

    def _has_commits(self) -> bool:
        snapshot = self._files.snapshot
        return snapshot.has_commits if snapshot is not None else True

    def _in_changes(self) -> bool:
        return self._tabs.currentIndex() == TAB_CHANGES

    def _history_file_path(self) -> str | None:
        panel = self._history.commit_files
        row = panel.current_row()
        if not row or not 0 < row <= len(panel.files):
            return None
        return panel.files[row - 1].path

    def refresh_state(self) -> None:
        """Enable/disable the actions based on the tab, the selection and running writes."""
        in_changes = self._in_changes()
        change = self._files.selected_change() if in_changes else None
        has_commit = not in_changes and self._history.selected_commit() is not None
        self.copy_hash_action.setEnabled(has_commit)
        self.copy_short_hash_action.setEnabled(has_commit)
        self.copy_path_action.setEnabled(
            change is not None or (not in_changes and self._history_file_path() is not None)
        )
        self.open_file_action.setEnabled(change is not None)
        reason = None
        if change is not None:
            reason = discard_block_reason(change, has_commits=self._has_commits())
        self.discard_action.setEnabled(
            change is not None and reason is None and not self._tasks.write_busy
        )
        self.discard_action.setToolTip(reason or shortcuts.tooltip("discard"))

    @staticmethod
    def _to_clipboard(text: str) -> None:
        QGuiApplication.clipboard().setText(text)

    def copy_hash(self) -> None:
        commit = self._history.selected_commit()
        if self._in_changes() or commit is None:
            return
        self._to_clipboard(commit.full_hash)
        self._set_status(f"Hash copiado: {commit.full_hash}")

    def copy_short_hash(self) -> None:
        commit = self._history.selected_commit()
        if self._in_changes() or commit is None:
            return
        self._to_clipboard(commit.short_hash)
        self._set_status(f"Hash curto copiado: {commit.short_hash}")

    def copy_path(self) -> None:
        if self._in_changes():
            change = self._files.selected_change()
            path = change.path if change is not None else None
        else:
            path = self._history_file_path()
        if path is None:
            self._set_status(MSG_NO_FILE)
            return
        self._to_clipboard(path)
        self._set_status(f"Caminho copiado: {path}")

    def discard(self) -> None:
        change = self._files.selected_change()
        if not self._in_changes() or change is None or self._tasks.write_busy:
            return
        has_commits = self._has_commits()
        reason = discard_block_reason(change, has_commits=has_commits)
        if reason is not None:
            self._set_status(reason)
            return
        if not self._confirm(discard_question(change), "Descartar", "Cancelar"):
            self._set_status(MSG_DISCARD_CANCELLED)
            return
        label = change.label
        self._write(
            "descarte",
            lambda: self._service.discard(change, has_commits=has_commits),
            lambda _v: self._set_status(f"Alterações de {label} descartadas"),
        )

    def open_file(self) -> None:
        change = self._files.selected_change()
        if not self._in_changes() or change is None:
            self._set_status(MSG_NO_FILE)
            return
        root = self._service.root.resolve()
        target = resolve_repo_file(root, change.path)
        if target is None:
            outside = not (root / change.path).resolve().is_relative_to(root)
            self._set_status(MSG_FILE_OUTSIDE if outside else MSG_FILE_MISSING)
            return
        self._open(target)

    def open_folder(self) -> None:
        self._open(self._service.root.resolve())

    def _open(self, target: Path) -> None:
        if not self.open_url(QUrl.fromLocalFile(str(target))):
            self._set_status(MSG_OPEN_FAILED)
