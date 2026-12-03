"""Item delegate that paints the commit graph and ref labels before the subject."""

from __future__ import annotations

from PySide6.QtCore import QModelIndex, QPersistentModelIndex, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QApplication,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
)

from gitprism.gui.appearance import current_theme
from gitprism.gui.graph import GraphRow, RefKind, ref_labels
from gitprism.gui.theme import Theme

GRAPH_ROLE = Qt.ItemDataRole.UserRole + 1
REFS_ROLE = Qt.ItemDataRole.UserRole + 2
LANE_WIDTH = 14
NODE_RADIUS = 4.0
CHIP_PADDING = 5
CHIP_SPACING = 4


def chip_color(kind: str, theme: Theme) -> str:
    return {
        RefKind.HEAD: theme.focus,
        RefKind.BRANCH: theme.status["A"],
        RefKind.REMOTE: theme.status["R"],
        RefKind.TAG: theme.warning,
    }[kind]


class GraphDelegate(QStyledItemDelegate):
    """Graph lanes, then branch/tag chips, then the commit subject."""

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        text = opt.text
        opt.text = ""
        widget = opt.widget
        style = widget.style() if widget is not None else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, widget)

        theme = current_theme()
        rect = opt.rect
        selected = bool(opt.state & QStyle.StateFlag.State_Selected)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        x = float(rect.left() + 4)
        row = index.data(GRAPH_ROLE)
        if isinstance(row, GraphRow):
            self._paint_graph(painter, rect.top(), rect.bottom() + 1, x, row, theme)
            x += row.width * LANE_WIDTH + 4
        refs = index.data(REFS_ROLE)
        color = opt.palette.highlightedText() if selected else opt.palette.text()
        if isinstance(refs, tuple) and refs:
            x = self._paint_chips(
                painter, rect.center().y(), x, rect.right(), refs, theme, color.color()
            )
        painter.setPen(QPen(color.color()))
        painter.setFont(opt.font)
        text_rect = QRectF(x, rect.top(), max(rect.right() - x - 4, 0), rect.height())
        elided = QFontMetrics(opt.font).elidedText(
            text, Qt.TextElideMode.ElideRight, int(text_rect.width())
        )
        painter.drawText(text_rect, int(Qt.AlignmentFlag.AlignVCenter), elided)
        painter.restore()

    @staticmethod
    def _paint_graph(
        painter: QPainter, top: int, bottom: int, left: float, row: GraphRow, theme: Theme
    ) -> None:
        mid = (top + bottom) / 2

        def lane_x(column: int) -> float:
            return left + column * LANE_WIDTH + LANE_WIDTH / 2

        for edges, y0, y1 in ((row.top, top, mid), (row.bottom, mid, bottom)):
            for start, end, color in edges:
                pen = QPen(QColor(theme.lane_color(color)), 2)
                painter.setPen(pen)
                path = QPainterPath(QPointF(lane_x(start), y0))
                if start == end:
                    path.lineTo(QPointF(lane_x(end), y1))
                else:
                    middle = (y0 + y1) / 2
                    path.cubicTo(
                        QPointF(lane_x(start), middle),
                        QPointF(lane_x(end), middle),
                        QPointF(lane_x(end), y1),
                    )
                painter.drawPath(path)
        node = QColor(theme.lane_color(row.color))
        painter.setPen(QPen(node, 2))
        painter.setBrush(QColor(theme.panel) if row.is_merge else node)
        painter.drawEllipse(QPointF(lane_x(row.column), mid), NODE_RADIUS, NODE_RADIUS)
        painter.setBrush(Qt.BrushStyle.NoBrush)

    @staticmethod
    def _paint_chips(
        painter: QPainter,
        center: int,
        x: float,
        right: int,
        refs: tuple[str, ...],
        theme: Theme,
        text_color: QColor,
    ) -> float:
        font = QFont(painter.font())
        font.setPointSizeF(max(font.pointSizeF() - 1, 7))
        metrics = QFontMetrics(font)
        height = metrics.height() + 2
        for label, kind in ref_labels(refs):
            bold = QFont(font)
            bold.setBold(kind == RefKind.HEAD)
            painter.setFont(bold)
            width = QFontMetrics(bold).horizontalAdvance(label) + 2 * CHIP_PADDING
            if x + width > right - 40:
                break
            chip = QRectF(x, center - height / 2, width, height)
            color = QColor(chip_color(kind, theme))
            fill = QColor(color)
            fill.setAlpha(40)
            painter.setPen(QPen(color, 1))
            painter.setBrush(fill)
            painter.drawRoundedRect(chip, 4, 4)
            painter.setPen(QPen(text_color))
            painter.drawText(chip, int(Qt.AlignmentFlag.AlignCenter), label)
            x += width + CHIP_SPACING
        painter.setBrush(Qt.BrushStyle.NoBrush)
        return x + 2
