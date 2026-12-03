"""Search bar inside the displayed diff (literal, case-insensitive)."""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor, QTextCharFormat, QTextCursor, QTextDocument
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QTextEdit,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from gitprism.gui import shortcuts
from gitprism.gui.appearance import current_theme
from gitprism.gui.diffview import DiffView
from gitprism.gui.search_edit import SearchLineEdit

DEBOUNCE_MS = 150
MAX_QUERY_CHARS = 200
MAX_HIGHLIGHTS = 5000
MSG_WRAPPED_START = "Voltou ao início"
MSG_WRAPPED_END = "Voltou ao fim"


def count_text(current: int, total: int, *, capped: bool) -> str:
    """Count label: `3 de 12`, `5000+ resultados` or `0 resultados`."""
    if total == 0:
        return "0 resultados"
    if capped:
        return f"{MAX_HIGHLIGHTS}+ resultados"
    return f"{current} de {total}"


class DiffSearchBar(QWidget):
    """Bottom bar bound to a `DiffView`; hidden until `open_bar()`."""

    message = Signal(str)

    def __init__(self, diff_view: DiffView, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._view = diff_view
        self._matches: list[tuple[int, int]] = []
        self._capped = False
        self._index = -1

        self.edit = SearchLineEdit(self)
        self.edit.setPlaceholderText("Buscar no diff…")
        self.edit.setAccessibleName("Buscar no diff")
        self.edit.setMinimumWidth(120)
        self.count_label = QLabel("", self)
        self.count_label.setTextFormat(Qt.TextFormat.PlainText)
        self.count_label.setMinimumWidth(110)
        self.count_label.setAccessibleName("Resultados da busca no diff")
        self.prev_button = QToolButton(self)
        self.prev_button.setText("▲")
        self.prev_button.setToolTip(shortcuts.tooltip("find_previous"))
        self.prev_button.setAccessibleName("Resultado anterior")
        self.next_button = QToolButton(self)
        self.next_button.setText("▼")
        self.next_button.setToolTip(shortcuts.tooltip("find_next"))
        self.next_button.setAccessibleName("Próximo resultado")
        self.close_button = QToolButton(self)
        self.close_button.setText("✕")
        self.close_button.setToolTip(shortcuts.tooltip("close_search"))
        self.close_button.setAccessibleName("Fechar busca no diff")

        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 2, 4, 2)
        layout.addWidget(QLabel("Buscar no diff:", self))
        layout.addWidget(self.edit, 1)
        layout.addWidget(self.count_label)
        layout.addWidget(self.prev_button)
        layout.addWidget(self.next_button)
        layout.addWidget(self.close_button)
        self.setVisible(False)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(DEBOUNCE_MS)
        self._timer.timeout.connect(self.search)
        self.edit.textChanged.connect(lambda _t: self._timer.start())
        self.edit.next_requested.connect(self.next_match)
        self.edit.previous_requested.connect(self.previous_match)
        self.edit.escape_pressed.connect(self.close_bar)
        self.next_button.clicked.connect(lambda _c=False: self.next_match())
        self.prev_button.clicked.connect(lambda _c=False: self.previous_match())
        self.close_button.clicked.connect(lambda _c=False: self.close_bar())
        diff_view.content_changed.connect(self._on_content_changed)

    @property
    def match_count(self) -> int:
        return len(self._matches)

    @property
    def current_index(self) -> int:
        return self._index

    def query(self) -> str:
        return self.edit.text()

    def open_bar(self) -> None:
        """Show the bar, prefill it with the diff selection (one line) and focus the field."""
        selected = self._view.textCursor().selectedText()
        if selected and "\u2029" not in selected and "\n" not in selected:
            self.edit.setText(selected[:MAX_QUERY_CHARS])
        self.setVisible(True)
        self.edit.setFocus()
        self.edit.selectAll()
        self.search()

    def close_bar(self) -> None:
        self._timer.stop()
        self.setVisible(False)
        self._clear_highlights()
        self._matches = []
        self._index = -1
        self._view.setFocus()

    def _on_content_changed(self) -> None:
        if self.isVisible():
            self.search()

    def search(self) -> None:
        """Recompute the matches of the current text and go to the first one."""
        self._timer.stop()
        query = self.edit.text()[:MAX_QUERY_CHARS]
        self._matches = []
        self._capped = False
        self._index = -1
        if query:
            document = self._view.document()
            cursor = document.find(query, 0)
            while not cursor.isNull():
                if len(self._matches) >= MAX_HIGHLIGHTS:
                    self._capped = True
                    break
                self._matches.append((cursor.selectionStart(), cursor.selectionEnd()))
                cursor = document.find(query, cursor)
            if self._matches:
                self._index = 0
        self._update_label(bool(query))
        self._apply_highlights()
        self._goto_current()

    def next_match(self) -> None:
        self._step(1)

    def previous_match(self) -> None:
        self._step(-1)

    def _step(self, delta: int) -> None:
        if self._timer.isActive():
            self.search()
        if not self._matches:
            return
        new = self._index + delta
        if new >= len(self._matches):
            new = 0
            self.message.emit(MSG_WRAPPED_START)
        elif new < 0:
            new = len(self._matches) - 1
            self.message.emit(MSG_WRAPPED_END)
        self._index = new
        self._update_label(True)
        self._apply_highlights()
        self._goto_current()

    def _goto_current(self) -> None:
        if not 0 <= self._index < len(self._matches):
            return
        start, end = self._matches[self._index]
        cursor = QTextCursor(self._view.document())
        cursor.setPosition(start)
        cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
        self._view.setTextCursor(cursor)
        self._view.ensureCursorVisible()

    def _update_label(self, has_query: bool) -> None:
        if not has_query:
            self.count_label.setText("")
            self.edit.setStyleSheet("")
            return
        total = len(self._matches)
        self.count_label.setText(count_text(self._index + 1, total, capped=self._capped))
        no_match = f"border: 2px solid {current_theme().error};"
        self.edit.setStyleSheet(no_match if total == 0 else "")

    def _format(self, colors: tuple[str, str], *, underline: bool = False) -> QTextCharFormat:
        fmt = QTextCharFormat()
        fmt.setBackground(QColor(colors[0]))
        fmt.setForeground(QColor(colors[1]))
        if underline:
            fmt.setFontUnderline(True)
        return fmt

    def _apply_highlights(self) -> None:
        colors = current_theme().diff
        all_fmt = self._format((colors.search_bg, colors.search_fg))
        current_fmt = self._format(
            (colors.search_current_bg, colors.search_current_fg), underline=True
        )
        selections: list[QTextEdit.ExtraSelection] = []
        document: QTextDocument = self._view.document()
        for position, (start, end) in enumerate(self._matches):
            selection = QTextEdit.ExtraSelection()
            cursor = QTextCursor(document)
            cursor.setPosition(start)
            cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
            selection.cursor = cursor
            selection.format = current_fmt if position == self._index else all_fmt
            selections.append(selection)
        self._view.setExtraSelections(selections)

    def _clear_highlights(self) -> None:
        self._view.setExtraSelections([])
        self.count_label.setText("")
        self.edit.setStyleSheet("")


class DiffPane(QWidget):
    """A `DiffView` with its search bar below."""

    def __init__(self, placeholder: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.view = DiffView(placeholder, self)
        self.search = DiffSearchBar(self.view, self)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.view, 1)
        layout.addWidget(self.search)
        self._layout = layout

    def set_header(self, widget: QWidget) -> None:
        """Button strip above the diff."""
        self._layout.insertWidget(0, widget)
