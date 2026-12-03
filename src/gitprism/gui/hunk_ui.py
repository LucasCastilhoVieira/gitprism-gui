"""Stage or unstage one hunk, or the selected lines, straight from the diff."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QObject
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QLabel, QWidget

from gitprism.git.models import DiffResult, FileChange, Group
from gitprism.git.patching import (
    MSG_BINARY,
    MSG_NO_HUNK,
    MSG_NO_LINES,
    FileDiff,
    PatchError,
    PatchService,
    parse_file_diff,
)
from gitprism.gui import shortcuts
from gitprism.gui.diffview import DiffView
from gitprism.gui.files_panel import FilesPanel
from gitprism.gui.tasks import TaskRunner

TIP_BUSY = "Aguarde a operação atual terminar"
TIP_EDITING = "Volte ao diff para separar trechos"
TIP_NO_DIFF = "Selecione um arquivo modificado para separar trechos"
MSG_MISMATCH = "O diff exibido não corresponde ao arquivo: atualize."
MSG_MULTI = "A seleção atravessa mais de um trecho: selecione dentro de um só."
MSG_TRUNCATED = "O diff é grande demais e foi truncado: faça stage do arquivo inteiro."


class HunkController(QObject):
    def __init__(
        self,
        parent: QWidget,
        *,
        service: PatchService,
        view: DiffView,
        files: FilesPanel,
        tasks: TaskRunner,
        write: Callable[..., bool],
        set_status: Callable[[str], None],
        diff_visible: Callable[[], bool],
    ) -> None:
        super().__init__(parent)
        self._service = service
        self._view = view
        self._files = files
        self._tasks = tasks
        self._write = write
        self._set_status = set_status
        self._diff_visible = diff_visible
        self._change: FileChange | None = None
        self._text = ""
        self._diff: FileDiff | None = None
        self._why = TIP_NO_DIFF
        make = shortcuts.make_action
        self.hunk_action: QAction = make(parent, "stage_hunk", "＋ Trecho", self.apply_hunk)
        self.lines_action: QAction = make(parent, "stage_lines", "＋ Linhas", self.apply_lines)
        self.actions = (self.hunk_action, self.lines_action)
        self.indicator = QLabel("", parent)
        self.indicator.setProperty("role", "secondary")
        view.cursorPositionChanged.connect(self._on_cursor)
        self.update_state()

    # -- diff ----------------------------------------------------------------------------

    def clear(self) -> None:
        self._change, self._text, self._diff, self._why = None, "", None, TIP_NO_DIFF
        self._view.set_active_range(None)
        self.update_state()

    def set_diff(self, change: FileChange, result: DiffResult) -> None:
        """Called when the diff of `change` is shown."""
        self._change, self._text, self._diff = change, result.text, None
        if change.group not in (Group.STAGED, Group.UNSTAGED):
            self._why = "Só arquivos modificados têm trechos separáveis"
        elif change.orig_path is not None or "R" in change.code or "C" in change.code:
            self._why = "Arquivo renomeado: faça stage do arquivo inteiro"
        elif result.binary:
            self._why = MSG_BINARY
        elif result.omitted_lines:
            self._why = MSG_TRUNCATED
        else:
            try:
                diff = parse_file_diff(result.text) if result.text.strip() else None
            except PatchError as exc:
                self._why = exc.message
            else:
                if diff is None:
                    self._why = TIP_NO_DIFF
                else:
                    raw = result.text.split("\n")
                    count = len(raw) - 1 if raw and raw[-1] == "" else len(raw)
                    if len(self._view.lines) - 1 != count:
                        self._why = MSG_MISMATCH
                    else:
                        self._diff, self._why = diff, ""
        self._on_cursor()
        self.update_state()

    # -- state ---------------------------------------------------------------------------

    def _reason(self) -> str:
        if self._tasks.write_busy:
            return TIP_BUSY
        if not self._diff_visible():
            return TIP_EDITING
        return self._why

    def update_state(self) -> None:
        reason = self._reason()
        unstage = self._change is not None and self._change.group is Group.STAGED
        sign = "－" if unstage else "＋"
        verb = "Tirar do stage" if unstage else "Fazer stage de"
        for action, shortcut_id, label, what in (
            (self.hunk_action, "stage_hunk", "Trecho", "o trecho sob o cursor"),
            (self.lines_action, "stage_lines", "Linhas", "as linhas selecionadas"),
        ):
            action.setText(f"{sign} {label}")
            action.setIconText(f"{sign} {label}")
            action.setEnabled(not reason)
            action.setToolTip(
                shortcuts.tooltip(shortcut_id, reason)
                if reason
                else shortcuts.tooltip(shortcut_id, f"{verb} {what}")
            )

    def _on_cursor(self) -> None:
        diff = self._diff
        if diff is None:
            self.indicator.setText("")
            self._view.set_active_range(None)
            return
        number = diff.hunk_at(self._view.textCursor().blockNumber())
        if number is None:
            self.indicator.setText(f"{len(diff.hunks)} trecho(s)")
            self._view.set_active_range(None)
            return
        hunk = diff.hunks[number]
        self.indicator.setText(f"Trecho {number + 1} de {len(diff.hunks)}")
        self._view.set_active_range((hunk.first, hunk.end - 1))

    # -- actions -------------------------------------------------------------------------

    def _run(self, hunk_number: int, selected: set[int] | None, what: str) -> None:
        change = self._change
        if change is None or self._tasks.write_busy:
            return
        text = self._text
        self._files.expect_selection(change.path, (change.group,))
        verb = "tirar do stage" if change.group is Group.STAGED else "stage"
        self._write(
            f"{verb} {what}",
            lambda: self._service.apply(change, text, hunk_number, selected),
            lambda _v: self._set_status(
                ("Trecho" if selected is None else "Linhas") + " fora do stage"
                if change.group is Group.STAGED
                else ("Trecho" if selected is None else "Linhas") + " em stage"
            ),
        )

    def apply_hunk(self) -> None:
        if self._reason() or self._diff is None:
            return
        number = self._diff.hunk_at(self._view.textCursor().blockNumber())
        if number is None:
            self._set_status(MSG_NO_HUNK)
            return
        self._run(number, None, "do trecho")

    def apply_lines(self) -> None:
        diff = self._diff
        if self._reason() or diff is None:
            return
        cursor = self._view.textCursor()
        document = self._view.document()
        first = document.findBlock(cursor.selectionStart()).blockNumber()
        end = cursor.selectionEnd()
        last = document.findBlock(max(end - 1, cursor.selectionStart())).blockNumber()
        if not cursor.hasSelection():
            last = first
        chosen = set(range(first, last + 1))
        owners = {
            number for number, hunk in enumerate(diff.hunks) if chosen & set(hunk.change_indexes())
        }
        if not owners:
            self._set_status(MSG_NO_LINES)
            return
        if len(owners) > 1:
            self._set_status(MSG_MULTI)
            return
        (number,) = owners
        self._run(number, chosen & set(diff.hunks[number].change_indexes()), "das linhas")
