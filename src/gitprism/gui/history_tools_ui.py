"""History tools wiring: undo last commit, reflog, compare, blame and file at a commit.

Writes go through the window's serialized `write`; reads run in threads and
only the main thread touches widgets.
"""

from __future__ import annotations

from collections.abc import Callable
from itertools import count
from typing import TypeVar

from PySide6.QtCore import QObject, Qt
from PySide6.QtGui import QAction, QGuiApplication
from PySide6.QtWidgets import QDialog, QWidget
from shiboken6 import isValid

from gitprism.git.history_tools import (
    BlameLine,
    FileContent,
    HistoryTools,
    RefChoice,
    ReflogEntry,
    UndoRange,
    UndoTarget,
)
from gitprism.git.models import Commit, FileChange, FileStat, Group, StatusSnapshot
from gitprism.git.refs import RefService
from gitprism.git.service import GitService
from gitprism.gui import shortcuts
from gitprism.gui.blame_dialog import BlameDialog
from gitprism.gui.compare_dialog import CompareDialog
from gitprism.gui.dialogs import NameAnswer
from gitprism.gui.file_version_dialog import FileVersionDialog
from gitprism.gui.reflog_dialog import ReflogDialog
from gitprism.gui.state import TAB_HISTORY, error_text
from gitprism.gui.tasks import TaskRunner

Writer = Callable[..., bool]
Confirmer = Callable[[str, str, str], bool]
NameAsker = Callable[..., NameAnswer | None]
StatusSetter = Callable[[str], None]

TIP_NO_COMMITS = "Faça o primeiro commit antes"
TIP_BUSY = "Aguarde a operação atual terminar"
TIP_NO_FILE = "Selecione um arquivo"
TIP_NO_FILE_VERSION = "Na aba Histórico, selecione um commit e um arquivo dele"
TIP_UNTRACKED = "Arquivo não rastreado: ainda não há histórico"
TIP_CONFLICT = "Arquivo em conflito: resolva antes"
TIP_SELECT_COMMIT = "Selecione um commit na lista"
TIP_NOT_LOCAL = "Só commits locais (marcados com ↑, ainda não enviados) podem ser desfeitos"
TIP_UNDO_RANGE = "Tira da branch este commit e os mais novos que ele; as alterações ficam em stage"
_ids = count(1)
_D = TypeVar("_D", bound=QDialog)


def _tip(shortcut_id: str, reason: str | None) -> str:
    """Tooltip with the shortcut; a disabled action also says why."""
    return shortcuts.tooltip(shortcut_id, reason) if reason else shortcuts.tooltip(shortcut_id)


def undo_question(target: UndoTarget) -> str:
    return (
        f"Desfazer o commit {target.short_hash} “{target.subject}”?\n\n"
        "O commit sai da branch, mas as alterações dele continuam em stage e a mensagem volta "
        "para a caixa de commit. Nada é apagado: o commit ainda aparece no Reflog."
    )


def undo_range_question(plan: UndoRange) -> str:
    listed = "\n".join(f"  {c.short_hash}  {c.subject}" for c in plan.commits[:15])
    extra = f"\n  … e mais {len(plan.commits) - 15}" if len(plan.commits) > 15 else ""
    return (
        f"Desfazer {len(plan.commits)} commit(s) local(is)?\n\n{listed}{extra}\n\n"
        "Eles saem da branch, mas as alterações continuam em stage na aba Alterações, "
        "prontas para um novo commit. Nada é apagado: os commits ainda aparecem no Reflog."
    )


def restore_question(path: str, short_hash: str, *, has_local_changes: bool) -> str:
    warning = (
        "\n\nATENÇÃO: este arquivo tem alterações não commitadas, que serão perdidas."
        if has_local_changes
        else ""
    )
    return (
        f"Substituir {path} no disco pela versão de {short_hash}?\n\n"
        "A restauração não cria commit: a mudança aparece na aba Alterações e você decide "
        f"se commita.{warning}"
    )


def reset_question(entry_hash: str) -> str:
    return (
        f"Mover a branch atual para {entry_hash[:7]}?\n\nOs commits que ficarem de fora continuam "
        "no Reflog. As alterações locais são preservadas; se alguma seria sobrescrita, o git "
        "recusa e nada muda."
    )


class HistoryToolsController(QObject):
    def __init__(
        self,
        parent: QWidget,
        *,
        service: GitService,
        tasks: TaskRunner,
        write: Writer,
        confirm: Confirmer,
        ask_name: NameAsker,
        set_status: StatusSetter,
        report: Callable[[str, BaseException], None],
        snapshot: Callable[[], StatusSnapshot | None],
        selected_commit: Callable[[], Commit | None],
        selected_change: Callable[[], FileChange | None],
        history_file: Callable[[], FileStat | None],
        current_tab: Callable[[], int],
        is_local: Callable[[Commit], bool] = lambda _c: False,
        restore_message: Callable[[str], None],
        show_changes: Callable[[], None],
    ) -> None:
        super().__init__(parent)
        self._parent = parent
        self._tools = HistoryTools(service.runner)
        self._refs = RefService(service.runner)
        self._tasks = tasks
        self._write = write
        self._confirm = confirm
        self._ask_name = ask_name
        self._set_status = set_status
        self._report = report
        self._snapshot = snapshot
        self._selected_commit = selected_commit
        self._selected_change = selected_change
        self._history_file = history_file
        self._current_tab = current_tab
        self._is_local = is_local
        self._restore_message = restore_message
        self._show_changes = show_changes
        self.reflog_dialog: ReflogDialog | None = None
        self.compare_dialog: CompareDialog | None = None
        self.blame_dialogs: list[BlameDialog] = []
        self.file_dialogs: list[FileVersionDialog] = []

        make = shortcuts.make_action
        self.undo_action = make(parent, "undo_commit", "Desfazer último commit…", self.undo)
        self.reflog_action = make(parent, "reflog", "Reflog…", self.open_reflog)
        self.compare_action = make(parent, "compare", "Comparar referências…", self.open_compare)
        self.blame_action = make(parent, "blame", "Blame…", self.blame)
        self.file_version_action = make(
            parent, "file_version", "Ver arquivo nesta versão…", self.view_file
        )
        self.undo_range_action = QAction("↶ Desfazer commits locais até aqui…", parent)
        self.undo_range_action.setIconText("↶ Desfazer até aqui")
        self.undo_range_action.triggered.connect(lambda _c=False: self.undo_range())
        self.actions = (
            self.undo_action,
            self.reflog_action,
            self.compare_action,
            self.blame_action,
            self.file_version_action,
        )
        self.update_state()

    def _blame_target(self) -> tuple[str, str | None, str] | None:
        """(path, revision or None for the working tree, title) of the blame action."""
        if self._current_tab() == TAB_HISTORY:
            stat, commit = self._history_file(), self._selected_commit()
            if stat is None or commit is None:
                return None
            revision = self._revision_of(commit, stat)
            if revision is None:
                return None
            return stat.path, revision, f"{stat.path} @ {revision[:7]}"
        change = self._selected_change()
        if change is None:
            return None
        return change.path, None, change.path

    @staticmethod
    def _revision_of(commit: Commit, stat: FileStat) -> str | None:
        """Commit that holds the file: the commit itself, or its parent for a deletion."""
        if stat.status != "D":
            return commit.full_hash
        return commit.parents[0] if commit.parents else None

    def update_state(self) -> None:
        busy = self._tasks.write_busy
        snapshot = self._snapshot()
        no_commits = snapshot is not None and not snapshot.has_commits
        for action, shortcut_id in (
            (self.reflog_action, "reflog"),
            (self.compare_action, "compare"),
        ):
            action.setEnabled(not no_commits)
            action.setToolTip(_tip(shortcut_id, TIP_NO_COMMITS if no_commits else None))
        self.undo_action.setEnabled(not no_commits and not busy)
        undo_reason = TIP_NO_COMMITS if no_commits else TIP_BUSY if busy else None
        self.undo_action.setToolTip(_tip("undo_commit", undo_reason))
        commit = self._selected_commit()
        range_reason = (
            TIP_SELECT_COMMIT
            if commit is None
            else TIP_NOT_LOCAL
            if not self._is_local(commit)
            else TIP_BUSY
            if busy
            else None
        )
        self.undo_range_action.setEnabled(range_reason is None)
        self.undo_range_action.setToolTip(range_reason or TIP_UNDO_RANGE)
        reason = self._blame_block_reason()
        self.blame_action.setEnabled(reason is None)
        self.blame_action.setToolTip(_tip("blame", reason))
        can_view = self._current_tab() == TAB_HISTORY and self._file_version_target() is not None
        self.file_version_action.setEnabled(can_view)
        self.file_version_action.setToolTip(
            _tip("file_version", None if can_view else TIP_NO_FILE_VERSION)
        )
        if self.reflog_dialog is not None:
            self.reflog_dialog.set_busy(busy)

    def _blame_block_reason(self) -> str | None:
        if self._current_tab() != TAB_HISTORY:
            change = self._selected_change()
            if change is None:
                return TIP_NO_FILE
            if change.group is Group.UNTRACKED:
                return TIP_UNTRACKED
            if change.group is Group.CONFLICT:
                return TIP_CONFLICT
            return None
        return None if self._blame_target() is not None else TIP_NO_FILE

    def undo(self) -> None:
        if not self.undo_action.isEnabled() or self._tasks.write_busy:
            return
        self._tasks.read(
            "undo_target",
            self._tools.undo_target,
            self._confirm_undo,
            lambda exc: self._report("Não é possível desfazer o último commit", exc),
        )

    def _confirm_undo(self, target: UndoTarget) -> None:
        if not self._confirm(undo_question(target), "Desfazer commit", "Cancelar"):
            return

        def done(_value: object) -> None:
            self._restore_message(target.message)
            self._set_status(f"Commit {target.short_hash} desfeito: alterações em stage")

        self._write(
            "desfazer commit",
            lambda: self._tools.undo_last_commit(target.full_hash),
            done,
            label="desfazer commit",
        )

    def undo_range(self) -> None:
        commit = self._selected_commit()
        if commit is None or not self.undo_range_action.isEnabled() or self._tasks.write_busy:
            return
        target = commit.full_hash
        self._tasks.read(
            "undo_range",
            lambda: self._tools.undo_range(target),
            lambda plan: self._confirm_undo_range(target, plan),
            lambda exc: self._report("Não é possível desfazer esses commits", exc),
        )

    def _confirm_undo_range(self, commit_hash: str, plan: UndoRange) -> None:
        if not self._confirm(undo_range_question(plan), "Desfazer commits", "Cancelar"):
            return
        count = len(plan.commits)
        self._write(
            "desfazer commits",
            lambda: self._tools.undo_through(commit_hash, plan.head),
            lambda _v: self._set_status(f"{count} commit(s) desfeito(s): alterações em stage"),
            label="desfazer commits",
        )

    def open_reflog(self) -> ReflogDialog | None:
        if not self.reflog_action.isEnabled():
            return None
        if self.reflog_dialog is None:
            dialog = ReflogDialog(self._parent)
            dialog.reset_requested.connect(self._reset)
            dialog.branch_requested.connect(self._branch_from)
            dialog.copy_requested.connect(self._copy_hash)
            self.reflog_dialog = dialog
        self.reflog_dialog.show()
        self.reflog_dialog.raise_()
        self._reload_reflog()
        return self.reflog_dialog

    def _reload_reflog(self) -> None:
        def show(entries: list[ReflogEntry]) -> None:
            if self.reflog_dialog is not None:
                self.reflog_dialog.set_entries(entries)

        def failed(exc: Exception) -> None:
            if self.reflog_dialog is not None:
                self.reflog_dialog.show_error(error_text(exc))

        self._tasks.read("reflog", self._tools.reflog, show, failed)

    def _after_reflog_write(self, message: str) -> Callable[[object], None]:
        def done(_value: object) -> None:
            self._set_status(message)
            self._reload_reflog()

        return done

    def _reset(self, commit_hash: str) -> None:
        if self._tasks.write_busy:
            return
        if not self._confirm(reset_question(commit_hash), "Voltar a este estado", "Cancelar"):
            return
        self._write(
            "voltar no histórico",
            lambda: self._tools.reset_to(commit_hash),
            self._after_reflog_write(f"Branch movida para {commit_hash[:7]}"),
            label="voltar no histórico",
        )

    def _branch_from(self, commit_hash: str) -> None:
        if self._tasks.write_busy:
            return
        answer = self._ask_name(
            "Criar branch",
            f"Nome da branch que vai apontar para {commit_hash[:7]}:",
            checkbox="Trocar para a nova branch",
            checked=False,
        )
        if answer is None:
            return
        name, switch = answer.name, answer.checked
        self._write(
            "criar branch",
            lambda: self._refs.create_branch_at(name, commit_hash, switch=switch),
            self._after_reflog_write(f"Branch {name} criada em {commit_hash[:7]}"),
            label="criar branch",
        )

    def _copy_hash(self, commit_hash: str) -> None:
        QGuiApplication.clipboard().setText(commit_hash)
        self._set_status(f"Hash copiado: {commit_hash}")

    def open_compare(self) -> None:
        if not self.compare_action.isEnabled():
            return
        self._tasks.read(
            "compare_ref_list",
            self._tools.list_refs,
            self._show_compare,
            lambda exc: self._report("Falha ao listar as referências", exc),
        )

    def open_compare_with(self, left: str, right: str) -> None:
        """Compare dialog already filled with `left` and `right` (from the graph tab)."""
        if not self.compare_action.isEnabled():
            return

        def show(refs: list[RefChoice]) -> None:
            if self.compare_dialog is None:
                self.compare_dialog = CompareDialog(
                    self._parent, tasks=self._tasks, tools=self._tools
                )
            self.compare_dialog.set_refs(refs, left, right)
            self.compare_dialog.show()
            self.compare_dialog.raise_()
            self.compare_dialog.compare()

        self._tasks.read(
            "compare_ref_list",
            self._tools.list_refs,
            show,
            lambda exc: self._report("Falha ao listar as referências", exc),
        )

    def _show_compare(self, refs: list[RefChoice]) -> None:
        if self.compare_dialog is None:
            self.compare_dialog = CompareDialog(self._parent, tasks=self._tasks, tools=self._tools)
        snapshot = self._snapshot()
        left = snapshot.branch if snapshot is not None and snapshot.branch else "HEAD"
        others = [r.name for r in refs if r.kind != "tag" and r.name != left]
        commit = self._selected_commit()
        right = commit.full_hash if commit is not None else others[0] if others else "HEAD"
        self.compare_dialog.set_refs(refs, left, right)
        self.compare_dialog.show()
        self.compare_dialog.raise_()

    @staticmethod
    def _track(dialog: _D, bucket: list[_D]) -> None:
        """Keep the dialog listed until it is closed and freed.

        Late results of its reads are dropped by the `isValid` guards.
        """
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        bucket.append(dialog)
        dialog.destroyed.connect(
            lambda _o=None: bucket.__setitem__(slice(None), [d for d in bucket if isValid(d)])
        )

    def blame(self) -> None:
        target = self._blame_target()
        if target is None or not self.blame_action.isEnabled():
            return
        self._open_blame(*target)

    def _open_blame(self, path: str, revision: str | None, title: str) -> None:
        dialog = BlameDialog(self._parent, title)
        self._track(dialog, self.blame_dialogs)
        dialog.show()
        kind = f"blame_{next(_ids)}"

        def show(lines: list[BlameLine]) -> None:
            if isValid(dialog):
                dialog.set_lines(lines)

        def failed(exc: Exception) -> None:
            if isValid(dialog):
                dialog.show_error(error_text(exc))

        self._tasks.read(kind, lambda: self._tools.blame(path, revision), show, failed)

    def _file_version_target(self) -> tuple[FileStat, Commit, str] | None:
        stat, commit = self._history_file(), self._selected_commit()
        if stat is None or commit is None:
            return None
        revision = self._revision_of(commit, stat)
        return None if revision is None else (stat, commit, revision)

    def view_file(self) -> None:
        target = self._file_version_target()
        if target is None or self._current_tab() != TAB_HISTORY:
            return
        stat, _commit, revision = target
        path = stat.path
        note = (
            "O arquivo foi excluído neste commit: mostrando a versão anterior."
            if (stat.status == "D")
            else ""
        )
        dialog = FileVersionDialog(self._parent, path=path, short_hash=revision[:7], note=note)
        self._track(dialog, self.file_dialogs)
        dialog.restore_requested.connect(lambda: self._restore(path, revision))
        dialog.blame_requested.connect(
            lambda: self._open_blame(path, revision, f"{path} @ {revision[:7]}")
        )
        dialog.show()
        kind = f"file_at_{next(_ids)}"

        def show(content: FileContent) -> None:
            if isValid(dialog):
                dialog.set_content(content)

        def failed(exc: Exception) -> None:
            if isValid(dialog):
                dialog.show_error(error_text(exc))

        self._tasks.read(kind, lambda: self._tools.file_at(revision, path), show, failed)

    def _restore(self, path: str, revision: str) -> None:
        if self._tasks.write_busy:
            return
        snapshot = self._snapshot()
        dirty = snapshot is not None and any(c.path == path for c in snapshot.changes)
        question = restore_question(path, revision[:7], has_local_changes=dirty)
        if not self._confirm(question, "Restaurar", "Cancelar"):
            return

        def done(_value: object) -> None:
            self._set_status(f"{path} restaurado para a versão {revision[:7]}")
            self._show_changes()

        self._write(
            "restaurar arquivo",
            lambda: self._tools.restore_file(revision, path),
            done,
            label="restaurar arquivo",
        )
