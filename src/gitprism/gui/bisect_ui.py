"""Guided bisect: the dialog and the controller."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QAction, QGuiApplication
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from gitprism.git.bisect import BisectService, BisectState, Verdict
from gitprism.git.history_tools import HistoryTools, RefChoice
from gitprism.git.models import StatusSnapshot
from gitprism.gui import shortcuts
from gitprism.gui.tasks import TaskRunner

TIP_NO_COMMITS = "Faça o primeiro commit antes"
TIP_BUSY = "Aguarde a operação atual terminar"
MSG_HINT = (
    "O bisect procura o commit que introduziu um problema. Informe um commit onde o problema "
    "já existe (ruim) e um mais antigo onde ainda não existia (bom). O gitprism troca para "
    "commits do meio; teste cada um e responda aqui."
)
MSG_NEED_GOOD = "Informe o commit bom: um commit mais antigo, sem o problema."
_ICONS = {Verdict.GOOD: "✔", Verdict.BAD: "✖", Verdict.SKIP: "⤼"}


@dataclass(frozen=True)
class BisectView:
    """Everything the dialog needs to draw itself; read in a worker thread."""

    state: BisectState
    refs: list[RefChoice]
    block_reason: str | None


def progress_text(state: BisectState) -> str:
    current = state.current
    where = f"{current.short_hash}  {current.subject}" if current is not None else "?"
    first = f"Testando agora: {where}"
    if state.remaining is None:
        return first
    steps = f" (cerca de {state.steps} passo(s))" if state.steps is not None else ""
    return f"{first}\nFaltam ~{state.remaining} commit(s) a testar{steps}."


def result_text(state: BisectState) -> str:
    bad = state.first_bad
    if bad is None:
        return ""
    return f"O primeiro commit ruim é {bad.short_hash}: {bad.subject}"


class BisectDialog(QDialog):
    start_requested = Signal(str, str)  # bad, good
    mark_requested = Signal(str)  # Verdict value
    reset_requested = Signal()
    copy_requested = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Bisect guiado")
        self.resize(640, 520)
        self._state = BisectState(active=False)
        self._busy = False
        self._can_start = True
        hint = QLabel(MSG_HINT, self)
        hint.setWordWrap(True)
        hint.setProperty("role", "secondary")

        self.setup_box = QGroupBox("Nova busca", self)
        self.bad_combo = self._combo("Commit ruim (tem o problema)")
        self.good_combo = self._combo("Commit bom (ainda não tinha o problema)")
        self.start_button = QPushButton("▶ Iniciar busca", self)
        self.start_button.setProperty("variant", "primary")
        self.start_button.setToolTip("git bisect start <ruim> <bom>")
        self.start_reason = QLabel("", self)
        self.start_reason.setTextFormat(Qt.TextFormat.PlainText)
        self.start_reason.setWordWrap(True)
        self.start_reason.setProperty("role", "error")
        setup = QVBoxLayout(self.setup_box)
        for label, combo in (("Ruim:", self.bad_combo), ("Bom:", self.good_combo)):
            row = QHBoxLayout()
            row.addWidget(QLabel(label, self.setup_box))
            row.addWidget(combo, 1)
            setup.addLayout(row)
        setup.addWidget(self.start_reason)
        setup.addWidget(self.start_button)

        self.run_box = QGroupBox("Busca em andamento", self)
        self.progress = QLabel("", self.run_box)
        self.progress.setTextFormat(Qt.TextFormat.PlainText)
        self.progress.setWordWrap(True)
        self.result_label = QLabel("", self.run_box)
        self.result_label.setTextFormat(Qt.TextFormat.PlainText)
        self.result_label.setWordWrap(True)
        self.result_label.setProperty("role", "banner")
        self.good_button = QPushButton("✔ Está bom", self.run_box)
        self.good_button.setToolTip("Este commit ainda não tem o problema (git bisect good)")
        self.bad_button = QPushButton("✖ Está ruim", self.run_box)
        self.bad_button.setToolTip("Este commit já tem o problema (git bisect bad)")
        self.skip_button = QPushButton("⤼ Pular", self.run_box)
        self.skip_button.setToolTip("Não dá para testar este commit (git bisect skip)")
        self.marks = QListWidget(self.run_box)
        self.marks.setAccessibleName("Respostas dadas")
        self.copy_button = QPushButton("⧉ Copiar hash", self.run_box)
        self.reset_button = QPushButton("■ Encerrar busca", self.run_box)
        self.reset_button.setProperty("variant", "danger")
        answers = QHBoxLayout()
        for button in (self.good_button, self.bad_button, self.skip_button):
            answers.addWidget(button)
        end = QHBoxLayout()
        end.addWidget(self.copy_button)
        end.addStretch(1)
        end.addWidget(self.reset_button)
        running = QVBoxLayout(self.run_box)
        running.addWidget(self.progress)
        running.addWidget(self.result_label)
        running.addLayout(answers)
        running.addWidget(self.marks, 1)
        running.addLayout(end)

        self.close_button = QPushButton("Fechar", self)
        footer = QHBoxLayout()
        footer.addStretch(1)
        footer.addWidget(self.close_button)
        layout = QVBoxLayout(self)
        layout.addWidget(hint)
        layout.addWidget(self.setup_box)
        layout.addWidget(self.run_box, 1)
        layout.addLayout(footer)

        self.start_button.clicked.connect(lambda _c=False: self._start())
        self.good_button.clicked.connect(lambda _c=False: self.mark_requested.emit("good"))
        self.bad_button.clicked.connect(lambda _c=False: self.mark_requested.emit("bad"))
        self.skip_button.clicked.connect(lambda _c=False: self.mark_requested.emit("skip"))
        self.reset_button.clicked.connect(lambda _c=False: self.reset_requested.emit())
        self.copy_button.clicked.connect(lambda _c=False: self._copy())
        self.close_button.clicked.connect(lambda _c=False: self.close())
        self.set_view(BisectView(self._state, [], None))

    @property
    def state(self) -> BisectState:
        return self._state

    def _combo(self, name: str) -> QComboBox:
        combo = QComboBox(self)
        combo.setEditable(True)
        combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        combo.setMinimumWidth(260)
        combo.setAccessibleName(name)
        return combo

    def set_view(self, view: BisectView) -> None:
        self._state = view.state
        self._can_start = view.block_reason is None
        names = [ref.name for ref in view.refs]
        for combo, default in ((self.bad_combo, "HEAD"), (self.good_combo, "")):
            typed = combo.currentText()
            combo.clear()
            combo.addItems(["HEAD", *names])
            combo.setCurrentText(typed or default)
        self.start_reason.setText(view.block_reason or "")
        state = view.state
        self.setup_box.setVisible(not state.active)
        self.run_box.setVisible(state.active)
        self.progress.setVisible(not state.finished)
        self.result_label.setVisible(state.finished)
        self.result_label.setText(result_text(state))
        if state.active and not state.finished:
            self.progress.setText(progress_text(state))
        self.marks.clear()
        for mark in state.marks:
            self.marks.addItem(
                f"{_ICONS[mark.verdict]} {mark.verdict.label}: {mark.short_hash}  {mark.subject}"
            )
        back = f" e voltar a {state.original}" if state.original else ""
        self.reset_button.setText(f"■ Encerrar{back}")
        self._update()

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        self._update()

    def _update(self) -> None:
        ready = not self._busy
        answering = self._state.active and not self._state.finished
        self.start_button.setEnabled(ready and self._can_start)
        for button in (self.good_button, self.bad_button, self.skip_button):
            button.setEnabled(ready and answering)
        self.reset_button.setEnabled(ready and self._state.active)
        self.copy_button.setEnabled(self._state.finished)

    def _start(self) -> None:
        bad, good = self.bad_combo.currentText().strip(), self.good_combo.currentText().strip()
        if not good:
            self.start_reason.setText(MSG_NEED_GOOD)
            return
        self.start_requested.emit(bad, good)

    def _copy(self) -> None:
        if self._state.first_bad is not None:
            self.copy_requested.emit(self._state.first_bad.full_hash)


class BisectController(QObject):
    def __init__(
        self,
        parent: QWidget,
        *,
        service: BisectService,
        tools: HistoryTools,
        tasks: TaskRunner,
        write: Callable[..., bool],
        confirm: Callable[[str, str, str], bool],
        set_status: Callable[[str], None],
        report: Callable[[str, BaseException], None],
        snapshot: Callable[[], StatusSnapshot | None],
    ) -> None:
        super().__init__(parent)
        self._parent = parent
        self._service = service
        self._tools = tools
        self._tasks = tasks
        self._write = write
        self._confirm = confirm
        self._set_status = set_status
        self._report = report
        self._snapshot = snapshot
        self.dialog: BisectDialog | None = None
        self.action: QAction = shortcuts.make_action(parent, "bisect", "Bisect guiado…", self.open)
        self.update_state()

    def update_state(self) -> None:
        busy = self._tasks.write_busy
        snapshot = self._snapshot()
        no_commits = snapshot is not None and not snapshot.has_commits
        self.action.setEnabled(not no_commits)
        reason = TIP_NO_COMMITS if no_commits else TIP_BUSY if busy else None
        self.action.setToolTip(
            shortcuts.tooltip("bisect", reason) if reason else shortcuts.tooltip("bisect")
        )
        if self.dialog is not None:
            self.dialog.set_busy(busy)

    def open(self) -> BisectDialog | None:
        if not self.action.isEnabled():
            return None
        if self.dialog is None:
            dialog = BisectDialog(self._parent)
            dialog.start_requested.connect(self._start)
            dialog.mark_requested.connect(self._mark)
            dialog.reset_requested.connect(self._reset)
            dialog.copy_requested.connect(self._copy)
            dialog.finished.connect(lambda _r: self._forget(dialog))
            self.dialog = dialog
        self.dialog.show()
        self.dialog.raise_()
        self.dialog.set_busy(self._tasks.write_busy)
        self.reload()
        return self.dialog

    def _forget(self, dialog: BisectDialog) -> None:
        if self.dialog is dialog:
            self.dialog = None
        dialog.deleteLater()

    def _read_view(self) -> BisectView:
        state = self._service.state()
        refs = self._tools.list_refs()
        reason = None if state.active else self._service.block_reason()
        return BisectView(state, refs, reason)

    def reload(self) -> None:
        def show(view: BisectView) -> None:
            if self.dialog is not None:
                self.dialog.set_view(view)

        self._tasks.read(
            "bisect_view",
            self._read_view,
            show,
            lambda exc: self._report("Falha ao ler o bisect", exc),
        )

    def _after(self, message: Callable[[BisectState], str]) -> Callable[[object], None]:
        def done(value: object) -> None:
            if isinstance(value, BisectState):
                self._set_status(message(value))
            self.reload()

        return done

    def _start(self, bad: str, good: str) -> None:
        self._write(
            "iniciar bisect",
            lambda: self._service.start(bad, good),
            self._after(lambda s: "Bisect iniciado. " + progress_text(s).splitlines()[0]),
            label="iniciar bisect",
        )

    def _mark(self, verdict: str) -> None:
        value = Verdict(verdict)

        def message(state: BisectState) -> str:
            if state.finished:
                return result_text(state)
            return f"Marcado como {value.label}. " + progress_text(state).splitlines()[0]

        self._write(
            f"bisect {value.value}",
            lambda: self._service.mark(value),
            self._after(message),
            label=f"bisect {value.value}",
        )

    def _reset(self) -> None:
        original = self.dialog.state.original if self.dialog is not None else None
        where = f" para {original}" if original else ""
        question = f"Encerrar a busca e voltar{where}? O que já foi respondido será descartado."
        if not self._confirm(question, "Encerrar", "Cancelar"):
            return
        self._write(
            "encerrar bisect",
            self._service.reset,
            self._after(lambda _s: "Bisect encerrado"),
            label="encerrar bisect",
        )

    def _copy(self, full_hash: str) -> None:
        QGuiApplication.clipboard().setText(full_hash)
        self._set_status(f"Hash {full_hash[:7]} copiado")
