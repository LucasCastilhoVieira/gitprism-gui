"""Edit mode of the Changes tab: swaps the diff for a text editor on the selected file."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QObject
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QStackedWidget, QWidget

from gitprism.git.models import FileChange, Group
from gitprism.gui import shortcuts
from gitprism.gui.daily_actions import MSG_FILE_MISSING, MSG_FILE_OUTSIDE, resolve_repo_file
from gitprism.gui.file_editor import (
    EditError,
    FileEditor,
    LoadedFile,
    load_text_file,
    save_text_file,
)
from gitprism.gui.files_panel import FilesPanel
from gitprism.gui.state import TAB_CHANGES
from gitprism.gui.tasks import TaskRunner

TIP_NO_FILE = "Selecione um arquivo na lista"
TIP_CONFLICT = "Arquivo em conflito: use Resolver conflitos"
TIP_BUSY = "Aguarde a operação atual terminar"
TIP_OTHER_TAB = "Disponível na aba Alterações"
MSG_BUSY_SAVE = "Aguarde a operação atual terminar para salvar"


def edit_block_reason(change: FileChange | None, root: Path) -> str | None:
    """Why the selected change cannot be edited (None = allowed)."""
    if change is None:
        return TIP_NO_FILE
    if change.group is Group.CONFLICT:
        return TIP_CONFLICT
    base = root.resolve()
    if not (base / change.path).resolve().is_relative_to(base):
        return MSG_FILE_OUTSIDE
    target = resolve_repo_file(base, change.path)
    if target is None or not target.is_file():
        return MSG_FILE_MISSING
    return None


class EditController(QObject):
    def __init__(
        self,
        parent: QWidget,
        *,
        root: Path,
        stack: QStackedWidget,
        diff_page: QWidget,
        files: FilesPanel,
        tasks: TaskRunner,
        current_tab: Callable[[], int],
        confirm: Callable[[str, str, str], bool],
        set_status: Callable[[str], None],
        after_save: Callable[[], None],
    ) -> None:
        super().__init__(parent)
        self._root = root
        self._stack = stack
        self._files = files
        self._tasks = tasks
        self._current_tab = current_tab
        self._confirm = confirm
        self._set_status = set_status
        self._after_save = after_save
        self._loaded: LoadedFile | None = None
        self.editor = FileEditor(stack)
        self._diff_page = diff_page
        stack.addWidget(self.editor)
        self.action: QAction = shortcuts.make_action(
            parent, "edit_file", "✎ Editar arquivo", self.toggle
        )
        self.save_action: QAction = shortcuts.make_action(
            parent, "save_file", "Salvar arquivo", self.save
        )
        self.save_action.setEnabled(False)
        self.editor.save_requested.connect(self.save)
        self.editor.close_requested.connect(self.close)
        files.selection_changed.connect(lambda _c: self.update_state())
        self.update_state()

    @property
    def editing(self) -> bool:
        return self._loaded is not None

    @property
    def has_unsaved(self) -> bool:
        return self.editing and self.editor.modified

    def update_state(self) -> None:
        if self.editing:
            self.action.setEnabled(True)
            self.action.setText("← Voltar ao diff")
            self.action.setToolTip(shortcuts.tooltip("edit_file", "Voltar ao diff"))
            return
        self.action.setText("✎ Editar arquivo")
        reason = None
        if self._current_tab() != TAB_CHANGES:
            reason = TIP_OTHER_TAB
        elif self._tasks.write_busy:
            reason = TIP_BUSY
        else:
            reason = edit_block_reason(self._files.selected_change(), self._root)
        self.action.setEnabled(reason is None)
        self.action.setToolTip(shortcuts.tooltip("edit_file", reason))

    def toggle(self) -> None:
        if self.editing:
            self.close()
        else:
            self.open()

    def open(self) -> None:
        change = self._files.selected_change()
        reason = edit_block_reason(change, self._root)
        if change is None or reason is not None:
            self._set_status(reason or TIP_NO_FILE)
            return
        target = resolve_repo_file(self._root.resolve(), change.path)
        if target is None:
            return
        try:
            loaded = load_text_file(target)
        except EditError as exc:
            self._set_status(str(exc))
            return
        self._loaded = loaded
        self.editor.load(change.path, loaded.text)
        self._stack.setCurrentWidget(self.editor)
        self._files.setEnabled(False)  # one file at a time: save or go back first
        self.save_action.setEnabled(True)
        self.update_state()

    def close(self) -> bool:
        """Back to the diff. Returns False when the user kept editing."""
        if not self.editing:
            return True
        if self.editor.modified and not self._confirm(
            "Descartar as edições não salvas deste arquivo?", "Descartar", "Continuar editando"
        ):
            return False
        self._loaded = None
        self._stack.setCurrentWidget(self._diff_page)
        self._files.setEnabled(True)
        self.save_action.setEnabled(False)
        self._files.tree.setFocus()
        self.update_state()
        return True

    def save(self) -> None:
        loaded = self._loaded
        if loaded is None:
            return
        if self._tasks.write_busy:
            self._set_status(MSG_BUSY_SAVE)
            return
        text = self.editor.text()
        try:
            self._loaded = save_text_file(loaded, text)
        except EditError as exc:
            self._set_status(str(exc))
            return
        self.editor.mark_saved(text)
        self._set_status(f"Arquivo salvo: {loaded.path.name}")
        self._after_save()
