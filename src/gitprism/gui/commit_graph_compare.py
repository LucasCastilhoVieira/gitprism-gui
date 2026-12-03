"""Compare bar of the graph tab: pick two branches and see how they split."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from gitprism.git.history_tools import Divergence

MSG_PICK = "Escolha duas branches (ou digite um hash) e clique em Comparar."
MSG_COMPARING = "Comparando…"
MSG_SAME = "As duas apontam para o mesmo commit."
MSG_UNRELATED = "sem base comum (históricos independentes)"


def _plural(count: int) -> str:
    return "1 commit" if count == 1 else f"{count} commits"


def divergence_text(result: Divergence, left: str, right: str, base_subject: str | None) -> str:
    """One line summary, e.g. `main: 3 commits só nela · feature: 5 · base comum abc1234 …`."""
    if result.left == result.right:
        return MSG_SAME
    parts = [
        f"A ({left}): {_plural(result.left_count)} só nela",
        f"B ({right}): {_plural(result.right_count)} só nela",
    ]
    if result.base is None:
        parts.append(MSG_UNRELATED)
    else:
        subject = f" “{base_subject}”" if base_subject else ""
        parts.append(f"base comum {result.base[:7]}{subject}")
    if result.left_count == 0 and result.right_count:
        parts.append(f"{left} está atrás: dá para avançar sem conflito (fast-forward)")
    elif result.right_count == 0 and result.left_count:
        parts.append(f"{right} está atrás: dá para avançar sem conflito (fast-forward)")
    return "  ·  ".join(parts)


def _combo(parent: QWidget, name: str) -> QComboBox:
    combo = QComboBox(parent)
    combo.setEditable(True)
    combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
    combo.setMinimumWidth(200)
    combo.setAccessibleName(name)
    return combo


class CompareBar(QWidget):
    """A ⇄ B pickers, the summary and the buttons; hidden until the user turns it on."""

    compare_requested = Signal(str, str)
    files_requested = Signal(str, str)
    cleared = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ActionBar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.left = _combo(self, "Branch A")
        self.right = _combo(self, "Branch B")
        self.swap_button = QPushButton("⇄", self)
        self.swap_button.setToolTip("Trocar A e B")
        self.swap_button.setFixedWidth(36)
        self.compare_button = QPushButton("Comparar", self)
        self.compare_button.setProperty("variant", "primary")
        self.files_button = QPushButton("Arquivos diferentes…", self)
        self.files_button.setToolTip("Abre a lista de arquivos e o diff entre A e B")
        self.files_button.setEnabled(False)
        self.clear_button = QPushButton("✕ Limpar", self)
        self.clear_button.setToolTip("Tira o destaque da comparação")
        self.summary = QLabel(MSG_PICK, self)
        self.summary.setTextFormat(Qt.TextFormat.PlainText)
        self.summary.setWordWrap(True)
        self.summary.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.key = QLabel(self)
        self.key.setTextFormat(Qt.TextFormat.RichText)
        self.key.setProperty("role", "secondary")

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(QLabel("A:", self))
        row.addWidget(self.left, 1)
        row.addWidget(self.swap_button)
        row.addWidget(QLabel("B:", self))
        row.addWidget(self.right, 1)
        row.addWidget(self.compare_button)
        row.addWidget(self.files_button)
        row.addWidget(self.clear_button)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 4, 6, 4)
        layout.setSpacing(2)
        layout.addLayout(row)
        layout.addWidget(self.summary)
        layout.addWidget(self.key)

        self.swap_button.clicked.connect(lambda _c=False: self.swap())
        self.compare_button.clicked.connect(lambda _c=False: self.submit())
        self.files_button.clicked.connect(
            lambda _c=False: self.files_requested.emit(self.left_text(), self.right_text())
        )
        self.clear_button.clicked.connect(lambda _c=False: self.cleared.emit())
        for combo in (self.left, self.right):
            edit = combo.lineEdit()
            if edit is not None:
                edit.returnPressed.connect(self.submit)

    def left_text(self) -> str:
        return self.left.currentText().strip()

    def right_text(self) -> str:
        return self.right.currentText().strip()

    def set_choices(self, names: list[str], left: str, right: str) -> None:
        """Fill both pickers, keeping what the user had chosen when it still exists."""
        keep = (self.left_text() or left, self.right_text() or right)
        for combo, value in zip((self.left, self.right), keep, strict=True):
            combo.blockSignals(True)
            combo.clear()
            combo.addItems(names)
            combo.setCurrentText(value)
            combo.blockSignals(False)

    def set_side(self, side: str, value: str) -> None:
        (self.left if side == "A" else self.right).setCurrentText(value)

    def swap(self) -> None:
        left, right = self.left_text(), self.right_text()
        self.left.setCurrentText(right)
        self.right.setCurrentText(left)
        if left and right:
            self.submit()

    def submit(self) -> None:
        left, right = self.left_text(), self.right_text()
        if not left or not right:
            self.summary.setText(MSG_PICK)
            return
        self.summary.setText(MSG_COMPARING)
        self.files_button.setEnabled(False)
        self.compare_requested.emit(left, right)

    def show_result(self, text: str, colors: tuple[str, str, str]) -> None:
        self.summary.setText(text)
        self.files_button.setEnabled(True)
        a, b, base = colors
        self.key.setText(
            f'<span style="color:{a}">●</span> só em A &nbsp; '
            f'<span style="color:{b}">●</span> só em B &nbsp; '
            f'<span style="color:{base}">◆</span> base comum &nbsp; '
            "(os demais ficam apagados; commits fora dos carregados não aparecem)"
        )

    def show_error(self, text: str) -> None:
        self.summary.setText(text)
        self.files_button.setEnabled(False)
        self.key.setText("")

    def reset(self) -> None:
        self.summary.setText(MSG_PICK)
        self.files_button.setEnabled(False)
        self.key.setText("")
