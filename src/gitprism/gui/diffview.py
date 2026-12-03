"""VS Code-style diff panel: gutter with numbers, per-line background and colors.

Content is always inserted as plain text; the gutter (old | new numbers) is
painted separately and is not part of the copied text.
"""

from __future__ import annotations

from PySide6.QtCore import QRect, QSize, Qt, Signal, Slot
from PySide6.QtGui import (
    QColor,
    QFont,
    QPainter,
    QPaintEvent,
    QResizeEvent,
    QTextBlockFormat,
    QTextCharFormat,
    QTextCursor,
)
from PySide6.QtWidgets import QPlainTextEdit, QWidget

from gitprism.git.models import DiffResult
from gitprism.gui.appearance import appearance, current_theme, monospace_font
from gitprism.gui.diff_format import LineKind, Segment, build_segments
from gitprism.gui.diff_render import RenderedLine, render_file, render_lines
from gitprism.gui.theme import Theme, contrast

GUTTER_PADDING = 6
MIN_WORD_CONTRAST = 4.5


def line_runs(line: RenderedLine) -> list[tuple[int, int, str | None, bool]]:
    """Split the line into runs (start, end, syntax role, changed word)."""
    points = {0, len(line.text)}
    for span in line.syntax:
        points.update((span.start, span.end))
    for start, end in line.words:
        points.update((start, end))
    edges = sorted(p for p in points if 0 <= p <= len(line.text))
    runs: list[tuple[int, int, str | None, bool]] = []
    for start, end in zip(edges, edges[1:], strict=False):
        role = next((s.role for s in line.syntax if s.start <= start < s.end), None)
        word = any(a <= start < b for a, b in line.words)
        runs.append((start, end, role, word))
    return runs


class _Gutter(QWidget):
    def __init__(self, view: DiffView) -> None:
        super().__init__(view)
        self._view = view

    def sizeHint(self) -> QSize:
        return QSize(self._view.gutter_width(), 0)

    def paintEvent(self, event: QPaintEvent) -> None:
        self._view.paint_gutter(event)


class DiffView(QPlainTextEdit):
    """Read-only area with the colored diff."""

    content_changed = Signal()

    def __init__(self, placeholder: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setReadOnly(True)
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.setFont(monospace_font())
        self.setAccessibleName("Diff")
        self.setTabStopDistance(4 * self.fontMetrics().horizontalAdvance(" "))
        self._placeholder = placeholder
        self._header_blocks: list[int] = []
        self._lines: list[RenderedLine] = []
        self._digits = 0
        self._single_column = False
        self._active: tuple[int, int] | None = None
        self._gutter = _Gutter(self)
        self.blockCountChanged.connect(lambda _n: self._update_margins())
        self.updateRequest.connect(self._on_update_request)
        appearance().changed.connect(self._restyle)
        self.show_info(placeholder)

    def set_active_range(self, lines: tuple[int, int] | None) -> None:
        """Mark display lines `first..last` with a bar in the gutter (the hunk being edited)."""
        if lines != self._active:
            self._active = lines
            self._gutter.update()

    def gutter_width(self) -> int:
        if not self._digits:
            return 0
        char = self.fontMetrics().horizontalAdvance("9")
        columns = 1 if self._single_column else 2
        return columns * (self._digits * char + 2 * GUTTER_PADDING) + 1

    def _update_margins(self) -> None:
        self.setViewportMargins(self.gutter_width(), 0, 0, 0)

    def _on_update_request(self, rect: QRect, dy: int) -> None:
        if dy:
            self._gutter.scroll(0, dy)
        else:
            self._gutter.update(0, rect.y(), self._gutter.width(), rect.height())

    def _place_gutter(self) -> None:
        area = self.contentsRect()
        self._gutter.setGeometry(QRect(area.left(), area.top(), self.gutter_width(), area.height()))

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._place_gutter()

    def paint_gutter(self, event: QPaintEvent) -> None:
        theme = current_theme()
        colors = theme.diff
        painter = QPainter(self._gutter)
        painter.fillRect(event.rect(), QColor(colors.gutter_bg))
        width = self.gutter_width()
        column = 0 if self._single_column else (width - 1) // 2
        painter.setFont(self.font())
        block = self.firstVisibleBlock()
        top = round(self.blockBoundingGeometry(block).translated(self.contentOffset()).top())
        while block.isValid() and top <= event.rect().bottom():
            height = round(self.blockBoundingRect(block).height())
            index = block.blockNumber()
            if block.isVisible() and index < len(self._lines):
                line = self._lines[index]
                background = {
                    LineKind.ADDED: colors.gutter_added_bg,
                    LineKind.REMOVED: colors.gutter_removed_bg,
                    LineKind.HUNK: colors.hunk_bg,
                    LineKind.FILE_HEADER: colors.file_bg,
                }.get(line.kind)
                if background is not None:
                    painter.fillRect(0, top, width, height, QColor(background))
                if self._active is not None and self._active[0] <= index <= self._active[1]:
                    painter.fillRect(0, top, 3, height, QColor(theme.primary_bg))
                painter.setPen(QColor(colors.gutter_fg))
                align = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
                if line.old_no is not None:
                    rect = QRect(0, top, column - GUTTER_PADDING, height)
                    painter.drawText(rect, align, str(line.old_no))
                if line.new_no is not None:
                    right = (width - 1 - column) - GUTTER_PADDING
                    rect = QRect(column, top, right, height)
                    painter.drawText(rect, align, str(line.new_no))
            block = block.next()
            top += height
        painter.setPen(QColor(colors.gutter_separator))
        bottom = event.rect().bottom()
        if not self._single_column:
            painter.drawLine(column, event.rect().top(), column, bottom)
        painter.drawLine(width - 1, event.rect().top(), width - 1, bottom)
        painter.end()

    @staticmethod
    def _block_format(line: RenderedLine, theme: Theme) -> QTextBlockFormat:
        colors = theme.diff
        fmt = QTextBlockFormat()
        background = {
            LineKind.ADDED: colors.added_bg,
            LineKind.REMOVED: colors.removed_bg,
            LineKind.HUNK: colors.hunk_bg,
            LineKind.FILE_HEADER: colors.file_bg,
        }.get(line.kind)
        if background is not None:
            fmt.setBackground(QColor(background))
        fmt.setLineHeight(118, QTextBlockFormat.LineHeightTypes.ProportionalHeight.value)
        if line.kind is LineKind.FILE_HEADER:
            fmt.setTopMargin(6)
        return fmt

    @staticmethod
    def _base_format(line: RenderedLine, theme: Theme) -> QTextCharFormat:
        colors = theme.diff
        fmt = QTextCharFormat()
        fmt.setForeground(QColor(theme.syntax.text))
        kind = line.kind
        if kind is LineKind.HEADER:
            fmt.setForeground(QColor(colors.header_fg))
            fmt.setFontItalic(True)
        elif kind is LineKind.HUNK:
            fmt.setForeground(QColor(colors.hunk_fg))
        elif kind is LineKind.FILE_HEADER:
            fmt.setForeground(QColor(colors.file_fg))
            fmt.setFontWeight(QFont.Weight.Bold)
        elif kind is LineKind.INFO:
            fmt.setForeground(QColor(colors.info_fg))
            fmt.setFontItalic(True)
        elif kind is LineKind.WARNING:
            fmt.setForeground(QColor(colors.warning_fg))
            fmt.setFontWeight(QFont.Weight.Bold)
        return fmt

    @staticmethod
    def _run_format(
        base: QTextCharFormat, line: RenderedLine, role: str | None, word: bool, theme: Theme
    ) -> QTextCharFormat:
        fmt = QTextCharFormat(base)
        color = getattr(theme.syntax, role) if role is not None else None
        if word:
            colors = theme.diff
            background = (
                colors.added_word_bg if line.kind is LineKind.ADDED else colors.removed_word_bg
            )
            fmt.setBackground(QColor(background))
            if color is not None and contrast(color, background) < MIN_WORD_CONTRAST:
                color = None
                fmt.setFontWeight(QFont.Weight.Bold)
        if color is not None:
            fmt.setForeground(QColor(color))
        if role == "comment":
            fmt.setFontItalic(True)
        return fmt

    def _insert_line(self, cursor: QTextCursor, line: RenderedLine, theme: Theme) -> None:
        cursor.setBlockFormat(self._block_format(line, theme))
        base = self._base_format(line, theme)
        if not line.syntax and not line.words:
            cursor.insertText(line.text, base)
            return
        for start, end, role, word in line_runs(line):
            cursor.insertText(line.text[start:end], self._run_format(base, line, role, word, theme))

    def _render(self) -> None:
        self._active = None
        theme = current_theme()
        # Diff background and default text come from the theme, not the system palette.
        self.setStyleSheet(
            f"QPlainTextEdit {{ background: {theme.diff.context_bg}; color: {theme.syntax.text}; }}"
        )
        self.clear()
        self._header_blocks = []
        numbers = [n for line in self._lines for n in (line.old_no, line.new_no) if n is not None]
        self._digits = len(str(max(numbers))) if numbers else 0
        self._update_margins()
        self._place_gutter()
        cursor = QTextCursor(self.document())
        cursor.beginEditBlock()
        for index, line in enumerate(self._lines):
            if index:
                cursor.insertBlock()
            if line.kind is LineKind.FILE_HEADER:
                self._header_blocks.append(index)
            self._insert_line(cursor, line, theme)
        cursor.endEditBlock()
        self._gutter.update()

    @Slot()
    def _restyle(self) -> None:
        vertical = self.verticalScrollBar().value()
        horizontal = self.horizontalScrollBar().value()
        self._render()
        self.verticalScrollBar().setValue(vertical)
        self.horizontalScrollBar().setValue(horizontal)
        self.content_changed.emit()

    def set_segments(self, segments: list[Segment]) -> None:
        self._single_column = False
        self._lines = render_lines(segments)
        # Empty last line: the displayed text ends with a newline, like git's output.
        self._lines.append(RenderedLine("", LineKind.CONTEXT))
        self._render()
        self.moveCursor(QTextCursor.MoveOperation.Start)
        self.verticalScrollBar().setValue(0)
        self.horizontalScrollBar().setValue(0)
        self.content_changed.emit()

    @property
    def lines(self) -> list[RenderedLine]:
        """Displayed lines (one per block), with numbers and colored spans."""
        return self._lines

    @property
    def file_header_count(self) -> int:
        """Number of per-file headers in the current content (All mode)."""
        return len(self._header_blocks)

    def scroll_to_file_header(self, index: int) -> bool:
        """Place the cursor and scroll to the header of file `index` (0-based)."""
        if not 0 <= index < len(self._header_blocks):
            return False
        block = self.document().findBlockByNumber(self._header_blocks[index])
        cursor = QTextCursor(block)
        self.setTextCursor(cursor)
        self.verticalScrollBar().setValue(block.blockNumber())  # no wrapping: 1 step = 1 line
        return True

    def show_file(self, path: str, text: str, title: str, *, note: str = "") -> None:
        """Show a whole file (one line-number column) instead of a diff."""
        self._single_column = True
        self._lines = render_file(path, text, title)
        if note:
            self._lines.append(RenderedLine(note, LineKind.WARNING))
        self._lines.append(RenderedLine("", LineKind.CONTEXT))
        self._render()
        self.moveCursor(QTextCursor.MoveOperation.Start)
        self.verticalScrollBar().setValue(0)
        self.horizontalScrollBar().setValue(0)
        self.content_changed.emit()

    @property
    def showing_file(self) -> bool:
        return self._single_column

    def show_diff(self, result: DiffResult, *, keep_position: bool = False) -> None:
        vertical = self.verticalScrollBar().value()
        horizontal = self.horizontalScrollBar().value()
        self.set_segments(build_segments(result))
        if keep_position:
            self.verticalScrollBar().setValue(vertical)
            self.horizontalScrollBar().setValue(horizontal)

    def show_info(self, text: str) -> None:
        self.set_segments([Segment(text + "\n", LineKind.INFO)])

    def show_error(self, text: str) -> None:
        self.set_segments([Segment(text + "\n", LineKind.WARNING)])

    def show_placeholder(self) -> None:
        self.show_info(self._placeholder)
