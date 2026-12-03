"""Fetch, branch manager, stash and the "branch/tag here" commit actions.

Every git write goes through the window's `write` (serialized, in a thread);
dialogs only emit requests and are refreshed after each write.
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QObject
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QWidget

from gitprism.git.models import Branch, Commit, StatusSnapshot
from gitprism.git.refs import RefService, RemoteBranch
from gitprism.git.service import GitService
from gitprism.git.stash import StashEntry, StashService
from gitprism.gui import shortcuts
from gitprism.gui.branches_dialog import BranchesDialog
from gitprism.gui.dialogs import NameAnswer
from gitprism.gui.stash_dialog import StashDialog
from gitprism.gui.state import error_text
from gitprism.gui.tasks import TaskRunner

Writer = Callable[..., bool]
Confirmer = Callable[[str, str, str], bool]
NameAsker = Callable[..., NameAnswer | None]
StatusSetter = Callable[[str], None]

TIP_NO_COMMITS = "Faça o primeiro commit antes"
TIP_NO_COMMIT_SELECTED = "Selecione um commit na lista"


def fetch_summary(snapshot: StatusSnapshot) -> str:
    """Status bar text after a fetch: how far behind/ahead of the upstream."""
    if snapshot.upstream is None:
        return "Fetch concluído (a branch atual não tem upstream)"
    if snapshot.behind:
        return (
            f"Fetch concluído: {snapshot.behind} commit(s) atrás de {snapshot.upstream}. "
            "Use Pull para trazer."
        )
    if snapshot.ahead:
        return f"Fetch concluído: {snapshot.ahead} commit(s) à frente de {snapshot.upstream}"
    return f"Fetch concluído: em dia com {snapshot.upstream}"


class RepoActions(QObject):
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
        switch_branch: Callable[[str], None],
        show_changes: Callable[[], None],
    ) -> None:
        super().__init__(parent)
        self._parent = parent
        self._service = service
        self._refs = RefService(service.runner)
        self._stash = StashService(service.runner)
        self._tasks = tasks
        self._write = write
        self._confirm = confirm
        self._ask_name = ask_name
        self._set_status = set_status
        self._report = report
        self._snapshot = snapshot
        self._selected_commit = selected_commit
        self._switch_branch = switch_branch
        self._show_changes = show_changes
        self.branches_dialog: BranchesDialog | None = None
        self.stash_dialog: StashDialog | None = None

        make = shortcuts.make_action
        self.fetch_action = make(parent, "fetch", "Fetch", self.fetch)
        self.branches_action = make(parent, "branches", "Gerenciar branches…", self.open_branches)
        self.stash_action = make(parent, "stash", "Stash…", self.open_stash)
        self.branch_here_action = QAction("⎇ Criar branch aqui…", parent)
        self.branch_here_action.setIconText("⎇ Branch daqui")
        self.branch_here_action.triggered.connect(lambda _c=False: self.branch_here())
        self.tag_action = QAction("🏷 Criar tag…", parent)
        self.tag_action.setIconText("🏷 Tag")
        self.tag_action.triggered.connect(lambda _c=False: self.tag_here())
        self.actions = (self.fetch_action, self.branches_action, self.stash_action)
        self.update_state()

    def update_state(self) -> None:
        busy = self._tasks.write_busy
        snapshot = self._snapshot()
        no_commits = snapshot is not None and not snapshot.has_commits
        self.fetch_action.setEnabled(not busy)
        self.branches_action.setEnabled(not no_commits)
        self.stash_action.setEnabled(not no_commits)
        commit = self._selected_commit()
        for action, tip in (
            (self.branch_here_action, "Criar uma branch apontando para este commit"),
            (self.tag_action, "Criar uma tag neste commit"),
        ):
            action.setEnabled(not busy and commit is not None)
            action.setToolTip(tip if commit is not None else TIP_NO_COMMIT_SELECTED)
        if self.stash_dialog is not None:
            self.stash_dialog.set_busy(busy)

    def fetch(self) -> None:
        if self._tasks.write_busy:
            return

        def run() -> StatusSnapshot:
            self._refs.fetch()
            return self._service.status()

        def done(value: object) -> None:
            if isinstance(value, StatusSnapshot):
                self._set_status(fetch_summary(value))
            self._reload_branches()

        self._write("fetch", run, done, label="fetch")

    def branch_here(self, commit: Commit | None = None) -> None:
        """`commit` comes from the graph tab; by default the History selection."""
        commit = commit or self._selected_commit()
        if commit is None or self._tasks.write_busy:
            return
        answer = self._ask_name(
            "Criar branch",
            f"Nome da branch que vai apontar para {commit.short_hash}:",
            checkbox="Trocar para a nova branch",
            checked=True,
        )
        if answer is None:
            return
        name, switch, target = answer.name, answer.checked, commit.full_hash
        self._write(
            "criar branch",
            lambda: self._refs.create_branch_at(name, target, switch=switch),
            lambda _v: self._set_status(f"Branch {name} criada em {commit.short_hash}"),
            label="criar branch",
        )

    def tag_here(self, commit: Commit | None = None) -> None:
        """`commit` comes from the graph tab; by default the History selection."""
        commit = commit or self._selected_commit()
        if commit is None or self._tasks.write_busy:
            return
        answer = self._ask_name(
            "Criar tag",
            f"Nome da tag em {commit.short_hash} (ex.: v1.2.0):",
            message_label="Mensagem (opcional; com mensagem a tag fica anotada):",
        )
        if answer is None:
            return
        name, message, target = answer.name, answer.message, commit.full_hash
        self._write(
            "criar tag",
            lambda: self._refs.create_tag(name, target, message),
            lambda _v: self._set_status(f"Tag {name} criada em {commit.short_hash}"),
            label="criar tag",
        )

    def open_branches(self) -> BranchesDialog | None:
        if not self.branches_action.isEnabled():
            return None
        if self.branches_dialog is None:
            dialog = BranchesDialog(self._parent)
            dialog.switch_requested.connect(self._on_switch)
            dialog.rename_requested.connect(self._on_rename)
            dialog.delete_requested.connect(self._on_delete)
            dialog.checkout_remote_requested.connect(self._on_checkout_remote)
            dialog.fetch_requested.connect(self.fetch)
            self.branches_dialog = dialog
        self.branches_dialog.show()
        self.branches_dialog.raise_()
        self._reload_branches()
        return self.branches_dialog

    def _reload_branches(self) -> None:
        dialog = self.branches_dialog
        if dialog is None or not dialog.isVisible():
            return

        def load() -> tuple[list[Branch], list[RemoteBranch]]:
            return self._service.branches(), self._refs.remote_branches()

        def show(value: tuple[list[Branch], list[RemoteBranch]]) -> None:
            if self.branches_dialog is not None:
                self.branches_dialog.set_branches(*value)

        self._tasks.read(
            "branches_dialog", load, show, lambda exc: dialog.set_status(error_text(exc))
        )

    def _after_branch_write(self, message: str) -> Callable[[object], None]:
        def done(_value: object) -> None:
            self._set_status(message)
            self._reload_branches()

        return done

    def _on_switch(self, name: str) -> None:
        self._switch_branch(name)
        self._reload_branches()

    def _on_rename(self, old: str) -> None:
        answer = self._ask_name("Renomear branch", f"Novo nome para {old}:", default=old)
        if answer is None or answer.name == old:
            return
        new = answer.name
        self._write(
            "renomear branch",
            lambda: self._refs.rename_branch(old, new),
            self._after_branch_write(f"Branch {old} renomeada para {new}"),
            label="renomear branch",
        )

    def _on_delete(self, name: str) -> None:
        question = (
            f"Apagar a branch {name}?\n\nSó funciona se os commits dela já estiverem em outra "
            "branch; o gitprism não força a exclusão."
        )
        if not self._confirm(question, "Apagar", "Cancelar"):
            return
        self._write(
            "apagar branch",
            lambda: self._refs.delete_branch(name),
            self._after_branch_write(f"Branch {name} apagada"),
            label="apagar branch",
        )

    def _on_checkout_remote(self, remote: object) -> None:
        if not isinstance(remote, RemoteBranch):
            return
        answer = self._ask_name(
            "Branch remota",
            f"Nome da branch local que vai acompanhar {remote.name}:",
            default=remote.short_name,
        )
        if answer is None:
            return
        local = answer.name
        self._write(
            "checkout remota",
            lambda: self._refs.checkout_remote(remote.name, local),
            self._after_branch_write(f"Agora em {local}, acompanhando {remote.name}"),
            label="checkout remota",
        )

    def open_stash(self) -> StashDialog | None:
        if not self.stash_action.isEnabled():
            return None
        if self.stash_dialog is None:
            dialog = StashDialog(self._parent)
            dialog.save_requested.connect(self.save_stash)
            dialog.apply_requested.connect(lambda ref: self._apply_stash(ref, remove=False))
            dialog.pop_requested.connect(lambda ref: self._apply_stash(ref, remove=True))
            dialog.drop_requested.connect(self._drop_stash)
            dialog.entry_selected.connect(self._show_stash)
            self.stash_dialog = dialog
        self.stash_dialog.show()
        self.stash_dialog.raise_()
        self._reload_stash()
        return self.stash_dialog

    def _reload_stash(self) -> None:
        def show(entries: list[StashEntry]) -> None:
            if self.stash_dialog is not None:
                self.stash_dialog.set_entries(entries)

        self._tasks.read(
            "stash_list", self._stash.list, show, lambda exc: self._report("Falha no stash", exc)
        )

    def _show_stash(self, ref: str) -> None:
        dialog = self.stash_dialog
        if dialog is None:
            return
        self._tasks.read(
            "stash_show",
            lambda: self._stash.show(ref),
            dialog.diff_view.show_diff,
            lambda exc: dialog.diff_view.show_error(error_text(exc)),
        )

    def _after_stash(self, message: str) -> Callable[[object], None]:
        def done(_value: object) -> None:
            self._set_status(message)
            self._reload_stash()

        return done

    def save_stash(self) -> None:
        if self._tasks.write_busy:
            return
        answer = self._ask_name(
            "Guardar alterações (stash)",
            "Descrição (opcional):",
            checkbox="Incluir arquivos não rastreados",
            allow_empty=True,
        )
        if answer is None:
            return
        message, untracked = answer.name, answer.checked
        self._write(
            "stash",
            lambda: self._stash.save(message, include_untracked=untracked),
            self._after_stash("Alterações guardadas no stash"),
            label="stash",
        )

    def _apply_stash(self, ref: str, *, remove: bool) -> None:
        def done(value: object) -> None:
            if value is False:
                self._set_status("Stash aplicado com conflitos: resolva na aba Alterações")
                self._show_changes()
            else:
                self._set_status(f"{ref} aplicado" + (" e removido" if remove else ""))
            self._reload_stash()

        self._write(
            "aplicar stash",
            lambda: self._stash.apply(ref, remove=remove),
            done,
            label="aplicar stash",
        )

    def _drop_stash(self, ref: str) -> None:
        question = f"Apagar {ref}? As alterações guardadas nele serão perdidas."
        if not self._confirm(question, "Apagar", "Cancelar"):
            return
        self._write(
            "apagar stash",
            lambda: self._stash.drop(ref),
            self._after_stash(f"{ref} apagado"),
            label="apagar stash",
        )
