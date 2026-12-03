"""Git user (name and e-mail) of this repository: dialog and controller."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from gitprism.git.identity import (
    Identity,
    IdentityError,
    IdentityInfo,
    IdentityService,
    validate_identity,
)
from gitprism.gui import shortcuts
from gitprism.gui.state import error_text
from gitprism.gui.tasks import TaskRunner

TIP_BUSY = "Aguarde a operação atual terminar"
MSG_HINT = (
    "Nome e e-mail que aparecem como autor dos próximos commits deste repositório. "
    "O valor é gravado só no .git/config daqui; a configuração global não é alterada."
)
MSG_MISSING = "Nenhum usuário configurado: o git vai recusar commits até você informar."
MSG_LOADING = "Carregando…"


def identity_text(identity: Identity) -> str:
    if not identity.name and not identity.email:
        return "(não definido)"
    return f"{identity.name or '(sem nome)'} <{identity.email or 'sem e-mail'}>"


def effective_text(info: IdentityInfo) -> str:
    if not info.effective.complete:
        return MSG_MISSING
    origin = "deste repositório" if info.local.complete else "da configuração global"
    return f"Os próximos commits usam {identity_text(info.effective)} ({origin})."


class IdentityDialog(QDialog):
    save_requested = Signal(str, str)
    clear_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Usuário do git")
        self.resize(520, 260)
        hint = QLabel(MSG_HINT, self)
        hint.setWordWrap(True)
        hint.setProperty("role", "secondary")
        self.name_edit = QLineEdit(self)
        self.name_edit.setAccessibleName("Nome do autor")
        self.email_edit = QLineEdit(self)
        self.email_edit.setAccessibleName("E-mail do autor")
        self.summary = QLabel(MSG_LOADING, self)
        self.summary.setTextFormat(Qt.TextFormat.PlainText)
        self.summary.setWordWrap(True)
        self.error = QLabel("", self)
        self.error.setTextFormat(Qt.TextFormat.PlainText)
        self.error.setWordWrap(True)
        self.error.setProperty("role", "error")
        self.save_button = QPushButton("&Salvar neste repositório", self)
        self.save_button.setProperty("variant", "primary")
        self.save_button.setDefault(True)
        self.save_button.setToolTip("git config --local user.name / user.email")
        self.clear_button = QPushButton("Usar a configuração &global", self)
        self.clear_button.setToolTip("Remove o usuário deste repositório (git config --unset)")
        self.close_button = QPushButton("Fechar", self)

        form = QFormLayout()
        form.addRow("&Nome:", self.name_edit)
        form.addRow("&E-mail:", self.email_edit)
        buttons = QHBoxLayout()
        buttons.addWidget(self.save_button)
        buttons.addWidget(self.clear_button)
        buttons.addStretch(1)
        buttons.addWidget(self.close_button)
        layout = QVBoxLayout(self)
        for widget in (hint,):
            layout.addWidget(widget)
        layout.addLayout(form)
        layout.addWidget(self.summary)
        layout.addWidget(self.error)
        layout.addStretch(1)
        layout.addLayout(buttons)

        self._busy = False
        self._has_local = False
        self.name_edit.textChanged.connect(lambda _t: self._update())
        self.email_edit.textChanged.connect(lambda _t: self._update())
        self.save_button.clicked.connect(lambda _c=False: self._submit())
        self.clear_button.clicked.connect(lambda _c=False: self.clear_requested.emit())
        self.close_button.clicked.connect(lambda _c=False: self.close())
        self._update()

    def set_info(self, info: IdentityInfo) -> None:
        """Fill the form with the repository's own value (or the inherited one as a hint)."""
        self.name_edit.setText(info.local.name or "")
        self.email_edit.setText(info.local.email or "")
        self.name_edit.setPlaceholderText(info.inherited.name or "Seu nome")
        self.email_edit.setPlaceholderText(info.inherited.email or "voce@exemplo.com")
        self.summary.setText(effective_text(info))
        self._has_local = bool(info.local.name or info.local.email)
        self.error.setText("")
        self._update()

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        self._update()

    def _submit(self) -> None:
        try:
            name, email = validate_identity(self.name_edit.text(), self.email_edit.text())
        except IdentityError as exc:
            self.error.setText(exc.message)
            return
        self.error.setText("")
        self.save_requested.emit(name, email)

    def _update(self) -> None:
        filled = bool(self.name_edit.text().strip() and self.email_edit.text().strip())
        self.save_button.setEnabled(filled and not self._busy)
        self.clear_button.setEnabled(self._has_local and not self._busy)


class IdentityController(QObject):
    def __init__(
        self,
        parent: QWidget,
        *,
        service: IdentityService,
        tasks: TaskRunner,
        write: Callable[..., bool],
        confirm: Callable[[str, str, str], bool],
        set_status: Callable[[str], None],
        report: Callable[[str, BaseException], None],
    ) -> None:
        super().__init__(parent)
        self._parent = parent
        self._service = service
        self._tasks = tasks
        self._write = write
        self._confirm = confirm
        self._set_status = set_status
        self._report = report
        self.dialog: IdentityDialog | None = None
        self.action: QAction = shortcuts.make_action(
            parent, "identity", "Usuário do git (nome e e-mail)…", self.open
        )
        self.update_state()

    def update_state(self) -> None:
        busy = self._tasks.write_busy
        self.action.setToolTip(
            shortcuts.tooltip("identity", TIP_BUSY) if busy else shortcuts.tooltip("identity")
        )
        if self.dialog is not None:
            self.dialog.set_busy(busy)

    def open(self) -> IdentityDialog:
        if self.dialog is None:
            dialog = IdentityDialog(self._parent)
            dialog.save_requested.connect(self._save)
            dialog.clear_requested.connect(self._clear)
            dialog.finished.connect(lambda _r: self._forget(dialog))
            self.dialog = dialog
        self.dialog.show()
        self.dialog.raise_()
        self.dialog.set_busy(self._tasks.write_busy)
        self.reload()
        return self.dialog

    def _forget(self, dialog: IdentityDialog) -> None:
        if self.dialog is dialog:
            self.dialog = None
        dialog.deleteLater()

    def reload(self) -> None:
        def show(info: IdentityInfo) -> None:
            if self.dialog is not None:
                self.dialog.set_info(info)

        def failed(exc: Exception) -> None:
            if self.dialog is not None:
                self.dialog.summary.setText(error_text(exc))

        self._tasks.read("identity", self._service.read, show, failed)

    def _after(self, message: str) -> Callable[[object], None]:
        def done(_value: object) -> None:
            self._set_status(message)
            self.reload()

        return done

    def _save(self, name: str, email: str) -> None:
        self._write(
            "salvar usuário do git",
            lambda: self._service.save_local(name, email),
            self._after(f"Usuário deste repositório: {name} <{email}>"),
            label="salvar usuário",
        )

    def _clear(self) -> None:
        question = (
            "Remover o nome e o e-mail deste repositório? Os próximos commits passam a usar "
            "a configuração global do git. Commits já feitos não mudam."
        )
        if not self._confirm(question, "Remover", "Cancelar"):
            return
        self._write(
            "remover usuário do repositório",
            self._service.clear_local,
            self._after("Usuário deste repositório removido; vale a configuração global"),
            label="remover usuário",
        )
