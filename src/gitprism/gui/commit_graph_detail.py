"""Side panel of the graph tab: full commit info, changed files and the diff."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from gitprism.git.models import Commit, FileStat
from gitprism.gui.commit_diff import count_texts
from gitprism.gui.diffview import DiffView

ALL_FILES = "Todos os arquivos"
MSG_NO_FILES = "Este commit não altera arquivos."
MSG_LOADING = "Carregando…"
MSG_PICK_FILE = "Escolha um arquivo para ver o diff."


def meta_text(commit: Commit, *, local: bool = False) -> str:
    parents = ", ".join(p[:7] for p in commit.parents) or "nenhum (commit inicial)"
    author = f"{commit.author} <{commit.author_email}>" if commit.author_email else commit.author
    lines = [
        f"Hash:   {commit.full_hash}",
        f"Autor:  {author}",
        f"Data:   {commit.absolute_date} ({commit.relative_date})",
        f"Pais:   {parents}",
    ]
    if local:
        lines.append("Estado: local, ainda não enviado (push)")
    return "\n".join(lines)


def file_row_text(stat: FileStat) -> str:
    plus, minus = count_texts(stat)
    name = f"{stat.orig_path} → {stat.path}" if stat.orig_path else stat.path
    return f"[{stat.status}] {name}   {plus} {minus}"


class CommitDetailPanel(QWidget):
    """Shows one commit. The controller fills in files and diff when they are read."""

    file_chosen = Signal(int)  # 0 = all files, n = n-th file
    closed = Signal()
    copied = Signal(str)
    amend_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._commit: Commit | None = None
        self.title = QLabel("", self)
        self.title.setWordWrap(True)
        self.title.setTextFormat(Qt.TextFormat.PlainText)
        font = self.title.font()
        font.setBold(True)
        self.title.setFont(font)
        self.title.setAccessibleName("Assunto do commit")
        self.refs = QLabel("", self)
        self.refs.setWordWrap(True)
        self.refs.setTextFormat(Qt.TextFormat.PlainText)
        self.meta = QLabel("", self)
        self.meta.setTextFormat(Qt.TextFormat.PlainText)
        self.meta.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.meta.setProperty("role", "secondary")
        self.message = QPlainTextEdit(self)
        self.message.setReadOnly(True)
        self.message.setMaximumHeight(90)
        self.message.setAccessibleName("Mensagem completa do commit")
        self.copy_hash_button = QPushButton("Copiar hash", self)
        self.copy_short_button = QPushButton("Hash curto", self)
        self.amend_button = QPushButton("Corrigir commit…", self)
        self.amend_button.setToolTip("Muda a mensagem ou inclui os arquivos em stage neste commit")
        self.amend_button.setVisible(False)
        self.close_button = QPushButton("✕ Fechar", self)
        buttons = QHBoxLayout()
        buttons.addWidget(self.copy_hash_button)
        buttons.addWidget(self.copy_short_button)
        buttons.addWidget(self.amend_button)
        buttons.addStretch(1)
        buttons.addWidget(self.close_button)

        self.files = QListWidget(self)
        self.files.setAccessibleName("Arquivos do commit")
        self.diff = DiffView(MSG_PICK_FILE, self)
        splitter = QSplitter(Qt.Orientation.Vertical, self)
        splitter.addWidget(self.files)
        splitter.addWidget(self.diff)
        splitter.setSizes([120, 360])

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.title)
        layout.addWidget(self.refs)
        layout.addWidget(self.meta)
        layout.addWidget(self.message)
        layout.addLayout(buttons)
        layout.addWidget(splitter, 1)

        self.copy_hash_button.clicked.connect(lambda _c=False: self._copy(short=False))
        self.copy_short_button.clicked.connect(lambda _c=False: self._copy(short=True))
        self.close_button.clicked.connect(lambda _c=False: self.closed.emit())
        self.amend_button.clicked.connect(lambda _c=False: self.amend_requested.emit())
        self.files.currentRowChanged.connect(self._on_row)

    @property
    def commit(self) -> Commit | None:
        return self._commit

    def show_commit(
        self, commit: Commit, refs: tuple[str, ...], *, local: bool = False, can_amend: bool = False
    ) -> None:
        self._commit = commit
        self.title.setText(commit.subject)
        self.refs.setText("Branches e tags: " + ", ".join(refs) if refs else "")
        self.refs.setVisible(bool(refs))
        self.meta.setText(meta_text(commit, local=local))
        self.amend_button.setVisible(can_amend)
        body = commit.message.strip()
        rest = body[len(commit.subject) :].strip() if body.startswith(commit.subject) else body
        self.message.setPlainText(rest)
        self.message.setVisible(bool(rest))
        self.files.clear()
        self.files.addItem(MSG_LOADING)
        self.diff.show_placeholder()

    def set_files(self, files: list[FileStat]) -> None:
        self.files.blockSignals(True)
        self.files.clear()
        if not files:
            self.files.addItem(MSG_NO_FILES)
            self.files.blockSignals(False)
            self.diff.show_info(MSG_NO_FILES)
            return
        self.files.addItem(f"{ALL_FILES} ({len(files)})")
        for stat in files:
            item = QListWidgetItem(file_row_text(stat))
            self.files.addItem(item)
        self.files.setCurrentRow(1)
        self.files.blockSignals(False)
        self.file_chosen.emit(1)

    def _on_row(self, row: int) -> None:
        if row >= 0 and self.files.count() > 1:
            self.file_chosen.emit(row)

    def _copy(self, *, short: bool) -> None:
        if self._commit is None:
            return
        text = self._commit.short_hash if short else self._commit.full_hash
        clipboard = QGuiApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(text)
        self.copied.emit(f"Hash {'curto ' if short else ''}copiado: {text}")
