"""Conflict resolver dialog: pick the current or incoming side of each conflicting block."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from gitprism.git.conflicts import Choice, ConflictFile, Hunk, choose
from gitprism.gui.appearance import monospace_font

MSG_PICK_FILE = "Selecione um arquivo em conflito à esquerda."
MSG_NO_CONFLICTS = "Nenhum arquivo em conflito."
MSG_PENDING = "{n} bloco(s) ainda sem escolha."
MSG_READY = "Todos os blocos resolvidos. Salve para marcar o arquivo como resolvido."
MAX_VIEW_LINES = 12
_PATH_ROLE = Qt.ItemDataRole.UserRole


def side_title(prefix: str, label: str) -> str:
    return f"{prefix} ({label})" if label else prefix


class HunkWidget(QFrame):
    """One conflicting block: both sides on top, editable result below."""

    changed = Signal()

    def __init__(self, number: int, total: int, hunk: Hunk, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.hunk = hunk
        self.decided = False
        self._crlf = any(line.endswith("\r\n") for line in (*hunk.ours, *hunk.theirs))
        self._programmatic = False
        self.setFrameShape(QFrame.Shape.StyledPanel)
        title = QLabel(f"Conflito {number} de {total}", self)
        title.setStyleSheet("font-weight: 600;")
        self.ours_view = self._viewer("".join(hunk.ours), "Versão atual")
        self.theirs_view = self._viewer("".join(hunk.theirs), "Versão recebida")
        self.result_view = QPlainTextEdit(self)
        self.result_view.setFont(monospace_font())
        self.result_view.setAccessibleName(f"Resultado do conflito {number}")
        self.result_view.setPlaceholderText("Escolha um lado ou escreva o resultado aqui")
        self.result_view.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self._fit(self.result_view, max(len(hunk.ours), len(hunk.theirs), 1) + 1)

        self.ours_button = QPushButton("Usar atual", self)
        self.theirs_button = QPushButton("Usar recebida", self)
        self.both_button = QPushButton("Ambas (atual, depois recebida)", self)
        self.both_reversed_button = QPushButton("Ambas (recebida, depois atual)", self)
        for button, choice in (
            (self.ours_button, Choice.OURS),
            (self.theirs_button, Choice.THEIRS),
            (self.both_button, Choice.BOTH),
            (self.both_reversed_button, Choice.BOTH_REVERSED),
        ):
            button.clicked.connect(lambda _c=False, c=choice: self.apply(c))

        sides = QHBoxLayout()
        for caption, view in (
            (side_title("Atual", hunk.ours_label), self.ours_view),
            (side_title("Recebida", hunk.theirs_label), self.theirs_view),
        ):
            column = QVBoxLayout()
            label = QLabel(caption, self)
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setProperty("role", "secondary")
            column.addWidget(label)
            column.addWidget(view)
            sides.addLayout(column, 1)
        buttons = QHBoxLayout()
        for button in (
            self.ours_button,
            self.theirs_button,
            self.both_button,
            self.both_reversed_button,
        ):
            buttons.addWidget(button)
        buttons.addStretch(1)
        layout = QVBoxLayout(self)
        layout.addWidget(title)
        layout.addLayout(sides)
        layout.addLayout(buttons)
        layout.addWidget(QLabel("Resultado:", self))
        layout.addWidget(self.result_view)
        self.result_view.textChanged.connect(self._on_text)

    def _viewer(self, text: str, name: str) -> QPlainTextEdit:
        view = QPlainTextEdit(self)
        view.setReadOnly(True)
        view.setFont(monospace_font())
        view.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        view.setAccessibleName(name)
        view.setPlainText(text)
        self._fit(view, text.count("\n") + 1)
        return view

    @staticmethod
    def _fit(view: QPlainTextEdit, lines: int) -> None:
        height = QFontMetrics(view.font()).lineSpacing() * min(max(lines, 2), MAX_VIEW_LINES)
        view.setFixedHeight(height + 14)

    def apply(self, choice: Choice) -> None:
        self._set_result(choose(self.hunk, choice))
        self._mark()

    def _set_result(self, text: str) -> None:
        self._programmatic = True
        try:
            self.result_view.setPlainText(text)
        finally:
            self._programmatic = False

    def _on_text(self) -> None:
        if not self._programmatic:
            self._mark()

    def _mark(self) -> None:
        self.decided = True
        self.changed.emit()

    def result_text(self) -> str:
        """Edited text with the file's line endings (Qt normalizes them to `\\n`)."""
        text = self.result_view.toPlainText()
        return text.replace("\n", "\r\n") if self._crlf else text


class ConflictDialog(QDialog):
    """Window with the list of conflicted files and the block editor of the selected one."""

    file_selected = Signal(str)
    save_requested = Signal(list)  # one resolved text per block
    ours_requested = Signal()
    theirs_requested = Signal()
    delete_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Resolver conflitos")
        self.resize(1040, 680)
        self.file_list = QListWidget(self)
        self.file_list.setAccessibleName("Arquivos em conflito")
        self.title = QLabel(MSG_PICK_FILE, self)
        self.title.setTextFormat(Qt.TextFormat.PlainText)
        self.title.setWordWrap(True)
        self.status = QLabel("", self)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        self.status.setProperty("role", "secondary")

        self._hunks_box = QWidget(self)
        self._hunks_layout = QVBoxLayout(self._hunks_box)
        self._hunks_layout.setContentsMargins(0, 0, 0, 0)
        self._hunks_layout.addStretch(1)
        self.hunks_area = QScrollArea(self)
        self.hunks_area.setWidgetResizable(True)
        self.hunks_area.setWidget(self._hunks_box)

        self.all_ours_button = QPushButton("Arquivo todo: atual", self)
        self.all_ours_button.setToolTip("git checkout --ours: fica a versão da branch atual")
        self.all_theirs_button = QPushButton("Arquivo todo: recebida", self)
        self.all_theirs_button.setToolTip("git checkout --theirs: fica a versão que chegou")
        self.delete_button = QPushButton("Excluir arquivo", self)
        self.delete_button.setProperty("variant", "danger")
        self.save_button = QPushButton("✔ Salvar e marcar resolvido", self)
        self.save_button.setProperty("variant", "primary")
        self.close_button = QPushButton("Fechar", self)
        bottom = QHBoxLayout()
        for button in (self.all_ours_button, self.all_theirs_button, self.delete_button):
            bottom.addWidget(button)
        bottom.addStretch(1)
        bottom.addWidget(self.save_button)
        bottom.addWidget(self.close_button)

        right = QWidget(self)
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.addWidget(self.title)
        right_layout.addWidget(self.hunks_area, 1)
        right_layout.addWidget(self.status)
        right_layout.addLayout(bottom)
        splitter = QSplitter(Qt.Orientation.Horizontal, self)
        splitter.addWidget(self.file_list)
        splitter.addWidget(right)
        splitter.setSizes([240, 800])
        layout = QVBoxLayout(self)
        layout.addWidget(splitter)

        self._widgets: list[HunkWidget] = []
        self._busy = False
        self.file_list.currentItemChanged.connect(lambda _c, _p: self._on_current())
        self.save_button.clicked.connect(lambda _c=False: self._save())
        self.all_ours_button.clicked.connect(lambda _c=False: self.ours_requested.emit())
        self.all_theirs_button.clicked.connect(lambda _c=False: self.theirs_requested.emit())
        self.delete_button.clicked.connect(lambda _c=False: self.delete_requested.emit())
        self.close_button.clicked.connect(lambda _c=False: self.close())
        self._update()

    def selected_path(self) -> str | None:
        item = self.file_list.currentItem()
        value = item.data(_PATH_ROLE) if item is not None else None
        return value if isinstance(value, str) else None

    def set_paths(self, paths: list[str]) -> None:
        keep = self.selected_path()
        self.file_list.blockSignals(True)
        self.file_list.clear()
        for path in paths:
            self.file_list.addItem(path)
            item = self.file_list.item(self.file_list.count() - 1)
            if item is not None:
                item.setData(_PATH_ROLE, path)
        self.file_list.blockSignals(False)
        if not paths:
            self._clear_hunks()
            self.title.setText(MSG_NO_CONFLICTS)
            self._update()
            return
        row = paths.index(keep) if keep in paths else 0
        self.file_list.setCurrentRow(row)
        self._on_current()

    def _on_current(self) -> None:
        path = self.selected_path()
        self._clear_hunks()
        self._update()
        if path is not None:
            self.title.setText(path)
            self.file_selected.emit(path)

    def _clear_hunks(self) -> None:
        for widget in self._widgets:
            self._hunks_layout.removeWidget(widget)
            widget.deleteLater()
        self._widgets = []

    def show_conflict(self, conflict: ConflictFile) -> None:
        self._clear_hunks()
        hunks = conflict.hunks
        for number, hunk in enumerate(hunks, start=1):
            widget = HunkWidget(number, len(hunks), hunk, self._hunks_box)
            widget.changed.connect(self._update)
            self._hunks_layout.insertWidget(self._hunks_layout.count() - 1, widget)
            self._widgets.append(widget)
        self.title.setText(f"{conflict.path}: {len(hunks)} conflito(s)")
        self._update()

    def show_message(self, text: str) -> None:
        """The selected file cannot be shown as blocks (deleted on one side, binary...)."""
        self._clear_hunks()
        self.title.setText(text)
        self._update()

    def hunk_widgets(self) -> list[HunkWidget]:
        return list(self._widgets)

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        self._update()

    def _pending(self) -> int:
        return sum(1 for w in self._widgets if not w.decided)

    def _update(self) -> None:
        has_file = self.selected_path() is not None
        ready = bool(self._widgets) and self._pending() == 0
        self.save_button.setEnabled(ready and not self._busy)
        for button in (self.all_ours_button, self.all_theirs_button, self.delete_button):
            button.setEnabled(has_file and not self._busy)
        if self._widgets:
            pending = self._pending()
            self.status.setText(MSG_PENDING.format(n=pending) if pending else MSG_READY)
        else:
            self.status.setText("")

    def _save(self) -> None:
        if self.save_button.isEnabled():
            self.save_requested.emit([w.result_text() for w in self._widgets])
