"""List of a commit's files and the bar to move between files."""

from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import QPoint, Qt, Signal, Slot
from PySide6.QtGui import QAction, QBrush, QColor, QFont
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMenu,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from gitprism.git.models import FileStat
from gitprism.gui import shortcuts
from gitprism.gui.appearance import appearance, current_theme
from gitprism.gui.commit_diff import (
    MAX_LISTED_FILES,
    MSG_LOADING_FILES,
    MSG_MERGE,
    MSG_NO_FILES,
    MSG_SELECT_COMMIT_FILES,
    MSG_VIEW_ALL,
    STATUS_NAMES,
    VIEW_LABELS,
    VIEW_TIPS,
    ViewMode,
    all_files_text,
    count_texts,
    nav_text,
    stat_label,
    total_changes,
)

_ROW_ROLE = Qt.ItemDataRole.UserRole
_RIGHT = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
COLUMNS = ("St", "Caminho", "+", "−")


class FileNavBar(QWidget):
    """`◀ ▶ 3 de 12  Diff · Todos`: buttons and counter above the diff."""

    previous_requested = Signal()
    next_requested = Signal()
    mode_changed = Signal(object)  # ViewMode

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.prev_button = QToolButton(self)
        self.prev_button.setText("◀")
        self.prev_button.setToolTip(shortcuts.tooltip("previous_file"))
        self.prev_button.setAccessibleName("Arquivo anterior")
        self.next_button = QToolButton(self)
        self.next_button.setText("▶")
        self.next_button.setToolTip(shortcuts.tooltip("next_file"))
        self.next_button.setAccessibleName("Próximo arquivo")
        self.counter = QLabel("", self)
        self.counter.setTextFormat(Qt.TextFormat.PlainText)
        self.counter.setAccessibleName("Posição do arquivo")
        self.mode_label = QLabel("", self)
        self.mode_label.setTextFormat(Qt.TextFormat.PlainText)
        # Two rows: navigation + view mode on top, file actions below, so no label is cut.
        outer = QVBoxLayout(self)
        outer.setContentsMargins(4, 3, 4, 3)
        outer.setSpacing(3)
        layout = QHBoxLayout()
        layout.setSpacing(4)
        outer.addLayout(layout)
        self._actions_row = QHBoxLayout()
        self._actions_row.setSpacing(4)
        self._actions_row.addStretch(1)
        outer.addLayout(self._actions_row)
        self.setObjectName("ActionBar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        layout.addWidget(self.prev_button)
        layout.addWidget(self.next_button)
        layout.addWidget(self.counter)
        layout.addWidget(self.mode_label, 1)
        self.mode_buttons: dict[ViewMode, QToolButton] = {}
        for mode in ViewMode:
            button = QToolButton(self)
            button.setText(VIEW_LABELS[mode])
            button.setCheckable(True)
            button.setAutoExclusive(True)
            button.setChecked(mode is ViewMode.DIFF)
            button.setToolTip(VIEW_TIPS[mode])
            button.setAccessibleName(VIEW_LABELS[mode])
            button.clicked.connect(lambda _c=False, m=mode: self._on_mode(m))
            layout.addWidget(button)
            self.mode_buttons[mode] = button
        self._mode = ViewMode.DIFF
        self.all_button = QToolButton(self)
        self.all_button.setText("☰ Todos os arquivos")
        self.all_button.setCheckable(True)
        self.all_button.setToolTip(shortcuts.tooltip("toggle_all"))
        self.all_button.setAccessibleName("Todos os arquivos")
        layout.addSpacing(8)
        layout.addWidget(self.all_button)
        self.prev_button.clicked.connect(lambda _c=False: self.previous_requested.emit())
        self.next_button.clicked.connect(lambda _c=False: self.next_requested.emit())
        self.set_state(None, 0, 0)

    @property
    def mode(self) -> ViewMode:
        return self._mode

    def set_mode(self, mode: ViewMode) -> None:
        """Select a view mode (emits `mode_changed` when it changes)."""
        self.mode_buttons[mode].setChecked(True)
        self._on_mode(mode)

    def _on_mode(self, mode: ViewMode) -> None:
        if mode is not self._mode:
            self._mode = mode
            self.mode_changed.emit(mode)

    def add_trailing(self, widget: QWidget) -> None:
        """Extra button on the right side of the bar."""
        self._actions_row.addWidget(widget)

    def set_state(self, position: int | None, total: int, row: int) -> None:
        """`position` is the file number (None = All); `row` is the current row."""
        self.counter.setText(nav_text(position, total) if total else "")
        self.mode_label.setText("Diff · Todos" if total and row == 0 else "")
        file_selected = total > 0 and row > 0
        self.mode_buttons[ViewMode.DIFF].setEnabled(total > 0)
        for mode in (ViewMode.NEW, ViewMode.OLD):
            button = self.mode_buttons[mode]
            button.setEnabled(file_selected)
            button.setToolTip(VIEW_TIPS[mode] if file_selected else MSG_VIEW_ALL)
        self.all_button.setEnabled(total > 0)
        self.all_button.setChecked(total > 0 and row == 0)
        self.prev_button.setEnabled(total > 0 and row > 0)
        self.next_button.setEnabled(total > 0 and row < total)


class CommitFilesPanel(QWidget):
    """Merge notice + `All files` row and the commit's files."""

    row_selected = Signal(int)  # 0 = All; n = n-th file

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._files: list[FileStat] = []
        self._context_actions: tuple[QAction, ...] = ()
        self.banner = QLabel("⚠ " + MSG_MERGE, self)
        self.banner.setTextFormat(Qt.TextFormat.PlainText)
        self.banner.setAccessibleName("Aviso de merge")
        self.banner.setProperty("role", "banner")
        self.banner.setVisible(False)

        self.tree = QTreeWidget(self)
        self.tree.setColumnCount(len(COLUMNS))
        self.tree.setHeaderLabels(list(COLUMNS))
        self.tree.setRootIsDecorated(False)
        self.tree.setUniformRowHeights(True)
        self.tree.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tree.setAccessibleName("Arquivos do commit")
        self.tree.setMinimumHeight(60)
        header = self.tree.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.banner)
        layout.addWidget(self.tree, 1)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._on_context_menu)
        self.tree.currentItemChanged.connect(self._on_current_changed)
        appearance().changed.connect(self._recolor)

    def set_context_actions(self, actions: Sequence[QAction]) -> None:
        """Context menu of a file row (the same actions as the window's)."""
        self._context_actions = tuple(actions)

    def _on_context_menu(self, pos: QPoint) -> None:
        item = self.tree.itemAt(pos)
        row = item.data(0, _ROW_ROLE) if item is not None else None
        if item is None or not isinstance(row, int) or row == 0 or not self._context_actions:
            return
        self.tree.setCurrentItem(item)
        menu = QMenu(self.tree)
        menu.setToolTipsVisible(True)
        menu.addActions(list(self._context_actions))
        menu.exec(self.tree.viewport().mapToGlobal(pos))

    def selected_file(self) -> FileStat | None:
        """The file row that is selected (None for the All row or no selection)."""
        row = self.current_row()
        if not row or not 0 < row <= len(self._files):
            return None
        return self._files[row - 1]

    @property
    def files(self) -> list[FileStat]:
        return self._files

    def current_row(self) -> int | None:
        item = self.tree.currentItem()
        row = item.data(0, _ROW_ROLE) if item is not None else None
        return row if isinstance(row, int) else None

    def listed_count(self) -> int:
        """Files shown (up to `MAX_LISTED_FILES`)."""
        return min(len(self._files), MAX_LISTED_FILES)

    def row_texts(self) -> list[tuple[str, ...]]:
        """Column texts of each row (for tests and accessibility)."""
        rows = []
        for index in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(index)
            if item is not None:
                rows.append(tuple(item.text(c) for c in range(len(COLUMNS))))
        return rows

    def _paint(self, item: QTreeWidgetItem, stat: FileStat) -> None:
        theme = current_theme()
        muted = QBrush(QColor(theme.text_secondary))
        item.setForeground(0, QBrush(QColor(theme.status_color(stat.status))))
        item.setForeground(2, muted if stat.binary else QBrush(QColor(theme.status["A"])))
        item.setForeground(3, muted if stat.binary else QBrush(QColor(theme.status["D"])))

    @Slot()
    def _recolor(self) -> None:
        for index in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(index)
            row = item.data(0, _ROW_ROLE) if item is not None else None
            if item is not None and isinstance(row, int) and 0 < row <= len(self._files):
                self._paint(item, self._files[row - 1])

    def _info_item(self, text: str) -> QTreeWidgetItem:
        item = QTreeWidgetItem(["", text, "", ""])
        item.setFlags(Qt.ItemFlag.NoItemFlags)
        return item

    def clear(self) -> None:
        self._files = []
        self.banner.setVisible(False)
        self.tree.blockSignals(True)
        self.tree.clear()
        self.tree.addTopLevelItem(self._info_item(MSG_SELECT_COMMIT_FILES))
        self.tree.blockSignals(False)

    def set_loading(self) -> None:
        self.tree.blockSignals(True)
        self.tree.clear()
        self.tree.addTopLevelItem(self._info_item(MSG_LOADING_FILES))
        self.tree.blockSignals(False)
        self.banner.setVisible(False)

    def set_files(
        self, files: list[FileStat], *, merge: bool, select_row: int | None = None
    ) -> None:
        """Fill the list without emitting `row_selected`; selects `select_row` if given."""
        self._files = files
        self.banner.setVisible(merge)
        self.tree.blockSignals(True)
        self.tree.clear()
        if files:
            plus, minus = total_changes(files)
            top = QTreeWidgetItem(["", all_files_text(files), f"+{plus}", f"−{minus}"])
            font = QFont(top.font(1))
            font.setBold(True)
            for column in range(len(COLUMNS)):
                top.setFont(column, font)
            top.setData(0, _ROW_ROLE, 0)
            self.tree.addTopLevelItem(top)
            for row, stat in enumerate(files[:MAX_LISTED_FILES], start=1):
                self.tree.addTopLevelItem(self._file_item(row, stat))
            if len(files) > MAX_LISTED_FILES:
                note = f"Lista truncada ({len(files)} arquivos no total)"
                self.tree.addTopLevelItem(self._info_item(note))
        else:
            empty = self._info_item(MSG_NO_FILES)
            self.tree.addTopLevelItem(empty)
        if select_row is not None:
            self._select(select_row)
        self.tree.blockSignals(False)

    def _file_item(self, row: int, stat: FileStat) -> QTreeWidgetItem:
        plus, minus = count_texts(stat)
        label = stat_label(stat)
        item = QTreeWidgetItem([stat.status, label, plus, minus])
        item.setData(0, _ROW_ROLE, row)
        item.setToolTip(0, STATUS_NAMES.get(stat.status, stat.status))
        item.setToolTip(1, label)
        self._paint(item, stat)
        for column in (2, 3):
            item.setTextAlignment(column, _RIGHT)
        return item

    def select_row(self, row: int) -> None:
        """Select the row and emit `row_selected` (if it changed)."""
        self._select(row)

    def _select(self, row: int) -> None:
        for index in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(index)
            if item is not None and item.data(0, _ROW_ROLE) == row:
                self.tree.setCurrentItem(item)
                return

    def _on_current_changed(self, current: QTreeWidgetItem | None, _previous: object) -> None:
        if current is None:
            return
        row = current.data(0, _ROW_ROLE)
        if isinstance(row, int):
            self.row_selected.emit(row)
