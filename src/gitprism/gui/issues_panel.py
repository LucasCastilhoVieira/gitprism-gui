"""Issues tab: list on the left, the full issue (like on GitHub/GitLab) on the right."""

from __future__ import annotations

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QBrush, QColor, QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTextBrowser,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from gitprism.gui.appearance import appearance, current_theme
from gitprism.gui.issue_render import Palette, issue_html
from gitprism.gui.search_edit import SearchLineEdit
from gitprism.hosting.client import Comment, Issue, IssueState

HEADERS = ("", "Título", "Autor", "Atualizada", "Com.")
STATES = (
    (IssueState.OPEN, "● Abertas"),
    (IssueState.CLOSED, "✔ Fechadas"),
    (IssueState.ALL, "Todas"),
)
MSG_SELECT = "Selecione uma issue para ver o conteúdo completo."
MSG_LOADING = "Carregando issues…"
MSG_EMPTY = "Nenhuma issue {state}."
STATE_WORDS = {
    IssueState.OPEN: "aberta",
    IssueState.CLOSED: "fechada",
    IssueState.ALL: "encontrada",
}
_ISSUE_ROLE = Qt.ItemDataRole.UserRole


def matches(issue: Issue, query: str) -> bool:
    """Case-insensitive match on number, title, author and labels."""
    text = query.strip().lower().lstrip("#")
    if not text:
        return True
    haystack = " ".join([str(issue.number), issue.title, issue.author, *issue.labels]).lower()
    return text in haystack


class IssuesPanel(QWidget):
    state_changed = Signal(object)  # IssueState
    refresh_requested = Signal()
    more_requested = Signal()
    token_requested = Signal()
    issue_selected = Signal(object)  # Issue | None

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._issues: list[Issue] = []
        self._state = IssueState.OPEN
        self._base_url = ""
        self._shown: tuple[Issue, list[Comment] | None, str] | None = None

        self.state_buttons: dict[IssueState, QToolButton] = {}
        group = QButtonGroup(self)
        group.setExclusive(True)
        bar = QHBoxLayout()
        bar.setContentsMargins(4, 4, 4, 4)
        for state, text in STATES:
            button = QToolButton(self)
            button.setText(text)
            button.setCheckable(True)
            button.setChecked(state is self._state)
            button.setAccessibleName(f"Issues {text.lstrip('●✔ ').lower()}")
            group.addButton(button)
            self.state_buttons[state] = button
            bar.addWidget(button)
            button.clicked.connect(lambda _c=False, s=state: self._on_state(s))
        self.filter_edit = SearchLineEdit(self)
        self.filter_edit.setPlaceholderText("Filtrar por número, título, autor ou label…")
        self.filter_edit.setAccessibleName("Filtrar issues")
        bar.addWidget(self.filter_edit, 1)
        self.refresh_button = QPushButton("↻ Atualizar", self)
        self.token_button = QPushButton("🔑 Token…", self)
        self.token_button.setToolTip("Configurar a chave de acesso (fica só neste computador)")
        self.browser_button = QPushButton("↗ Abrir no navegador", self)
        self.browser_button.setEnabled(False)
        for action_button in (self.refresh_button, self.token_button, self.browser_button):
            bar.addWidget(action_button)

        self.repo_label = QLabel("", self)
        self.repo_label.setTextFormat(Qt.TextFormat.PlainText)
        self.repo_label.setProperty("role", "secondary")

        self.table = QTableWidget(0, len(HEADERS), self)
        self.table.setHorizontalHeaderLabels(list(HEADERS))
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.verticalHeader().setVisible(False)
        self.table.setShowGrid(False)
        self.table.setAccessibleName("Lista de issues")
        header = self.table.horizontalHeader()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        for column in (2, 3, 4):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        self.message = QLabel(MSG_LOADING, self)
        self.message.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.message.setWordWrap(True)
        self.message.setTextFormat(Qt.TextFormat.PlainText)
        self.stack = QStackedWidget(self)
        self.stack.addWidget(self.table)
        self.stack.addWidget(self.message)
        self.stack.setCurrentWidget(self.message)
        self.more_button = QPushButton("Carregar mais", self)
        self.more_button.setVisible(False)
        self.footer = QLabel("", self)
        self.footer.setTextFormat(Qt.TextFormat.PlainText)
        self.footer.setProperty("role", "secondary")

        left = QWidget(self)
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.addWidget(self.stack, 1)
        left_layout.addWidget(self.footer)
        left_layout.addWidget(self.more_button)

        self.detail = QTextBrowser(self)
        self.detail.setOpenLinks(False)
        self.detail.setAccessibleName("Conteúdo da issue")
        self.detail.setPlaceholderText(MSG_SELECT)
        self.detail.setReadOnly(True)
        splitter = QSplitter(Qt.Orientation.Horizontal, self)
        splitter.addWidget(left)
        splitter.addWidget(self.detail)
        splitter.setSizes([420, 680])
        self.splitter = splitter

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(bar)
        layout.addWidget(self.repo_label)
        layout.addWidget(splitter, 1)

        self.table.itemSelectionChanged.connect(self._on_selection)
        self.refresh_button.clicked.connect(lambda _c=False: self.refresh_requested.emit())
        self.token_button.clicked.connect(lambda _c=False: self.token_requested.emit())
        self.more_button.clicked.connect(lambda _c=False: self.more_requested.emit())
        self.browser_button.clicked.connect(lambda _c=False: self.open_in_browser())
        self.filter_edit.textChanged.connect(lambda _t: self._apply_filter())
        self.filter_edit.escape_pressed.connect(self.filter_edit.clear)
        self.detail.anchorClicked.connect(self._on_link)
        appearance().changed.connect(self._recolor)

    @property
    def state(self) -> IssueState:
        return self._state

    def current_issue(self) -> Issue | None:
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return None
        item = self.table.item(rows[0].row(), 0)
        value = item.data(_ISSUE_ROLE) if item is not None else None
        return value if isinstance(value, Issue) else None

    def visible_numbers(self) -> list[int]:
        return [
            issue.number
            for row, issue in enumerate(self._issues)
            if not self.table.isRowHidden(row)
        ]

    def focus_filter(self) -> None:
        self.filter_edit.setFocus()
        self.filter_edit.selectAll()

    def _on_state(self, state: IssueState) -> None:
        if state is not self._state:
            self._state = state
            self.state_changed.emit(state)

    def set_loading(self, text: str = MSG_LOADING) -> None:
        self.show_message(text)
        self.more_button.setVisible(False)

    def show_message(self, text: str) -> None:
        self.message.setText(text)
        self.stack.setCurrentWidget(self.message)
        self.footer.setText("")
        self.more_button.setVisible(False)
        self._shown = None
        self.detail.clear()
        self.browser_button.setEnabled(False)

    def set_repo_info(self, text: str) -> None:
        self.repo_label.setText(text)

    def set_issues(self, issues: list[Issue], *, has_more: bool, append: bool = False) -> None:
        """Replace the list (or add a page to it)."""
        previous = self.current_issue()
        self.table.blockSignals(True)
        self._issues = [*self._issues, *issues] if append else list(issues)
        self.table.setRowCount(len(self._issues))
        for row, issue in enumerate(self._issues):
            self._fill_row(row, issue)
        self.table.blockSignals(False)
        self.more_button.setVisible(has_more)
        if not self._issues:
            self.show_message(MSG_EMPTY.format(state=STATE_WORDS[self._state]))
            return
        self.stack.setCurrentWidget(self.table)
        self.footer.setText(f"{len(self._issues)} issue(s) carregadas")
        self._apply_filter()
        if previous is not None:
            for row, issue in enumerate(self._issues):
                if issue.number == previous.number and not self.table.isRowHidden(row):
                    self.table.blockSignals(True)
                    self.table.selectRow(row)
                    self.table.blockSignals(False)
                    break

    def _fill_row(self, row: int, issue: Issue) -> None:
        cells = (
            "● " if issue.state == "open" else "✔ ",
            f"{issue.title}   #{issue.number}",
            issue.author,
            issue.updated,
            str(issue.comments) if issue.comments else "",
        )
        for column, text in enumerate(cells):
            item = QTableWidgetItem(text)
            item.setData(_ISSUE_ROLE, issue)
            if column == 0:
                item.setForeground(QBrush(QColor(self._state_color(issue))))
            if column == 1:
                item.setToolTip(", ".join(issue.labels) or issue.title)
            if column == 4:
                item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.table.setItem(row, column, item)

    @staticmethod
    def _state_color(issue: Issue) -> str:
        theme = current_theme()
        return theme.status_color("A" if issue.state == "open" else "R")

    def _recolor(self) -> None:
        for row, issue in enumerate(self._issues):
            item = self.table.item(row, 0)
            if item is not None:
                item.setForeground(QBrush(QColor(self._state_color(issue))))
        if self._shown is not None:
            issue, comments, note = self._shown
            self.show_issue(issue, comments, comments_note=note)

    def _apply_filter(self) -> None:
        query = self.filter_edit.text()
        for row, issue in enumerate(self._issues):
            self.table.setRowHidden(row, not matches(issue, query))
        if query.strip():
            shown = len(self.visible_numbers())
            self.footer.setText(f"{shown} de {len(self._issues)} issue(s)")
        elif self._issues:
            self.footer.setText(f"{len(self._issues)} issue(s) carregadas")

    def _on_selection(self) -> None:
        issue = self.current_issue()
        self.browser_button.setEnabled(issue is not None and bool(issue.url))
        if issue is None:
            self._shown = None
            self.detail.clear()
        self.issue_selected.emit(issue)

    def set_base_url(self, url: str) -> None:
        """Web URL of the repository, used to resolve relative links and uploads."""
        self._base_url = url

    def show_issue(
        self, issue: Issue, comments: list[Comment] | None, *, comments_note: str = ""
    ) -> None:
        """Render the whole issue. `comments` None = still loading."""
        same = self._shown is not None and self._shown[0].number == issue.number
        self._shown = (issue, comments, comments_note)
        scroll = self.detail.verticalScrollBar().value() if same else 0
        self.detail.setHtml(
            issue_html(
                issue,
                comments,
                base_url=self._base_url,
                palette=self.palette_for_theme(),
                comments_note=comments_note,
            )
        )
        self.detail.verticalScrollBar().setValue(scroll)

    @staticmethod
    def palette_for_theme() -> Palette:
        t = current_theme()
        return Palette(
            text=t.text,
            muted=t.text_secondary,
            border=t.border,
            card_header=t.panel_alt,
            card=t.panel,
            code_bg=t.panel_alt if not t.dark else "#2b2b2f",
            link=t.focus,
        )

    def shown_html(self) -> str:
        return self.detail.toHtml()

    def open_in_browser(self) -> None:
        issue = self.current_issue()
        if issue is not None:
            self._open_url(issue.url)

    def _on_link(self, url: QUrl) -> None:
        self._open_url(url.toString())

    @staticmethod
    def _open_url(url: str) -> bool:
        target = QUrl(url)
        if target.scheme() not in ("https", "http"):
            return False
        return QDesktopServices.openUrl(target)
