"""Interactive rebase: the plan dialog and the controller that runs it."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from gitprism.git.integration import Outcome, OutcomeKind
from gitprism.git.models import StatusSnapshot
from gitprism.git.rebase import (
    RebaseAction,
    RebaseService,
    RebaseStep,
    RebaseTarget,
    plan_problem,
)
from gitprism.gui import shortcuts
from gitprism.gui.tasks import TaskRunner

HEADERS = ("Ação", "Hash", "Assunto")
TIP_NO_COMMITS = "Faça o primeiro commit antes"
TIP_BUSY = "Aguarde a operação atual terminar"
TIP_IN_PROGRESS = "Termine (Continuar) ou aborte a operação em andamento"
TIP_DETACHED = "HEAD desanexado: troque para uma branch antes"
MSG_HINT = (
    "Só os commits que ainda não foram enviados a um remote aparecem aqui. Do mais antigo "
    "(no topo) para o mais novo. Mude a ação de cada commit e a ordem; os commits antigos "
    "continuam no Reflog."
)
MSG_UNCHANGED = "Nenhuma mudança no plano: altere uma ação ou a ordem."
MSG_TRUNCATED = "Mostrando só os {n} commits mais recentes."
MSG_STOPPED = "A lista termina em um merge: commits de antes dele não podem ser reescritos."


def edit_message(parent: QWidget, subject: str, message: str) -> str | None:
    """Modal editor for a commit message; None when cancelled."""
    dialog = QDialog(parent)
    dialog.setWindowTitle(f"Mensagem do commit {subject}")
    dialog.resize(520, 320)
    editor = QPlainTextEdit(dialog)
    editor.setPlainText(message)
    editor.setAccessibleName("Nova mensagem do commit")
    buttons = QDialogButtonBox(
        QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, dialog
    )
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout = QVBoxLayout(dialog)
    layout.addWidget(editor)
    layout.addWidget(buttons)
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return None
    text = editor.toPlainText().strip()
    return text or None


class RebaseDialog(QDialog):
    """Table with one row per local commit: action, hash, subject."""

    submitted = Signal(list, str)  # list[RebaseStep], expected HEAD

    def __init__(self, target: RebaseTarget, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._target = target
        self._actions = [RebaseAction.PICK] * len(target.commits)
        self._messages = [c.message for c in target.commits]
        self._order = list(range(len(target.commits)))
        self.ask_message: Callable[[str, str], str | None] = lambda subject, message: edit_message(
            self, subject, message
        )
        self.setWindowTitle("Rebase interativo")
        self.resize(820, 460)

        notes = [MSG_HINT]
        if target.truncated:
            notes.append(MSG_TRUNCATED.format(n=len(target.commits)))
        if target.stopped_at_merge:
            notes.append(MSG_STOPPED)
        hint = QLabel(" ".join(notes), self)
        hint.setWordWrap(True)
        hint.setProperty("role", "secondary")
        self.table = QTableWidget(0, len(HEADERS), self)
        self.table.setHorizontalHeaderLabels(list(HEADERS))
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.verticalHeader().setVisible(False)
        self.table.setAccessibleName("Commits do rebase")
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.problem = QLabel("", self)
        self.problem.setTextFormat(Qt.TextFormat.PlainText)
        self.problem.setWordWrap(True)
        self.problem.setProperty("role", "error")

        self.up_button = QPushButton("▲ Subir", self)
        self.up_button.setToolTip("Aplica este commit mais cedo (mais para o topo)")
        self.down_button = QPushButton("▼ Descer", self)
        self.down_button.setToolTip("Aplica este commit mais tarde (mais para baixo)")
        self.message_button = QPushButton("✎ Mudar mensagem…", self)
        self.message_button.setToolTip("Escreve uma nova mensagem para o commit selecionado")
        self.start_button = QPushButton("▶ Iniciar rebase", self)
        self.start_button.setProperty("variant", "primary")
        self.cancel_button = QPushButton("Cancelar", self)
        buttons = QHBoxLayout()
        for button in (self.up_button, self.down_button, self.message_button):
            buttons.addWidget(button)
        buttons.addStretch(1)
        buttons.addWidget(self.start_button)
        buttons.addWidget(self.cancel_button)
        layout = QVBoxLayout(self)
        layout.addWidget(hint)
        layout.addWidget(self.table, 1)
        layout.addWidget(self.problem)
        layout.addLayout(buttons)

        self.up_button.clicked.connect(lambda _c=False: self.move_selected(-1))
        self.down_button.clicked.connect(lambda _c=False: self.move_selected(1))
        self.message_button.clicked.connect(lambda _c=False: self.reword_selected())
        self.start_button.clicked.connect(lambda _c=False: self._submit())
        self.cancel_button.clicked.connect(lambda _c=False: self.reject())
        self.table.itemSelectionChanged.connect(self._update)
        self._render(select=len(self._order) - 1 if self._order else None)

    # -- model ------------------------------------------------------------------------

    def steps(self) -> list[RebaseStep]:
        commits = self._target.commits
        return [
            RebaseStep(commits[i].full_hash, self._actions[i], self._messages[i])
            for i in self._order
        ]

    def selected_row(self) -> int | None:
        rows = self.table.selectionModel().selectedRows()
        return rows[0].row() if rows else None

    def set_action(self, row: int, action: RebaseAction) -> bool:
        """Change the action of `row`; rewording asks for the message first."""
        index = self._order[row]
        if action is RebaseAction.REWORD:
            commit = self._target.commits[index]
            text = self.ask_message(commit.short_hash, self._messages[index])
            if text is None:
                self._render(select=row)  # put the combo back
                return False
            self._messages[index] = text
        self._actions[index] = action
        self._render(select=row)
        return True

    def reword_selected(self) -> None:
        row = self.selected_row()
        if row is not None:
            self.set_action(row, RebaseAction.REWORD)

    def move_selected(self, delta: int) -> None:
        row = self.selected_row()
        if row is None:
            return
        target = row + delta
        if not 0 <= target < len(self._order):
            return
        self._order[row], self._order[target] = self._order[target], self._order[row]
        self._render(select=target)

    def is_changed(self) -> bool:
        original = list(range(len(self._order)))
        return self._order != original or any(a is not RebaseAction.PICK for a in self._actions)

    # -- view -------------------------------------------------------------------------

    def _render(self, *, select: int | None) -> None:
        commits = self._target.commits
        self.table.blockSignals(True)
        self.table.setRowCount(len(self._order))
        for row, index in enumerate(self._order):
            commit = commits[index]
            combo = QComboBox(self.table)
            combo.setAccessibleName(f"Ação do commit {commit.short_hash}")
            for action in RebaseAction:
                combo.addItem(action.label, action)
            combo.setCurrentIndex(list(RebaseAction).index(self._actions[index]))
            combo.activated.connect(lambda _i, r=row, c=combo: self._on_combo(r, c))
            self.table.setCellWidget(row, 0, combo)
            subject = commit.subject
            if self._actions[index] is RebaseAction.REWORD:
                subject = self._messages[index].splitlines()[0] + "  ✎"
            for column, text in ((1, commit.short_hash), (2, subject)):
                item = QTableWidgetItem(text)
                item.setToolTip(commit.full_hash if column == 1 else self._messages[index])
                self.table.setItem(row, column, item)
        self.table.blockSignals(False)
        if select is not None and 0 <= select < len(self._order):
            self.table.selectRow(select)
        self._update()

    def _on_combo(self, row: int, combo: QComboBox) -> None:
        action = combo.currentData()
        if isinstance(action, RebaseAction):
            self.set_action(row, action)

    def _update(self) -> None:
        row = self.selected_row()
        self.up_button.setEnabled(row is not None and row > 0)
        self.down_button.setEnabled(row is not None and row < len(self._order) - 1)
        self.message_button.setEnabled(row is not None)
        problem = plan_problem(self.steps())
        reason = problem or (None if self.is_changed() else MSG_UNCHANGED)
        self.problem.setText(reason or "")
        self.start_button.setEnabled(reason is None)
        self.start_button.setToolTip(reason or "git rebase --interactive")

    def _submit(self) -> None:
        if self.start_button.isEnabled():
            self.submitted.emit(self.steps(), self._target.head)
            self.accept()


def plan_summary(steps: list[RebaseStep], target: RebaseTarget) -> str:
    """Text for the confirmation: what will happen, in the user's terms."""
    by_hash = {c.full_hash: c for c in target.commits}
    lines = [
        f"  {step.action.label:<28}{by_hash[step.full_hash].short_hash}  "
        f"{by_hash[step.full_hash].subject}"
        for step in steps
    ]
    return "\n".join(lines)


class RebaseController(QObject):
    def __init__(
        self,
        parent: QWidget,
        *,
        service: RebaseService,
        tasks: TaskRunner,
        write: Callable[..., bool],
        confirm: Callable[[str, str, str], bool],
        set_status: Callable[[str], None],
        report: Callable[[str, BaseException], None],
        snapshot: Callable[[], StatusSnapshot | None],
        operation_active: Callable[[], bool],
        show_changes: Callable[[], None],
    ) -> None:
        super().__init__(parent)
        self._parent = parent
        self._service = service
        self._tasks = tasks
        self._write = write
        self._confirm = confirm
        self._set_status = set_status
        self._report = report
        self._snapshot = snapshot
        self._operation_active = operation_active
        self._show_changes = show_changes
        self.dialog: RebaseDialog | None = None
        self._target: RebaseTarget | None = None
        self.action: QAction = shortcuts.make_action(
            parent, "rebase", "Rebase interativo…", self.open
        )
        self.update_state()

    def _block_reason(self) -> str | None:
        snapshot = self._snapshot()
        if self._tasks.write_busy:
            return TIP_BUSY
        if self._operation_active():
            return TIP_IN_PROGRESS
        if snapshot is not None and not snapshot.has_commits:
            return TIP_NO_COMMITS
        if snapshot is not None and snapshot.detached:
            return TIP_DETACHED
        return None

    def update_state(self) -> None:
        reason = self._block_reason()
        self.action.setEnabled(reason is None)
        self.action.setToolTip(
            shortcuts.tooltip("rebase", reason) if reason else shortcuts.tooltip("rebase")
        )

    def open(self) -> None:
        if not self.action.isEnabled() or self._tasks.write_busy:
            return
        self._tasks.read(
            "rebase_target",
            self._service.target,
            self._show_dialog,
            lambda exc: self._report("Não é possível reescrever o histórico", exc),
        )

    def _show_dialog(self, target: RebaseTarget) -> None:
        if self.dialog is not None:
            self.dialog.close()
        dialog = RebaseDialog(target, self._parent)
        dialog.submitted.connect(lambda steps, head: self._confirm_and_run(target, steps, head))
        dialog.finished.connect(lambda _r: self._forget(dialog))
        self.dialog = dialog
        self._target = target
        dialog.open()

    def _forget(self, dialog: RebaseDialog) -> None:
        if self.dialog is dialog:
            self.dialog = None
        dialog.deleteLater()

    def _confirm_and_run(self, target: RebaseTarget, steps: list[RebaseStep], head: str) -> None:
        question = (
            f"Reescrever o histórico local com este plano?\n\n{plan_summary(steps, target)}\n\n"
            "Os hashes dos commits afetados vão mudar. Os commits antigos continuam no Reflog. "
            "Se houver conflito, você resolve e clica em Continuar, ou aborta."
        )
        if not self._confirm(question, "Iniciar rebase", "Cancelar"):
            return
        self._write(
            "rebase interativo",
            lambda: self._service.start(steps, head),
            self._done,
            label="rebase interativo",
        )

    def _done(self, value: object) -> None:
        if not isinstance(value, Outcome):
            return
        self._set_status(value.message)
        if value.kind is not OutcomeKind.DONE:
            self._show_changes()
