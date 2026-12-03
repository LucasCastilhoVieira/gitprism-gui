"""Tools menu (cherry-pick, merge) and the in-progress operation banner.

Writes go through the window's `write` (serialized, in a thread); only the
main thread touches widgets.
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QObject, Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QHBoxLayout, QLabel, QMenu, QPushButton, QToolButton, QWidget

from gitprism.git.integration import IntegrationService, Operation, Outcome, OutcomeKind, PickCommit
from gitprism.git.models import Commit, StatusSnapshot
from gitprism.gui import shortcuts
from gitprism.gui.cherry_pick_dialog import KIND as KIND_CANDIDATES
from gitprism.gui.cherry_pick_dialog import CherryPickDialog
from gitprism.gui.merge_dialog import KIND_DIFF as KIND_FILE_DIFF
from gitprism.gui.merge_dialog import KIND_PREVIEW, MergeDialog
from gitprism.gui.tasks import TaskRunner

Writer = Callable[..., bool]
Confirmer = Callable[[str, str, str], bool]
StatusSetter = Callable[[str], None]

TIP_DETACHED = "HEAD desanexado: troque para uma branch antes"
TIP_NO_COMMITS = "Faça o primeiro commit antes"
TIP_IN_PROGRESS = "Termine (Continuar) ou aborte a operação em andamento"
TIP_BUSY = "Aguarde a operação atual terminar"


def banner_text(operation: Operation, conflicts: int) -> str:
    if conflicts:
        return (
            f"{operation.label} em andamento: {conflicts} arquivo(s) em conflito. Use Resolver "
            "conflitos (ou edite o arquivo e clique em Marcar resolvido) e depois em Continuar."
        )
    if operation is Operation.REBASE:
        return (
            "Rebase em andamento, parado em um commit. Se foi marcado para edição, altere o "
            "que precisar (Corrigir último commit, ou novos commits) e clique em Continuar."
        )
    return f"{operation.label} em andamento: conflitos resolvidos. Clique em Continuar."


class OperationBanner(QWidget):
    """Banner at the top of the window while a merge/cherry-pick is stopped."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ActionBar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.label = QLabel("", self)
        self.label.setTextFormat(Qt.TextFormat.PlainText)
        self.label.setWordWrap(True)
        self.label.setProperty("role", "banner")
        self.resolve_button = QPushButton("⚔ Resolver conflitos…", self)
        self.resolve_button.setToolTip("Escolher, bloco a bloco, a versão que fica no arquivo")
        self.continue_button = QPushButton("✔ Continuar", self)
        self.continue_button.setProperty("variant", "primary")
        self.abort_button = QPushButton("✖ Abortar", self)
        self.abort_button.setProperty("variant", "danger")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(6, 4, 6, 4)
        layout.addWidget(self.label, 1)
        layout.addWidget(self.resolve_button)
        layout.addWidget(self.continue_button)
        layout.addWidget(self.abort_button)
        self.setVisible(False)


class IntegrationController(QObject):
    """Create the cherry-pick and merge actions and track the in-progress operation."""

    def __init__(
        self,
        parent: QWidget,
        *,
        integration: IntegrationService,
        tasks: TaskRunner,
        write: Writer,
        confirm: Confirmer,
        set_status: StatusSetter,
        report: Callable[[str, BaseException], None],
        branches: Callable[[], list[str]],
        snapshot: Callable[[], StatusSnapshot | None],
        selected_commit: Callable[[], Commit | None],
        show_changes: Callable[[], None],
    ) -> None:
        super().__init__(parent)
        self._parent = parent
        self._integration = integration
        self._tasks = tasks
        self._write = write
        self._confirm = confirm
        self._set_status = set_status
        self._report = report
        self._branches = branches
        self._snapshot = snapshot
        self._selected_commit = selected_commit
        self._show_changes = show_changes
        self._operation: Operation | None = None
        self.dialog: CherryPickDialog | MergeDialog | None = None

        make = shortcuts.make_action
        self.cherry_pick_action = make(parent, "cherry_pick", "Cherry-pick…", self.open_cherry_pick)
        self.merge_action = make(parent, "merge", "Merge com prévia…", self.open_merge)
        self.continue_action = QAction("Continuar operação", parent)
        self.continue_action.triggered.connect(lambda _c=False: self.continue_operation())
        self.abort_action = QAction("Abortar operação…", parent)
        self.abort_action.triggered.connect(lambda _c=False: self.abort_operation())
        self.revert_action = QAction("↶ Reverter commit…", parent)
        self.revert_action.setIconText("↶ Reverter")
        self.revert_action.triggered.connect(lambda _c=False: self.revert_selected())
        self.actions = (self.cherry_pick_action, self.merge_action)

        self.button = QToolButton(parent)
        self.button.setText("⚙ Ferramentas ▾")
        self.button.setAccessibleName("Ferramentas")
        self.button.setToolTip("Ferramentas por grupo (Ctrl+Shift+T: todas; Ctrl+K: buscar)")
        self.button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(self.button)
        menu.setToolTipsVisible(True)
        self.button.setMenu(menu)
        self.menu = menu

        self.banner = OperationBanner(parent)
        self.banner.continue_button.clicked.connect(lambda _c=False: self.continue_operation())
        self.banner.abort_button.clicked.connect(lambda _c=False: self.abort_operation())
        self.update_state()

    @property
    def operation(self) -> Operation | None:
        return self._operation

    def refresh(self) -> None:
        """Re-read whether a merge/cherry-pick is in progress."""
        self._tasks.read(
            "in_progress", self._integration.in_progress, self._on_state, lambda _e: None
        )

    def _on_state(self, operation: Operation | None) -> None:
        self._operation = operation
        self.update_state()

    def _conflicts(self) -> int:
        snapshot = self._snapshot()
        return len(snapshot.conflicts) if snapshot is not None else 0

    def _start_reason(self) -> str | None:
        snapshot = self._snapshot()
        if self._tasks.write_busy:
            return TIP_BUSY
        if self._operation is not None:
            return TIP_IN_PROGRESS
        if snapshot is not None and not snapshot.has_commits:
            return TIP_NO_COMMITS
        return None

    def update_state(self) -> None:
        reason = self._start_reason()
        snapshot = self._snapshot()
        detached = snapshot is not None and snapshot.detached
        self.cherry_pick_action.setEnabled(reason is None)
        self.cherry_pick_action.setToolTip(reason or shortcuts.tooltip("cherry_pick"))
        commit = self._selected_commit()
        revert_reason = reason or (None if commit is not None else "Selecione um commit na lista")
        self.revert_action.setEnabled(revert_reason is None)
        self.revert_action.setToolTip(
            revert_reason or "Cria um novo commit que desfaz este (git revert)"
        )
        merge_reason = reason or (TIP_DETACHED if detached else None)
        self.merge_action.setEnabled(merge_reason is None)
        self.merge_action.setToolTip(merge_reason or shortcuts.tooltip("merge"))
        operation = self._operation
        busy = self._tasks.write_busy
        active = operation is not None
        self.continue_action.setEnabled(active and not busy)
        self.abort_action.setEnabled(active and not busy)
        self.banner.setVisible(active)
        if operation is not None:
            conflicts = self._conflicts()
            self.banner.label.setText(banner_text(operation, conflicts))
            self.banner.resolve_button.setVisible(conflicts > 0)
            self.banner.continue_button.setEnabled(not busy and conflicts == 0)
            self.banner.continue_button.setToolTip(
                "Resolva os conflitos antes" if conflicts else f"git {operation.value} --continue"
            )
            self.banner.abort_button.setEnabled(not busy)
            self.banner.abort_button.setToolTip(f"git {operation.value} --abort")

    def _branch_names(self) -> list[str]:
        return self._branches()

    def _close_dialog(self) -> None:
        if self.dialog is not None:
            # A read still in flight would otherwise deliver to the deleted dialog.
            for kind in (KIND_PREVIEW, KIND_FILE_DIFF, KIND_CANDIDATES):
                self._tasks.invalidate(kind)
            self.dialog.close()
            self.dialog.deleteLater()
            self.dialog = None

    def open_cherry_pick(self) -> CherryPickDialog | None:
        if not self.cherry_pick_action.isEnabled():
            return None
        self._close_dialog()
        snapshot = self._snapshot()
        dialog = CherryPickDialog(
            self._parent,
            tasks=self._tasks,
            integration=self._integration,
            branches=self._branch_names(),
            current=snapshot.branch if snapshot is not None else None,
            preselect=commit.full_hash if (commit := self._selected_commit()) else None,
        )
        dialog.submitted.connect(self._on_pick_submitted)
        self.dialog = dialog
        dialog.show()
        return dialog

    def open_merge(self) -> MergeDialog | None:
        snapshot = self._snapshot()
        if not self.merge_action.isEnabled() or snapshot is None or snapshot.branch is None:
            return None
        self._close_dialog()
        dialog = MergeDialog(
            self._parent,
            tasks=self._tasks,
            integration=self._integration,
            branches=self._branch_names(),
            current=snapshot.branch,
        )
        dialog.merge_all.connect(self._on_merge_all)
        dialog.merge_partial.connect(self._on_merge_partial)
        self.dialog = dialog
        dialog.show()
        return dialog

    def _done(self, value: object) -> None:
        if not isinstance(value, Outcome):
            return
        self._set_status(value.message)
        if value.kind is not OutcomeKind.DONE:
            self._show_changes()

    def _run(self, name: str, fn: Callable[[], Outcome]) -> bool:
        started = self._write(name, fn, self._done, label=name)
        if started:
            self._close_dialog()
        return started

    def _on_pick_submitted(self, target: str, commits: list[PickCommit]) -> None:
        lines = "\n".join(f"  {c.short_hash}  {c.subject}" for c in commits)
        question = (
            f"Aplicar {len(commits)} commit(s) na branch {target}?\n\n{lines}\n\n"
            f"O gitprism vai trocar para {target} se ela não for a branch atual."
        )
        if not self._confirm(question, "Aplicar", "Cancelar"):
            return
        self._run("cherry-pick", lambda: self._integration.cherry_pick(target, commits))

    def revert_selected(self) -> None:
        commit = self._selected_commit()
        if commit is None or not self.revert_action.isEnabled():
            return
        extra = (
            "\n\nÉ um commit de merge: as mudanças são desfeitas em relação ao primeiro pai."
            if commit.is_merge
            else ""
        )
        question = (
            f"Reverter {commit.short_hash} “{commit.subject}”?\n\nO gitprism cria um novo "
            f"commit que desfaz as mudanças dele; o histórico não é reescrito.{extra}"
        )
        if not self._confirm(question, "Reverter", "Cancelar"):
            return
        target, merge = commit.full_hash, commit.is_merge
        self._run("revert", lambda: self._integration.revert(target, merge=merge))

    def _on_merge_all(self, source: str) -> None:
        self._run("merge", lambda: self._integration.merge_all(source))

    def _on_merge_partial(self, source: str, paths: list[str], message: str) -> None:
        question = (
            f"Criar um commit com {len(paths)} arquivo(s) de {source}?\n\n"
            f"A branch {source} não ficará marcada como mesclada."
        )
        if not self._confirm(question, "Criar commit", "Cancelar"):
            return
        self._run("merge parcial", lambda: self._integration.merge_partial(source, paths, message))

    def continue_operation(self) -> None:
        if self._operation is None or self._tasks.write_busy:
            return
        self._write(
            "continuar", self._integration.continue_operation, self._done, label="continuar"
        )

    def abort_operation(self) -> None:
        operation = self._operation
        if operation is None or self._tasks.write_busy:
            return
        question = (
            f"Abortar o {operation.label.lower()}? O repositório volta ao estado de antes, "
            "e as resoluções de conflito feitas serão perdidas."
        )
        if not self._confirm(question, "Abortar", "Cancelar"):
            return
        self._write("abortar", self._integration.abort_operation, self._done, label="abortar")
