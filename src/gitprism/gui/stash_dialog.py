"""Stash dialog: saved changes on the left, their diff on the right."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from gitprism.git.stash import StashEntry
from gitprism.gui.diffview import DiffView

_REF_ROLE = Qt.ItemDataRole.UserRole
MSG_EMPTY = "Nenhuma alteração guardada. Use “Guardar alterações” para criar um stash."
MSG_SELECT = "Selecione um stash para ver as alterações guardadas"


class StashDialog(QDialog):
    save_requested = Signal()
    apply_requested = Signal(str)
    pop_requested = Signal(str)
    drop_requested = Signal(str)
    entry_selected = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Stash")
        self.resize(940, 540)
        self.list = QListWidget(self)
        self.list.setAccessibleName("Alterações guardadas")
        self.diff_view = DiffView(MSG_SELECT, self)
        self.empty = QLabel(MSG_EMPTY, self)
        self.empty.setWordWrap(True)
        self.empty.setProperty("role", "secondary")
        self.save_button = QPushButton("⇩ Guardar alterações…", self)
        self.save_button.setProperty("variant", "primary")
        self.save_button.setToolTip("git stash push: guarda e limpa as alterações atuais")
        self.apply_button = QPushButton("⇧ Aplicar", self)
        self.apply_button.setToolTip("git stash apply: traz de volta e mantém na lista")
        self.pop_button = QPushButton("⇧ Aplicar e remover", self)
        self.pop_button.setToolTip("git stash pop: traz de volta e tira da lista")
        self.drop_button = QPushButton("⌫ Apagar…", self)
        self.drop_button.setProperty("variant", "danger")
        self.close_button = QPushButton("Fechar", self)

        left = QWidget(self)
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.addWidget(self.list, 1)
        left_layout.addWidget(self.empty)
        splitter = QSplitter(Qt.Orientation.Horizontal, self)
        splitter.addWidget(left)
        splitter.addWidget(self.diff_view)
        splitter.setSizes([320, 620])
        buttons = QHBoxLayout()
        for button in (self.save_button, self.apply_button, self.pop_button, self.drop_button):
            buttons.addWidget(button)
        buttons.addStretch(1)
        buttons.addWidget(self.close_button)
        layout = QVBoxLayout(self)
        layout.addWidget(splitter, 1)
        layout.addLayout(buttons)

        self.list.currentItemChanged.connect(lambda _c, _p: self._on_current())
        self.save_button.clicked.connect(lambda _c=False: self.save_requested.emit())
        self.apply_button.clicked.connect(lambda _c=False: self._emit(self.apply_requested.emit))
        self.pop_button.clicked.connect(lambda _c=False: self._emit(self.pop_requested.emit))
        self.drop_button.clicked.connect(lambda _c=False: self._emit(self.drop_requested.emit))
        self.close_button.clicked.connect(lambda _c=False: self.close())
        self.set_entries([])

    def set_entries(self, entries: list[StashEntry]) -> None:
        self.list.clear()
        for entry in entries:
            item = QListWidgetItem(f"{entry.ref}  {entry.message}\n{entry.relative_date}")
            item.setData(_REF_ROLE, entry.ref)
            item.setToolTip(entry.full_hash)
            self.list.addItem(item)
        self.empty.setVisible(not entries)
        if entries:
            self.list.setCurrentRow(0)
        else:
            self.diff_view.show_placeholder()
        self._update()

    def selected_ref(self) -> str | None:
        item = self.list.currentItem()
        value = item.data(_REF_ROLE) if item is not None else None
        return value if isinstance(value, str) else None

    def set_busy(self, busy: bool) -> None:
        self.save_button.setEnabled(not busy)
        self._update(busy)

    def _update(self, busy: bool = False) -> None:
        has = self.selected_ref() is not None and not busy
        for button in (self.apply_button, self.pop_button, self.drop_button):
            button.setEnabled(has)

    def _on_current(self) -> None:
        self._update()
        ref = self.selected_ref()
        if ref is not None:
            self.entry_selected.emit(ref)

    def _emit(self, emit: Callable[[str], object]) -> None:
        ref = self.selected_ref()
        if ref is not None:
            emit(ref)
