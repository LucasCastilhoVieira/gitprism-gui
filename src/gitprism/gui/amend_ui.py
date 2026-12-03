"""Fix the last commit: dialog with the message and the controller that runs the amend."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from gitprism.git.amend import AmendService, AmendTarget
from gitprism.git.models import StatusSnapshot
from gitprism.gui import shortcuts
from gitprism.gui.tasks import TaskRunner

MAX_LISTED = 8
TIP_NO_COMMITS = "Faça o primeiro commit antes"
TIP_BUSY = "Aguarde a operação atual terminar"


def staged_text(paths: tuple[str, ...]) -> str:
    if not paths:
        return "Nenhum arquivo em stage: só a mensagem será alterada."
    shown = "\n".join(f"  • {p}" for p in paths[:MAX_LISTED])
    more = f"\n  … e mais {len(paths) - MAX_LISTED}" if len(paths) > MAX_LISTED else ""
    return f"{len(paths)} arquivo(s) em stage entram no commit:\n{shown}{more}"


class AmendDialog(QDialog):
    """Edit the message of the last commit; staged files are added to it."""

    submitted = Signal(str)

    def __init__(self, target: AmendTarget, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Corrigir último commit")
        self.setModal(True)
        self.resize(520, 380)
        intro = QLabel(f"Commit {target.short_hash} (ainda não enviado):", self)
        intro.setTextFormat(Qt.TextFormat.PlainText)
        self.edit = QPlainTextEdit(self)
        self.edit.setPlainText(target.message)
        self.edit.setAccessibleName("Mensagem do commit")
        info = QLabel(staged_text(target.staged), self)
        info.setTextFormat(Qt.TextFormat.PlainText)
        warn = QLabel(
            "O hash do commit vai mudar. O commit antigo continua no Reflog. "
            "Alterações fora do stage não entram.",
            self,
        )
        warn.setWordWrap(True)
        warn.setProperty("role", "secondary")
        self.ok_button = QPushButton("&Corrigir commit", self)
        cancel = QPushButton("Cancelar", self)
        cancel.setDefault(True)
        buttons = QDialogButtonBox(self)
        buttons.addButton(self.ok_button, QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton(cancel, QDialogButtonBox.ButtonRole.RejectRole)
        layout = QVBoxLayout(self)
        for widget in (intro, self.edit, info, warn, buttons):
            layout.addWidget(widget)
        self.edit.textChanged.connect(
            lambda: self.ok_button.setEnabled(bool(self.edit.toPlainText().strip()))
        )
        self.ok_button.clicked.connect(self.submit)
        cancel.clicked.connect(self.reject)

    def submit(self) -> None:
        text = self.edit.toPlainText().strip()
        if text:
            self.submitted.emit(text)
            self.accept()


class AmendController(QObject):
    def __init__(
        self,
        parent: QWidget,
        *,
        service: AmendService,
        tasks: TaskRunner,
        write: Callable[..., bool],
        set_status: Callable[[str], None],
        report: Callable[[str, BaseException], None],
        snapshot: Callable[[], StatusSnapshot | None],
    ) -> None:
        super().__init__(parent)
        self._parent = parent
        self._service = service
        self._tasks = tasks
        self._write = write
        self._set_status = set_status
        self._report = report
        self._snapshot = snapshot
        self.dialog: AmendDialog | None = None
        self.action: QAction = shortcuts.make_action(
            parent, "amend_commit", "Corrigir último commit…", self.open
        )
        self.update_state()

    def update_state(self) -> None:
        busy = self._tasks.write_busy
        snapshot = self._snapshot()
        no_commits = snapshot is not None and not snapshot.has_commits
        self.action.setEnabled(not no_commits and not busy)
        reason = TIP_NO_COMMITS if no_commits else TIP_BUSY if busy else None
        tip = (
            shortcuts.tooltip("amend_commit", reason)
            if reason
            else shortcuts.tooltip("amend_commit")
        )
        self.action.setToolTip(tip)

    def open(self) -> None:
        if not self.action.isEnabled() or self._tasks.write_busy:
            return
        self._tasks.read(
            "amend_target",
            self._service.target,
            self._show_dialog,
            lambda exc: self._report("Não é possível corrigir o último commit", exc),
        )

    def _show_dialog(self, target: AmendTarget) -> None:
        dialog = AmendDialog(target, self._parent)
        dialog.submitted.connect(lambda message: self._run(target, message))
        dialog.finished.connect(lambda _r: self._forget(dialog))
        self.dialog = dialog
        dialog.open()

    def _forget(self, dialog: AmendDialog) -> None:
        if self.dialog is dialog:
            self.dialog = None
        dialog.deleteLater()

    def _run(self, target: AmendTarget, message: str) -> None:
        self._write(
            "corrigir commit",
            lambda: self._service.amend(message, target.full_hash),
            lambda short: self._set_status(
                f"Commit {target.short_hash} corrigido; o novo é {short}"
            ),
            label="corrigir commit",
        )
