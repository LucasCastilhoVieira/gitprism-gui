"""Changes tab extras: line counts, group staging, `.gitignore` rules and cleaning untracked files.

Git writes go through the window's `write` (serialized, in a thread). Cleaning
never deletes: files go to the system trash, so they can be recovered.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path

from PySide6.QtCore import QFile, QObject, Qt, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from gitprism.git.changes import ChangeService, IgnoreError, IgnoreMode, StatMap, gitignore_pattern
from gitprism.git.errors import GitPrismError
from gitprism.git.models import FileChange, Group, StatusSnapshot
from gitprism.gui import shortcuts
from gitprism.gui.files_panel import FilesPanel
from gitprism.gui.tasks import TaskRunner

TIP_BUSY = "Aguarde a operação atual terminar"
MSG_NOTHING = "Nenhum arquivo não rastreado para limpar."
MSG_CLEAN_HINT = (
    "Estes arquivos ainda não estão no git. Os marcados vão para a lixeira do sistema, "
    "de onde dá para recuperá-los. Arquivos ignorados pelo .gitignore não aparecem aqui."
)
MSG_NOT_IGNORED = (
    "A regra foi gravada no .gitignore, mas o git ainda não ignora este arquivo "
    "(talvez outra regra com “!” o libere)."
)
MSG_GONE = "já não é um arquivo não rastreado"
MSG_OUTSIDE = "fora do repositório"
MSG_TRASH_FAILED = "a lixeira do sistema recusou o arquivo"


def move_to_trash(root: Path, paths: Sequence[str], allowed: set[str]) -> tuple[int, list[str]]:
    """Send `paths` to the trash; returns (moved, problems). Only `allowed` paths are touched."""
    base = root.resolve()
    moved = 0
    problems: list[str] = []
    folders: set[Path] = set()
    for rel in paths:
        target = root / rel
        if rel not in allowed:
            problems.append(f"{rel}: {MSG_GONE}")
        elif not target.parent.resolve().is_relative_to(base):
            problems.append(f"{rel}: {MSG_OUTSIDE}")
        elif not (target.exists() or target.is_symlink()):
            problems.append(f"{rel}: {MSG_GONE}")
        elif QFile.moveToTrash(str(target)):
            moved += 1
            folders.add(target.parent)
        else:
            problems.append(f"{rel}: {MSG_TRASH_FAILED}")
    for folder in sorted(folders, key=lambda f: len(f.parts), reverse=True):
        current = folder
        while current != base and current.is_relative_to(base):
            try:
                current.rmdir()  # only succeeds when empty
            except OSError:
                break
            current = current.parent
    return moved, problems


class CleanDialog(QDialog):
    """Preview of the untracked files, each one checkable, before they go to the trash."""

    submitted = Signal(list)  # list[str]

    def __init__(self, paths: Sequence[str], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Limpar arquivos não rastreados")
        self.resize(560, 420)
        hint = QLabel(MSG_CLEAN_HINT, self)
        hint.setWordWrap(True)
        hint.setProperty("role", "secondary")
        self.list = QListWidget(self)
        self.list.setAccessibleName("Arquivos não rastreados")
        for path in paths:
            item = QListWidgetItem(path)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked)
            self.list.addItem(item)
        self.summary = QLabel("", self)
        self.all_button = QPushButton("Marcar todos", self)
        self.none_button = QPushButton("Desmarcar todos", self)
        self.clean_button = QPushButton("Mover para a lixeira", self)
        self.clean_button.setProperty("variant", "danger")
        self.cancel_button = QPushButton("Cancelar", self)
        self.cancel_button.setDefault(True)
        buttons = QHBoxLayout()
        buttons.addWidget(self.all_button)
        buttons.addWidget(self.none_button)
        buttons.addStretch(1)
        buttons.addWidget(self.clean_button)
        buttons.addWidget(self.cancel_button)
        layout = QVBoxLayout(self)
        layout.addWidget(hint)
        layout.addWidget(self.list, 1)
        layout.addWidget(self.summary)
        layout.addLayout(buttons)
        self.list.itemChanged.connect(lambda _i: self._update())
        self.all_button.clicked.connect(lambda _c=False: self.set_all(True))
        self.none_button.clicked.connect(lambda _c=False: self.set_all(False))
        self.clean_button.clicked.connect(lambda _c=False: self._submit())
        self.cancel_button.clicked.connect(lambda _c=False: self.reject())
        self._update()

    def checked_paths(self) -> list[str]:
        paths: list[str] = []
        for row in range(self.list.count()):
            item = self.list.item(row)
            if item is not None and item.checkState() is Qt.CheckState.Checked:
                paths.append(item.text())
        return paths

    def set_all(self, checked: bool) -> None:
        state = Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
        for row in range(self.list.count()):
            item = self.list.item(row)
            if item is not None:
                item.setCheckState(state)

    def _update(self) -> None:
        count = len(self.checked_paths())
        self.summary.setText(f"{count} de {self.list.count()} arquivo(s) marcados")
        self.clean_button.setEnabled(count > 0)

    def _submit(self) -> None:
        paths = self.checked_paths()
        if paths:
            self.submitted.emit(paths)
            self.accept()


class ChangesController(QObject):
    def __init__(
        self,
        parent: QWidget,
        *,
        service: ChangeService,
        root: Path,
        files: FilesPanel,
        tasks: TaskRunner,
        write: Callable[..., bool],
        set_status: Callable[[str], None],
        report: Callable[[str, BaseException], None],
        snapshot: Callable[[], StatusSnapshot | None],
    ) -> None:
        super().__init__(parent)
        self._parent = parent
        self._service = service
        self._root = root
        self._files = files
        self._tasks = tasks
        self._write = write
        self._set_status = set_status
        self._report = report
        self._snapshot = snapshot
        self.dialog: CleanDialog | None = None

        self.ignore_file_action = QAction("Ignorar este arquivo", parent)
        self.ignore_ext_action = QAction("Ignorar todos os arquivos com esta extensão", parent)
        self.ignore_folder_action = QAction("Ignorar a pasta deste arquivo", parent)
        for action, mode in (
            (self.ignore_file_action, IgnoreMode.FILE),
            (self.ignore_ext_action, IgnoreMode.EXTENSION),
            (self.ignore_folder_action, IgnoreMode.FOLDER),
        ):
            action.triggered.connect(lambda _c=False, m=mode: self.ignore_selected(m))
        self.clean_action: QAction = shortcuts.make_action(
            parent, "clean_untracked", "Limpar arquivos não rastreados…", self.open_clean
        )
        self.actions = (self.clean_action,)
        files.set_extra_context(self.context_actions)
        files.add_more_action(self.clean_action)
        files.group_requested.connect(self.stage_group)
        self.update_state()

    def update_state(self) -> None:
        busy = self._tasks.write_busy
        snapshot = self._snapshot()
        has_untracked = snapshot is not None and bool(snapshot.untracked)
        reason = TIP_BUSY if busy else None if has_untracked else MSG_NOTHING
        self.clean_action.setEnabled(not busy)
        self.clean_action.setToolTip(
            shortcuts.tooltip("clean_untracked", reason)
            if reason
            else shortcuts.tooltip("clean_untracked")
        )

    # -- line counts ---------------------------------------------------------------------

    def load_stats(self, snapshot: StatusSnapshot) -> None:
        changes = snapshot.changes

        def read() -> StatMap:
            return self._service.stats(changes)

        self._tasks.read("change_stats", read, self._files.set_stats, lambda _e: None)

    # -- groups --------------------------------------------------------------------------

    def stage_group(self, group: object) -> None:
        snapshot = self._snapshot()
        if self._tasks.write_busy or snapshot is None or not isinstance(group, Group):
            return
        changes = [c for c in snapshot.changes if c.group is group]
        if not changes:
            return
        has_commits = snapshot.has_commits
        if group is Group.STAGED:
            self._write(
                "unstage do grupo",
                lambda: self._service.unstage_many(changes, has_commits=has_commits),
                lambda _v: self._set_status(f"{len(changes)} arquivo(s) fora do stage"),
            )
        elif group in (Group.UNSTAGED, Group.UNTRACKED):
            self._write(
                "stage do grupo",
                lambda: self._service.stage_many(changes),
                lambda _v: self._set_status(f"{len(changes)} arquivo(s) em stage"),
            )

    # -- .gitignore ----------------------------------------------------------------------

    def context_actions(self, change: FileChange) -> list[QAction]:
        """Ignore rules offered in the context menu of an untracked file."""
        if change.group is not Group.UNTRACKED:
            return []
        busy = self._tasks.write_busy
        result: list[QAction] = []
        for action, mode in (
            (self.ignore_file_action, IgnoreMode.FILE),
            (self.ignore_ext_action, IgnoreMode.EXTENSION),
            (self.ignore_folder_action, IgnoreMode.FOLDER),
        ):
            try:
                rule = gitignore_pattern(change.path, mode)
            except IgnoreError:
                continue
            action.setToolTip(f"Acrescenta {rule} ao .gitignore")
            action.setEnabled(not busy)
            result.append(action)
        return result

    def ignore_selected(self, mode: IgnoreMode) -> None:
        change = self._files.selected_change()
        if change is None or change.group is not Group.UNTRACKED or self._tasks.write_busy:
            return
        path = change.path

        def run() -> tuple[str, bool, bool]:
            rule, added = self._service.ignore(path, mode)
            return rule, added, self._service.is_ignored(path)

        def done(value: object) -> None:
            if not (isinstance(value, tuple) and len(value) == 3):
                return
            rule, added, ignored = value
            if not ignored:
                self._set_status(MSG_NOT_IGNORED)
            elif added:
                self._set_status(f"Regra {rule} adicionada ao .gitignore")
            else:
                self._set_status(f"A regra {rule} já estava no .gitignore")

        self._write("ignorar", run, done, label="ignorar")

    # -- clean ---------------------------------------------------------------------------

    def open_clean(self) -> None:
        if self._tasks.write_busy:
            return
        self._tasks.read(
            "untracked_files",
            self._service.untracked_files,
            self._show_clean,
            lambda exc: self._report("Falha ao listar arquivos não rastreados", exc),
        )

    def _show_clean(self, paths: list[str]) -> None:
        if not paths:
            self._set_status(MSG_NOTHING)
            return
        if self.dialog is not None:
            self.dialog.close()
        dialog = CleanDialog(paths, self._parent)
        dialog.submitted.connect(self._clean)
        dialog.finished.connect(lambda _r: self._forget(dialog))
        self.dialog = dialog
        dialog.open()

    def _forget(self, dialog: CleanDialog) -> None:
        if self.dialog is dialog:
            self.dialog = None
        dialog.deleteLater()

    def _clean(self, paths: list[str]) -> None:
        root = self._root

        def run() -> tuple[int, list[str]]:
            allowed = set(self._service.untracked_files())
            return move_to_trash(root, paths, allowed)

        def done(value: object) -> None:
            if not (isinstance(value, tuple) and len(value) == 2):
                return
            moved, problems = value
            self._set_status(f"{moved} arquivo(s) movidos para a lixeira")
            if problems:
                shown = "\n".join(problems[:10])
                self._report("Alguns arquivos não foram para a lixeira", GitPrismError(shown))

        self._write("limpar", run, done, label="limpar não rastreados")
