"""History tab: commit list, details and commit diff (gitk style)."""

from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QAction, QBrush, QColor, QFont
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHeaderView,
    QLabel,
    QMenu,
    QPlainTextEdit,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from gitprism.git.models import Commit, LocalCommits
from gitprism.gui.appearance import appearance, current_theme
from gitprism.gui.commit_files import CommitFilesPanel, FileNavBar
from gitprism.gui.diff_format import MSG_NO_COMMIT
from gitprism.gui.diff_search import DiffPane
from gitprism.gui.graph import GraphBuilder
from gitprism.gui.graph_delegate import GRAPH_ROLE, REFS_ROLE, GraphDelegate
from gitprism.gui.history_search import HistorySearchBar
from gitprism.gui.state import history_footer

HEADERS = ("Hash", "Assunto", "Autor", "Data")


def author_line(commit: Commit) -> str:
    """`Name <e-mail>` (just the name when git has no e-mail)."""
    return f"{commit.author} <{commit.author_email}>" if commit.author_email else commit.author


MSG_NO_COMMITS = "Nenhum commit ainda"
MSG_NO_LOCAL = "Nenhum commit local: tudo já foi enviado para o remote."
LOCAL_MARK = "↑ "
TIP_LOCAL = "Commit local: ainda não foi enviado (push) para nenhum remote"
_COMMIT_ROLE = Qt.ItemDataRole.UserRole


class HistoryPanel(QWidget):
    """Paged list on top and details + diff below."""

    commit_selected = Signal(object)
    more_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._commits: list[Commit] = []
        self._end_reached = False
        self._query = ""
        self._only_local = False
        self._local = LocalCommits(False, frozenset())
        self._context_actions: tuple[QAction, ...] = ()

        self.search_bar = HistorySearchBar(self)
        self.table = QTableWidget(0, len(HEADERS), self)
        self.table.setHorizontalHeaderLabels(list(HEADERS))
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.verticalHeader().setVisible(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        header.setStretchLastSection(False)
        self.table.setAccessibleName("Lista de commits")
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._graph = GraphBuilder()
        self._graph_delegate = GraphDelegate(self.table)
        self.table.setItemDelegateForColumn(1, self._graph_delegate)

        self.empty_label = QLabel(MSG_NO_COMMITS, self)
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_label.setTextFormat(Qt.TextFormat.PlainText)
        self.empty_label.setAccessibleName("Resultado vazio")
        self.stack = QStackedWidget(self)
        self.stack.addWidget(self.table)
        self.stack.addWidget(self.empty_label)

        self.footer = QLabel("", self)
        self.footer.setTextFormat(Qt.TextFormat.PlainText)

        top = QWidget(self)
        top_layout = QVBoxLayout(top)
        top_layout.setContentsMargins(0, 0, 0, 0)
        top_layout.addWidget(self.stack)
        top_layout.addWidget(self.footer)

        self.details = QPlainTextEdit(self)
        self.details.setReadOnly(True)
        self.details.setAccessibleName("Detalhes do commit")
        self.details_box = QWidget(self)
        self._details_layout = QVBoxLayout(self.details_box)
        self._details_layout.setContentsMargins(0, 0, 0, 0)
        self._details_layout.setSpacing(0)
        self._details_layout.addWidget(self.details, 1)
        self.commit_files = CommitFilesPanel(self)
        self.nav_bar = FileNavBar(self)
        self.diff_pane = DiffPane(MSG_NO_COMMIT, self)
        self.diff_view = self.diff_pane.view
        diff_area = QWidget(self)
        diff_layout = QVBoxLayout(diff_area)
        diff_layout.setContentsMargins(0, 0, 0, 0)
        diff_layout.setSpacing(0)
        diff_layout.addWidget(self.nav_bar)
        diff_layout.addWidget(self.diff_pane, 1)
        right = QSplitter(Qt.Orientation.Vertical, self)
        right.addWidget(self.commit_files)
        right.addWidget(diff_area)
        right.setSizes([150, 270])
        self.right_splitter = right
        bottom = QSplitter(Qt.Orientation.Horizontal, self)
        bottom.addWidget(self.details_box)
        bottom.addWidget(right)
        bottom.setSizes([400, 700])
        self.bottom_splitter = bottom

        self.splitter = QSplitter(Qt.Orientation.Vertical, self)
        self.splitter.addWidget(top)
        self.splitter.addWidget(bottom)
        self.splitter.setSizes([280, 420])
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.search_bar)
        layout.addWidget(self.splitter)
        QWidget.setTabOrder(self.search_bar.edit, self.table)
        QWidget.setTabOrder(self.table, self.commit_files.tree)
        QWidget.setTabOrder(self.commit_files.tree, self.diff_view)

        self.table.itemSelectionChanged.connect(self._on_selection_changed)
        self.table.currentCellChanged.connect(self._on_current_cell)
        self.table.verticalScrollBar().valueChanged.connect(self._on_scroll)
        self.table.customContextMenuRequested.connect(self._on_context_menu)
        appearance().changed.connect(self._paint_local)

    def set_details_bar(self, widget: QWidget) -> None:
        """Button strip above the commit details."""
        self._details_layout.insertWidget(0, widget)

    def selected_commit(self) -> Commit | None:
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return None
        row = rows[0].row()
        return self._commits[row] if 0 <= row < len(self._commits) else None

    def commit_count(self) -> int:
        return len(self._commits)

    def set_commits(self, commits: list[Commit], *, end_reached: bool) -> None:
        """Replace the list (reload from the start); keeps the selection if its hash remains."""
        previous = self.selected_commit()
        self.table.blockSignals(True)
        self.table.setRowCount(0)
        self._commits = []
        self._graph.reset()
        self._append_rows(commits)
        keep = None
        if previous is not None:
            keep = next(
                (i for i, c in enumerate(self._commits) if c.full_hash == previous.full_hash),
                None,
            )
        if keep is not None:
            self.table.selectRow(keep)
        self.table.blockSignals(False)
        self.table.scrollToTop()
        self.update_footer(end_reached)
        self._on_selection_changed()

    def append_commits(self, commits: list[Commit], *, end_reached: bool) -> None:
        self.table.blockSignals(True)
        self._append_rows(commits)
        self.table.blockSignals(False)
        self.update_footer(end_reached)

    def is_local(self, commit: Commit) -> bool:
        return commit.full_hash in self._local.hashes

    @property
    def local_count(self) -> int:
        return len(self._local.hashes)

    def set_only_local(self, enabled: bool) -> None:
        """Only local commits are listed: the graph would be incomplete, so it is hidden."""
        self._only_local = enabled

    def set_local(self, local: LocalCommits) -> None:
        self._local = local
        self._paint_local()
        self._refresh_footer()

    def _paint_local(self) -> None:
        color = QBrush(QColor(current_theme().warning))
        for row, commit in enumerate(self._commits):
            item = self.table.item(row, 0)
            if item is None:
                continue
            local = commit.full_hash in self._local.hashes
            item.setText((LOCAL_MARK if local else "") + commit.short_hash)
            item.setToolTip(TIP_LOCAL if local else commit.full_hash)
            font = QFont(item.font())
            font.setBold(local)
            item.setFont(font)
            item.setForeground(color if local else QBrush())

    def _refresh_footer(self) -> None:
        self.update_footer(self._end_reached)

    def set_query(self, text: str) -> None:
        """Active search text ('' = no filter); changes the empty-list messages."""
        self._query = text

    def update_footer(self, end_reached: bool) -> None:
        self._end_reached = end_reached
        total = len(self._commits)
        filtered = bool(self._query) or self._only_local
        text = history_footer(total, end_reached, filtered=filtered)
        if self._local.hashes:
            more = "+" if self._local.truncated else ""
            text += f"   ·   ↑ = commit local, ainda não enviado ({self.local_count}{more})"
        self.footer.setText(text)
        empty = total == 0 and end_reached
        if empty:
            if self._only_local and not self._query:
                self.empty_label.setText(MSG_NO_LOCAL)
            elif filtered:
                self.empty_label.setText(
                    f"Nenhum commit encontrado para '{self._query}'\n"
                    "Tente outro termo ou limpe a busca (Esc)."
                )
            else:
                self.empty_label.setText(MSG_NO_COMMITS)
        self.stack.setCurrentWidget(self.empty_label if empty else self.table)

    def _append_rows(self, commits: list[Commit]) -> None:
        start = self.table.rowCount()
        self.table.setRowCount(start + len(commits))
        for offset, commit in enumerate(commits):
            row = start + offset
            # The graph only makes sense for the full, unfiltered history.
            plain = not self._query and not self._only_local
            graph = self._graph.add(commit.full_hash, commit.parents) if plain else None
            cells = (commit.short_hash, commit.subject, commit.author, commit.relative_date)
            for column, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if column == 1:
                    item.setData(GRAPH_ROLE, graph)
                    item.setData(REFS_ROLE, commit.refs)
                    item.setToolTip(commit.subject)
                elif column == 2:
                    item.setToolTip(author_line(commit))
                elif column == 3:
                    item.setToolTip(commit.absolute_date)
                item.setData(_COMMIT_ROLE, commit.full_hash)
                self.table.setItem(row, column, item)
        self._commits.extend(commits)
        self._paint_local()

    def _on_selection_changed(self) -> None:
        commit = self.selected_commit()
        self.details.setPlainText(self._details_text(commit) if commit else "")
        self.commit_selected.emit(commit)

    @staticmethod
    def _details_text(commit: Commit) -> str:
        return (
            f"Commit: {commit.full_hash}\n"
            f"Autor: {author_line(commit)}\n"
            f"Data: {commit.absolute_date} ({commit.relative_date})\n\n"
            f"{commit.message}"
        )

    def _on_scroll(self, value: int) -> None:
        bar = self.table.verticalScrollBar()
        if bar.maximum() > 0 and value >= bar.maximum():
            self.more_requested.emit()

    def _on_current_cell(self, row: int, _column: int, _prev_row: int, _prev_col: int) -> None:
        if row >= 0 and row == self.table.rowCount() - 1:
            self.more_requested.emit()

    @property
    def context_actions(self) -> tuple[QAction, ...]:
        return self._context_actions

    def set_context_actions(self, actions: Sequence[QAction]) -> None:
        """Context menu actions of the commit list (the same as the window's)."""
        self._context_actions = tuple(actions)

    def _on_context_menu(self, pos: QPoint) -> None:
        item = self.table.itemAt(pos)
        if item is None or not self._context_actions:
            return
        self.table.selectRow(item.row())
        menu = QMenu(self.table)
        menu.setToolTipsVisible(True)
        menu.addActions(list(self._context_actions))
        menu.exec(self.table.viewport().mapToGlobal(pos))
