"""Cherry-pick dialog: source, target and one commit or a range (Shift+click)."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from gitprism.git.integration import IntegrationService, PickCommit
from gitprism.gui.state import error_text
from gitprism.gui.tasks import TaskRunner

HEADERS = ("Hash", "Assunto", "Autor", "Data")
MSG_HINT = "Clique em um commit, ou Shift+clique para um intervalo (Ctrl+clique soma commits)."
MSG_LOADING = "Carregando commits…"
MSG_NONE = "Nenhum commit de {src} que falte em {dst}."
MSG_SAME = "Origem e destino precisam ser branches diferentes."
MSG_ONE_BRANCH = "É preciso ter pelo menos duas branches para fazer cherry-pick."
MSG_SELECT = "Selecione ao menos um commit."
MSG_MERGE = "{short} é um commit de merge: cherry-pick de merge não é suportado."
KIND = "pick_candidates"


def selection_summary(commits: list[PickCommit], target: str) -> str:
    if len(commits) == 1:
        return f"1 commit será aplicado em {target}: {commits[0].short_hash} {commits[0].subject}"
    return (
        f"{len(commits)} commits serão aplicados em {target}, do mais antigo "
        f"({commits[0].short_hash}) ao mais novo ({commits[-1].short_hash})."
    )


class CherryPickDialog(QDialog):
    """Pick commits from one branch to apply on another."""

    submitted = Signal(str, list)  # target, commits oldest first

    def __init__(
        self,
        parent: QWidget | None,
        *,
        tasks: TaskRunner,
        integration: IntegrationService,
        branches: list[str],
        current: str | None,
        preselect: str | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Cherry-pick")
        self.resize(820, 520)
        self._tasks = tasks
        self._integration = integration
        self._commits: list[PickCommit] = []
        self._preselect = preselect
        self.read_error: Callable[[str], None] | None = None

        self.source = QComboBox(self)
        self.target = QComboBox(self)
        self.source.addItems(branches)
        self.target.addItems(branches)
        if current in branches:
            self.source.setCurrentText(current)
        others = [b for b in branches if b != self.source.currentText()]
        if others:
            self.target.setCurrentText(others[0])
        self.source.setAccessibleName("Branch de origem")
        self.target.setAccessibleName("Branch de destino")

        self.table = QTableWidget(0, len(HEADERS), self)
        self.table.setHorizontalHeaderLabels(list(HEADERS))
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.verticalHeader().setVisible(False)
        self.table.setAccessibleName("Commits disponíveis")
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)

        self.hint = QLabel(MSG_HINT, self)
        self.hint.setProperty("role", "secondary")
        self.summary = QLabel("", self)
        self.summary.setTextFormat(Qt.TextFormat.PlainText)
        self.summary.setWordWrap(True)
        self.cancel_button = QPushButton("Cancelar", self)
        self.apply_button = QPushButton("Aplicar cherry-pick", self)
        self.apply_button.setProperty("variant", "primary")
        self.apply_button.setDefault(True)

        form = QFormLayout()
        form.addRow("Pegar commits de:", self.source)
        form.addRow("Aplicar na branch:", self.target)
        buttons = QHBoxLayout()
        buttons.addWidget(self.summary, 1)
        buttons.addWidget(self.cancel_button)
        buttons.addWidget(self.apply_button)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.hint)
        layout.addWidget(self.table, 1)
        layout.addLayout(buttons)

        self.source.currentTextChanged.connect(lambda _t: self.reload())
        self.target.currentTextChanged.connect(lambda _t: self.reload())
        self.table.itemSelectionChanged.connect(self._update)
        self.cancel_button.clicked.connect(lambda _c=False: self.reject())
        self.apply_button.clicked.connect(lambda _c=False: self.submit())
        if len(branches) < 2:
            self._set_message(MSG_ONE_BRANCH)
        else:
            self.reload()

    @property
    def commits(self) -> list[PickCommit]:
        return self._commits

    def selected_commits(self) -> list[PickCommit]:
        """Selected commits oldest first (application order)."""
        rows = sorted({index.row() for index in self.table.selectionModel().selectedRows()})
        return [self._commits[r] for r in reversed(rows) if 0 <= r < len(self._commits)]

    def select_rows(self, rows: list[int]) -> None:
        self.table.clearSelection()
        model = self.table.selectionModel()
        for row in rows:
            index = self.table.model().index(row, 0)
            model.select(
                index,
                model.SelectionFlag.Select | model.SelectionFlag.Rows,
            )
        self._update()

    def reload(self) -> None:
        src, dst = self.source.currentText(), self.target.currentText()
        self._commits = []
        self.table.setRowCount(0)
        if not src or not dst:
            return
        if src == dst:
            self._set_message(MSG_SAME)
            return
        self._set_message(MSG_LOADING)
        self._tasks.read(
            KIND,
            lambda: self._integration.pick_candidates(src, dst),
            lambda commits: self._on_loaded(src, dst, commits),
            self._on_error,
        )

    def _on_loaded(self, src: str, dst: str, commits: list[PickCommit]) -> None:
        if (src, dst) != (self.source.currentText(), self.target.currentText()):
            return
        self._commits = commits
        self.table.setRowCount(len(commits))
        for row, commit in enumerate(commits):
            values = (commit.short_hash, commit.subject, commit.author, commit.relative_date)
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setToolTip(commit.full_hash if column == 0 else value)
                self.table.setItem(row, column, item)
            subject = self.table.item(row, 1)
            if commit.parents > 1 and subject is not None:
                subject.setText(f"⚠ (merge) {commit.subject}")
        if not commits:
            self._set_message(MSG_NONE.format(src=src, dst=dst))
            return
        preselected = [i for i, c in enumerate(commits) if c.full_hash == self._preselect]
        self._preselect = None
        self.select_rows(preselected or [0])

    def _on_error(self, exc: Exception) -> None:
        self._set_message(error_text(exc))
        if self.read_error is not None:
            self.read_error(error_text(exc))

    def _set_message(self, text: str) -> None:
        self.summary.setText(text)
        self.apply_button.setEnabled(False)

    def block_reason(self) -> str | None:
        if self.source.currentText() == self.target.currentText():
            return MSG_SAME
        selected = self.selected_commits()
        if not selected:
            return MSG_SELECT
        merge = next((c for c in selected if c.parents > 1), None)
        if merge is not None:
            return MSG_MERGE.format(short=merge.short_hash)
        return None

    def _update(self) -> None:
        if not self._commits:
            return
        reason = self.block_reason()
        if reason is None:
            target = self.target.currentText()
            self.summary.setText(selection_summary(self.selected_commits(), target))
        else:
            self.summary.setText(reason)
        self.apply_button.setEnabled(reason is None)

    def submit(self) -> None:
        if self.block_reason() is not None:
            return
        self.submitted.emit(self.target.currentText(), self.selected_commits())
