"""Dialog to save (or remove) the access token of a hosting service."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from gitprism.hosting.remote import Provider

HELP = {
    Provider.GITHUB: (
        "No GitHub: Settings → Developer settings → Personal access tokens → Fine-grained "
        "tokens. Escolha o repositório e a permissão Issues: Read-only. Repositório público "
        "também funciona sem token, mas com limite menor de requisições."
    ),
    Provider.GITLAB: (
        "No GitLab: Preferences → Access tokens. Marque só o escopo read_api. Repositório "
        "público também funciona sem token."
    ),
}
STORAGE_NOTE = (
    "A chave fica só neste computador (chaveiro do sistema, ou o arquivo "
    "~/.config/gitprism/tokens.json com permissão 0600) e só é enviada para {host}. "
    "Ela nunca vai para o git, para o repositório nem para logs."
)
SOURCE_TEXT = {
    "env": "Usando o token da variável de ambiente.",
    "saved": "Há um token salvo para este servidor.",
    None: "Nenhum token configurado.",
}


class TokenDialog(QDialog):
    save_requested = Signal(str)
    remove_requested = Signal()

    def __init__(
        self, parent: QWidget | None, *, provider: Provider, host: str, source: str | None
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Token do {provider.label}")
        self.setMinimumWidth(520)
        intro = QLabel(f"Servidor: {host}\n{SOURCE_TEXT[source]}", self)
        intro.setTextFormat(Qt.TextFormat.PlainText)
        help_label = QLabel(HELP[provider], self)
        help_label.setWordWrap(True)
        help_label.setTextFormat(Qt.TextFormat.PlainText)
        note = QLabel(STORAGE_NOTE.format(host=host), self)
        note.setWordWrap(True)
        note.setTextFormat(Qt.TextFormat.PlainText)
        note.setProperty("role", "secondary")
        self.edit = QLineEdit(self)
        self.edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.edit.setPlaceholderText("Cole o token aqui")
        self.edit.setAccessibleName("Token de acesso")
        self.error = QLabel("", self)
        self.error.setTextFormat(Qt.TextFormat.PlainText)
        self.error.setWordWrap(True)
        self.error.setProperty("role", "error")
        self.save_button = QPushButton("Salvar", self)
        self.save_button.setProperty("variant", "primary")
        self.save_button.setEnabled(False)
        self.remove_button = QPushButton("Remover token salvo", self)
        self.remove_button.setProperty("variant", "danger")
        self.remove_button.setEnabled(source == "saved")
        self.cancel_button = QPushButton("Cancelar", self)
        buttons = QHBoxLayout()
        buttons.addWidget(self.remove_button)
        buttons.addStretch(1)
        buttons.addWidget(self.save_button)
        buttons.addWidget(self.cancel_button)
        layout = QVBoxLayout(self)
        for widget in (intro, help_label, self.edit, self.error, note):
            layout.addWidget(widget)
        layout.addLayout(buttons)
        self.edit.textChanged.connect(lambda text: self.save_button.setEnabled(bool(text.strip())))
        self.edit.returnPressed.connect(self._save)
        self.save_button.clicked.connect(lambda _c=False: self._save())
        self.remove_button.clicked.connect(lambda _c=False: self.remove_requested.emit())
        self.cancel_button.clicked.connect(lambda _c=False: self.reject())

    def _save(self) -> None:
        if self.save_button.isEnabled():
            self.save_requested.emit(self.edit.text())

    def clear_secret(self) -> None:
        """Wipe the field so the token does not stay in the widget."""
        self.edit.clear()

    def show_error(self, text: str) -> None:
        self.error.setText(text)

    def done(self, result: int) -> None:
        self.clear_secret()
        super().done(result)
