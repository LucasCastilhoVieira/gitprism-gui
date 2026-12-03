"""Tools: grouped menu, Tools window (cards with search) and command palette."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QEvent, QObject, Qt, Signal
from PySide6.QtGui import QAction, QKeyEvent
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from gitprism.gui import shortcuts
from gitprism.gui.tools_catalog import TOOL_GROUPS, ToolEntry, search

COLUMNS = 2
MSG_NOTHING = (
    "Nenhuma ferramenta encontrada. Tente outra palavra, como “bug”, “desfazer” ou “juntar”."
)
MSG_PALETTE_HINT = "Digite o que quer fazer (por exemplo: bug, desfazer, push)…"


def menu_text(entry: ToolEntry) -> str:
    """`Title  ·  short description` plus the shortcut in the right-hand column."""
    info = entry.info
    keys = f"\t{info.keys}" if info.keys else ""
    return f"{info.icon}  {info.title}  ·  {info.short}{keys}"


class MenuProxy(QObject):
    """A menu item that forwards to `entry.action` and mirrors its state."""

    def __init__(self, entry: ToolEntry, parent: QObject) -> None:
        super().__init__(parent)
        self.entry = entry
        self.action = QAction(menu_text(entry), parent)
        self.action.triggered.connect(lambda _c=False: entry.action.trigger())
        entry.action.changed.connect(self.sync)
        self.sync()

    def sync(self) -> None:
        entry = self.entry
        self.action.setEnabled(entry.enabled)
        self.action.setToolTip(entry.info.description if entry.enabled else entry.reason)


class ToolCard(QFrame):
    """One tool in the Tools window: icon, name, what it does, shortcut and a button."""

    chosen = Signal(object)  # ToolEntry

    def __init__(self, entry: ToolEntry, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.entry = entry
        info = entry.info
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.title = QLabel(f"{info.icon}  {info.title}", self)
        font = self.title.font()
        font.setBold(True)
        self.title.setFont(font)
        self.title.setTextFormat(Qt.TextFormat.PlainText)
        self.description = QLabel(info.description, self)
        self.description.setWordWrap(True)
        self.description.setTextFormat(Qt.TextFormat.PlainText)
        self.reason = QLabel("", self)
        self.reason.setWordWrap(True)
        self.reason.setTextFormat(Qt.TextFormat.PlainText)
        self.reason.setProperty("role", "banner")
        self.keys = QLabel(info.keys, self)
        self.keys.setProperty("role", "secondary")
        self.button = QPushButton("Abrir", self)
        self.button.setAccessibleName(f"Abrir {info.title}")
        footer = QHBoxLayout()
        footer.addWidget(self.keys)
        footer.addStretch(1)
        footer.addWidget(self.button)
        layout = QVBoxLayout(self)
        layout.addWidget(self.title)
        layout.addWidget(self.description, 1)
        layout.addWidget(self.reason)
        layout.addLayout(footer)
        self.button.clicked.connect(lambda _c=False: self.chosen.emit(self.entry))
        entry.action.changed.connect(self.sync)
        self.sync()

    def sync(self) -> None:
        enabled = self.entry.enabled
        self.button.setEnabled(enabled)
        self.reason.setText(self.entry.reason)
        self.reason.setVisible(not enabled)


class ToolsDialog(QDialog):
    """Every tool, by group, with a search box that filters the cards."""

    chosen = Signal(object)  # ToolEntry

    def __init__(self, entries: list[ToolEntry], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Ferramentas")
        self.resize(820, 620)
        self._entries = [e for e in entries if e.info.group in TOOL_GROUPS]
        self.search_edit = QLineEdit(self)
        self.search_edit.setPlaceholderText("Buscar ferramenta… (bug, desfazer, juntar)")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setAccessibleName("Buscar ferramenta")
        self.empty = QLabel(MSG_NOTHING, self)
        self.empty.setWordWrap(True)
        self.empty.setProperty("role", "secondary")

        body = QWidget(self)
        body_layout = QVBoxLayout(body)
        self.cards: list[ToolCard] = []
        self._headings: dict[str, QLabel] = {}
        self._grids: dict[str, QGridLayout] = {}
        for group in TOOL_GROUPS:
            heading = QLabel(group, body)
            font = heading.font()
            font.setBold(True)
            font.setPointSize(font.pointSize() + 2)
            heading.setFont(font)
            grid = QGridLayout()
            self._headings[group] = heading
            self._grids[group] = grid
            body_layout.addWidget(heading)
            body_layout.addLayout(grid)
        body_layout.addStretch(1)
        for entry in self._entries:
            card = ToolCard(entry, body)
            card.chosen.connect(self._on_chosen)
            self.cards.append(card)
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setWidget(body)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.close_button = QPushButton("Fechar", self)
        footer = QHBoxLayout()
        footer.addStretch(1)
        footer.addWidget(self.close_button)
        layout = QVBoxLayout(self)
        layout.addWidget(self.search_edit)
        layout.addWidget(scroll, 1)
        layout.addWidget(self.empty)
        layout.addLayout(footer)
        self.search_edit.textChanged.connect(self.apply_filter)
        self.close_button.clicked.connect(lambda _c=False: self.close())
        self.apply_filter("")

    def visible_cards(self) -> list[ToolCard]:
        return [card for card in self.cards if not card.isHidden()]

    def apply_filter(self, query: str) -> None:
        """Show only the matching cards (best match first) and the groups that have any."""
        matches = search(self._entries, query)
        rank = {id(entry): position for position, entry in enumerate(matches)}
        per_group: dict[str, int] = dict.fromkeys(TOOL_GROUPS, 0)
        for card in sorted(self.cards, key=lambda c: rank.get(id(c.entry), len(rank))):
            group = card.entry.info.group
            grid = self._grids[group]
            grid.removeWidget(card)
            if id(card.entry) in rank:
                position = per_group[group]
                grid.addWidget(card, position // COLUMNS, position % COLUMNS)
                per_group[group] += 1
                card.setVisible(True)
            else:
                card.setVisible(False)
        for group, heading in self._headings.items():
            heading.setVisible(per_group[group] > 0)
        self.empty.setVisible(not matches)

    def _on_chosen(self, entry: object) -> None:
        self.close()
        self.chosen.emit(entry)


class CommandPalette(QDialog):
    """Quick search over every action: type, arrows, Enter."""

    chosen = Signal(object)  # ToolEntry

    def __init__(self, entries: list[ToolEntry], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._entries = entries
        self.setWindowTitle("Buscar ação")
        self.resize(640, 420)
        self.edit = QLineEdit(self)
        self.edit.setPlaceholderText(MSG_PALETTE_HINT)
        self.edit.setAccessibleName("Buscar ação")
        self.list = QListWidget(self)
        self.list.setAccessibleName("Ações encontradas")
        layout = QVBoxLayout(self)
        layout.addWidget(self.edit)
        layout.addWidget(self.list, 1)
        self.edit.textChanged.connect(self.apply_filter)
        self.edit.returnPressed.connect(self.run_current)
        self.list.itemActivated.connect(lambda _item: self.run_current())
        self.edit.installEventFilter(self)
        self.apply_filter("")

    def apply_filter(self, query: str) -> None:
        self.list.clear()
        for entry in search(self._entries, query):
            info = entry.info
            keys = f"    [{info.keys}]" if info.keys else ""
            item = QListWidgetItem(f"{info.icon}  {info.title}  ·  {info.short}{keys}")
            item.setData(Qt.ItemDataRole.UserRole, entry)
            tip = info.description if entry.enabled else entry.reason
            item.setToolTip(f"{info.group}: {tip}" if tip else info.group)
            if not entry.enabled:
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEnabled)
            self.list.addItem(item)
        self._select_first_enabled()

    def _select_first_enabled(self) -> None:
        for row in range(self.list.count()):
            item = self.list.item(row)
            if item is not None and item.flags() & Qt.ItemFlag.ItemIsEnabled:
                self.list.setCurrentRow(row)
                return
        self.list.setCurrentRow(-1)

    def current_entry(self) -> ToolEntry | None:
        item = self.list.currentItem()
        if item is None or not item.flags() & Qt.ItemFlag.ItemIsEnabled:
            return None
        entry = item.data(Qt.ItemDataRole.UserRole)
        return entry if isinstance(entry, ToolEntry) else None

    def run_current(self) -> None:
        entry = self.current_entry()
        if entry is None:
            return
        self.close()
        self.chosen.emit(entry)

    def select_next(self, step: int) -> None:
        """Select the next enabled row (wraps around)."""
        row = self.list.currentRow()
        count = self.list.count()
        for _ in range(count):
            row = (row + step) % count
            item = self.list.item(row)
            if item is not None and item.flags() & Qt.ItemFlag.ItemIsEnabled:
                self.list.setCurrentRow(row)
                return

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802 - Qt API
        if watched is self.edit and isinstance(event, QKeyEvent):
            if event.type() == QEvent.Type.KeyPress and event.key() in (
                Qt.Key.Key_Down,
                Qt.Key.Key_Up,
            ):
                self.select_next(1 if event.key() == Qt.Key.Key_Down else -1)
                return True
        return super().eventFilter(watched, event)


class ToolsController(QObject):
    """Owns the entries and the three ways to reach them."""

    def __init__(self, parent: QWidget, *, entries: Callable[[], list[ToolEntry]]) -> None:
        super().__init__(parent)
        self._parent = parent
        self._entries = entries
        self.window_dialog: ToolsDialog | None = None
        self.palette_dialog: CommandPalette | None = None
        make = shortcuts.make_action
        self.window_action = make(parent, "tools_window", "Todas as ferramentas…", self.open_window)
        self.palette_action = make(parent, "command_palette", "Buscar ação…", self.open_palette)
        self.actions = (self.window_action, self.palette_action)
        self._proxies: list[MenuProxy] = []
        self.headers: list[QAction] = []

    def populate_menu(self, menu: QMenu, ongoing: tuple[QAction, ...]) -> None:
        """Rebuild the menu: the two entry points, then one titled section per group."""
        menu.clear()
        self._proxies.clear()
        self.headers.clear()
        menu.setToolTipsVisible(True)
        menu.addAction(self.window_action)
        menu.addAction(self.palette_action)
        entries = [e for e in self._entries() if e.info.group in TOOL_GROUPS]
        for group in TOOL_GROUPS:
            self._header(menu, group)
            for entry in entries:
                if entry.info.group == group:
                    proxy = MenuProxy(entry, menu)
                    self._proxies.append(proxy)
                    menu.addAction(proxy.action)
        self._header(menu, "Operação em andamento")
        for action in ongoing:
            menu.addAction(action)

    def _header(self, menu: QMenu, title: str) -> None:
        """A bold, disabled title line (`addSection` text is not drawn by every style)."""
        menu.addSeparator()
        header = menu.addAction(title)
        header.setEnabled(False)
        font = header.font()
        font.setBold(True)
        header.setFont(font)
        self.headers.append(header)

    def menu_actions(self) -> list[QAction]:
        return [proxy.action for proxy in self._proxies]

    def open_window(self) -> ToolsDialog:
        if self.window_dialog is not None:
            self.window_dialog.close()
        dialog = ToolsDialog(self._entries(), self._parent)
        dialog.chosen.connect(self._run)
        dialog.finished.connect(lambda _r: self._forget_window(dialog))
        self.window_dialog = dialog
        dialog.show()
        dialog.search_edit.setFocus()
        return dialog

    def _forget_window(self, dialog: ToolsDialog) -> None:
        if self.window_dialog is dialog:
            self.window_dialog = None
        dialog.deleteLater()

    def open_palette(self) -> CommandPalette:
        if self.palette_dialog is not None:
            self.palette_dialog.close()
        dialog = CommandPalette(self._entries(), self._parent)
        dialog.chosen.connect(self._run)
        dialog.finished.connect(lambda _r: self._forget_palette(dialog))
        self.palette_dialog = dialog
        dialog.show()
        dialog.edit.setFocus()
        return dialog

    def _forget_palette(self, dialog: CommandPalette) -> None:
        if self.palette_dialog is dialog:
            self.palette_dialog = None
        dialog.deleteLater()

    def _run(self, entry: object) -> None:
        if isinstance(entry, ToolEntry) and entry.action.isEnabled():
            entry.action.trigger()
