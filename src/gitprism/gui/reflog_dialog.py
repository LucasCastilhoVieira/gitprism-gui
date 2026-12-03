"""Reflog dialog: where HEAD has been, with ways to go back to a state."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from gitprism.git.history_tools import ReflogEntry

HEADERS = ("Posição", "Hash", "O que aconteceu", "Quando", "Commit")
MSG_HINT = (
    "O reflog é o diário local de onde o HEAD já esteve. Escolha um estado para voltar a ele "
    "ou para criar uma branch a partir dele; nada é apagado."
)
MSG_LOADING = "Carregando reflog…"
MSG_EMPTY = "O reflog está vazio."
_HASH_ROLE = Qt.ItemDataRole.UserRole


class ReflogDialog(QDialog):
    reset_requested = Signal(str)
    branch_requested = Signal(str)
    copy_requested = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Reflog")
        self.resize(900, 460)
        hint = QLabel(MSG_HINT, self)
        hint.setWordWrap(True)
        hint.setProperty("role", "secondary")
        self.table = QTableWidget(0, len(HEADERS), self)
        self.table.setHorizontalHeaderLabels(list(HEADERS))
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.verticalHeader().setVisible(False)
        self.table.setAccessibleName("Entradas do reflog")
        header = self.table.horizontalHeader()
        header.setStretchLastSection(False)
        for column in (0, 1, 3):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self.status = QLabel(MSG_LOADING, self)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        self.status.setProperty("role", "secondary")

        self.reset_button = QPushButton("↶ Voltar a este estado…", self)
        self.reset_button.setProperty("variant", "primary")
        self.reset_button.setToolTip(
            "git reset --keep: move a branch atual para este commit e preserva "
            "as alterações locais (o git recusa se alguma seria sobrescrita)"
        )
        self.branch_button = QPushButton("⎇ Criar branch aqui…", self)
        self.branch_button.setToolTip("Cria uma branch neste commit, sem mexer na branch atual")
        self.copy_button = QPushButton("⧉ Copiar hash", self)
        self.close_button = QPushButton("Fechar", self)
        buttons = QHBoxLayout()
        for button in (self.reset_button, self.branch_button, self.copy_button):
            buttons.addWidget(button)
        buttons.addStretch(1)
        buttons.addWidget(self.close_button)
        layout = QVBoxLayout(self)
        layout.addWidget(hint)
        layout.addWidget(self.table, 1)
        layout.addWidget(self.status)
        layout.addLayout(buttons)

        self.table.itemSelectionChanged.connect(self._update)
        self.reset_button.clicked.connect(lambda _c=False: self._emit(self.reset_requested.emit))
        self.branch_button.clicked.connect(lambda _c=False: self._emit(self.branch_requested.emit))
        self.copy_button.clicked.connect(lambda _c=False: self._emit(self.copy_requested.emit))
        self.close_button.clicked.connect(lambda _c=False: self.close())
        self._busy = False
        self._update()

    def selected_hash(self) -> str | None:
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return None
        item = self.table.item(rows[0].row(), 1)
        value = item.data(_HASH_ROLE) if item is not None else None
        return value if isinstance(value, str) else None

    def set_entries(self, entries: list[ReflogEntry]) -> None:
        self.table.setRowCount(len(entries))
        for row, entry in enumerate(entries):
            cells = (entry.selector, entry.short_hash, entry.action, entry.relative_date)
            for column, text in enumerate((*cells, entry.subject)):
                item = QTableWidgetItem(text)
                item.setToolTip(entry.full_hash if column == 1 else text)
                item.setData(_HASH_ROLE, entry.full_hash)
                self.table.setItem(row, column, item)
        self.status.setText("" if entries else MSG_EMPTY)
        if entries:
            self.table.selectRow(0)
        self._update()

    def show_error(self, text: str) -> None:
        self.status.setText(text)

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        self._update()

    def _update(self) -> None:
        has = self.selected_hash() is not None
        self.reset_button.setEnabled(has and not self._busy)
        self.branch_button.setEnabled(has and not self._busy)
        self.copy_button.setEnabled(has)

    def _emit(self, emit: object) -> None:
        value = self.selected_hash()
        if value is not None and callable(emit):
            emit(value)
