"""Panel of changed files, grouped like git status."""

from __future__ import annotations

from collections.abc import Callable, Sequence

from PySide6.QtCore import QEvent, QPoint, Qt, Signal, Slot
from PySide6.QtGui import QAction, QHelpEvent, QKeyEvent, QMouseEvent
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QStackedWidget,
    QToolButton,
    QToolTip,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from gitprism.git.changes import LineStat, StatMap
from gitprism.git.models import FileChange, Group, StatusSnapshot
from gitprism.gui import shortcuts
from gitprism.gui.appearance import appearance
from gitprism.gui.commit_diff import MSG_FIRST_FILE, MSG_LAST_FILE
from gitprism.gui.file_rows import (
    ACTION_TIPS,
    ROLE_CHANGE,
    ROLE_STAT,
    FileRowDelegate,
    row_regions,
)
from gitprism.gui.search_edit import SearchLineEdit

GROUP_ORDER = (Group.UNSTAGED, Group.STAGED, Group.UNTRACKED, Group.CONFLICT)
GROUP_TITLES = {
    Group.UNSTAGED: "Não staged",
    Group.STAGED: "Staged",
    Group.UNTRACKED: "Não rastreados",
    Group.CONFLICT: "Conflitos",
}
MSG_CLEAN = "Nada a commitar, árvore de trabalho limpa"
MSG_LOADING = "Carregando…"
TIP_CONFLICT = (
    "Edite o arquivo, remova os marcadores <<<<<<< ======= >>>>>>> "
    "e marque como resolvido (git add)"
)

_CHANGE_ROLE = ROLE_CHANGE
_PLAIN_KEYS = (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter)


class _FileTree(QTreeWidget):
    activate_key = Signal()
    row_clicked = Signal(object, str)  # item, region name (checkbox, group or an inline action)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.row_delegate = FileRowDelegate(self)
        self.setItemDelegate(self.row_delegate)
        self.setMouseTracking(True)
        self.setUniformRowHeights(False)
        self.setIndentation(14)

    def region_at(self, pos: QPoint) -> tuple[QTreeWidgetItem | None, str | None]:
        """The row under `pos` and the checkbox/button inside it, if any."""
        item = self.itemAt(pos)
        if item is None:
            return None, None
        index = self.indexFromItem(item)
        rect = self.visualRect(index)
        data = item.data(0, ROLE_CHANGE)
        hovered = self.row_delegate.is_hovered(index) or item is self.currentItem()
        if isinstance(data, FileChange):
            regions = row_regions(rect, data, None, hovered=hovered)
        else:
            group = data if isinstance(data, Group) else None
            regions = row_regions(rect, None, group, hovered=False)
        return item, regions.hit(pos)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802 - Qt API
        item = self.itemAt(event.position().toPoint())
        index = self.indexFromItem(item) if item is not None else None
        if index != self.row_delegate.hovered:
            self.row_delegate.hovered = index
            self.viewport().update()
        _item, region = self.region_at(event.position().toPoint())
        self.viewport().setCursor(
            Qt.CursorShape.PointingHandCursor if region else Qt.CursorShape.ArrowCursor
        )
        super().mouseMoveEvent(event)

    def leaveEvent(self, event: QEvent) -> None:  # noqa: N802 - Qt API
        self.row_delegate.hovered = None
        self.viewport().update()
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802 - Qt API
        super().mouseReleaseEvent(event)
        if event.button() != Qt.MouseButton.LeftButton:
            return
        item, region = self.region_at(event.position().toPoint())
        if item is not None and region is not None:
            self.row_clicked.emit(item, region)

    def viewportEvent(self, event: QEvent) -> bool:  # noqa: N802 - Qt API
        if event.type() == QEvent.Type.ToolTip and isinstance(event, QHelpEvent):
            _item, region = self.region_at(event.pos())
            tip = {"checkbox": "Stage / unstage deste arquivo", "group": "Aplicar ao grupo todo"}
            text = tip.get(region or "", ACTION_TIPS.get(region or ""))
            if text:
                QToolTip.showText(event.globalPos(), text, self.viewport())
                return True
        return super().viewportEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802 - Qt API
        plain = event.modifiers() in (
            Qt.KeyboardModifier.NoModifier,
            Qt.KeyboardModifier.KeypadModifier,
        )
        if plain and event.key() in _PLAIN_KEYS:
            self.activate_key.emit()
            event.accept()
            return
        super().keyPressEvent(event)


class FilesPanel(QWidget):
    """Tree with the four fixed groups and stage/unstage buttons."""

    selection_changed = Signal(object)
    toggle_requested = Signal()
    stage_all_requested = Signal()
    unstage_all_requested = Signal()
    inline_requested = Signal(str)  # open, copy, discard or ignore, for the selected file
    group_requested = Signal(object)  # Group: stage (or unstage) the whole group

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._snapshot: StatusSnapshot | None = None
        self._write_enabled = True
        self._leaves: list[QTreeWidgetItem] = []
        self._expect: tuple[str, tuple[Group, ...]] | None = None
        self._context_actions: tuple[QAction, ...] = ()
        self._extra_context: Callable[[FileChange], Sequence[QAction]] | None = None
        self._stats: StatMap = {}

        self.toggle_button = QPushButton("&Stage", self)
        self.stage_all_button = QPushButton("Stage &tudo", self)
        self.unstage_all_button = QPushButton("Unstage tudo", self)
        self.toggle_button.setAccessibleName("Stage ou unstage do arquivo selecionado")
        self.stage_all_button.setAccessibleName("Stage tudo")
        self.unstage_all_button.setAccessibleName("Unstage tudo")
        row = QHBoxLayout()
        row.addWidget(self.toggle_button)
        row.addWidget(self.stage_all_button)
        row.addWidget(self.unstage_all_button)
        self.more_button = QToolButton(self)
        self.more_button.setText("⋯")
        self.more_button.setAccessibleName("Mais ações da lista")
        self.more_button.setToolTip("Mais ações: expandir, recolher, limpar não rastreados")
        self.more_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.more_menu = QMenu(self.more_button)
        self.more_menu.setToolTipsVisible(True)
        self.expand_action = self.more_menu.addAction("Expandir todos os grupos")
        self.collapse_action = self.more_menu.addAction("Recolher todos os grupos")
        self.more_button.setMenu(self.more_menu)
        row.addWidget(self.more_button)

        self.filter_edit = SearchLineEdit(self)
        self.filter_edit.setPlaceholderText("Filtrar arquivos por nome ou caminho…")
        self.filter_edit.setAccessibleName("Filtrar arquivos")
        self.filter_edit.setToolTip(shortcuts.tooltip("find", "Filtrar arquivos"))
        self.filter_info = QLabel("", self)
        self.filter_info.setTextFormat(Qt.TextFormat.PlainText)
        self.filter_info.setProperty("role", "secondary")
        self.filter_info.setVisible(False)
        self.summary = QLabel("", self)
        self.summary.setTextFormat(Qt.TextFormat.RichText)
        self.summary.setProperty("role", "secondary")
        self.summary.setVisible(False)

        self.tree = _FileTree(self)
        self.tree.setHeaderHidden(True)
        self.tree.setRootIsDecorated(True)
        self.tree.setSelectionMode(QTreeWidget.SelectionMode.SingleSelection)
        self.tree.setAccessibleName("Arquivos alterados")
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.message = QLabel(MSG_LOADING, self)
        self.message.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.message.setTextFormat(Qt.TextFormat.PlainText)
        self.stack = QStackedWidget(self)
        self.stack.addWidget(self.tree)
        self.stack.addWidget(self.message)
        self.stack.setCurrentWidget(self.message)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(row)
        layout.addWidget(self.filter_edit)
        layout.addWidget(self.filter_info)
        layout.addWidget(self.summary)
        layout.addWidget(self.stack)
        self._layout = layout

        self.tree.currentItemChanged.connect(self._on_current_changed)
        self.tree.itemDoubleClicked.connect(self._on_double_click)
        self.tree.activate_key.connect(self._on_activate_key)
        self.tree.customContextMenuRequested.connect(self._on_context_menu)
        self.tree.row_clicked.connect(self._on_row_clicked)
        self.expand_action.triggered.connect(lambda _c=False: self.set_all_expanded(True))
        self.collapse_action.triggered.connect(lambda _c=False: self.set_all_expanded(False))
        appearance().changed.connect(self._recolor)
        self.filter_edit.textChanged.connect(lambda _t: self._apply_filter())
        self.filter_edit.escape_pressed.connect(self.clear_filter)
        self.filter_edit.next_requested.connect(self._focus_first_match)
        self.toggle_button.clicked.connect(self.toggle_requested)
        self.stage_all_button.clicked.connect(self.stage_all_requested)
        self.unstage_all_button.clicked.connect(self.unstage_all_requested)
        self._update_buttons()

    def add_action_row(self, widget: QWidget) -> None:
        """Button strip for the selected file, below the list."""
        self._layout.addWidget(widget)

    def selected_change(self) -> FileChange | None:
        return self._change_of(self.tree.currentItem())

    @staticmethod
    def _change_of(item: QTreeWidgetItem | None) -> FileChange | None:
        if item is None:
            return None
        data = item.data(0, _CHANGE_ROLE)
        return data if isinstance(data, FileChange) else None

    @property
    def snapshot(self) -> StatusSnapshot | None:
        return self._snapshot

    @property
    def context_actions(self) -> tuple[QAction, ...]:
        return self._context_actions

    def set_context_actions(self, actions: Sequence[QAction]) -> None:
        """Context menu actions (the same as the window's, with shortcuts and tooltips)."""
        self._context_actions = tuple(actions)

    def set_extra_context(self, provider: Callable[[FileChange], Sequence[QAction]]) -> None:
        """Extra context-menu actions that depend on the file under the pointer."""
        self._extra_context = provider

    def add_more_action(self, action: QAction) -> None:
        """An item of the `⋯` menu above the list."""
        self.more_menu.addAction(action)

    def set_all_expanded(self, expanded: bool) -> None:
        for header in self._headers():
            header.setExpanded(expanded)

    def set_stats(self, stats: StatMap) -> None:
        """Line counts per (group, path); drawn next to each file."""
        self._stats = stats
        for leaf in self._leaves:
            change = self._change_of(leaf)
            if change is not None:
                leaf.setData(0, ROLE_STAT, stats.get((change.group, change.path)))
        self.tree.viewport().update()
        self._update_summary()

    def summary_text(self) -> str:
        return self.summary.text() if not self.summary.isHidden() else ""

    def _update_summary(self) -> None:
        snapshot = self._snapshot
        if snapshot is None or not snapshot.changes:
            self.summary.setVisible(False)
            return
        total = len(snapshot.changes)
        parts = [f"{total} arquivo{'s' if total != 1 else ''}"]
        if snapshot.staged:
            parts.append(f"{len(snapshot.staged)} em stage")
        added = removed = 0
        for change in snapshot.changes:
            stat = self._stats.get((change.group, change.path))
            if isinstance(stat, LineStat) and not stat.binary:
                added += stat.added
                removed += stat.removed
        text = " · ".join(parts)
        if added or removed:
            text += (
                f" · <span style='color:{_status_color('A')}'>+{added}</span>"
                f" <span style='color:{_status_color('D')}'>−{removed}</span>"
            )
        self.summary.setText(text)
        self.summary.setVisible(True)

    def step(self, delta: int) -> str | None:
        """Select the next/previous file; returns a notice when at the edge."""
        leaves = self.visible_leaves()
        if not leaves:
            return None
        item = self.tree.currentItem()
        current = leaves.index(item) if item in leaves else None
        if current is None:
            target = 0 if delta > 0 else len(leaves) - 1
        else:
            target = current + delta
        if target >= len(leaves):
            return MSG_LAST_FILE
        if target < 0:
            return MSG_FIRST_FILE
        leaf = leaves[target]
        parent = leaf.parent()
        if parent is not None:
            parent.setExpanded(True)
        self.tree.setCurrentItem(leaf)
        return None

    def focus_filter(self) -> None:
        self.filter_edit.setFocus()
        self.filter_edit.selectAll()

    def clear_filter(self) -> None:
        self.filter_edit.clear()
        self.tree.setFocus()

    def visible_leaves(self) -> list[QTreeWidgetItem]:
        return [leaf for leaf in self._leaves if not leaf.isHidden()]

    def _apply_filter(self) -> None:
        """Hide files whose path does not contain the text (case-insensitive)."""
        query = self.filter_edit.text().strip().casefold()
        shown = 0
        for header in self._headers():
            visible = 0
            for index in range(header.childCount()):
                leaf = header.child(index)
                if leaf is None:
                    continue
                change = self._change_of(leaf)
                match = not query or (
                    change is not None and any(query in p.casefold() for p in change.paths)
                )
                leaf.setHidden(not match)
                visible += int(match)
            header.setHidden(visible == 0)
            shown += visible
        total = len(self._leaves)
        if query and total:
            text = (
                f"Nenhum arquivo contém “{self.filter_edit.text().strip()}”"
                if shown == 0
                else f"{shown} de {total} arquivos"
            )
            self.filter_info.setText(text)
        self.filter_info.setVisible(bool(query and total))
        current = self.tree.currentItem()
        if query and (current is None or current.isHidden()):
            leaves = self.visible_leaves()
            if leaves:
                self.tree.setCurrentItem(leaves[0])
            else:
                self.tree.setCurrentItem(None)  # type: ignore[call-overload]

    def _focus_first_match(self) -> None:
        leaves = self.visible_leaves()
        if leaves:
            current = self.tree.currentItem()
            if current not in leaves:
                self.tree.setCurrentItem(leaves[0])
            self.tree.setFocus()

    def staged_count(self) -> int:
        return len(self._snapshot.staged) if self._snapshot else 0

    def leaf_texts(self) -> list[str]:
        return [leaf.text(0) for leaf in self._leaves]

    def _headers(self) -> list[QTreeWidgetItem]:
        items = (self.tree.topLevelItem(i) for i in range(self.tree.topLevelItemCount()))
        return [item for item in items if item is not None]

    def group_titles(self) -> list[str]:
        return [header.text(0) for header in self._headers()]

    def expect_selection(self, path: str, groups: tuple[Group, ...]) -> None:
        """On the next refresh, prefer selecting `path` in one of `groups`."""
        self._expect = (path, groups)

    def set_write_enabled(self, enabled: bool) -> None:
        self._write_enabled = enabled
        self._update_buttons()

    def set_snapshot(self, snapshot: StatusSnapshot) -> None:
        previous = self.selected_change()
        previous_index = self._leaf_index(self.tree.currentItem())
        expanded = {header.data(0, _CHANGE_ROLE): header.isExpanded() for header in self._headers()}
        expect, self._expect = self._expect, None
        self._snapshot = snapshot

        self.tree.blockSignals(True)
        self.tree.clear()
        self._leaves = []
        for group in GROUP_ORDER:
            changes = [c for c in snapshot.changes if c.group is group]
            if not changes:
                continue
            header = QTreeWidgetItem([f"{GROUP_TITLES[group]} ({len(changes)})"])
            header.setData(0, _CHANGE_ROLE, group)
            header.setFlags(Qt.ItemFlag.ItemIsEnabled)
            self.tree.addTopLevelItem(header)
            for change in changes:
                leaf = QTreeWidgetItem([self._row_text(change)])
                leaf.setData(0, _CHANGE_ROLE, change)
                leaf.setData(0, ROLE_STAT, self._stats.get((change.group, change.path)))
                header.addChild(leaf)
                self._leaves.append(leaf)
            header.setExpanded(expanded.get(group, True))

        target = self._choose(expect, previous, previous_index)
        if target is not None:
            self.tree.setCurrentItem(target)
        self.tree.blockSignals(False)
        self.stack.setCurrentWidget(self.tree if self._leaves else self.message)
        self.message.setText(MSG_CLEAN)
        self._apply_filter()
        self._update_buttons()
        self._update_summary()
        self.selection_changed.emit(self.selected_change())

    @Slot()
    def _recolor(self) -> None:
        self.tree.viewport().update()
        self._update_summary()

    def _on_row_clicked(self, item: QTreeWidgetItem, region: str) -> None:
        if region == "group":
            group = item.data(0, _CHANGE_ROLE)
            if isinstance(group, Group):
                self.group_requested.emit(group)
            return
        if self._change_of(item) is None:
            return
        self.tree.setCurrentItem(item)
        if region == "checkbox":
            self.toggle_requested.emit()
        else:
            self.inline_requested.emit(region)

    @staticmethod
    def _row_text(change: FileChange) -> str:
        text = f"{change.code}  {change.label}"
        if change.group is Group.CONFLICT:
            text += "  (conflito)"
        return text

    def _leaf_index(self, item: QTreeWidgetItem | None) -> int | None:
        if item is None:
            return None
        return self._leaves.index(item) if item in self._leaves else None

    def _find(self, group: Group, path: str) -> QTreeWidgetItem | None:
        for leaf in self._leaves:
            change = self._change_of(leaf)
            if change is not None and change.group is group and change.path == path:
                return leaf
        return None

    def _choose(
        self,
        expect: tuple[str, tuple[Group, ...]] | None,
        previous: FileChange | None,
        previous_index: int | None,
    ) -> QTreeWidgetItem | None:
        if expect is not None:
            path, groups = expect
            for group in groups:
                found = self._find(group, path)
                if found is not None:
                    return found
        if previous is not None:
            found = self._find(previous.group, previous.path)
            if found is not None:
                return found
        if previous_index is not None and self._leaves:
            return self._leaves[min(previous_index, len(self._leaves) - 1)]
        return None

    def _on_current_changed(self, current: QTreeWidgetItem | None) -> None:
        self._update_buttons()
        self.selection_changed.emit(self._change_of(current))

    def _on_double_click(self, item: QTreeWidgetItem) -> None:
        if self._change_of(item) is not None:
            self.toggle_requested.emit()

    def _on_activate_key(self) -> None:
        item = self.tree.currentItem()
        if item is None:
            return
        if self._change_of(item) is None:
            item.setExpanded(not item.isExpanded())
            return
        self.toggle_requested.emit()

    def _on_context_menu(self, pos: QPoint) -> None:
        item = self.tree.itemAt(pos)
        if item is None or self._change_of(item) is None or not self._context_actions:
            return
        self.tree.setCurrentItem(item)
        menu = QMenu(self.tree)
        menu.setToolTipsVisible(True)
        menu.addActions(list(self._context_actions))
        change = self._change_of(item)
        extras = self._extra_context(change) if self._extra_context and change else ()
        if extras:
            menu.addSeparator()
            menu.addActions(list(extras))
        menu.exec(self.tree.viewport().mapToGlobal(pos))

    def _update_buttons(self) -> None:
        change = self.selected_change()
        snapshot = self._snapshot
        enabled = self._write_enabled
        can_toggle = enabled and change is not None
        self.toggle_button.setEnabled(can_toggle)
        staged = change is not None and change.group is Group.STAGED
        conflict = change is not None and change.group is Group.CONFLICT
        self.toggle_button.setText(
            "&Marcar resolvido" if conflict else "&Unstage" if staged else "&Stage"
        )
        if conflict:
            self.toggle_button.setToolTip(TIP_CONFLICT)
        else:
            self.toggle_button.setToolTip(shortcuts.tooltip("toggle_stage"))
        has_staged = snapshot is not None and bool(snapshot.staged)
        has_unstaged = snapshot is not None and bool(snapshot.unstaged or snapshot.untracked)
        self.stage_all_button.setEnabled(enabled and has_unstaged)
        self.unstage_all_button.setEnabled(enabled and has_staged)
        self.stage_all_button.setToolTip(shortcuts.tooltip("stage_all"))
        self.unstage_all_button.setToolTip(shortcuts.tooltip("unstage_all"))


def _status_color(letter: str) -> str:
    from gitprism.gui.appearance import current_theme

    return current_theme().status.get(letter, current_theme().text)
