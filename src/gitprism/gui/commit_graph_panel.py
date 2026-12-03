"""Graph tab: the commit history drawn as lanes of nodes, left (old) to right (new).

Interaction: click a commit for its details, files and diff on the right; the
legend names each colored line and highlights it on click; the filter dims the
commits that do not match; Ctrl+wheel (or the buttons) zooms.
"""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QContextMenuEvent,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QIcon,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QPixmap,
    QResizeEvent,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QGraphicsEllipseItem,
    QGraphicsItem,
    QGraphicsScene,
    QGraphicsSimpleTextItem,
    QGraphicsView,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QScrollArea,
    QSplitter,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from gitprism.git.history_tools import Divergence
from gitprism.git.models import Commit, LocalCommits
from gitprism.gui.appearance import appearance, current_theme
from gitprism.gui.commit_graph_compare import CompareBar, divergence_text
from gitprism.gui.commit_graph_detail import CommitDetailPanel
from gitprism.gui.graph_layout import (
    GraphEdge,
    GraphLayout,
    GraphNode,
    LegendEntry,
    build_layout,
    build_legend,
    node_matches,
)
from gitprism.gui.search_edit import SearchLineEdit
from gitprism.gui.theme import Theme

STEP = 90.0  # horizontal distance between commits
LANE_HEIGHT = 100.0
NODE_RADIUS = 9.0
MARGIN = 40.0
GUTTER_WIDTH = 170  # branch names, outside the scrolling area
LABEL_WIDTH = 2 * STEP - 12
LEFT_MARGIN = LABEL_WIDTH / 2 + 12  # the first subject fits without being cut
CLICK_SLOP = 4
DIM_OPACITY = 0.15
ZOOM_STEP = 1.25
ZOOM_MIN = 0.3
ZOOM_MAX = 3.0
MSG_EMPTY = "Nenhum commit ainda."
MSG_LOADING = "Carregando o gráfico…"
LEGEND_HINT = "Clique em uma linha para destacá-la."
NODE_INDEX = 0  # QGraphicsItem.data key holding the node index


def node_center(node: GraphNode) -> QPointF:
    return QPointF(
        LEFT_MARGIN + node.rank * STEP, MARGIN + LANE_HEIGHT / 2 + node.lane * LANE_HEIGHT
    )


def edge_path(start: QPointF, end: QPointF, *, bend_at_end: bool) -> QPainterPath:
    """Line from `start` (parent) to `end` (child) that changes lane with one smooth bend.

    A branch leaves its parent bending right away; a merged branch runs on its own
    lane and bends just before the merge commit.
    """
    path = QPainterPath(start)
    if start.y() == end.y():
        path.lineTo(end)
        return path
    span = min(STEP, end.x() - start.x())
    if bend_at_end:
        x0 = end.x() - span
        path.lineTo(QPointF(x0, start.y()))
        path.cubicTo(QPointF(x0 + span / 2, start.y()), QPointF(x0 + span / 2, end.y()), end)
    else:
        x1 = start.x() + span
        path.cubicTo(
            QPointF(start.x() + span / 2, start.y()),
            QPointF(x1 - span / 2, end.y()),
            QPointF(x1, end.y()),
        )
        path.lineTo(end)
    return path


def color_icon(color: str) -> QIcon:
    pixmap = QPixmap(14, 14)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(color))
    painter.drawEllipse(1, 1, 12, 12)
    painter.end()
    return QIcon(pixmap)


class _Gutter(QWidget):
    """Left strip of the graph view with the branch names, aligned with their lanes."""

    def __init__(self, view: _GraphView) -> None:
        super().__init__(view)
        self._view = view
        self.setAccessibleName("Nomes das branches")

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        self._view.paint_gutter(painter)
        painter.end()


class _GraphView(QGraphicsView):
    node_clicked = Signal(int)
    node_menu = Signal(int, object)  # node index, global QPoint

    def __init__(self, scene: QGraphicsScene, parent: QWidget | None = None) -> None:
        super().__init__(scene, parent)
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setAccessibleName("Gráfico de commits")
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self._press: QPointF | None = None
        self._pills: list[tuple[float, str, QColor, float, float]] = []
        self._pill_bg = QColor("#FFFFFF")
        self._pill_fg = QColor("#000000")
        self._gutter = _Gutter(self)

    def set_pills(
        self,
        pills: list[tuple[float, str, QColor, float, float]],
        background: QColor,
        foreground: QColor,
    ) -> None:
        """Branch names in the left gutter: (scene y, name, color, scene x from, scene x to).

        A lane can hold several branches at different times; the gutter shows the
        one under the visible part of the graph (or the nearest one).
        """
        self._pills = pills
        self._pill_bg = background
        self._pill_fg = foreground
        self.setViewportMargins(GUTTER_WIDTH if pills else 0, 0, 0, 0)
        self._place_gutter()
        self._gutter.update()

    def _place_gutter(self) -> None:
        frame = self.frameWidth()
        self._gutter.setGeometry(frame, frame, GUTTER_WIDTH, self.viewport().height())
        self._gutter.setVisible(bool(self._pills))

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._place_gutter()

    def scrollContentsBy(self, dx: int, dy: int) -> None:
        super().scrollContentsBy(dx, dy)
        self._gutter.update()

    def paint_gutter(self, painter: QPainter) -> None:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self._gutter.rect(), self._pill_bg)
        font = QFont(self.font())
        font.setBold(True)
        painter.setFont(font)
        metrics = QFontMetrics(font)
        height = metrics.height() + 8
        width = GUTTER_WIDTH - 12
        visible = self.mapToScene(self.viewport().rect()).boundingRect()
        center = visible.center().x()
        best: dict[float, tuple[float, str, QColor]] = {}
        for y, name, color, x0, x1 in self._pills:
            overlap = min(x1, visible.right()) - max(x0, visible.left())
            # most visible wins; when none is visible, the nearest to the center
            score = -overlap if overlap >= 0 else min(abs(x0 - center), abs(x1 - center))
            if y not in best or score < best[y][0]:
                best[y] = (score, name, color)
        for y, (_score, name, color) in best.items():
            top = self.mapFromScene(0.0, y).y() - height / 2
            box = QRectF(6, top, width, height)
            fill = QColor(color)
            fill.setAlpha(28)
            painter.setBrush(fill)
            painter.setPen(QPen(color, 2))
            painter.drawRoundedRect(box, 6, 6)
            painter.setBrush(color)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(QPointF(18, top + height / 2), 5, 5)
            text = metrics.elidedText(name, Qt.TextElideMode.ElideMiddle, width - 30)
            painter.setPen(QPen(self._pill_fg))
            painter.drawText(
                QRectF(30, top, width - 30, height),
                int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft),
                text,
            )
        edge = QColor(self._pill_fg)
        edge.setAlpha(40)
        painter.setPen(QPen(edge, 1))
        painter.drawLine(GUTTER_WIDTH - 1, 0, GUTTER_WIDTH - 1, self._gutter.height())

    @property
    def zoom_level(self) -> float:
        return float(self.transform().m11())

    def zoom(self, factor: float) -> None:
        target = min(max(self.zoom_level * factor, ZOOM_MIN), ZOOM_MAX)
        ratio = target / self.zoom_level
        self.scale(ratio, ratio)
        self._gutter.update()

    def wheelEvent(self, event: QWheelEvent) -> None:
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.zoom(ZOOM_STEP if event.angleDelta().y() > 0 else 1 / ZOOM_STEP)
            event.accept()
            return
        super().wheelEvent(event)

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        item = self.itemAt(event.pos())
        index = item.data(NODE_INDEX) if item is not None else None
        if isinstance(index, int):
            self.node_menu.emit(index, event.globalPos())
            event.accept()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        self._press = event.position()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        press, self._press = self._press, None
        super().mouseReleaseEvent(event)
        if press is None or (event.position() - press).manhattanLength() > CLICK_SLOP:
            return  # it was a drag
        item = self.itemAt(event.position().toPoint())
        index = item.data(NODE_INDEX) if item is not None else None
        if isinstance(index, int):
            self.node_clicked.emit(index)


class CommitGraphPanel(QWidget):
    """Toolbar, legend, the graph and, after a click, the commit details on the right."""

    options_changed = Signal()
    more_requested = Signal()
    refresh_requested = Signal()
    commit_selected = Signal(str)
    status_message = Signal(str)
    amend_requested = Signal()
    compare_requested = Signal(str, str)
    compare_files_requested = Signal(str, str)
    compare_refs_needed = Signal()
    branch_requested = Signal(object)  # Commit
    tag_requested = Signal(object)  # Commit

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._layout: GraphLayout | None = None
        self._selected: int | None = None
        self._message = MSG_EMPTY
        self._legend: list[LegendEntry] = []
        self._highlight: frozenset[int] | None = None
        self._matches: list[int] = []
        self._match_pos = -1
        self._node_items: dict[int, list[QGraphicsItem]] = {}
        self._edge_items: list[QGraphicsItem] = []
        self._local = LocalCommits(False, frozenset())
        self._compare: Divergence | None = None

        self.all_branches = QCheckBox("Todas as branches", self)
        self.all_branches.setChecked(True)
        self.all_branches.setAccessibleName("Todas as branches no gráfico")
        self.only_local = QCheckBox("↑ Só locais", self)
        self.only_local.setToolTip(
            "Destaca só os commits que ainda não foram enviados (push). "
            "No gráfico eles têm um anel tracejado."
        )
        self.only_local.setEnabled(False)
        self.filter_edit = SearchLineEdit(self)
        self.filter_edit.setPlaceholderText(
            "Filtrar: mensagem, autor, hash ou branch (Enter: próximo)"
        )
        self.filter_edit.setClearButtonEnabled(True)
        self.filter_edit.setAccessibleName("Filtrar commits do gráfico")
        self.filter_edit.setMinimumWidth(260)
        self.match_label = QLabel("", self)
        self.match_label.setProperty("role", "secondary")
        self.zoom_out_button = QPushButton("−", self)
        self.zoom_in_button = QPushButton("+", self)
        self.fit_button = QPushButton("Ajustar", self)
        self.zoom_out_button.setToolTip("Diminuir (Ctrl + roda do mouse)")
        self.zoom_in_button.setToolTip("Aumentar (Ctrl + roda do mouse)")
        self.fit_button.setToolTip("Mostrar o gráfico inteiro")
        for button in (self.zoom_out_button, self.zoom_in_button):
            button.setFixedWidth(32)
        self.compare_toggle = QPushButton("⇄ Comparar branches", self)
        self.compare_toggle.setCheckable(True)
        self.compare_toggle.setToolTip(
            "Escolha duas branches: o gráfico destaca o que só existe em cada uma "
            "e onde elas se separaram"
        )
        self.compare_bar = CompareBar(self)
        self.compare_bar.setVisible(False)
        self.refresh_button = QPushButton("↻ Atualizar", self)
        self.more_button = QPushButton("Carregar mais", self)
        self.more_button.setEnabled(False)
        self.info = QLabel("", self)
        self.info.setProperty("role", "secondary")

        top = QHBoxLayout()
        top.addWidget(self.all_branches)
        top.addWidget(self.only_local)
        top.addWidget(self.filter_edit, 1)
        top.addWidget(self.match_label)
        top.addWidget(self.compare_toggle)
        top.addWidget(self.zoom_out_button)
        top.addWidget(self.zoom_in_button)
        top.addWidget(self.fit_button)
        top.addWidget(self.refresh_button)
        top.addWidget(self.more_button)

        self._legend_box = QWidget(self)
        self._legend_layout = QHBoxLayout(self._legend_box)
        self._legend_layout.setContentsMargins(4, 2, 4, 2)
        self._legend_area = QScrollArea(self)
        self._legend_area.setWidget(self._legend_box)
        self._legend_area.setWidgetResizable(True)
        self._legend_area.setFrameShape(QFrame.Shape.NoFrame)
        self._legend_area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._legend_area.setFixedHeight(48)
        self._legend_area.setAccessibleName("Legenda das linhas do gráfico")
        self._legend_buttons: list[QToolButton] = []

        self.scene_ = QGraphicsScene(self)
        self.view = _GraphView(self.scene_, self)
        self.detail = CommitDetailPanel(self)
        self.detail.setVisible(False)
        self.splitter = QSplitter(Qt.Orientation.Horizontal, self)
        self.splitter.addWidget(self.view)
        self.splitter.addWidget(self.detail)
        self.splitter.setStretchFactor(0, 3)
        self.splitter.setStretchFactor(1, 2)
        self.splitter.setChildrenCollapsible(False)
        self.hint = QLabel(
            "Clique em um commit para ver os detalhes, arquivos e diff. "
            "Anel tracejado = commit local, ainda não enviado.",
            self,
        )
        self.hint.setProperty("role", "secondary")

        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addWidget(self.compare_bar)
        layout.addWidget(self._legend_area)
        layout.addWidget(self.splitter, 1)
        bottom = QHBoxLayout()
        bottom.addWidget(self.hint, 1)
        bottom.addWidget(self.info)
        layout.addLayout(bottom)

        self.all_branches.toggled.connect(lambda _c: self.options_changed.emit())
        self.refresh_button.clicked.connect(lambda _c=False: self.refresh_requested.emit())
        self.more_button.clicked.connect(lambda _c=False: self.more_requested.emit())
        self.zoom_in_button.clicked.connect(lambda _c=False: self.view.zoom(ZOOM_STEP))
        self.zoom_out_button.clicked.connect(lambda _c=False: self.view.zoom(1 / ZOOM_STEP))
        self.fit_button.clicked.connect(lambda _c=False: self.fit())
        self.view.node_clicked.connect(self.select_node)
        self.view.node_menu.connect(self._show_node_menu)
        self.compare_toggle.toggled.connect(self._on_compare_toggled)
        self.compare_bar.compare_requested.connect(self.compare_requested.emit)
        self.compare_bar.files_requested.connect(self.compare_files_requested.emit)
        self.compare_bar.cleared.connect(self.clear_comparison)
        self.filter_edit.textChanged.connect(lambda _t: self._on_filter())
        self.filter_edit.returnPressed.connect(self.next_match)
        self.filter_edit.escape_pressed.connect(self.filter_edit.clear)
        self.detail.closed.connect(self.close_detail)
        self.detail.copied.connect(self.status_message.emit)
        self.detail.amend_requested.connect(self.amend_requested.emit)
        self.only_local.toggled.connect(lambda _c: self._apply_dim())
        appearance().changed.connect(self._on_theme)
        self._rebuild_legend()
        self._redraw()

    @property
    def layout_data(self) -> GraphLayout | None:
        return self._layout

    @property
    def selected_hash(self) -> str | None:
        if self._layout is None or self._selected is None:
            return None
        return self._layout.nodes[self._selected].commit.full_hash

    @property
    def matches(self) -> list[int]:
        return list(self._matches)

    @property
    def legend(self) -> list[LegendEntry]:
        return list(self._legend)

    @property
    def highlighted(self) -> frozenset[int] | None:
        return self._highlight

    @property
    def comparison(self) -> Divergence | None:
        return self._compare

    def branch_names(self) -> list[str]:
        """Branch names in the loaded graph (legend order), for the compare pickers."""
        if self._layout is None:
            return []
        names = [label.name for label in sorted(self._layout.labels, key=lambda x: x.lane)]
        for node in self._layout.nodes:
            for name in (*node.local_branches, *node.remote_branches):
                if name not in names:
                    names.append(name)
        return names

    def set_ref_choices(self, names: list[str]) -> None:
        current = next(
            (n.local_branches[0] for n in self._nodes() if n.is_head and n.local_branches), "HEAD"
        )
        others = [n for n in names if n != current]
        self.compare_bar.set_choices(["HEAD", *names], current, others[0] if others else "HEAD")

    def _nodes(self) -> tuple[GraphNode, ...]:
        return self._layout.nodes if self._layout is not None else ()

    def start_compare(self, left: str | None = None, right: str | None = None) -> None:
        """Open the compare bar; with both sides given, run the comparison right away."""
        if not self.compare_toggle.isChecked():
            self.compare_toggle.setChecked(True)
        if left is not None:
            self.compare_bar.set_side("A", left)
        if right is not None:
            self.compare_bar.set_side("B", right)
        if left is not None and right is not None:
            self.compare_bar.submit()

    def _on_compare_toggled(self, on: bool) -> None:
        self.compare_bar.setVisible(on)
        if on:
            self.compare_bar.set_choices(["HEAD", *self.branch_names()], "HEAD", "")
            self.compare_refs_needed.emit()
        else:
            self.clear_comparison()

    def set_comparison(self, result: Divergence, left: str, right: str) -> None:
        self._compare = result
        base_subject = next(
            (n.commit.subject for n in self._nodes() if n.commit.full_hash == result.base), None
        )
        theme = current_theme()
        self.compare_bar.show_result(
            divergence_text(result, left, right, base_subject),
            (theme.focus, theme.warning, theme.text),
        )
        self._redraw()
        if result.base is not None:
            for node in self._nodes():
                if node.commit.full_hash == result.base:
                    self.view.centerOn(node_center(node))

    def show_compare_error(self, text: str) -> None:
        self._compare = None
        self.compare_bar.show_error(text)
        self._redraw()

    def clear_comparison(self) -> None:
        self._compare = None
        self.compare_bar.reset()
        self._redraw()

    def _show_node_menu(self, index: int, pos: object) -> None:
        if self._layout is None or not 0 <= index < len(self._layout.nodes):
            return
        node = self._layout.nodes[index]
        commit = node.commit
        name = node.local_branches[0] if node.local_branches else commit.short_hash
        menu = QMenu(self.view)
        menu.addAction("Ver detalhes", lambda: self.select_node(index))
        menu.addSeparator()
        menu.addAction("Copiar hash", lambda: self._copy(commit.full_hash))
        menu.addAction("Copiar hash curto", lambda: self._copy(commit.short_hash))
        menu.addSeparator()
        menu.addAction(f"Comparar {name} com HEAD", lambda: self.start_compare("HEAD", name))
        menu.addAction(f"Usar {name} como A", lambda: self.start_compare(left=name))
        menu.addAction(f"Usar {name} como B", lambda: self.start_compare(right=name))
        menu.addSeparator()
        menu.addAction("Destacar esta linha", lambda: self._highlight_line(node))
        menu.addAction("Criar branch aqui…", lambda: self.branch_requested.emit(commit))
        menu.addAction("Criar tag aqui…", lambda: self.tag_requested.emit(commit))
        menu.popup(pos)  # type: ignore[arg-type]
        self._menu = menu

    def _highlight_line(self, node: GraphNode) -> None:
        for entry in self._legend:
            if node.branch in entry.ids:
                if self._highlight != entry.ids:
                    self.toggle_highlight(entry)
                return

    def _copy(self, text: str) -> None:
        clipboard = QGuiApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(text)
        self.status_message.emit(f"Copiado: {text}")

    def is_local(self, node: GraphNode) -> bool:
        """Not on any remote branch yet (without a remote, everything is local)."""
        return not self._local.has_remote or node.commit.full_hash in self._local.hashes

    def set_local(self, local: LocalCommits) -> None:
        self._local = local
        self.only_local.setEnabled(local.has_remote)
        if not local.has_remote and self.only_local.isChecked():
            self.only_local.setChecked(False)
        self._redraw()
        self._refresh_detail()

    def _refresh_detail(self) -> None:
        if self._layout is not None and self._selected is not None:
            node = self._layout.nodes[self._selected]
            self.detail.show_commit(
                node.commit,
                node.refs,
                local=self.is_local(node),
                can_amend=node.is_head and self.is_local(node),
            )

    def focus_filter(self) -> None:
        self.filter_edit.setFocus()
        self.filter_edit.selectAll()

    def set_commits(self, commits: list[Commit], *, more: bool) -> None:
        selected = self.selected_hash
        self._layout = build_layout(commits)
        self._selected = None
        if selected is not None:
            for index, node in enumerate(self._layout.nodes):
                if node.commit.full_hash == selected:
                    self._selected = index
        if self._selected is None:
            self.detail.setVisible(False)
        self._message = MSG_EMPTY
        self.more_button.setEnabled(more)
        self.info.setText(f"{len(commits)} commits, {self._layout.lanes} linhas" if commits else "")
        self._legend = build_legend(self._layout)
        if self._highlight is not None and not any(e.ids == self._highlight for e in self._legend):
            self._highlight = None
        self._rebuild_legend()
        self._redraw()
        self.view.horizontalScrollBar().setValue(self.view.horizontalScrollBar().maximum())

    def show_message(self, text: str) -> None:
        self._layout = None
        self._selected = None
        self._message = text
        self._legend = []
        self._highlight = None
        self.more_button.setEnabled(False)
        self.info.setText("")
        self.detail.setVisible(False)
        self._rebuild_legend()
        self._redraw()

    def select_node(self, index: int) -> None:
        if self._layout is None or not 0 <= index < len(self._layout.nodes):
            return
        node = self._layout.nodes[index]
        self._selected = index
        self.detail.show_commit(
            node.commit,
            node.refs,
            local=self.is_local(node),
            can_amend=node.is_head and self.is_local(node),
        )
        if not self.detail.isVisible():
            self.detail.setVisible(True)
            total = max(self.splitter.width(), 1)
            self.splitter.setSizes([total * 3 // 5, total * 2 // 5])
        self._redraw()
        self.view.centerOn(node_center(node))
        self.commit_selected.emit(node.commit.full_hash)

    def close_detail(self) -> None:
        self._selected = None
        self.detail.setVisible(False)
        self._redraw()

    def fit(self) -> None:
        self.view.resetTransform()
        self.view.viewport().update()
        rect = self.scene_.sceneRect()
        if rect.isEmpty():
            return
        self.view.fitInView(rect, Qt.AspectRatioMode.KeepAspectRatio)
        if self.view.zoom_level > 1.0:  # never enlarge small graphs
            self.view.resetTransform()
        elif self.view.zoom_level < ZOOM_MIN:
            self.view.resetTransform()
            self.view.zoom(ZOOM_MIN)

    def next_match(self) -> None:
        """Enter in the filter: select the next matching commit (newest to oldest)."""
        if not self._matches:
            return
        self._match_pos = (self._match_pos + 1) % len(self._matches)
        self.select_node(self._matches[self._match_pos])
        self._update_match_label()

    def toggle_highlight(self, entry: LegendEntry) -> None:
        self._highlight = None if self._highlight == entry.ids else entry.ids
        for button, other in zip(self._legend_buttons, self._legend, strict=False):
            button.setChecked(other.ids == self._highlight)
        self._apply_dim()

    def _on_theme(self) -> None:
        self._rebuild_legend()
        self._redraw()

    def _on_filter(self) -> None:
        self._match_pos = -1
        self._apply_dim()

    def _is_active(self, node: GraphNode) -> bool:
        compare = self._compare
        if compare is not None:
            full = node.commit.full_hash
            if full not in compare.only_left and full not in compare.only_right:
                if full != compare.base:
                    return False
        if self._highlight is not None and node.branch not in self._highlight:
            return False
        if self.only_local.isChecked() and not self.is_local(node):
            return False
        return node_matches(node, self.filter_edit.text())

    def _apply_dim(self) -> None:
        layout = self._layout
        query = self.filter_edit.text().strip()
        if layout is None:
            self._matches = []
            self._update_match_label()
            return
        active = [self._is_active(node) for node in layout.nodes]
        self._matches = [i for i, ok in enumerate(active) if ok] if query else []
        for index, items in self._node_items.items():
            for item in items:
                item.setOpacity(1.0 if active[index] else DIM_OPACITY)
        for edge, item in zip(layout.edges, self._edge_items, strict=False):
            both = active[edge.parent] and active[edge.child]
            item.setOpacity(1.0 if both else DIM_OPACITY)
        self._update_match_label()

    def _update_match_label(self) -> None:
        if not self.filter_edit.text().strip() or self._layout is None:
            self.match_label.setText("")
        elif not self._matches:
            self.match_label.setText("nenhum commit")
        elif self._match_pos >= 0:
            self.match_label.setText(f"{self._match_pos + 1} de {len(self._matches)}")
        else:
            self.match_label.setText(f"{len(self._matches)} commits")

    def _rebuild_legend(self) -> None:
        theme = current_theme()
        while self._legend_layout.count():
            item = self._legend_layout.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.deleteLater()
        self._legend_buttons = []
        if not self._legend:
            return
        for entry in self._legend:
            color = theme.branch_color(entry.color)
            button = QToolButton(self._legend_box)
            button.setCheckable(True)
            button.setChecked(entry.ids == self._highlight)
            button.setIcon(color_icon(color))
            button.setText(f"{entry.name} ({entry.commits})")
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            button.setToolTip(
                "Cada cor é uma linha do gráfico. Clique para destacar só esta linha; "
                "clique de novo para voltar."
            )
            button.clicked.connect(lambda _c=False, e=entry: self.toggle_highlight(e))
            self._legend_layout.addWidget(button)
            self._legend_buttons.append(button)
        self._legend_layout.addStretch(1)

    def _redraw(self) -> None:
        theme = current_theme()
        scene = self.scene_
        scene.clear()
        self._node_items = {}
        self._edge_items = []
        scene.setBackgroundBrush(QBrush(QColor(theme.panel)))
        layout = self._layout
        if layout is None or not layout.nodes:
            self.view.set_pills([], QColor(theme.panel), QColor(theme.text))
            text = scene.addText(self._message)
            text.setDefaultTextColor(QColor(theme.text_secondary))
            text.setPos(MARGIN, MARGIN)
            scene.setSceneRect(scene.itemsBoundingRect().adjusted(-MARGIN, -MARGIN, MARGIN, MARGIN))
            return
        font = QFont(self.font())
        small = QFont(font)
        small.setPointSizeF(max(font.pointSizeF() - 1, 7))
        small.setBold(True)
        metrics = QFontMetrics(font)
        small_metrics = QFontMetrics(small)

        self._draw_lanes(layout, theme)
        for edge in layout.edges:
            self._edge_items.append(self._draw_edge(layout, edge, theme.branch_color(edge.color)))
        for index, node in enumerate(layout.nodes):
            self._node_items[index] = self._draw_node(
                index, node, theme, font, small, metrics, small_metrics
            )
        width = 2 * LEFT_MARGIN + (layout.columns - 1) * STEP
        height = MARGIN * 2 + layout.lanes * LANE_HEIGHT
        scene.setSceneRect(QRectF(0, 0, width, height))
        self._apply_dim()

    def _draw_lanes(self, layout: GraphLayout, theme: Theme) -> None:
        """A faint guide line per named branch and the pinned name tags."""
        pills: list[tuple[float, str, QColor, float, float]] = []
        for label in layout.labels:
            y = MARGIN + LANE_HEIGHT / 2 + label.lane * LANE_HEIGHT
            color = QColor(theme.branch_color(label.color))
            guide = QColor(color)
            guide.setAlpha(45)
            x0 = LEFT_MARGIN + label.start * STEP - STEP / 2
            x1 = LEFT_MARGIN + label.end * STEP + STEP / 2
            line = self.scene_.addLine(x0, y, x1, y, QPen(guide, 1, Qt.PenStyle.DashLine))
            line.setZValue(-1)
            pills.append((y, label.name, color, x0, x1))
        self.view.set_pills(pills, QColor(theme.panel), QColor(theme.text))

    def _draw_edge(self, layout: GraphLayout, edge: GraphEdge, color: str) -> QGraphicsItem:
        start = node_center(layout.nodes[edge.parent])
        end = node_center(layout.nodes[edge.child])
        path = edge_path(start, end, bend_at_end=edge.merge)
        item = self.scene_.addPath(path, QPen(QColor(color), 3))
        item.setZValue(0)
        return item

    def _draw_node(
        self,
        index: int,
        node: GraphNode,
        theme: Theme,
        font: QFont,
        small: QFont,
        metrics: QFontMetrics,
        small_metrics: QFontMetrics,
    ) -> list[QGraphicsItem]:
        items: list[QGraphicsItem] = []
        center = node_center(node)
        color = QColor(theme.branch_color(node.color))
        fill = QColor(theme.panel) if node.is_merge else color
        ring = QRectF(
            center.x() - NODE_RADIUS, center.y() - NODE_RADIUS, 2 * NODE_RADIUS, 2 * NODE_RADIUS
        )
        if index == self._selected:
            halo: QGraphicsEllipseItem = self.scene_.addEllipse(
                ring.adjusted(-5, -5, 5, 5),
                QPen(QColor(theme.focus), 2),
                QBrush(Qt.BrushStyle.NoBrush),
            )
            halo.setZValue(1)
            items.append(halo)
        compare = self._compare
        if compare is not None:
            full = node.commit.full_hash
            side = "A" if full in compare.only_left else "B" if full in compare.only_right else None
            if side is not None:
                mark = QColor(theme.focus if side == "A" else theme.warning)
                outer = self.scene_.addEllipse(
                    ring.adjusted(-6, -6, 6, 6), QPen(mark, 3), QBrush(Qt.BrushStyle.NoBrush)
                )
                outer.setZValue(1)
                badge = self.scene_.addSimpleText(side, small)
                badge.setBrush(QBrush(mark))
                badge.setPos(center.x() + NODE_RADIUS + 3, center.y() - NODE_RADIUS - 14)
                items += [outer, badge]
            elif full == compare.base:
                diamond = QPainterPath()
                r = NODE_RADIUS + 8
                diamond.moveTo(center.x(), center.y() - r)
                diamond.lineTo(center.x() + r, center.y())
                diamond.lineTo(center.x(), center.y() + r)
                diamond.lineTo(center.x() - r, center.y())
                diamond.closeSubpath()
                shape = self.scene_.addPath(diamond, QPen(QColor(theme.text), 2))
                shape.setZValue(1)
                tag = self.scene_.addSimpleText("base comum", small)
                tag.setBrush(QBrush(QColor(theme.text)))
                tag.setPos(center.x() + r + 2, center.y() - r - 4)
                items += [shape, tag]
        item = self.scene_.addEllipse(ring, QPen(color, 3), QBrush(fill))
        item.setZValue(2)
        item.setData(NODE_INDEX, index)
        item.setCursor(Qt.CursorShape.PointingHandCursor)
        commit = node.commit
        marked = self.is_local(node) and self._local.has_remote
        item.setToolTip(
            f"{commit.short_hash}  {commit.subject}\n{commit.author}, {commit.absolute_date}"
            + (
                "\n↑ local, ainda não enviado"
                if self.is_local(node) and self._local.has_remote
                else ""
            )
            + "\nClique para ver os detalhes"
        )
        items.append(item)
        if marked:
            pen = QPen(color, 1.5, Qt.PenStyle.DashLine)
            dashed = self.scene_.addEllipse(
                ring.adjusted(-4, -4, 4, 4), pen, QBrush(Qt.BrushStyle.NoBrush)
            )
            dashed.setZValue(1)
            items.append(dashed)

        above = index % 2 == 0
        sign = -1 if above else 1
        y_near = center.y() + sign * (NODE_RADIUS + 6)
        y_far = y_near
        if node.refs:
            chip = small_metrics.elidedText(
                ", ".join(node.refs), Qt.TextElideMode.ElideRight, int(LABEL_WIDTH)
            )
            text = self.scene_.addSimpleText(chip, small)
            text.setBrush(QBrush(color))
            self._place(text, center.x(), y_near, above)
            items.append(text)
            y_far = y_near + sign * (small_metrics.height() + 2)
        subject = metrics.elidedText(commit.subject, Qt.TextElideMode.ElideRight, int(LABEL_WIDTH))
        label = self.scene_.addSimpleText(subject, font)
        label.setBrush(QBrush(QColor(theme.text)))
        self._place(label, center.x(), y_far, above)
        label.setData(NODE_INDEX, index)
        items.append(label)
        return items

    @staticmethod
    def _place(item: QGraphicsSimpleTextItem, x: float, y: float, above: bool) -> None:
        """Center `item` on x, with its bottom (above) or top (below) edge at y."""
        box = item.boundingRect()
        top = y - box.height() if above else y
        item.setPos(x - box.width() / 2, top)
