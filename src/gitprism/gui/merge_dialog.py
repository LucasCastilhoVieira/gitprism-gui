"""Merge dialog with preview: changed files, conflicts and file selection."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QSplitter,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from gitprism.git.integration import IntegrationService, MergePreview
from gitprism.git.models import FileStat
from gitprism.gui.appearance import current_theme
from gitprism.gui.commit_diff import count_texts, stat_label
from gitprism.gui.diffview import DiffView
from gitprism.gui.state import error_text
from gitprism.gui.tasks import TaskRunner

COLUMNS = ("", "St", "Caminho", "+", "−")
KIND_PREVIEW = "merge_preview"
KIND_DIFF = "merge_file_diff"
MSG_LOADING = "Calculando a prévia do merge (o repositório não é alterado)…"
MSG_MERGED = "A branch {src} já está toda contida em {dst}: não há nada a mesclar."
MSG_CLEAN = "✔ Sem conflitos: {n} arquivo(s) mudam ao mesclar {src} em {dst}."
MSG_CONFLICTS = "⚠ {c} arquivo(s) com conflito de {n}. Você resolverá na aba Alterações."
MSG_NO_BRANCH = "Não há outra branch para mesclar."
MSG_PARTIAL = (
    "Merge parcial: será criado um commit comum só com os arquivos marcados, no estado "
    "que teriam após o merge. A branch {src} NÃO ficará marcada como mesclada."
)
MSG_PARTIAL_CONFLICT = (
    "Merge parcial não aceita arquivos com conflito: desmarque {path} ou marque todos."
)
MSG_NONE_CHECKED = "Marque ao menos um arquivo."
MSG_SELECT_FILE = "Selecione um arquivo para ver como ele fica após o merge"
_PATH_ROLE = Qt.ItemDataRole.UserRole


class MergeDialog(QDialog):
    """Preview of merging another branch into the current one."""

    merge_all = Signal(str)  # source
    merge_partial = Signal(str, list, str)  # source, paths, message

    def __init__(
        self,
        parent: QWidget | None,
        *,
        tasks: TaskRunner,
        integration: IntegrationService,
        branches: list[str],
        current: str,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Merge em {current}")
        self.resize(1000, 640)
        self._tasks = tasks
        self._integration = integration
        self._current = current
        self._preview: MergePreview | None = None
        self._custom_message = False
        self.read_error: Callable[[str], None] | None = None

        self.source = QComboBox(self)
        self.source.addItems([b for b in branches if b != current])
        self.source.setAccessibleName("Branch de origem do merge")
        self.summary = QLabel("", self)
        self.summary.setTextFormat(Qt.TextFormat.PlainText)
        self.summary.setWordWrap(True)

        self.tree = QTreeWidget(self)
        self.tree.setColumnCount(len(COLUMNS))
        self.tree.setHeaderLabels(list(COLUMNS))
        self.tree.setRootIsDecorated(False)
        self.tree.setAccessibleName("Arquivos do merge")
        header = self.tree.header()
        header.setStretchLastSection(False)
        for column in (0, 1, 3, 4):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.all_button = QPushButton("☑ Marcar todos", self)
        self.none_button = QPushButton("☐ Desmarcar todos", self)
        self.diff_view = DiffView(MSG_SELECT_FILE, self)

        left = QWidget(self)
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        row.addWidget(self.all_button)
        row.addWidget(self.none_button)
        row.addStretch(1)
        left_layout.addLayout(row)
        left_layout.addWidget(self.tree, 1)
        splitter = QSplitter(Qt.Orientation.Horizontal, self)
        splitter.addWidget(left)
        splitter.addWidget(self.diff_view)
        splitter.setSizes([380, 620])

        self.mode_label = QLabel("", self)
        self.mode_label.setTextFormat(Qt.TextFormat.PlainText)
        self.mode_label.setWordWrap(True)
        self.mode_label.setProperty("role", "banner")
        self.message = QLineEdit(self)
        self.message.setAccessibleName("Mensagem do commit parcial")
        self.cancel_button = QPushButton("Cancelar", self)
        self.apply_button = QPushButton("Mesclar", self)
        self.apply_button.setProperty("variant", "primary")

        form = QFormLayout()
        form.addRow(f"Mesclar em {current} a branch:", self.source)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(self.cancel_button)
        buttons.addWidget(self.apply_button)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.summary)
        layout.addWidget(splitter, 1)
        layout.addWidget(self.mode_label)
        layout.addWidget(self.message)
        layout.addLayout(buttons)

        self.source.currentTextChanged.connect(lambda _t: self.reload())
        self.tree.itemChanged.connect(lambda _i, _c: self._update())
        self.tree.currentItemChanged.connect(lambda item, _p: self._show_file(item))
        self.all_button.clicked.connect(lambda _c=False: self.set_all_checked(True))
        self.none_button.clicked.connect(lambda _c=False: self.set_all_checked(False))
        self.message.textEdited.connect(lambda _t: self._mark_custom())
        self.message.textEdited.connect(lambda _t: self._update())
        self.cancel_button.clicked.connect(lambda _c=False: self.reject())
        self.apply_button.clicked.connect(lambda _c=False: self.submit())
        if self.source.count() == 0:
            self._set_empty(MSG_NO_BRANCH)
        else:
            self.reload()

    @property
    def preview(self) -> MergePreview | None:
        return self._preview

    def _items(self) -> list[QTreeWidgetItem]:
        items = (self.tree.topLevelItem(i) for i in range(self.tree.topLevelItemCount()))
        return [item for item in items if item is not None]

    def checked_paths(self) -> list[str]:
        return [
            str(item.data(0, _PATH_ROLE))
            for item in self._items()
            if item.checkState(0) == Qt.CheckState.Checked
        ]

    def set_checked(self, path: str, checked: bool) -> None:
        state = Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
        for item in self._items():
            if item.data(0, _PATH_ROLE) == path:
                item.setCheckState(0, state)

    def set_all_checked(self, checked: bool) -> None:
        state = Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
        self.tree.blockSignals(True)
        for item in self._items():
            item.setCheckState(0, state)
        self.tree.blockSignals(False)
        self._update()

    def is_partial(self) -> bool:
        preview = self._preview
        return preview is not None and 0 < len(self.checked_paths()) < len(preview.files)

    def reload(self) -> None:
        source = self.source.currentText()
        self._preview = None
        self.tree.clear()
        self.diff_view.show_placeholder()
        self._set_empty(MSG_LOADING)
        self._tasks.read(
            KIND_PREVIEW,
            lambda: self._integration.merge_preview(source),
            self._on_preview,
            self._on_error,
        )

    def _on_preview(self, preview: MergePreview) -> None:
        if preview.source != self.source.currentText():
            return
        self._preview = preview
        if preview.already_merged:
            self._set_empty(MSG_MERGED.format(src=preview.source, dst=preview.target))
            return
        self.tree.blockSignals(True)
        self.tree.clear()
        for stat in preview.files:
            self.tree.addTopLevelItem(self._item(stat, stat.path in preview.conflicts))
        self.tree.blockSignals(False)
        n = len(preview.files)
        if preview.has_conflicts:
            text = MSG_CONFLICTS.format(c=len(preview.conflicts), n=n)
        else:
            text = MSG_CLEAN.format(n=n, src=preview.source, dst=preview.target)
        self.summary.setText(text)
        self.all_button.setEnabled(True)
        self.none_button.setEnabled(True)
        if self._items():
            self.tree.setCurrentItem(self._items()[0])
        self._update()

    @staticmethod
    def _item(stat: FileStat, conflict: bool) -> QTreeWidgetItem:
        colors = current_theme()
        plus, minus = count_texts(stat)
        status = "⚠" if conflict else stat.status
        item = QTreeWidgetItem(["", status, stat_label(stat), plus, minus])
        item.setData(0, _PATH_ROLE, stat.path)
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        item.setCheckState(0, Qt.CheckState.Checked)
        color = colors.warning if conflict else colors.status_color(stat.status)
        item.setForeground(1, QBrush(QColor(color)))
        item.setForeground(3, QBrush(QColor(colors.status["A"])))
        item.setForeground(4, QBrush(QColor(colors.status["D"])))
        if conflict:
            item.setToolTip(1, "Conflito: o git não consegue juntar as duas versões sozinho")
        return item

    def _show_file(self, item: QTreeWidgetItem | None) -> None:
        preview = self._preview
        if item is None or preview is None or preview.tree is None:
            return
        path = str(item.data(0, _PATH_ROLE))
        tree = preview.tree
        self._tasks.read(
            KIND_DIFF,
            lambda: self._integration.merge_file_diff(tree, path),
            self.diff_view.show_diff,
            lambda exc: self.diff_view.show_error(error_text(exc)),
        )

    def _on_error(self, exc: Exception) -> None:
        self._set_empty(error_text(exc))
        if self.read_error is not None:
            self.read_error(error_text(exc))

    def _set_empty(self, text: str) -> None:
        self.summary.setText(text)
        self.tree.clear()
        self.all_button.setEnabled(False)
        self.none_button.setEnabled(False)
        self.apply_button.setEnabled(False)
        self.message.setVisible(False)
        self.mode_label.setVisible(False)

    def _mark_custom(self) -> None:
        self._custom_message = True

    def block_reason(self) -> str | None:
        preview = self._preview
        if preview is None or preview.already_merged:
            return "Prévia indisponível"
        checked = self.checked_paths()
        if not checked:
            return MSG_NONE_CHECKED
        if self.is_partial():
            conflict = next((p for p in checked if p in preview.conflicts), None)
            if conflict is not None:
                return MSG_PARTIAL_CONFLICT.format(path=conflict)
            if not self.message.text().strip():
                return "A mensagem do commit é obrigatória"
        return None

    def _update(self) -> None:
        preview = self._preview
        if preview is None or preview.already_merged:
            return
        partial = self.is_partial()
        checked = len(self.checked_paths())
        self.message.setVisible(partial)
        if partial and not self._custom_message:
            self.message.setText(f"Traz {checked} arquivo(s) de {preview.source} (merge parcial)")
        reason = self.block_reason()
        if partial:
            self.apply_button.setText(f"Criar commit com {checked} arquivo(s)")
            self.mode_label.setText(reason or MSG_PARTIAL.format(src=preview.source))
        else:
            self.apply_button.setText("Mesclar tudo")
            note = reason or (
                f"Merge completo (--no-ff): cria um commit de merge de {preview.source}."
                + (" Haverá conflitos para resolver." if preview.has_conflicts else "")
            )
            self.mode_label.setText(note)
        self.mode_label.setVisible(True)
        self.apply_button.setEnabled(reason is None)

    def submit(self) -> None:
        preview = self._preview
        if preview is None or self.block_reason() is not None:
            return
        if self.is_partial():
            self.merge_partial.emit(preview.source, self.checked_paths(), self.message.text())
        else:
            self.merge_all.emit(preview.source)
