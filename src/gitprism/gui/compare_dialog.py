"""Compare two refs (branches, tags or commits): changed files and their diff."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from gitprism.git.history_tools import CompareResult, HistoryTools, RefChoice
from gitprism.git.models import FileStat
from gitprism.gui.commit_files import CommitFilesPanel
from gitprism.gui.diffview import DiffView
from gitprism.gui.state import error_text
from gitprism.gui.tasks import TaskRunner

KIND_COMPARE = "compare_refs"
KIND_DIFF = "compare_diff"
MSG_PLACEHOLDER = "Escolha duas referências e clique em Comparar"
MSG_LOADING = "Comparando…"
MSG_SAME = "As duas referências têm exatamente o mesmo conteúdo."
MSG_TYPE_HINT = "Dica: você pode digitar um hash ou o nome de qualquer branch, tag ou commit."


def summary_text(result: CompareResult, left: str, right: str) -> str:
    if not result.files and result.left == result.right:
        return MSG_SAME
    if not result.files:
        return f"{MSG_SAME} Os históricos são diferentes, mas o conteúdo é igual."
    return (
        f"{len(result.files)} arquivo(s) diferentes. "
        f"{result.only_left} commit(s) só em {left}; {result.only_right} commit(s) só em {right}."
    )


def _make_combo(parent: QWidget) -> QComboBox:
    combo = QComboBox(parent)
    combo.setEditable(True)
    combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
    combo.setMinimumWidth(220)
    return combo


def _fill_combo(combo: QComboBox, refs: list[RefChoice], value: str) -> None:
    combo.clear()
    combo.addItem("HEAD")
    for ref in refs:
        combo.addItem(ref.name)
        combo.setItemData(combo.count() - 1, ref.kind, Qt.ItemDataRole.ToolTipRole)
    combo.setCurrentText(value)


class CompareDialog(QDialog):
    def __init__(
        self,
        parent: QWidget | None,
        *,
        tasks: TaskRunner,
        tools: HistoryTools,
    ) -> None:
        super().__init__(parent)
        self._tasks = tasks
        self._tools = tools
        self._result: CompareResult | None = None
        self.setWindowTitle("Comparar referências")
        self.resize(1000, 600)

        self.left_combo = _make_combo(self)
        self.left_combo.setAccessibleName("Referência de origem")
        self.right_combo = _make_combo(self)
        self.right_combo.setAccessibleName("Referência de destino")
        self.swap_button = QPushButton("⇄ Trocar", self)
        self.swap_button.setToolTip("Inverte os dois lados")
        self.compare_button = QPushButton("Comparar", self)
        self.compare_button.setProperty("variant", "primary")
        self.compare_button.setDefault(True)
        self.summary = QLabel(MSG_TYPE_HINT, self)
        self.summary.setTextFormat(Qt.TextFormat.PlainText)
        self.summary.setWordWrap(True)
        self.summary.setProperty("role", "secondary")
        self.files = CommitFilesPanel(self)
        self.files.clear()
        self.diff_view = DiffView(MSG_PLACEHOLDER, self)
        self.diff_view.show_placeholder()

        top = QHBoxLayout()
        top.addWidget(QLabel("De:", self))
        top.addWidget(self.left_combo, 1)
        top.addWidget(self.swap_button)
        top.addWidget(QLabel("Para:", self))
        top.addWidget(self.right_combo, 1)
        top.addWidget(self.compare_button)
        splitter = QSplitter(Qt.Orientation.Horizontal, self)
        splitter.addWidget(self.files)
        splitter.addWidget(self.diff_view)
        splitter.setSizes([340, 660])
        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addWidget(self.summary)
        layout.addWidget(splitter, 1)

        self.compare_button.clicked.connect(lambda _c=False: self.compare())
        self.swap_button.clicked.connect(lambda _c=False: self.swap())
        self.files.row_selected.connect(self._load_diff)

    def set_refs(self, refs: list[RefChoice], left: str, right: str) -> None:
        """Refill the choices and reset the view (called each time the dialog opens)."""
        _fill_combo(self.left_combo, refs, left)
        _fill_combo(self.right_combo, refs, right)
        self._tasks.invalidate(KIND_COMPARE)
        self._tasks.invalidate(KIND_DIFF)
        self._result = None
        self.files.clear()
        self.diff_view.show_placeholder()
        self.summary.setText(MSG_TYPE_HINT)

    def swap(self) -> None:
        left, right = self.left_combo.currentText(), self.right_combo.currentText()
        self.left_combo.setCurrentText(right)
        self.right_combo.setCurrentText(left)

    def compare(self) -> None:
        left, right = self.left_combo.currentText().strip(), self.right_combo.currentText().strip()
        self.summary.setText(MSG_LOADING)
        self.files.clear()
        self.diff_view.show_placeholder()
        self._result = None

        def ok(result: CompareResult) -> None:
            self._on_result(result, left, right)

        self._tasks.read(KIND_COMPARE, lambda: self._tools.compare(left, right), ok, self._on_error)

    def _on_result(self, result: CompareResult, left: str, right: str) -> None:
        self._result = result
        self.summary.setText(summary_text(result, left, right))
        self.files.set_files(
            list(result.files), merge=False, select_row=0 if result.files else None
        )
        if result.files:
            self._load_diff(0)
        else:
            self.diff_view.show_info(summary_text(result, left, right))

    def _on_error(self, exc: Exception) -> None:
        self.summary.setText(error_text(exc))
        self.diff_view.show_error(error_text(exc))

    def _load_diff(self, row: int) -> None:
        result = self._result
        if result is None:
            return
        stat: FileStat | None = None
        if row > 0:
            if row > len(result.files):
                return
            stat = result.files[row - 1]
        self.diff_view.show_info("Carregando diff…")
        self._tasks.read(
            KIND_DIFF,
            lambda: self._tools.compare_diff(result.left, result.right, stat),
            self.diff_view.show_diff,
            lambda exc: self.diff_view.show_error(error_text(exc)),
        )
