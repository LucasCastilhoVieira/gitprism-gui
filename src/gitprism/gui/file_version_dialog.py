"""Shows a file as it was in a commit, with a button to restore that version."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from gitprism.git.history_tools import FileContent
from gitprism.gui.appearance import monospace_font

MSG_LOADING = "Carregando arquivo…"
MSG_BINARY = "Arquivo binário: não há prévia de texto. Ainda é possível restaurar a versão."
MSG_TRUNCATED = "Arquivo grande: mostrando só o início."


class FileVersionDialog(QDialog):
    restore_requested = Signal()
    blame_requested = Signal()

    def __init__(self, parent: QWidget | None, *, path: str, short_hash: str, note: str) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"{path} @ {short_hash}")
        self.resize(820, 560)
        self.header = QLabel(f"{path} na versão {short_hash}" + (f"\n{note}" if note else ""), self)
        self.header.setTextFormat(Qt.TextFormat.PlainText)
        self.header.setWordWrap(True)
        self.view = QPlainTextEdit(self)
        self.view.setReadOnly(True)
        self.view.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.view.setFont(monospace_font())
        self.view.setAccessibleName("Conteúdo do arquivo nesta versão")
        self.view.setPlainText(MSG_LOADING)
        self.info = QLabel("", self)
        self.info.setTextFormat(Qt.TextFormat.PlainText)
        self.info.setWordWrap(True)
        self.info.setProperty("role", "secondary")
        self.restore_button = QPushButton("↶ Restaurar esta versão…", self)
        self.restore_button.setProperty("variant", "danger")
        self.restore_button.setToolTip(
            "Substitui o arquivo no disco por esta versão. A mudança aparece em Alterações, "
            "sem commit automático."
        )
        self.restore_button.setEnabled(False)
        self.blame_button = QPushButton("Blame desta versão", self)
        self.copy_button = QPushButton("⧉ Copiar conteúdo", self)
        self.copy_button.setEnabled(False)
        self.close_button = QPushButton("Fechar", self)
        buttons = QHBoxLayout()
        for button in (self.restore_button, self.blame_button, self.copy_button):
            buttons.addWidget(button)
        buttons.addStretch(1)
        buttons.addWidget(self.close_button)
        layout = QVBoxLayout(self)
        layout.addWidget(self.header)
        layout.addWidget(self.view, 1)
        layout.addWidget(self.info)
        layout.addLayout(buttons)
        self._text = ""
        self.restore_button.clicked.connect(lambda _c=False: self.restore_requested.emit())
        self.blame_button.clicked.connect(lambda _c=False: self.blame_requested.emit())
        self.copy_button.clicked.connect(lambda _c=False: self._copy())
        self.close_button.clicked.connect(lambda _c=False: self.close())

    def set_content(self, content: FileContent) -> None:
        self.restore_button.setEnabled(True)
        if content.binary:
            self._text = ""
            self.view.setPlainText("")
            self.info.setText(MSG_BINARY)
            self.copy_button.setEnabled(False)
            return
        self._text = content.text
        self.view.setPlainText(content.text)
        self.info.setText(MSG_TRUNCATED if content.truncated else "")
        self.copy_button.setEnabled(True)

    def show_error(self, text: str) -> None:
        self._text = ""
        self.view.setPlainText("")
        self.info.setText(text)
        self.restore_button.setEnabled(False)
        self.copy_button.setEnabled(False)

    def set_busy(self, busy: bool) -> None:
        if busy:
            self.restore_button.setEnabled(False)

    def _copy(self) -> None:
        QGuiApplication.clipboard().setText(self._text)
        self.info.setText("Conteúdo copiado")
