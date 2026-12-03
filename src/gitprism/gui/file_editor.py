"""Edit a working-tree file inside the Changes tab (text files only).

`load_text_file` / `save_text_file` are plain functions (no Qt). The editor keeps
the file's line endings and refuses to save over a file that changed on disk.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from gitprism.gui.appearance import monospace_font

MAX_EDIT_BYTES = 1_000_000
MSG_BINARY = "Arquivo binário: não dá para editar como texto."
MSG_NOT_UTF8 = "O arquivo não está em UTF-8: não dá para editar aqui."
MSG_TOO_BIG = "Arquivo grande demais para editar aqui (limite de 1 MB)."
MSG_CHANGED = "O arquivo mudou no disco enquanto você editava. Feche o editor e abra de novo."


class EditError(Exception):
    """The file cannot be loaded or saved; the message is safe to show."""


@dataclass(frozen=True)
class LoadedFile:
    path: Path
    text: str  # always with "\n" line endings
    crlf: bool
    stamp: tuple[int, int]  # (mtime_ns, size) when it was read


def _stamp(path: Path) -> tuple[int, int]:
    info = path.stat()
    return (info.st_mtime_ns, info.st_size)


def load_text_file(path: Path) -> LoadedFile:
    try:
        stamp = _stamp(path)
        if stamp[1] > MAX_EDIT_BYTES:
            raise EditError(MSG_TOO_BIG)
        data = path.read_bytes()
    except OSError as exc:
        raise EditError(f"Não foi possível ler o arquivo: {exc.strerror or exc}") from exc
    if b"\0" in data:
        raise EditError(MSG_BINARY)
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise EditError(MSG_NOT_UTF8) from exc
    crlf = "\r\n" in text
    if crlf:
        text = text.replace("\r\n", "\n")
    return LoadedFile(path, text, crlf, stamp)


def save_text_file(loaded: LoadedFile, text: str) -> LoadedFile:
    """Write `text` over the file (same inode, so permissions stay) and return the new state."""
    try:
        if _stamp(loaded.path) != loaded.stamp:
            raise EditError(MSG_CHANGED)
        out = text.replace("\n", "\r\n") if loaded.crlf else text
        loaded.path.write_bytes(out.encode("utf-8"))
        return LoadedFile(loaded.path, text, loaded.crlf, _stamp(loaded.path))
    except OSError as exc:
        raise EditError(f"Não foi possível salvar: {exc.strerror or exc}") from exc


class FileEditor(QWidget):
    """Path, Save / Back buttons and the text."""

    save_requested = Signal()
    close_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.title = QLabel("", self)
        self.title.setWordWrap(False)
        font = self.title.font()
        font.setBold(True)
        self.title.setFont(font)
        self.state = QLabel("", self)
        self.state.setProperty("role", "secondary")
        self.save_button = QPushButton("Salvar", self)
        self.save_button.setProperty("variant", "primary")
        self.back_button = QPushButton("← Voltar ao diff", self)
        self.edit = QPlainTextEdit(self)
        self.edit.setFont(monospace_font())
        self.edit.setTabChangesFocus(False)
        self.edit.setAccessibleName("Editor do arquivo")
        self.hint = QLabel(
            "Edita o arquivo no disco. Depois de salvar, use Stage para incluí-lo no commit.",
            self,
        )
        self.hint.setProperty("role", "secondary")
        bar = QHBoxLayout()
        bar.addWidget(self.title)
        bar.addWidget(self.state)
        bar.addStretch(1)
        bar.addWidget(self.save_button)
        bar.addWidget(self.back_button)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.addLayout(bar)
        layout.addWidget(self.edit, 1)
        layout.addWidget(self.hint)
        self._saved = ""
        self.edit.textChanged.connect(self._update_state)
        self.save_button.clicked.connect(lambda _c=False: self.save_requested.emit())
        self.back_button.clicked.connect(lambda _c=False: self.close_requested.emit())

    @property
    def modified(self) -> bool:
        return self.edit.toPlainText() != self._saved

    def text(self) -> str:
        return self.edit.toPlainText()

    def load(self, label: str, text: str) -> None:
        self.title.setText(f"✎ {label}")
        self._saved = text
        self.edit.setPlainText(text)
        self.edit.moveCursor(self.edit.textCursor().MoveOperation.Start)
        self._update_state()
        self.edit.setFocus()

    def mark_saved(self, text: str) -> None:
        self._saved = text
        self._update_state()

    def _update_state(self) -> None:
        self.state.setText("● não salvo" if self.modified else "salvo")
        self.save_button.setEnabled(self.modified)
