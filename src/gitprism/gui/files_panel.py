"""Panel of changed files, grouped like git status."""

from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import QPoint, Qt, Signal, Slot
from PySide6.QtGui import QAction, QBrush, QColor, QKeyEvent
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QStackedWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from gitprism.git.models import FileChange, Group, StatusSnapshot
from gitprism.gui import shortcuts
from gitprism.gui.appearance import appearance, current_theme
from gitprism.gui.commit_diff import MSG_FIRST_FILE, MSG_LAST_FILE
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

_CHANGE_ROLE = Qt.ItemDataRole.UserRole
_PLAIN_KEYS = (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter)


class _FileTree(QTreeWidget):
    activate_key = Signal()

    def keyPressEvent(self, event: QKeyEvent) -> None:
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

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._snapshot: StatusSnapshot | None = None
        self._write_enabled = True
        self._leaves: list[QTreeWidgetItem] = []
        self._expect: tuple[str, tuple[Group, ...]] | None = None
        self._context_actions: tuple[QAction, ...] = ()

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

        self.filter_edit = SearchLineEdit(self)
        self.filter_edit.setPlaceholderText("Filtrar arquivos por nome ou caminho…")
        self.filter_edit.setAccessibleName("Filtrar arquivos")
        self.filter_edit.setToolTip(shortcuts.tooltip("find", "Filtrar arquivos"))
        self.filter_info = QLabel("", self)
        self.filter_info.setTextFormat(Qt.TextFormat.PlainText)
        self.filter_info.setProperty("role", "secondary")
        self.filter_info.setVisible(False)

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
        layout.addWidget(self.stack)
        self._layout = layout

        self.tree.currentItemChanged.connect(self._on_current_changed)
        self.tree.itemDoubleClicked.connect(self._on_double_click)
        self.tree.activate_key.connect(self._on_activate_key)
        self.tree.customContextMenuRequested.connect(self._on_context_menu)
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
                self._paint(leaf, change)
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
        self.selection_changed.emit(self.selected_change())

    @staticmethod
    def _paint(leaf: QTreeWidgetItem, change: FileChange) -> None:
        theme = current_theme()
        if change.group is Group.CONFLICT:
            color = theme.warning
        elif change.group is Group.UNTRACKED:
            color = theme.status["A"]
        else:
            letter = next((c for c in change.code if c.isalpha()), "")
            color = theme.status.get(letter, theme.text)
        leaf.setForeground(0, QBrush(QColor(color)))

    @Slot()
    def _recolor(self) -> None:
        for leaf in self._leaves:
            change = self._change_of(leaf)
            if change is not None:
                self._paint(leaf, change)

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
