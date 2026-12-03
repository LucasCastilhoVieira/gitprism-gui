"""UI dialogs. Any text coming from git is shown as plain text."""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from gitprism.git.errors import InvalidBranchNameError
from gitprism.git.service import validate_branch_name_syntax
from gitprism.gui import shortcuts

HELP_TEXT = (
    shortcuts.help_text()
    + """

Fora do escopo
  push --force, --no-verify, git branch -D e rebase de commits já enviados."""
)


def show_error(parent: QWidget, summary: str, details: str) -> None:
    """Modal error dialog with a button to copy the details."""
    ok = QMessageBox.StandardButton.Ok
    box = QMessageBox(QMessageBox.Icon.Critical, "Erro", summary, ok, parent)
    box.setTextFormat(Qt.TextFormat.PlainText)
    box.setInformativeText(details)
    box.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    copy = box.addButton("Copiar detalhes", QMessageBox.ButtonRole.ActionRole)
    while True:
        box.exec()
        if box.clickedButton() is not copy:
            return
        QGuiApplication.clipboard().setText(details)


def confirm(parent: QWidget, text: str, accept_label: str, cancel_label: str) -> bool:
    """Confirmation where the default button is the safe one (cancel)."""
    box = QMessageBox(
        QMessageBox.Icon.Question, "Confirmar", text, QMessageBox.StandardButton.NoButton, parent
    )
    box.setTextFormat(Qt.TextFormat.PlainText)
    accept = box.addButton(accept_label, QMessageBox.ButtonRole.AcceptRole)
    cancel = box.addButton(cancel_label, QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(cancel)
    box.setEscapeButton(cancel)
    box.exec()
    return box.clickedButton() is accept


@dataclass(frozen=True)
class NameAnswer:
    name: str
    checked: bool = False
    message: str = ""


def ask_name(
    parent: QWidget,
    title: str,
    label: str,
    *,
    default: str = "",
    checkbox: str | None = None,
    checked: bool = False,
    message_label: str | None = None,
    allow_empty: bool = False,
) -> NameAnswer | None:
    """Small modal form: a name, an optional checkbox and an optional message."""
    dialog = QDialog(parent)
    dialog.setWindowTitle(title)
    dialog.setMinimumWidth(420)
    edit = QLineEdit(default, dialog)
    edit.setAccessibleName(label)
    edit.selectAll()
    layout = QVBoxLayout(dialog)
    layout.addWidget(QLabel(label, dialog))
    layout.addWidget(edit)
    box = QCheckBox(checkbox, dialog) if checkbox else None
    if box is not None:
        box.setChecked(checked)
        layout.addWidget(box)
    message = QLineEdit(dialog) if message_label else None
    if message is not None and message_label:
        layout.addWidget(QLabel(message_label, dialog))
        layout.addWidget(message)
    buttons = QDialogButtonBox(
        QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, dialog
    )
    ok = buttons.button(QDialogButtonBox.StandardButton.Ok)
    ok.setProperty("variant", "primary")
    buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Cancelar")
    layout.addWidget(buttons)
    if not allow_empty:
        ok.setEnabled(bool(default.strip()))
        edit.textChanged.connect(lambda text: ok.setEnabled(bool(text.strip())))
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return None
    return NameAnswer(
        edit.text().strip(),
        box.isChecked() if box is not None else False,
        message.text() if message is not None else "",
    )


def show_help(parent: QWidget) -> None:
    box = QMessageBox(
        QMessageBox.Icon.Information, "Ajuda", HELP_TEXT, QMessageBox.StandardButton.Ok, parent
    )
    box.setTextFormat(Qt.TextFormat.PlainText)
    box.exec()


class NewBranchDialog(QDialog):
    """Ask for the new branch name; validates locally while the user types."""

    submitted = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Nova branch")
        self.setModal(True)
        self._edit = QLineEdit(self)
        self._edit.setPlaceholderText("nome-da-branch")
        self._edit.setAccessibleName("Nome da nova branch")
        self._error = QLabel(self)
        self._error.setTextFormat(Qt.TextFormat.PlainText)
        self._error.setWordWrap(True)
        self._error.setProperty("role", "error")
        self._progress = QProgressBar(self)
        self._progress.setRange(0, 0)
        self._progress.setVisible(False)
        self._buttons = QDialogButtonBox(self)
        self._create = QPushButton("&Criar", self)
        self._create.setDefault(True)
        self._cancel = QPushButton("Cancelar", self)
        self._buttons.addButton(self._create, QDialogButtonBox.ButtonRole.AcceptRole)
        self._buttons.addButton(self._cancel, QDialogButtonBox.ButtonRole.RejectRole)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Nome da nova branch:", self))
        layout.addWidget(self._edit)
        layout.addWidget(self._error)
        layout.addWidget(self._progress)
        layout.addWidget(self._buttons)
        self._edit.textChanged.connect(self._validate)
        self._create.clicked.connect(self._submit)
        self._cancel.clicked.connect(self.reject)
        self._edit.returnPressed.connect(self._submit)
        self._validate("")
        self._error.clear()

    @property
    def name(self) -> str:
        return self._edit.text()

    def set_name(self, text: str) -> None:
        self._edit.setText(text)

    def error_text(self) -> str:
        return self._error.text()

    def create_enabled(self) -> bool:
        return self._create.isEnabled()

    def submit(self) -> None:
        """Same as clicking Create."""
        self._submit()

    def _validate(self, text: str) -> None:
        try:
            validate_branch_name_syntax(text)
        except InvalidBranchNameError as exc:
            self._create.setEnabled(False)
            # An empty field is not an error to show before the user has typed anything.
            self._error.setText(exc.message if text else "")
        else:
            self._create.setEnabled(True)
            self._error.clear()

    def _submit(self) -> None:
        if not self._create.isEnabled() or not self._edit.isEnabled():
            return
        self.set_busy(True)
        self.submitted.emit(self._edit.text())

    def set_busy(self, busy: bool) -> None:
        self._edit.setEnabled(not busy)
        self._cancel.setEnabled(not busy)
        self._create.setEnabled(not busy and not self._invalid())
        self._progress.setVisible(busy)

    def _invalid(self) -> bool:
        try:
            validate_branch_name_syntax(self._edit.text())
        except InvalidBranchNameError:
            return True
        return False

    def show_error(self, message: str) -> None:
        """Show the service error keeping the dialog open and the typed text."""
        self.set_busy(False)
        self._error.setText(message)
        self._edit.setFocus()
