"""History search bar: field + text, with debounce (filter logic has no Qt)."""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QCheckBox, QComboBox, QHBoxLayout, QLabel, QWidget

from gitprism.git.errors import InvalidSearchError
from gitprism.git.models import LogFilter, LogFilterKind
from gitprism.git.service import (
    MAX_SEARCH_CHARS,
    MSG_INVALID_HASH,
    normalize_search_text,
    validate_hash_prefix,
)
from gitprism.gui.search_edit import SearchLineEdit

DEBOUNCE_MS = 300
FIELDS: tuple[tuple[str, LogFilterKind, str], ...] = (
    ("Mensagem", LogFilterKind.MESSAGE, "Buscar na mensagem…"),
    ("Autor", LogFilterKind.AUTHOR, "Nome ou e-mail do autor…"),
    ("Hash", LogFilterKind.HASH, "Prefixo do hash (4 a 64 hex)…"),
    ("Arquivo", LogFilterKind.PATH, "Caminho relativo à raiz, ex.: src/app.py"),
)
MSG_SEARCHING = "Buscando…"
MSG_TRUNCATED = f"Busca limitada a {MAX_SEARCH_CHARS} caracteres"
TIP_PATH_MODE = "Busca literal; não segue renomeações"
TIP_ONLY_LOCAL = "Mostrar só os commits que ainda não foram enviados (push) para nenhum remote"
TIP_NO_REMOTE = "Sem remote configurado: todos os commits são locais"


def build_filter(kind: LogFilterKind, raw_text: str) -> tuple[LogFilter | None, str]:
    """Filter (or None if the text is empty) and a notice for the label.

    An invalid hash returns `(None, MSG_INVALID_HASH)` without calling git.
    """
    text, cut = normalize_search_text(raw_text)
    if not text:
        return None, ""
    if kind is LogFilterKind.HASH:
        try:
            validate_hash_prefix(text)
        except InvalidSearchError:
            return None, MSG_INVALID_HASH
    return LogFilter(kind, text), MSG_TRUNCATED if cut else ""


class HistorySearchBar(QWidget):
    """Field selector, search box and result/error label."""

    filter_changed = Signal(object)  # LogFilter | None
    escape_pressed = Signal()
    all_branches_changed = Signal(bool)
    only_local_changed = Signal(bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.field = QComboBox(self)
        for label, kind, _hint in FIELDS:
            self.field.addItem(label, kind)
        self.field.setAccessibleName("Campo da busca")
        self.field.setToolTip(f"Arquivo: {TIP_PATH_MODE}")
        self.edit = SearchLineEdit(self)
        self.edit.setAccessibleName("Buscar commits")
        self.edit.setMinimumWidth(200)
        self.edit.setPlaceholderText(FIELDS[0][2])
        self.result_label = QLabel("", self)
        self.result_label.setTextFormat(Qt.TextFormat.PlainText)
        self.result_label.setMinimumWidth(0)
        self.result_label.setAccessibleName("Resultado da busca")

        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 0)
        layout.addWidget(self.field)
        layout.addWidget(self.edit, 1)
        layout.addWidget(self.result_label, 1)
        self.all_branches = QCheckBox("Todas as branches", self)
        self.all_branches.setToolTip(
            "Mostrar no histórico e no grafo os commits de todas as branches, remotas e tags"
        )
        self.only_local = QCheckBox("↑ Só commits locais", self)
        self.only_local.setToolTip(TIP_ONLY_LOCAL)
        layout.addWidget(self.only_local)
        layout.addWidget(self.all_branches)
        self.all_branches.toggled.connect(self.all_branches_changed)
        self.only_local.toggled.connect(self.only_local_changed)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(DEBOUNCE_MS)
        self._timer.timeout.connect(self.submit)
        self._last: LogFilter | None = None
        self.edit.textChanged.connect(lambda _t: self._timer.start())
        self.edit.next_requested.connect(self.submit)
        self.edit.escape_pressed.connect(self._on_escape)
        self.field.currentIndexChanged.connect(self._on_field_changed)

    def kind(self) -> LogFilterKind:
        data = self.field.currentData()
        return data if isinstance(data, LogFilterKind) else LogFilterKind.MESSAGE

    def current_filter(self) -> LogFilter | None:
        return build_filter(self.kind(), self.edit.text())[0]

    def focus_search(self) -> None:
        self.edit.setFocus()
        self.edit.selectAll()

    def set_result(self, text: str) -> None:
        self.result_label.setText(text)
        self.result_label.setToolTip(text)

    def set_local_available(self, available: bool) -> None:
        """Without a remote there is nothing to compare with: the filter is disabled."""
        self.only_local.setEnabled(available or self.only_local.isChecked())
        self.only_local.setToolTip(TIP_ONLY_LOCAL if available else TIP_NO_REMOTE)

    def set_search_enabled(self, enabled: bool) -> None:
        self.field.setEnabled(enabled)
        self.edit.setEnabled(enabled)

    def reset(self) -> None:
        """Clear the field without triggering a new search."""
        self._timer.stop()
        self.edit.blockSignals(True)
        self.edit.clear()
        self.edit.blockSignals(False)
        self._last = None
        self.set_result("")

    def _on_escape(self) -> None:
        if self.edit.text():
            self.edit.clear()
            self.submit()
        self.escape_pressed.emit()

    def _on_field_changed(self, index: int) -> None:
        self.edit.setPlaceholderText(FIELDS[index][2])
        if self.edit.text().strip():
            self.submit()

    def submit(self) -> None:
        """Apply the current text (debounce expired, Enter or field change)."""
        self._timer.stop()
        log_filter, notice = build_filter(self.kind(), self.edit.text())
        self.set_result(notice)
        if log_filter is None and notice == MSG_INVALID_HASH:
            return  # does not query git; keeps the previous list
        if log_filter == self._last:
            return
        self._last = log_filter
        self.filter_changed.emit(log_filter)
