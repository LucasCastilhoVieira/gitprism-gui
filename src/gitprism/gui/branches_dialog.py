"""Branch manager: switch, rename, delete local branches and check out remote ones."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from gitprism.git.models import Branch
from gitprism.git.refs import RemoteBranch

_NAME_ROLE = Qt.ItemDataRole.UserRole
MSG_LOADING = "Carregando branches…"
MSG_NO_REMOTE = "Nenhuma branch remota. Use Fetch para buscar do servidor."


class BranchesDialog(QDialog):
    """Lists local and remote branches; every action is a signal handled outside."""

    switch_requested = Signal(str)
    rename_requested = Signal(str)
    delete_requested = Signal(str)
    checkout_remote_requested = Signal(object)  # RemoteBranch
    fetch_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Branches")
        self.resize(760, 460)
        self._remotes: list[RemoteBranch] = []

        self.local_list = QListWidget(self)
        self.local_list.setAccessibleName("Branches locais")
        self.remote_list = QListWidget(self)
        self.remote_list.setAccessibleName("Branches remotas")
        self.switch_button = QPushButton("⎇ Trocar para ela", self)
        self.rename_button = QPushButton("✎ Renomear…", self)
        self.delete_button = QPushButton("⌫ Apagar…", self)
        self.delete_button.setProperty("variant", "danger")
        self.checkout_button = QPushButton("⎇ Criar branch local e trocar…", self)
        self.checkout_button.setProperty("variant", "primary")
        self.fetch_button = QPushButton("⟳ Fetch", self)
        self.fetch_button.setToolTip("Buscar branches e commits novos de todos os remotes")
        self.status = QLabel(MSG_LOADING, self)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setProperty("role", "secondary")
        self.close_button = QPushButton("Fechar", self)

        local_buttons = QHBoxLayout()
        for button in (self.switch_button, self.rename_button, self.delete_button):
            local_buttons.addWidget(button)
        local_buttons.addStretch(1)
        remote_buttons = QHBoxLayout()
        remote_buttons.addWidget(self.checkout_button)
        remote_buttons.addStretch(1)
        remote_buttons.addWidget(self.fetch_button)
        grid = QGridLayout()
        grid.addWidget(QLabel("Locais", self), 0, 0)
        grid.addWidget(QLabel("Remotas", self), 0, 1)
        grid.addWidget(self.local_list, 1, 0)
        grid.addWidget(self.remote_list, 1, 1)
        grid.addLayout(local_buttons, 2, 0)
        grid.addLayout(remote_buttons, 2, 1)
        footer = QHBoxLayout()
        footer.addWidget(self.status, 1)
        footer.addWidget(self.close_button)
        layout = QVBoxLayout(self)
        layout.addLayout(grid, 1)
        layout.addLayout(footer)

        self.local_list.currentItemChanged.connect(lambda _c, _p: self._update())
        self.remote_list.currentItemChanged.connect(lambda _c, _p: self._update())
        self.local_list.itemDoubleClicked.connect(
            lambda _i: self._emit_local(self.switch_requested.emit)
        )
        self.switch_button.clicked.connect(
            lambda _c=False: self._emit_local(self.switch_requested.emit)
        )
        self.rename_button.clicked.connect(
            lambda _c=False: self._emit_local(self.rename_requested.emit)
        )
        self.delete_button.clicked.connect(
            lambda _c=False: self._emit_local(self.delete_requested.emit)
        )
        self.checkout_button.clicked.connect(lambda _c=False: self._emit_remote())
        self.fetch_button.clicked.connect(lambda _c=False: self.fetch_requested.emit())
        self.close_button.clicked.connect(lambda _c=False: self.close())
        self._update()

    def set_branches(self, local: list[Branch], remote: list[RemoteBranch]) -> None:
        keep_local = self.selected_local()
        keep_remote = self.selected_remote()
        self.local_list.clear()
        for branch in local:
            item = QListWidgetItem(("● " if branch.current else "   ") + branch.name)
            item.setData(_NAME_ROLE, branch.name)
            if branch.current:
                font = QFont(item.font())
                font.setBold(True)
                item.setFont(font)
                item.setToolTip("Branch atual")
            self.local_list.addItem(item)
            if branch.name == keep_local:
                self.local_list.setCurrentItem(item)
        self._remotes = list(remote)
        self.remote_list.clear()
        for index, remote_branch in enumerate(remote):
            item = QListWidgetItem(remote_branch.name)
            item.setData(_NAME_ROLE, index)
            self.remote_list.addItem(item)
            if keep_remote is not None and remote_branch.name == keep_remote.name:
                self.remote_list.setCurrentItem(item)
        self.status.setText(
            MSG_NO_REMOTE if not remote else f"{len(local)} locais, {len(remote)} remotas"
        )
        self._update()

    def set_status(self, text: str) -> None:
        self.status.setText(text)

    def select_local(self, name: str) -> None:
        for index in range(self.local_list.count()):
            item = self.local_list.item(index)
            if item is not None and item.data(_NAME_ROLE) == name:
                self.local_list.setCurrentItem(item)

    def select_remote(self, name: str) -> None:
        for index in range(self.remote_list.count()):
            item = self.remote_list.item(index)
            if item is not None and item.text() == name:
                self.remote_list.setCurrentItem(item)

    def selected_local(self) -> str | None:
        item = self.local_list.currentItem()
        value = item.data(_NAME_ROLE) if item is not None else None
        return value if isinstance(value, str) else None

    def selected_remote(self) -> RemoteBranch | None:
        item = self.remote_list.currentItem()
        value = item.data(_NAME_ROLE) if item is not None else None
        return self._remotes[value] if isinstance(value, int) else None

    def _is_current(self, name: str) -> bool:
        item = self.local_list.currentItem()
        return item is not None and item.text().startswith("●") and self.selected_local() == name

    def _update(self) -> None:
        name = self.selected_local()
        current = name is not None and self._is_current(name)
        self.switch_button.setEnabled(name is not None and not current)
        self.rename_button.setEnabled(name is not None)
        self.delete_button.setEnabled(name is not None and not current)
        self.delete_button.setToolTip(
            "Não dá para apagar a branch atual" if current else "git branch --delete"
        )
        self.checkout_button.setEnabled(self.selected_remote() is not None)

    def _emit_local(self, emit: Callable[[str], object]) -> None:
        name = self.selected_local()
        if name is not None:
            emit(name)

    def _emit_remote(self) -> None:
        remote = self.selected_remote()
        if remote is not None:
            self.checkout_remote_requested.emit(remote)
