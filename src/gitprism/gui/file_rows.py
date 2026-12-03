"""Painting of the Changes list: status badge, name with folder, line counts, checkbox.

Rows are drawn by a delegate; the item text stays the plain `M  path` line so
accessibility tools, the filter and tests still see the same strings. All
geometry lives in `row_regions`, which the tree also uses for mouse hits.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import PurePosixPath

from PySide6.QtCore import QModelIndex, QPersistentModelIndex, QPoint, QRect, QSize, Qt
from PySide6.QtGui import QColor, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QStyle, QStyledItemDelegate, QStyleOptionViewItem, QWidget

from gitprism.git.changes import LineStat
from gitprism.git.models import FileChange, Group
from gitprism.gui.appearance import current_theme

ROLE_CHANGE = Qt.ItemDataRole.UserRole
ROLE_STAT = Qt.ItemDataRole.UserRole + 1

ROW_HEIGHT = 30
HEADER_HEIGHT = 28
PAD = 8
CHECK = 15
BADGE = 18
BUTTON = 22

GROUP_ACTION_TEXT = {
    Group.UNSTAGED: "Stage tudo",
    Group.UNTRACKED: "Stage tudo",
    Group.STAGED: "Unstage tudo",
}
ACTION_GLYPHS = {"open": "↗", "copy": "⧉", "discard": "⌫", "ignore": "⊘"}
ACTION_TIPS = {
    "open": "Abrir o arquivo no aplicativo padrão",
    "copy": "Copiar o caminho do arquivo",
    "discard": "Descartar as alterações do arquivo…",
    "ignore": "Ignorar este arquivo (.gitignore)…",
}


@dataclass(frozen=True)
class RowRegions:
    """Clickable areas of one row, in viewport coordinates."""

    checkbox: QRect | None = None
    actions: dict[str, QRect] = field(default_factory=dict)
    group_button: QRect | None = None

    def hit(self, point: QPoint) -> str | None:
        """`checkbox`, `group`, or the name of an inline action under `point`."""
        if self.checkbox is not None and self.checkbox.contains(point):
            return "checkbox"
        if self.group_button is not None and self.group_button.contains(point):
            return "group"
        for name, rect in self.actions.items():
            if rect.contains(point):
                return name
        return None


def inline_actions(change: FileChange) -> tuple[str, ...]:
    """Buttons shown when the pointer is over a row, by kind of file."""
    if change.group is Group.CONFLICT:
        return ("open", "copy")
    if change.group is Group.UNTRACKED:
        return ("open", "copy", "ignore")
    return ("open", "copy", "discard")


def status_letter(change: FileChange) -> str:
    if change.group is Group.CONFLICT:
        return "!"
    if change.group is Group.UNTRACKED:
        return "?"
    return next((c for c in change.code if c.isalpha()), "M")


def split_path(change: FileChange) -> tuple[str, str]:
    """(file name, folder text) of a change; renames show where they came from."""
    posix = PurePosixPath(change.path)
    folder = "" if str(posix.parent) == "." else str(posix.parent)
    if change.orig_path is not None:
        folder = f"{folder}  ← {change.orig_path}" if folder else f"← {change.orig_path}"
    return posix.name or change.path, folder


def stat_text(stat: LineStat | None) -> tuple[str, str]:
    """(added, removed) texts; empty when unknown or zero."""
    if stat is None:
        return "", ""
    if stat.binary:
        return "bin", ""
    return (f"+{stat.added}" if stat.added else ""), (f"−{stat.removed}" if stat.removed else "")


def row_regions(
    rect: QRect, change: FileChange | None, group: Group | None, *, hovered: bool
) -> RowRegions:
    """Where the checkbox/buttons of a row are. `change` for files, `group` for headers."""
    if change is None:
        if group in GROUP_ACTION_TEXT:
            width = 92
            return RowRegions(
                group_button=QRect(rect.right() - width - PAD, rect.top(), width, rect.height())
            )
        return RowRegions()
    checkbox = None
    if change.group is not Group.CONFLICT:
        top = rect.top() + (rect.height() - CHECK) // 2
        checkbox = QRect(rect.left() + PAD, top, CHECK, CHECK)
    actions: dict[str, QRect] = {}
    if hovered:
        x = rect.right() - PAD
        for name in reversed(inline_actions(change)):
            x -= BUTTON
            top = rect.top() + (rect.height() - BUTTON) // 2
            actions[name] = QRect(x, top, BUTTON, BUTTON)
    # Left-to-right order, the way the buttons are drawn.
    return RowRegions(checkbox, dict(reversed(list(actions.items()))))


def _blend(foreground: QColor, background: QColor, ratio: float) -> QColor:
    inv = 1 - ratio
    return QColor(
        round(foreground.red() * ratio + background.red() * inv),
        round(foreground.green() * ratio + background.green() * inv),
        round(foreground.blue() * ratio + background.blue() * inv),
    )


class FileRowDelegate(QStyledItemDelegate):
    """Draws group headers and file rows of the Changes list."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.hovered: QModelIndex | None = None

    def sizeHint(
        self, option: QStyleOptionViewItem, index: QModelIndex | QPersistentModelIndex
    ) -> QSize:  # noqa: N802
        is_file = isinstance(index.data(ROLE_CHANGE), FileChange)
        return QSize(option.rect.width(), ROW_HEIGHT if is_file else HEADER_HEIGHT)

    def is_hovered(self, index: QModelIndex | QPersistentModelIndex) -> bool:
        return self.hovered is not None and self.hovered == index

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        data = index.data(ROLE_CHANGE)
        style_option = QStyleOptionViewItem(option)
        self.initStyleOption(style_option, index)
        text = style_option.text
        style_option.text = ""
        widget = option.widget
        style = widget.style() if widget is not None else None
        if style is not None:
            style.drawPrimitive(
                QStyle.PrimitiveElement.PE_PanelItemViewItem, style_option, painter, widget
            )
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        theme = current_theme()
        base = QColor(theme.selection_fg if selected else theme.text)
        muted = QColor(theme.selection_fg if selected else theme.text_secondary)
        if isinstance(data, FileChange):
            self._paint_file(painter, option, index, data, base, muted, selected)
        else:
            self._paint_header(painter, option, index, data, text, base)
        painter.restore()

    def _paint_header(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
        group: object,
        text: str,
        base: QColor,
    ) -> None:
        rect = option.rect
        font = painter.font()
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(base)
        group_value = group if isinstance(group, Group) else None
        regions = row_regions(rect, None, group_value, hovered=False)
        right = regions.group_button.left() if regions.group_button else rect.right() - PAD
        label = QRect(rect.left() + 4, rect.top(), max(right - rect.left() - 8, 0), rect.height())
        elided = QFontMetrics(font).elidedText(
            text.upper(), Qt.TextElideMode.ElideRight, label.width()
        )
        painter.drawText(label, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided)
        if regions.group_button is not None and group_value is not None:
            link = QColor(
                current_theme().selection_fg
                if option.state & QStyle.StateFlag.State_Selected
                else current_theme().primary_bg
            )
            font.setBold(False)
            font.setUnderline(self.is_hovered(index))
            painter.setFont(font)
            painter.setPen(link)
            align = Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight
            painter.drawText(regions.group_button, align, GROUP_ACTION_TEXT[group_value])

    def _paint_file(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
        change: FileChange,
        base: QColor,
        muted: QColor,
        selected: bool,
    ) -> None:
        rect = option.rect
        theme = current_theme()
        hovered = self.is_hovered(index)
        regions = row_regions(rect, change, None, hovered=hovered or selected)
        x = rect.left() + PAD
        if regions.checkbox is not None:
            self._paint_checkbox(painter, regions.checkbox, change.group is Group.STAGED, selected)
        x = (regions.checkbox.right() if regions.checkbox else rect.left()) + 1 + PAD
        letter = status_letter(change)
        color = QColor(theme.warning if letter == "!" else theme.status.get(letter, theme.text))
        badge = QRect(x, rect.top() + (rect.height() - BADGE) // 2, BADGE, BADGE)
        self._paint_badge(painter, badge, letter, color, selected)
        x = badge.right() + 1 + PAD

        stat = index.data(ROLE_STAT)
        stat_value = stat if isinstance(stat, LineStat) else None
        right = rect.right() - PAD
        if regions.actions:
            right = min(r.left() for r in regions.actions.values()) - 4
            self._paint_buttons(painter, regions, change, selected)
        else:
            right = self._paint_stats(painter, rect, stat_value, right, selected) - PAD

        name, folder = split_path(change)
        font = painter.font()
        metrics = QFontMetrics(font)
        align = Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft
        strike = change.group is Group.STAGED and "D" in change.code
        font.setStrikeOut(strike)
        painter.setFont(font)
        available = max(right - x, 0)
        shown_name = QFontMetrics(font).elidedText(name, Qt.TextElideMode.ElideMiddle, available)
        painter.setPen(base)
        painter.drawText(QRect(x, rect.top(), available, rect.height()), align, shown_name)
        used = QFontMetrics(font).horizontalAdvance(shown_name) + 8
        font.setStrikeOut(False)
        painter.setFont(font)
        if folder and available - used > 24:
            painter.setPen(muted)
            shown = metrics.elidedText(folder, Qt.TextElideMode.ElideLeft, available - used)
            painter.drawText(
                QRect(x + used, rect.top(), available - used, rect.height()), align, shown
            )

    @staticmethod
    def _paint_checkbox(painter: QPainter, box: QRect, checked: bool, selected: bool) -> None:
        theme = current_theme()
        border = QColor(theme.selection_fg if selected else theme.text_secondary)
        if checked:
            fill = QColor(theme.selection_fg if selected else theme.primary_bg)
            painter.setPen(QPen(fill, 1))
            painter.setBrush(fill)
            painter.drawRoundedRect(box.adjusted(0, 0, -1, -1), 3, 3)
            tick = QColor(theme.selection_bg if selected else theme.primary_fg)
            painter.setPen(QPen(tick, 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            a = QPoint(box.left() + 3, box.center().y())
            b = QPoint(box.left() + 6, box.bottom() - 4)
            c = QPoint(box.right() - 3, box.top() + 4)
            painter.drawPolyline([a, b, c])
        else:
            painter.setPen(QPen(border, 1))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(box.adjusted(0, 0, -1, -1), 3, 3)

    @staticmethod
    def _paint_badge(
        painter: QPainter, box: QRect, letter: str, color: QColor, selected: bool
    ) -> None:
        theme = current_theme()
        background = QColor(theme.selection_bg if selected else theme.panel)
        fill = _blend(color, background, 0.22)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(fill)
        painter.drawRoundedRect(box, 4, 4)
        font = painter.font()
        font.setBold(True)
        font.setPointSizeF(max(font.pointSizeF() - 1, 7))
        painter.setFont(font)
        painter.setPen(QColor(theme.selection_fg) if selected else color)
        painter.drawText(box, Qt.AlignmentFlag.AlignCenter, letter)
        font.setBold(False)
        painter.setFont(font)

    @staticmethod
    def _paint_stats(
        painter: QPainter, rect: QRect, stat: LineStat | None, right: int, selected: bool
    ) -> int:
        """Draw `+N −N` at the right edge; returns the x where the text starts."""
        added, removed = stat_text(stat)
        theme = current_theme()
        metrics = QFontMetrics(painter.font())
        x = right
        for text, key in ((removed, "D"), (added, "A")):
            if not text:
                continue
            width = metrics.horizontalAdvance(text)
            x -= width
            color = QColor(theme.selection_fg if selected else theme.status.get(key, theme.text))
            painter.setPen(color)
            painter.drawText(
                QRect(x, rect.top(), width + 2, rect.height()),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                text,
            )
            x -= 6
        return x

    @staticmethod
    def _paint_buttons(
        painter: QPainter, regions: RowRegions, change: FileChange, selected: bool
    ) -> None:
        theme = current_theme()
        for name, box in regions.actions.items():
            danger = name == "discard"
            color = QColor(
                theme.selection_fg
                if selected
                else (theme.error if danger else theme.text_secondary)
            )
            painter.setPen(QPen(color, 1))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(box.adjusted(1, 1, -2, -2), 4, 4)
            painter.drawText(box, Qt.AlignmentFlag.AlignCenter, ACTION_GLYPHS[name])
