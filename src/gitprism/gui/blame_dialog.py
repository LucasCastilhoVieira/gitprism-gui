"""Blame dialog: author, date and commit of every line of a file."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QFont, QGuiApplication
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

from gitprism.git.history_tools import MAX_BLAME_LINES, BlameLine
from gitprism.gui.appearance import monospace_font

HEADERS = ("Linha", "Commit", "Autor", "Data", "Conteúdo")
MSG_LOADING = "Carregando blame…"
MSG_UNCOMMITTED = "Linha ainda não commitada"
MSG_NO_LINES = "O arquivo está vazio."


class BlameDialog(QDialog):
    """One row per line; neighbouring blocks from different commits get different shades."""

    def __init__(self, parent: QWidget | None, title: str) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Blame: {title}")
        self.resize(1000, 560)
        self.table = QTableWidget(0, len(HEADERS), self)
        self.table.setHorizontalHeaderLabels(list(HEADERS))
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(20)
        self.table.setShowGrid(False)
        self.table.setFont(monospace_font())
        self.table.setAccessibleName("Linhas do arquivo com autor")
        header = self.table.horizontalHeader()
        header.setStretchLastSection(True)
        for column in range(4):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        self.detail = QLabel(MSG_LOADING, self)
        self.detail.setTextFormat(Qt.TextFormat.PlainText)
        self.detail.setWordWrap(True)
        self.detail.setProperty("role", "secondary")
        self.copy_button = QPushButton("⧉ Copiar hash do commit da linha", self)
        self.close_button = QPushButton("Fechar", self)
        buttons = QHBoxLayout()
        buttons.addWidget(self.copy_button)
        buttons.addStretch(1)
        buttons.addWidget(self.close_button)
        layout = QVBoxLayout(self)
        layout.addWidget(self.table, 1)
        layout.addWidget(self.detail)
        layout.addLayout(buttons)
        self._lines: list[BlameLine] = []
        self.table.itemSelectionChanged.connect(self._on_selection)
        self.copy_button.clicked.connect(lambda _c=False: self._copy())
        self.close_button.clicked.connect(lambda _c=False: self.close())
        self.copy_button.setEnabled(False)

    def selected_line(self) -> BlameLine | None:
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return None
        row = rows[0].row()
        return self._lines[row] if 0 <= row < len(self._lines) else None

    def set_lines(self, lines: list[BlameLine]) -> None:
        self._lines = lines
        self.table.setUpdatesEnabled(False)
        self.table.setRowCount(len(lines))
        palette = self.palette()
        shades = (QBrush(palette.base()), QBrush(palette.alternateBase()))
        shade = 0
        previous = ""
        italic = QFont(self.table.font())
        italic.setItalic(True)
        for row, line in enumerate(lines):
            if line.full_hash != previous:
                shade ^= 1
                previous = line.full_hash
            author = line.author if line.committed else "Não commitado"
            short = line.short_hash if line.committed else "·······"
            cells = (str(line.number), short, author, line.date, line.content)
            for column, text in enumerate(cells):
                item = QTableWidgetItem(text)
                item.setBackground(shades[shade])
                if column == 0:
                    item.setTextAlignment(
                        Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
                    )
                if column == 1:
                    item.setToolTip(line.full_hash if line.committed else MSG_UNCOMMITTED)
                if not line.committed:
                    item.setFont(italic)
                self.table.setItem(row, column, item)
        self.table.setUpdatesEnabled(True)
        if len(lines) >= MAX_BLAME_LINES:
            self.detail.setText(f"Mostrando as primeiras {MAX_BLAME_LINES} linhas.")
        else:
            self.detail.setText("" if lines else MSG_NO_LINES)

    def show_error(self, text: str) -> None:
        self._lines = []
        self.table.setRowCount(0)
        self.detail.setText(text)

    def _on_selection(self) -> None:
        line = self.selected_line()
        self.copy_button.setEnabled(line is not None and line.committed)
        if line is None:
            return
        if not line.committed:
            self.detail.setText(MSG_UNCOMMITTED)
            return
        self.detail.setText(f"{line.short_hash}  {line.author}  {line.date}  {line.summary}")

    def _copy(self) -> None:
        line = self.selected_line()
        if line is not None and line.committed:
            QGuiApplication.clipboard().setText(line.full_hash)
            self.detail.setText(f"Hash copiado: {line.full_hash}")
