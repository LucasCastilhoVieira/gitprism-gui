"""Repositories tab: recent repositories, with their current branch, to switch to."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from gitprism.git.runner import GitRunner, locate_git
from gitprism.gui.search_edit import SearchLineEdit

HEADERS = ("Repositório", "Branch", "Pasta")
MSG_EMPTY = "Nenhum repositório recente. Use “Abrir outra pasta…” para escolher um."
MSG_HINT = "Clique duas vezes (ou em Abrir) para trocar o repositório desta janela."
MSG_MISSING = "pasta não existe mais"
MSG_NOT_REPO = "não é mais um repositório"
MSG_NO_MATCH = "Nenhum repositório com “{text}”. Esc limpa a busca."


def repo_matches(repo: RepoInfo, query: str) -> bool:
    """Case-insensitive match on name, branch and folder."""
    text = query.strip().lower()
    return not text or text in f"{repo.name}\n{repo.branch}\n{repo.path}".lower()


_PATH_ROLE = Qt.ItemDataRole.UserRole


@dataclass(frozen=True)
class RepoInfo:
    path: str
    branch: str  # "" when unknown
    problem: str = ""

    @property
    def name(self) -> str:
        return Path(self.path).name or self.path


def read_repo_info(paths: list[str]) -> list[RepoInfo]:
    """Current branch of each repository (runs git; call it off the GUI thread)."""
    try:
        git = locate_git()
    except Exception:  # noqa: BLE001 - no git: show the list without branches
        return [RepoInfo(p, "") for p in paths]
    result: list[RepoInfo] = []
    for path in paths:
        folder = Path(path)
        if not folder.is_dir():
            result.append(RepoInfo(path, "", MSG_MISSING))
            continue
        try:
            runner = GitRunner(git, folder)
            inside = runner.run(["rev-parse", "--is-inside-work-tree"], ok_codes=(0, 128))
            if inside.stdout.strip() != "true":
                result.append(RepoInfo(path, "", MSG_NOT_REPO))
                continue
            branch = runner.run(["branch", "--show-current"]).stdout.strip()
            if not branch:
                short = runner.run(["rev-parse", "--short", "HEAD"], ok_codes=(0, 128))
                branch = f"HEAD desanexado ({short.stdout.strip()})" if short.stdout else ""
            result.append(RepoInfo(path, branch))
        except Exception:  # noqa: BLE001 - one broken repository must not hide the others
            result.append(RepoInfo(path, ""))
    return result


class ReposPanel(QWidget):
    open_requested = Signal(str)
    browse_requested = Signal()
    remove_requested = Signal(str)
    clear_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._current = ""
        self._repos: list[RepoInfo] = []
        self.filter_edit = SearchLineEdit(self)
        self.filter_edit.setPlaceholderText("Buscar por nome, branch ou pasta…")
        self.filter_edit.setAccessibleName("Buscar repositórios")
        self.filter_info = QLabel("", self)
        self.filter_info.setTextFormat(Qt.TextFormat.PlainText)
        self.filter_info.setProperty("role", "secondary")
        self.title = QLabel("Repositórios recentes", self)
        font = QFont(self.title.font())
        font.setBold(True)
        font.setPointSizeF(font.pointSizeF() * 1.15)
        self.title.setFont(font)
        self.hint = QLabel(MSG_HINT, self)
        self.hint.setProperty("role", "secondary")
        self.hint.setTextFormat(Qt.TextFormat.PlainText)
        self.table = QTableWidget(0, len(HEADERS), self)
        self.table.setHorizontalHeaderLabels(list(HEADERS))
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.verticalHeader().setVisible(False)
        self.table.setShowGrid(False)
        self.table.setAccessibleName("Repositórios recentes")
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.empty = QLabel(MSG_EMPTY, self)
        self.empty.setProperty("role", "secondary")
        self.empty.setTextFormat(Qt.TextFormat.PlainText)
        self.empty.setVisible(False)

        self.open_button = QPushButton("↪ Abrir", self)
        self.open_button.setProperty("variant", "primary")
        self.open_button.setToolTip("Trocar esta janela para o repositório selecionado")
        self.browse_button = QPushButton("📁 Abrir outra pasta…", self)
        self.remove_button = QPushButton("Remover da lista", self)
        self.remove_button.setToolTip("Só tira da lista; a pasta não é apagada")
        self.clear_button = QPushButton("Limpar a lista", self)
        buttons = QHBoxLayout()
        for button in (self.open_button, self.browse_button, self.remove_button):
            buttons.addWidget(button)
        buttons.addStretch(1)
        buttons.addWidget(self.clear_button)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.addWidget(self.title)
        layout.addWidget(self.hint)
        layout.addWidget(self.filter_edit)
        layout.addWidget(self.filter_info)
        layout.addWidget(self.table, 1)
        layout.addWidget(self.empty)
        layout.addLayout(buttons)

        self.table.itemSelectionChanged.connect(self._update)
        self.filter_edit.textChanged.connect(lambda _t: self._apply_filter())
        self.filter_edit.escape_pressed.connect(self.filter_edit.clear)
        self.filter_edit.next_requested.connect(self._open_first_match)
        self.table.itemDoubleClicked.connect(lambda _i: self._emit_open())
        self.open_button.clicked.connect(lambda _c=False: self._emit_open())
        self.browse_button.clicked.connect(lambda _c=False: self.browse_requested.emit())
        self.remove_button.clicked.connect(lambda _c=False: self._emit_remove())
        self.clear_button.clicked.connect(lambda _c=False: self.clear_requested.emit())
        self._update()

    def focus_filter(self) -> None:
        self.filter_edit.setFocus()
        self.filter_edit.selectAll()

    def visible_paths(self) -> list[str]:
        return [p for row, p in enumerate(self.paths()) if not self.table.isRowHidden(row)]

    def _apply_filter(self) -> None:
        query = self.filter_edit.text()
        shown = 0
        for row, repo in enumerate(self._repos):
            hidden = not repo_matches(repo, query)
            self.table.setRowHidden(row, hidden)
            shown += 0 if hidden else 1
        selected = self.selected_path()
        if selected is not None and selected not in self.visible_paths():
            self.table.clearSelection()
        if not query.strip():
            self.filter_info.setText("")
        elif shown:
            self.filter_info.setText(f"{shown} de {len(self._repos)} repositório(s)")
        else:
            self.filter_info.setText(MSG_NO_MATCH.format(text=query.strip()))
        self._update()

    def _open_first_match(self) -> None:
        """Enter in the search field: select the first match (and open it if it is the only one)."""
        visible = self.visible_paths()
        if not visible:
            return
        self.table.selectRow(self.paths().index(visible[0]))
        if len(visible) == 1:
            self._emit_open()
        else:
            self.table.setFocus()

    def selected_path(self) -> str | None:
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return None
        item = self.table.item(rows[0].row(), 0)
        value = item.data(_PATH_ROLE) if item is not None else None
        return value if isinstance(value, str) else None

    def paths(self) -> list[str]:
        out = []
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if item is not None:
                out.append(str(item.data(_PATH_ROLE)))
        return out

    def set_repos(self, repos: list[RepoInfo], current: str) -> None:
        keep = self.selected_path()
        self._current = current
        self._repos = list(repos)
        self.table.setRowCount(len(repos))
        bold = QFont(self.table.font())
        bold.setBold(True)
        for row, repo in enumerate(repos):
            is_current = repo.path == current
            name = f"● {repo.name}  (atual)" if is_current else repo.name
            branch = repo.problem or (f"⎇ {repo.branch}" if repo.branch else "")
            for column, text in enumerate((name, branch, repo.path)):
                item = QTableWidgetItem(text)
                item.setData(_PATH_ROLE, repo.path)
                item.setToolTip(repo.path)
                if is_current:
                    item.setFont(bold)
                if repo.problem and column == 1:
                    item.setForeground(self.palette().placeholderText())
                self.table.setItem(row, column, item)
            if repo.path == keep:
                self.table.selectRow(row)
        self.empty.setVisible(not repos)
        self.clear_button.setEnabled(bool(repos))
        self._apply_filter()

    def _update(self) -> None:
        path = self.selected_path()
        self.open_button.setEnabled(path is not None and path != self._current)
        self.remove_button.setEnabled(path is not None and path != self._current)

    def _emit_open(self) -> None:
        path = self.selected_path()
        if path is not None and path != self._current:
            self.open_requested.emit(path)

    def _emit_remove(self) -> None:
        path = self.selected_path()
        if path is not None:
            self.remove_requested.emit(path)
