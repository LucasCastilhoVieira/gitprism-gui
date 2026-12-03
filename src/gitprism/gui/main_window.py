"""gitprism main window."""

from __future__ import annotations

import sys
import time
import traceback
from collections.abc import Callable
from pathlib import Path
from typing import ClassVar

from PySide6.QtCore import QCoreApplication, QEvent, Qt, QThreadPool, QTimer, Slot
from PySide6.QtGui import QAction, QActionGroup, QCloseEvent
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QStatusBar,
    QTabWidget,
    QToolBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from gitprism.git.amend import AmendService
from gitprism.git.bisect import BisectService
from gitprism.git.changes import ChangeService
from gitprism.git.conflicts import ConflictService
from gitprism.git.history_tools import HistoryTools
from gitprism.git.identity import IdentityService
from gitprism.git.integration import IntegrationService
from gitprism.git.models import Branch, DiffResult, FileChange, Group, StatusSnapshot
from gitprism.git.patching import PatchService
from gitprism.git.rebase import RebaseService
from gitprism.git.service import GitService
from gitprism.gui import dialogs, shortcuts
from gitprism.gui.action_bars import action_bar, action_button
from gitprism.gui.amend_ui import AmendController
from gitprism.gui.appearance import MODE_LABELS, MODE_SHORT, MODES, appearance
from gitprism.gui.auto_refresh import AutoRefresher
from gitprism.gui.bisect_ui import BisectController
from gitprism.gui.changes_ui import ChangesController
from gitprism.gui.commit_graph_panel import CommitGraphPanel
from gitprism.gui.commit_graph_ui import CommitGraphController
from gitprism.gui.conflict_ui import ConflictController
from gitprism.gui.daily_actions import DailyActions
from gitprism.gui.dialogs import NewBranchDialog
from gitprism.gui.diff_format import MSG_LOADING, MSG_NO_SELECTION
from gitprism.gui.diff_search import DiffPane, DiffSearchBar
from gitprism.gui.edit_ui import EditController
from gitprism.gui.files_panel import FilesPanel
from gitprism.gui.history_controller import HistoryController
from gitprism.gui.history_panel import HistoryPanel
from gitprism.gui.history_tools_ui import HistoryToolsController
from gitprism.gui.hunk_ui import HunkController
from gitprism.gui.identity_ui import IdentityController
from gitprism.gui.integration_ui import IntegrationController
from gitprism.gui.issues_panel import IssuesPanel
from gitprism.gui.issues_ui import IssuesController
from gitprism.gui.rebase_ui import RebaseController
from gitprism.gui.repo_actions import RepoActions
from gitprism.gui.repo_windows import RecentRepos, RepoWindows
from gitprism.gui.repos_panel import RepoInfo, ReposPanel, read_repo_info
from gitprism.gui.state import (
    SUBJECT_LIMIT,
    TAB_CHANGES,
    TAB_GRAPH,
    TAB_HISTORY,
    TAB_ISSUES,
    TAB_REPOS,
    branch_label,
    commit_block_reason,
    error_text,
    staged_summary,
    subject_counter_text,
    subject_length,
    summarize_output,
    upstream_text,
    window_title,
)
from gitprism.gui.tasks import TaskRunner
from gitprism.gui.tools_catalog import GENERAL, TOOLS, ToolEntry
from gitprism.gui.tools_ui import ToolsController
from gitprism.hosting.tokens import TokenStore

READ_SHUTDOWN_WAIT_MS = 2000
WRITE_SHUTDOWN_WAIT_MS = 5000
STATUS_MS = 5000
REMOTE_STATUS_MS = 8000
DIFF_LOADING_DELAY_MS = 300
TIP_DETACHED = "HEAD desanexado: push/pull indisponíveis"
TIP_NO_COMMITS = "Faça o primeiro commit antes de criar branches"

ErrorPresenter = Callable[[QWidget, str, str], None]
ConfirmPresenter = Callable[[QWidget, str, str, str], bool]
NamePresenter = Callable[..., dialogs.NameAnswer | None]
AUTO_REFRESH_ON_FOCUS_S = 2.0
MSG_SWITCH_BUSY = "Aguarde a operação atual terminar antes de trocar de repositório"
MSG_SWITCH_MESSAGE = (
    "Trocar para {name}? A mensagem de commit que você digitou aqui será descartada."
)


class MainWindow(QMainWindow):
    """Changes, history, branches, commit, pull and push in one window."""

    _windows: ClassVar[list[MainWindow]] = []

    def __init__(
        self,
        service: GitService,
        *,
        auto_refresh: bool = False,
        recent: RecentRepos | None = None,
        tokens: TokenStore | None = None,
    ) -> None:
        super().__init__()
        self._service = service
        self._recent = recent if recent is not None else RecentRepos()
        self._tokens = tokens if tokens is not None else TokenStore()
        self._snapshot: StatusSnapshot | None = None
        self._branches: list[Branch] = []
        self._error_open = False
        self._closing = False
        self._new_branch_dialog: NewBranchDialog | None = None
        self.show_error_dialog: ErrorPresenter = dialogs.show_error
        self.ask_confirmation: ConfirmPresenter = dialogs.confirm
        self.ask_name: NamePresenter = dialogs.ask_name
        self._last_refresh = 0.0
        self._diff_key: tuple[object, str] | None = None
        self._diff_change: FileChange | None = None
        self._auto_refresh_on = auto_refresh

        self._pool = QThreadPool(self)
        self.tasks = TaskRunner(self._pool, self)

        self.setWindowTitle(window_title(service.root, None))
        self.resize(1100, 700)
        self.setMinimumSize(800, 500)

        self.appearance = appearance()
        if not self.appearance.started:
            self.appearance.start()

        self._build_actions()
        self._build_toolbar()
        self._build_central()
        self._build_action_bars()
        self._build_status_bar()
        self._wire()
        self._update_controls()
        self.repos.remember(service.root)
        MainWindow._windows.append(self)

    def _build_actions(self) -> None:
        act = self._make_action
        self.refresh_action = act("refresh", "&Atualizar", self.refresh)
        self.pull_action = act("pull", "&Pull", self.pull)
        self.push_action = act("push", "P&ush", self.push)
        self.new_branch_action = act(
            "new_branch", "&Nova branch…", lambda: self.open_new_branch_dialog()
        )
        self.stage_all_action = act("stage_all", "Stage tudo", self.stage_all)
        self.unstage_all_action = act("unstage_all", "Unstage tudo", self.unstage_all)
        self.commit_action = act("commit", "&Commit", self.commit)
        self.commit_push_action = act("commit_push", "Commit e &push", self.commit_and_push)
        self.focus_message_action = act("focus_message", "Mensagem", self._focus_message)
        self.changes_tab_action = act(
            "changes_tab", "Alterações", lambda: self.tabs.setCurrentIndex(TAB_CHANGES)
        )
        self.history_tab_action = act(
            "history_tab", "Histórico", lambda: self.tabs.setCurrentIndex(TAB_HISTORY)
        )
        self.issues_tab_action = act(
            "issues_tab", "Issues", lambda: self.tabs.setCurrentIndex(TAB_ISSUES)
        )
        self.repos_tab_action = act(
            "repos_tab", "Repositórios", lambda: self.tabs.setCurrentIndex(TAB_REPOS)
        )
        self.graph_tab_action = act(
            "graph_tab", "Gráfico", lambda: self.tabs.setCurrentIndex(TAB_GRAPH)
        )
        self.next_tab_action = act("next_tab", "Próxima aba", lambda: self._cycle_tab(1))
        self.previous_tab_action = act("previous_tab", "Aba anterior", lambda: self._cycle_tab(-1))
        self.branch_menu_action = act("branch_menu", "Branches", self._open_branch_menu)
        self.find_action = act("find", "Buscar", self._focus_search)
        self.find_in_diff_action = act("find_in_diff", "Buscar no diff", self._open_diff_search)
        self.find_next_action = act(
            "find_next", "Próximo resultado", lambda: self._diff_search().next_match()
        )
        self.find_previous_action = act(
            "find_previous", "Resultado anterior", lambda: self._diff_search().previous_match()
        )
        self.next_file_action = act("next_file", "Próximo arquivo", self._next_file)
        self.previous_file_action = act("previous_file", "Arquivo anterior", self._previous_file)
        self.toggle_all_action = act("toggle_all", "Todos os arquivos", self._toggle_all)
        self.help_action = act("help", "Ajuda", lambda: dialogs.show_help(self))
        self.quit_action = act("quit", "Sair", lambda: self.close())
        for action in (
            self.stage_all_action,
            self.unstage_all_action,
            self.commit_action,
            self.commit_push_action,
            self.focus_message_action,
            self.changes_tab_action,
            self.history_tab_action,
            self.issues_tab_action,
            self.repos_tab_action,
            self.graph_tab_action,
            self.next_tab_action,
            self.previous_tab_action,
            self.branch_menu_action,
            self.find_action,
            self.find_in_diff_action,
            self.find_next_action,
            self.find_previous_action,
            self.next_file_action,
            self.previous_file_action,
            self.toggle_all_action,
            self.help_action,
            self.quit_action,
        ):
            self.addAction(action)

    def _make_action(self, shortcut_id: str, text: str, slot: Callable[[], object]) -> QAction:
        return shortcuts.make_action(self, shortcut_id, text, slot)

    def _build_toolbar(self) -> None:
        bar = QToolBar("Principal", self)
        bar.setMovable(False)
        self.addToolBar(bar)
        self.branch_button = QToolButton(self)
        self.branch_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.branch_button.setAccessibleName("Branch atual")
        self.branch_button.setToolTip(shortcuts.tooltip("branch_menu"))
        self.branch_menu = QMenu(self.branch_button)
        self.branch_button.setMenu(self.branch_menu)
        self.branch_button.setText(branch_label(None) + " ▾")
        bar.addWidget(self.branch_button)
        bar.addAction(self.new_branch_action)
        bar.addSeparator()
        bar.addAction(self.refresh_action)
        bar.addAction(self.pull_action)
        self._fetch_slot = bar.addSeparator()
        bar.addAction(self.push_action)
        bar.addSeparator()
        self.upstream_label = QLabel("", self)
        self.upstream_label.setTextFormat(Qt.TextFormat.PlainText)
        self.upstream_label.setMinimumWidth(0)
        self.upstream_label.setProperty("role", "secondary")
        bar.addWidget(self.upstream_label)
        spacer = QWidget(self)
        spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        bar.addWidget(spacer)
        self.toolbar = bar

    def _build_central(self) -> None:
        self.files = FilesPanel(self)
        self.commit_box = QPlainTextEdit(self)
        self.commit_box.setPlaceholderText("Mensagem do commit (primeira linha é o assunto)")
        self.commit_box.setAccessibleName("Mensagem do commit")
        self.commit_box.setMinimumHeight(60)
        self.commit_button = QPushButton("&Commit", self)
        self.commit_button.setAccessibleName("Commit")
        self.commit_button.setToolTip(shortcuts.tooltip("commit"))
        self.commit_button.setProperty("variant", "primary")
        self.commit_more_button = QToolButton(self)
        self.commit_more_button.setText("▾")
        self.commit_more_button.setAccessibleName("Mais opções de commit")
        self.commit_more_button.setToolTip("Commit e push, corrigir, desfazer e mensagens recentes")
        self.commit_more_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.commit_menu = QMenu(self.commit_more_button)
        self.commit_menu.setToolTipsVisible(True)
        self.commit_more_button.setMenu(self.commit_menu)
        self.recent_menu = QMenu("Reaproveitar mensagem anterior", self.commit_menu)
        self.recent_menu.setToolTipsVisible(True)
        self._recent_messages: list[str] = []
        self.commit_counter = QLabel("", self)
        self.commit_counter.setTextFormat(Qt.TextFormat.PlainText)
        self.commit_counter.setProperty("role", "secondary")
        self.commit_info = QLabel("", self)
        self.commit_info.setTextFormat(Qt.TextFormat.PlainText)
        self.commit_info.setProperty("role", "secondary")

        commit_area = QWidget(self)
        commit_layout = QVBoxLayout(commit_area)
        commit_layout.setContentsMargins(0, 0, 0, 0)
        commit_layout.addWidget(self.commit_box)
        meta = QHBoxLayout()
        meta.setContentsMargins(2, 0, 2, 0)
        meta.addWidget(self.commit_counter)
        meta.addStretch(1)
        meta.addWidget(self.commit_info)
        commit_layout.addLayout(meta)
        buttons = QHBoxLayout()
        buttons.setSpacing(2)
        buttons.addWidget(self.commit_button, 1)
        buttons.addWidget(self.commit_more_button)
        commit_layout.addLayout(buttons)
        self._commit_layout = commit_layout

        left = QSplitter(Qt.Orientation.Vertical, self)
        left.addWidget(self.files)
        left.addWidget(commit_area)
        left.setSizes([420, 160])
        self.left_splitter = left

        self.diff_pane = DiffPane(MSG_NO_SELECTION, self)
        self.diff_view = self.diff_pane.view
        self.changes_splitter = QSplitter(Qt.Orientation.Horizontal, self)
        self.changes_splitter.addWidget(left)
        self.diff_stack = QStackedWidget(self)
        self.diff_stack.addWidget(self.diff_pane)
        self.changes_splitter.addWidget(self.diff_stack)
        self.changes_splitter.setSizes([385, 715])

        self.history = HistoryPanel(self)
        self.issues_panel = IssuesPanel(self)
        self.tabs = QTabWidget(self)
        self.tabs.addTab(self.changes_splitter, "Alterações")
        self.tabs.addTab(self.history, "Histórico")
        self.tabs.addTab(self.issues_panel, "Issues")
        self.repos_panel = ReposPanel(self)
        self.tabs.addTab(self.repos_panel, "Repositórios")
        self.graph_panel = CommitGraphPanel(self)
        self.tabs.addTab(self.graph_panel, "Gráfico")
        central = QWidget(self)
        central_layout = QVBoxLayout(central)
        central_layout.setContentsMargins(0, 0, 0, 0)
        central_layout.setSpacing(0)
        self._central_layout = central_layout
        central_layout.addWidget(self.tabs, 1)
        self.setCentralWidget(central)

        QWidget.setTabOrder(self.branch_button, self.files.tree)
        QWidget.setTabOrder(self.files.tree, self.diff_view)
        QWidget.setTabOrder(self.diff_view, self.commit_box)
        QWidget.setTabOrder(self.commit_box, self.commit_button)

        self._diff_timer = QTimer(self)
        self._diff_timer.setSingleShot(True)
        self._diff_timer.setInterval(DIFF_LOADING_DELAY_MS)
        self._diff_timer.timeout.connect(lambda: self.diff_view.show_info(MSG_LOADING))
        self.history_ctl = HistoryController(
            self._service, self.tasks, self.history, self.report_error, self.set_status, self
        )
        self.edit = EditController(
            self,
            root=self._service.root,
            stack=self.diff_stack,
            diff_page=self.diff_pane,
            files=self.files,
            tasks=self.tasks,
            current_tab=self.tabs.currentIndex,
            confirm=lambda text, accept, cancel: self.ask_confirmation(self, text, accept, cancel),
            set_status=self.set_status,
            after_save=self.refresh_status,
        )
        for action in (self.edit.action, self.edit.save_action):
            self.addAction(action)
        self.tabs.currentChanged.connect(lambda _i: self.edit.update_state())
        self.graph_ctl = CommitGraphController(
            self._service, self.tasks, self.graph_panel, self.report_error, self
        )
        self.graph_panel.status_message.connect(self.set_status)
        self.graph_panel.amend_requested.connect(lambda: self.amend.open())
        self.graph_panel.compare_files_requested.connect(
            lambda left, right: self.history_tools.open_compare_with(left, right)
        )
        self.daily = DailyActions(
            self,
            service=self._service,
            tasks=self.tasks,
            tabs=self.tabs,
            files=self.files,
            history=self.history,
            set_status=self.set_status,
            write=self._write,
            confirm=lambda text, accept, cancel: self.ask_confirmation(self, text, accept, cancel),
        )
        for action in self.daily.actions:
            self.addAction(action)
        self.integration = IntegrationController(
            self,
            integration=IntegrationService(self._service.runner),
            tasks=self.tasks,
            write=self._write,
            confirm=lambda text, accept, cancel: self.ask_confirmation(self, text, accept, cancel),
            set_status=self.set_status,
            report=self.report_error,
            branches=lambda: [b.name for b in self._branches],
            snapshot=lambda: self._snapshot,
            selected_commit=self.history.selected_commit,
            show_changes=lambda: self.tabs.setCurrentIndex(TAB_CHANGES),
        )
        self._central_layout.insertWidget(0, self.integration.banner)
        for action in self.integration.actions:
            self.addAction(action)
        self.repo = RepoActions(
            self,
            service=self._service,
            tasks=self.tasks,
            write=self._write,
            confirm=lambda text, accept, cancel: self.ask_confirmation(self, text, accept, cancel),
            ask_name=lambda *args, **kwargs: self.ask_name(self, *args, **kwargs),
            set_status=self.set_status,
            report=self.report_error,
            snapshot=lambda: self._snapshot,
            selected_commit=self.history.selected_commit,
            switch_branch=self.switch_branch,
            show_changes=lambda: self.tabs.setCurrentIndex(TAB_CHANGES),
        )
        for action in self.repo.actions:
            self.addAction(action)
        self.graph_panel.branch_requested.connect(self.repo.branch_here)
        self.graph_panel.tag_requested.connect(self.repo.tag_here)
        self.history.set_context_actions(
            (
                *self.history.context_actions,
                self.integration.revert_action,
                self.repo.branch_here_action,
                self.repo.tag_action,
            )
        )
        self._build_history_tools()
        self.issues = IssuesController(
            self,
            panel=self.issues_panel,
            runner=self._service.runner,
            store=self._tokens,
            set_status=self.set_status,
            report=self.report_error,
        )
        self.changes = ChangesController(
            self,
            service=ChangeService(self._service.runner),
            root=self._service.root,
            files=self.files,
            tasks=self.tasks,
            write=self._write,
            set_status=self.set_status,
            report=self.report_error,
            snapshot=lambda: self._snapshot,
        )
        self.hunks = HunkController(
            self,
            service=PatchService(self._service.runner),
            view=self.diff_view,
            files=self.files,
            tasks=self.tasks,
            write=self._write,
            set_status=self.set_status,
            diff_visible=lambda: self.diff_stack.currentWidget() is self.diff_pane,
        )
        for action in (*self.changes.actions, *self.hunks.actions):
            self.addAction(action)
        self.tools = ToolsController(self, entries=self._tool_entries)
        for action in self.tools.actions:
            self.addAction(action)
        menu = self.integration.menu
        self.tools.populate_menu(
            menu, (self.integration.continue_action, self.integration.abort_action)
        )
        menu.addSeparator()
        self.auto_refresh_action = menu.addAction("Atualizar automaticamente")
        self.auto_refresh_action.setCheckable(True)
        self.auto_refresh_action.setChecked(self._auto_refresh_on)
        self.auto_refresh_action.setToolTip(
            "Atualiza a lista quando um arquivo muda no disco, sem precisar de F5"
        )
        self.auto_refresh = AutoRefresher(self._service, self.tasks, self)
        self.auto_refresh.set_enabled(self._auto_refresh_on)
        self.auto_refresh_action.toggled.connect(self.auto_refresh.set_enabled)
        self.auto_refresh.worktree_changed.connect(self._on_worktree_changed)
        self.auto_refresh.repo_changed.connect(self._on_repo_changed)

    def _tool_entries(self) -> list[ToolEntry]:
        """Every action the Tools menu, the Tools window and the palette can reach."""
        actions: dict[str, QAction] = {
            "cherry_pick": self.integration.cherry_pick_action,
            "merge": self.integration.merge_action,
            "rebase": self.rebase.action,
            "amend_commit": self.amend.action,
            "undo_commit": self.history_tools.undo_action,
            "bisect": self.bisect.action,
            "compare": self.history_tools.compare_action,
            "reflog": self.history_tools.reflog_action,
            "branches": self.repo.branches_action,
            "fetch": self.repo.fetch_action,
            "stash": self.repo.stash_action,
            "conflicts": self.conflicts.action,
            "identity": self.identity.action,
            "clean_untracked": self.changes.clean_action,
            "refresh": self.refresh_action,
            "pull": self.pull_action,
            "push": self.push_action,
            "new_branch": self.new_branch_action,
            "open_repo": self.repos.action,
            "changes_tab": self.changes_tab_action,
            "history_tab": self.history_tab_action,
            "issues_tab": self.issues_tab_action,
            "repos_tab": self.repos_tab_action,
            "graph_tab": self.graph_tab_action,
            "help": self.help_action,
        }
        infos = (*TOOLS, *GENERAL)
        return [ToolEntry(info, actions[info.id]) for info in infos if info.id in actions]

    def _build_history_tools(self) -> None:
        """Undo, reflog, compare, blame, file at a commit, conflict resolver and repositories."""
        confirm = lambda text, accept, cancel: self.ask_confirmation(  # noqa: E731
            self, text, accept, cancel
        )
        self.history_tools = HistoryToolsController(
            self,
            service=self._service,
            tasks=self.tasks,
            write=self._write,
            confirm=confirm,
            ask_name=lambda *args, **kwargs: self.ask_name(self, *args, **kwargs),
            set_status=self.set_status,
            report=self.report_error,
            snapshot=lambda: self._snapshot,
            selected_commit=self.history.selected_commit,
            selected_change=self.files.selected_change,
            history_file=self.history.commit_files.selected_file,
            current_tab=self.tabs.currentIndex,
            is_local=self.history.is_local,
            restore_message=self._restore_commit_message,
            show_changes=lambda: self.tabs.setCurrentIndex(TAB_CHANGES),
        )
        self.amend = AmendController(
            self,
            service=AmendService(self._service.runner),
            tasks=self.tasks,
            write=self._write,
            set_status=self.set_status,
            report=self.report_error,
            snapshot=lambda: self._snapshot,
        )
        self.addAction(self.amend.action)
        runner = self._service.runner
        self.rebase = RebaseController(
            self,
            service=RebaseService(runner),
            tasks=self.tasks,
            write=self._write,
            confirm=confirm,
            set_status=self.set_status,
            report=self.report_error,
            snapshot=lambda: self._snapshot,
            operation_active=lambda: self.integration.operation is not None,
            show_changes=lambda: self.tabs.setCurrentIndex(TAB_CHANGES),
        )
        self.bisect = BisectController(
            self,
            service=BisectService(runner),
            tools=HistoryTools(runner),
            tasks=self.tasks,
            write=self._write,
            confirm=confirm,
            set_status=self.set_status,
            report=self.report_error,
            snapshot=lambda: self._snapshot,
        )
        self.identity = IdentityController(
            self,
            service=IdentityService(runner),
            tasks=self.tasks,
            write=self._write,
            confirm=confirm,
            set_status=self.set_status,
            report=self.report_error,
        )
        for action in (self.rebase.action, self.bisect.action, self.identity.action):
            self.addAction(action)
        self.conflicts = ConflictController(
            self,
            service=ConflictService(self._service.runner),
            tasks=self.tasks,
            write=self._write,
            confirm=confirm,
            set_status=self.set_status,
            report=self.report_error,
            snapshot=lambda: self._snapshot,
        )
        self.repos = RepoWindows(
            self,
            tasks=self.tasks,
            root=self._service.root,
            recent=self._recent,
            find_open=self._find_open_window,
            open_window=self.switch_repository,
            set_status=self.set_status,
            report=self.report_error,
        )
        for action in (
            *self.history_tools.actions,
            self.conflicts.action,
            self.repos.action,
        ):
            self.addAction(action)
        self.files.set_context_actions(
            (*self.files.context_actions, self.history_tools.blame_action)
        )
        self.history.set_context_actions(
            (*self.history.context_actions, self.history_tools.undo_range_action)
        )
        self.history.commit_files.set_context_actions(
            (
                self.daily.copy_path_action,
                self.history_tools.blame_action,
                self.history_tools.file_version_action,
            )
        )
        panel = self.repos_panel
        self.repos.changed = self.reload_repos
        panel.open_requested.connect(self.repos.open_path)
        panel.browse_requested.connect(self.repos.choose)
        panel.remove_requested.connect(self.repos.remove)
        panel.clear_requested.connect(self._clear_recent)
        self.integration.banner.resolve_button.clicked.connect(
            lambda _c=False: self.conflicts.open()
        )

    def reload_repos(self) -> None:
        """Fill the Repositories tab (branches are read in a thread)."""
        paths = self._recent.paths()
        current = str(self._service.root)
        self.repos_panel.set_repos([RepoInfo(p, "") for p in paths], current)

        def show(infos: list[RepoInfo]) -> None:
            self.repos_panel.set_repos(infos, current)

        self.tasks.read("repos_info", lambda: read_repo_info(paths), show, lambda _e: None)

    def _clear_recent(self) -> None:
        question = "Limpar a lista de repositórios recentes? As pastas não são apagadas."
        if self.ask_confirmation(self, question, "Limpar", "Cancelar"):
            self.repos.clear()
            self.repos.remember(self._service.root)
            self.reload_repos()

    def _restore_commit_message(self, text: str) -> None:
        """After undoing a commit, bring its message back unless the user already typed one."""
        if not self.commit_box.toPlainText().strip():
            self.commit_box.setPlainText(text)

    def _find_open_window(self, root: Path) -> QWidget | None:
        return self if self._service.root.resolve() == root.resolve() else None

    @staticmethod
    def current() -> MainWindow | None:
        """The window being shown (there is one per running gitprism)."""
        return MainWindow._windows[-1] if MainWindow._windows else None

    def switch_repository(self, service: GitService) -> MainWindow | None:
        """Show `service` in this same screen, replacing the current repository.

        Every panel is bound to its repository, so the window is rebuilt in place:
        same position, size, maximized state and tab; the old one is then closed.
        Returns the window now showing the repository (None when refused).
        """
        if self.tasks.write_busy:
            self.set_status(MSG_SWITCH_BUSY)
            return None
        if self.edit.has_unsaved and not self.edit.close():
            return None
        if self.commit_box.toPlainText().strip():
            question = MSG_SWITCH_MESSAGE.format(name=service.root.name)
            if not self.ask_confirmation(self, question, "Trocar", "Cancelar"):
                return None
        window = MainWindow(
            service, auto_refresh=self._auto_refresh_on, recent=self._recent, tokens=self._tokens
        )
        window.show_error_dialog = self.show_error_dialog
        window.ask_confirmation = self.ask_confirmation
        window.ask_name = self.ask_name
        window.setGeometry(self.geometry())
        # From the Repositories tab, land on Changes to see the repository just opened.
        tab = self.tabs.currentIndex()
        tab = TAB_CHANGES if tab == TAB_REPOS else tab
        if self.isMaximized():
            window.showMaximized()
        elif self.isFullScreen():
            window.showFullScreen()
        else:
            window.show()
        window.refresh()
        window.tabs.setCurrentIndex(tab)
        window.set_status(f"Repositório {service.root.name} aberto")
        self.close()
        return window

    def _build_theme_button(self) -> QToolButton:
        button = QToolButton(self)
        button.setText("◐ Tema ▾")
        button.setAccessibleName("Tema")
        button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(button)
        group = QActionGroup(menu)
        group.setExclusive(True)
        self.theme_actions: dict[str, QAction] = {}
        for mode in MODES:
            action = menu.addAction(MODE_LABELS[mode])
            action.setCheckable(True)
            action.setData(mode)
            group.addAction(action)
            self.theme_actions[mode] = action
        group.triggered.connect(lambda action: self.appearance.set_mode(str(action.data())))
        button.setMenu(menu)
        self.theme_button = button
        self._sync_theme_button()
        self.appearance.changed.connect(self._sync_theme_button)
        return button

    @Slot()
    def _sync_theme_button(self) -> None:
        mode = self.appearance.mode
        self.theme_actions[mode].setChecked(True)
        self.theme_button.setToolTip(f"Aparência: {MODE_SHORT[mode]}")

    def _build_action_bars(self) -> None:
        """Visible buttons for the actions that also have a shortcut."""
        daily = self.daily
        self.folder_button = action_button(daily.open_folder_action, self)
        self.help_button = action_button(self.help_action, self)
        self.toolbar.insertAction(self._fetch_slot, self.repo.fetch_action)
        self.toolbar.addWidget(self.repos.button)
        self.toolbar.addWidget(self.integration.button)
        self.toolbar.addWidget(self.folder_button)
        self.toolbar.addWidget(self._build_theme_button())
        self.toolbar.addWidget(self.help_button)

        self.discard_button = action_button(daily.discard_action, self, variant="danger")
        self.files.add_action_row(
            action_bar(
                self.files,
                [
                    action_button(daily.open_file_action, self),
                    action_button(daily.copy_path_action, self),
                    action_button(self.history_tools.blame_action, self),
                ],
                [self.discard_button],
            )
        )
        self.diff_pane.set_header(
            action_bar(
                self.diff_pane,
                [
                    action_button(self.edit.action, self),
                    action_button(self.previous_file_action, self),
                    action_button(self.next_file_action, self),
                    action_button(self.hunks.hunk_action, self),
                    action_button(self.hunks.lines_action, self),
                ],
                [self.hunks.indicator, action_button(self.find_in_diff_action, self)],
            )
        )
        # Two rows so no button label gets cut in a narrow details pane.
        # `set_details_bar` inserts at the top: the second row goes in first.
        self.history.set_details_bar(
            action_bar(
                self.history,
                [
                    action_button(self.integration.revert_action, self),
                    action_button(self.history_tools.undo_range_action, self),
                ],
            )
        )
        self.history.set_details_bar(
            action_bar(
                self.history,
                [
                    action_button(daily.copy_hash_action, self),
                    action_button(daily.copy_short_hash_action, self),
                    action_button(self.repo.branch_here_action, self),
                    action_button(self.repo.tag_action, self),
                ],
            )
        )
        nav = self.history.nav_bar
        nav.all_button.clicked.connect(lambda _c=False: self.toggle_all_action.trigger())
        nav.add_trailing(action_button(daily.copy_path_action, self))
        nav.add_trailing(action_button(self.history_tools.blame_action, self))
        nav.add_trailing(action_button(self.history_tools.file_version_action, self))
        self._build_commit_menu()
        nav.add_trailing(action_button(self.find_in_diff_action, self))

    def _build_commit_menu(self) -> None:
        """`▾` next to Commit: push right after, fix or undo the last commit, reuse a message."""
        menu = self.commit_menu
        menu.addAction(self.commit_push_action)
        menu.addSeparator()
        menu.addAction(self.amend.action)
        menu.addAction(self.history_tools.undo_action)
        menu.addSeparator()
        menu.addMenu(self.recent_menu)
        menu.aboutToShow.connect(self._fill_recent_menu)

    def _fill_recent_menu(self) -> None:
        self.recent_menu.clear()
        if not self._recent_messages:
            self.recent_menu.setEnabled(False)
            return
        self.recent_menu.setEnabled(True)
        for message in self._recent_messages:
            subject = message.split("\n", 1)[0]
            shown = subject if len(subject) <= 60 else subject[:57] + "…"
            action = self.recent_menu.addAction(shown.replace("&", "&&"))
            action.setToolTip(message)
            action.triggered.connect(lambda _c=False, text=message: self._use_message(text))

    def _use_message(self, text: str) -> None:
        self.commit_box.setPlainText(text)
        self.commit_box.setFocus()

    def _build_status_bar(self) -> None:
        bar = QStatusBar(self)
        self.setStatusBar(bar)
        self.status_label = QLabel("Carregando…", self)
        self.status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.progress = QProgressBar(self)
        self.progress.setRange(0, 0)
        self.progress.setMaximumWidth(160)
        self.progress.setVisible(False)
        self.branch_status_label = QLabel("", self)
        self.branch_status_label.setTextFormat(Qt.TextFormat.PlainText)
        bar.addWidget(self.status_label, 1)
        bar.addPermanentWidget(self.progress)
        bar.addPermanentWidget(self.branch_status_label)
        self._status_timer = QTimer(self)
        self._status_timer.setSingleShot(True)
        self._status_timer.timeout.connect(lambda: self.status_label.setText(""))

    def _wire(self) -> None:
        self.history.commit_selected.connect(lambda _c: self._update_controls())
        self.files.selection_changed.connect(self._on_file_selected)
        self.files.toggle_requested.connect(self.toggle_selected)
        self.files.inline_requested.connect(self._on_inline_action)
        self.files.stage_all_requested.connect(self.stage_all)
        self.files.unstage_all_requested.connect(self.unstage_all)
        self.commit_button.clicked.connect(lambda _checked=False: self.commit())
        self.commit_box.textChanged.connect(self._update_controls)
        self.branch_menu.triggered.connect(self._on_branch_action)
        self.tabs.currentChanged.connect(self._on_tab_changed)
        self.history_ctl.loading_changed.connect(self._update_progress)
        self.diff_pane.search.message.connect(self.set_status)
        self.history.diff_pane.search.message.connect(self.set_status)
        self.tasks.write_changed.connect(self._on_write_changed)
        self.history.commit_files.row_selected.connect(lambda _r: self._update_controls())
        self.tabs.currentChanged.connect(lambda _i: self._update_controls())

    def set_status(self, text: str, timeout_ms: int = STATUS_MS) -> None:
        self.status_label.setText(text)
        self._status_timer.start(timeout_ms)

    def report_error(self, summary: str, exc: BaseException) -> None:
        """Show an error dialog; at most one at a time."""
        if self._error_open:
            return
        self._error_open = True
        try:
            self.show_error_dialog(self, summary, error_text(exc))
        finally:
            self._error_open = False

    def report_unexpected(self, exc: BaseException) -> None:
        traceback.print_exception(type(exc), exc, exc.__traceback__, file=sys.stderr)
        self.report_error("Erro inesperado", exc)

    @property
    def snapshot(self) -> StatusSnapshot | None:
        return self._snapshot

    def is_idle(self) -> bool:
        return self.tasks.pending_count == 0 and self.issues.pending_count == 0

    def refresh(self) -> None:
        """Reload status, branches and header; mark the history as stale."""
        self._last_refresh = time.monotonic()
        self.tasks.read("status", self._service.status, self._on_status, self._on_read_error)
        self.tasks.read("branches", self._service.branches, self._on_branches, self._on_read_error)
        self.integration.refresh()
        self.history_ctl.mark_stale()
        self.graph_ctl.mark_stale()
        if self.tabs.currentIndex() == TAB_HISTORY:
            self.history_ctl.reload()
        elif self.tabs.currentIndex() == TAB_GRAPH:
            self.graph_ctl.reload()

    def refresh_status(self) -> None:
        """Lighter refresh after a file edit: status, diff and operation banner."""
        self._last_refresh = time.monotonic()
        self.tasks.read("status", self._service.status, self._on_status, self._on_read_error)
        self.integration.refresh()

    def _on_worktree_changed(self) -> None:
        if not self._closing and not self.tasks.write_busy:
            self.refresh_status()

    def _on_repo_changed(self) -> None:
        if not self._closing and not self.tasks.write_busy:
            self.refresh()

    def changeEvent(self, event: QEvent) -> None:  # noqa: N802 - Qt API
        super().changeEvent(event)
        # Back to the window (e.g. after a commit in the terminal): refresh everything.
        recent = time.monotonic() - self._last_refresh < AUTO_REFRESH_ON_FOCUS_S
        if (
            event.type() == QEvent.Type.ActivationChange
            and self.isActiveWindow()
            and self.auto_refresh.enabled
            and not recent
            and not self._closing
            and not self.tasks.write_busy
        ):
            self.refresh()

    def _on_read_error(self, exc: Exception) -> None:
        self.set_status("Falha ao ler o repositório")
        self.report_error("Falha ao ler o repositório", exc)

    def _on_status(self, snapshot: StatusSnapshot) -> None:
        self._snapshot = snapshot
        self.setWindowTitle(window_title(self._service.root, snapshot))
        self.branch_button.setText(branch_label(snapshot).replace("&", "&&") + " ▾")
        self.upstream_label.setText(upstream_text(snapshot))
        self.branch_status_label.setText(
            f"{branch_label(snapshot)}  {upstream_text(snapshot)}".strip()
        )
        self.files.set_snapshot(snapshot)
        self.changes.load_stats(snapshot)
        self.tasks.read(
            "recent_messages",
            self._service.recent_messages,
            lambda messages: setattr(self, "_recent_messages", messages),
            lambda _e: None,
        )
        self._rebuild_branch_menu()
        self._update_controls()
        if self.status_label.text() == "Carregando…":
            self.status_label.setText("")

    def _on_branches(self, branches: list[Branch]) -> None:
        self._branches = branches
        self._rebuild_branch_menu()

    def _on_file_selected(self, change: object) -> None:
        self._update_controls()
        if not isinstance(change, FileChange):
            self._diff_timer.stop()
            self.tasks.invalidate("diff")
            self._diff_key = None
            self.diff_view.show_placeholder()
            self.hunks.clear()
            return
        self._diff_change = change
        key = (change.group, change.path)
        same = key == self._diff_key
        if not same:
            self._diff_timer.start()
        self.tasks.read(
            "diff",
            lambda: self._service.diff(change),
            lambda result: self._on_diff_ready(result, key, same),
            self._on_diff_error,
        )

    def _on_diff_ready(
        self, result: DiffResult, key: tuple[object, str] | None = None, same: bool = False
    ) -> None:
        self._diff_timer.stop()
        self._diff_key = key
        # Same file again (auto refresh): keep the scroll position.
        self.diff_view.show_diff(result, keep_position=same)
        shown = self._diff_change
        if shown is not None and key == (shown.group, shown.path):
            self.hunks.set_diff(shown, result)

    def _on_diff_error(self, exc: Exception) -> None:
        self._diff_timer.stop()
        self.diff_view.show_error(error_text(exc))
        self.hunks.clear()
        self.report_error("Falha ao obter o diff", exc)

    def _on_tab_changed(self, index: int) -> None:
        if index == TAB_HISTORY and self.history_ctl.stale:
            self.history_ctl.reload()
        elif index == TAB_ISSUES:
            self.issues.on_shown()
        elif index == TAB_REPOS:
            self.reload_repos()
        elif index == TAB_GRAPH and self.graph_ctl.stale:
            self.graph_ctl.reload()

    def _cycle_tab(self, delta: int) -> None:
        self.tabs.setCurrentIndex((self.tabs.currentIndex() + delta) % self.tabs.count())

    def _next_file(self) -> None:
        self._step_file(1)

    def _previous_file(self) -> None:
        self._step_file(-1)

    def _step_file(self, delta: int) -> None:
        """Alt+Down/Alt+Up: next/previous file of the active tab."""
        if self.tabs.currentIndex() in (TAB_ISSUES, TAB_REPOS, TAB_GRAPH):
            return
        if self.tabs.currentIndex() == TAB_HISTORY:
            if delta > 0:
                self.history_ctl.next_file()
            else:
                self.history_ctl.previous_file()
            return
        message = self.files.step(delta)
        if message is not None:
            self.set_status(message)

    def _toggle_all(self) -> None:
        if self.tabs.currentIndex() == TAB_HISTORY:
            self.history_ctl.toggle_all()

    def _focus_search(self) -> None:
        """Ctrl+F: file filter (Changes tab) or commit search (History tab)."""
        if self.tabs.currentIndex() == TAB_HISTORY:
            self.history.search_bar.focus_search()
        elif self.tabs.currentIndex() == TAB_ISSUES:
            self.issues_panel.focus_filter()
        elif self.tabs.currentIndex() == TAB_REPOS:
            self.repos_panel.focus_filter()
        elif self.tabs.currentIndex() == TAB_GRAPH:
            self.graph_panel.focus_filter()
        else:
            self.files.focus_filter()

    def _diff_search(self) -> DiffSearchBar:
        if self.tabs.currentIndex() == TAB_HISTORY:
            return self.history.diff_pane.search
        return self.diff_pane.search

    def _open_diff_search(self) -> None:
        self._diff_search().open_bar()

    def _write(
        self,
        name: str,
        fn: Callable[[], object],
        on_ok: Callable[[object], None] | None = None,
        *,
        label: str | None = None,
        refresh: bool = True,
        on_error: Callable[[Exception], None] | None = None,
    ) -> bool:
        """Start a write; ignore the request if another one is running."""
        if self._closing or self.tasks.write_busy:
            return False
        shown = label or name

        def ok(value: object) -> None:
            self.status_label.setText("")
            if on_ok is not None:
                on_ok(value)
            if refresh:
                self.refresh()

        def err(exc: Exception) -> None:
            self.set_status(f"Falha ao executar {shown}")
            if on_error is not None:
                on_error(exc)
            else:
                self.report_error(f"Falha ao executar {shown}", exc)
            if refresh:
                self.refresh()

        started = self.tasks.write(shown, fn, ok, err)
        if started:
            self.set_status(f"Executando {shown}…", 60000)
        return started

    def _on_write_changed(self, busy: bool) -> None:
        self._update_progress()
        self._update_controls()

    def toggle_selected(self) -> None:
        change = self.files.selected_change()
        if change is None or self.tasks.write_busy:
            return
        if change.group is Group.CONFLICT:
            self._write("marcar resolvido", lambda: self._service.stage(change))
            return
        has_commits = self._snapshot.has_commits if self._snapshot else True
        if change.group is Group.STAGED:
            self.files.expect_selection(change.path, (Group.UNSTAGED, Group.UNTRACKED))
            self._write("unstage", lambda: self._service.unstage(change, has_commits=has_commits))
        else:
            self.files.expect_selection(change.path, (Group.STAGED,))
            self._write("stage", lambda: self._service.stage(change))

    def stage_all(self) -> None:
        if self.tasks.write_busy or not self.stage_all_action.isEnabled():
            return
        self._write("stage tudo", self._service.stage_all)

    def unstage_all(self) -> None:
        if self.tasks.write_busy or not self.unstage_all_action.isEnabled():
            return
        has_commits = self._snapshot.has_commits if self._snapshot else True
        self._write("unstage tudo", lambda: self._service.unstage_all(has_commits=has_commits))

    def commit(self, *, then_push: bool = False) -> None:
        if self.tasks.write_busy:
            return
        message = self.commit_box.toPlainText()
        reason = commit_block_reason(self.files.staged_count(), message)
        if reason is not None:
            self.set_status(reason)
            return
        if then_push and not self._remote_allowed():
            self.set_status(TIP_DETACHED)
            return

        def done(value: object) -> None:
            if self.commit_box.toPlainText() == message:
                self.commit_box.clear()
            self.set_status(f"Commit {value} criado")
            if then_push:
                self.push()

        self._write("commit", lambda: self._service.commit(message), done)

    def commit_and_push(self) -> None:
        self.commit(then_push=True)

    def _on_inline_action(self, name: str) -> None:
        """Buttons that appear on a hovered row: they act on the (just selected) file."""
        if name == "open":
            self.daily.open_file_action.trigger()
        elif name == "copy":
            self.daily.copy_path_action.trigger()
        elif name == "discard":
            self.daily.discard_action.trigger()
        elif name == "ignore":
            self.changes.ignore_file_action.trigger()

    def _focus_message(self) -> None:
        self.tabs.setCurrentIndex(TAB_CHANGES)
        self.commit_box.setFocus()

    def _rebuild_branch_menu(self) -> None:
        self.branch_menu.clear()
        snapshot = self._snapshot
        if not self._branches:
            if snapshot is not None and snapshot.branch and not snapshot.detached:
                initial = self.branch_menu.addAction(snapshot.branch.replace("&", "&&"))
                initial.setEnabled(False)
            return
        for branch in self._branches:
            action = self.branch_menu.addAction(branch.name.replace("&", "&&"))
            action.setCheckable(True)
            action.setChecked(branch.current)
            action.setData(branch.name)

    def branch_menu_names(self) -> list[str]:
        return [str(a.data()) for a in self.branch_menu.actions() if a.data() is not None]

    def _open_branch_menu(self) -> None:
        if self.branch_button.isEnabled():
            self.branch_button.showMenu()

    def _on_branch_action(self, action: QAction) -> None:
        name = action.data()
        if isinstance(name, str):
            self.switch_branch(name)

    def switch_branch(self, name: str) -> None:
        if self.tasks.write_busy:
            return
        snapshot = self._snapshot
        if snapshot is not None and not snapshot.detached and snapshot.branch == name:
            self.set_status(f"Já está na branch {name}")
            return
        self._write(
            "troca de branch",
            lambda: self._service.switch_branch(name),
            lambda _v: self._after_branch_change(f"Branch {name} ativa"),
        )

    def _after_branch_change(self, message: str) -> None:
        self.history_ctl.reset_filter()
        self.set_status(message)

    def open_new_branch_dialog(self) -> NewBranchDialog | None:
        if self.tasks.write_busy or not self.new_branch_action.isEnabled():
            return None
        dialog = NewBranchDialog(self)
        dialog.submitted.connect(lambda name: self._create_branch(dialog, name))
        dialog.finished.connect(lambda _r: self._forget_dialog(dialog))
        self._new_branch_dialog = dialog
        dialog.open()
        return dialog

    def _forget_dialog(self, dialog: NewBranchDialog) -> None:
        if self._new_branch_dialog is dialog:
            self._new_branch_dialog = None

    def _create_branch(self, dialog: NewBranchDialog, name: str) -> None:
        def ok(_value: object) -> None:
            dialog.accept()
            self._after_branch_change(f"Branch {name} criada")

        started = self._write(
            "nova branch",
            lambda: self._service.create_branch(name),
            ok,
            on_error=lambda exc: dialog.show_error(error_text(exc)),
        )
        if not started:
            dialog.show_error("Há outra operação em andamento")

    def push(self) -> None:
        if not self._remote_allowed():
            return
        self._write(
            "push",
            self._service.needs_upstream,
            self._push_after_check,
            refresh=False,
        )

    def _push_after_check(self, needs_upstream: object) -> None:
        snapshot = self._snapshot
        branch = snapshot.branch if snapshot and snapshot.branch else "atual"
        if needs_upstream:
            question = f"Definir upstream origin/{branch} e enviar?"
            if not self.ask_confirmation(self, question, "Definir e enviar", "Cancelar"):
                self.set_status("Push cancelado")
                self.refresh()
                return
            self._write(
                "push",
                lambda: self._service.push(set_upstream=True),
                self._remote_done,
            )
        else:
            self._write("push", self._service.push, self._remote_done)

    def pull(self) -> None:
        if not self._remote_allowed():
            return
        self._write("pull", self._service.pull, self._remote_done)

    def _remote_allowed(self) -> bool:
        snapshot = self._snapshot
        return not (self.tasks.write_busy or snapshot is None or snapshot.detached or self._closing)

    def _remote_done(self, output: object) -> None:
        summary = summarize_output(str(output))
        self.set_status(summary or "Concluído", REMOTE_STATUS_MS)

    def _update_progress(self) -> None:
        self.progress.setVisible(self.tasks.write_busy or self.history_ctl.loading)

    def _update_controls(self) -> None:
        busy = self.tasks.write_busy
        snapshot = self._snapshot
        ready = snapshot is not None
        self.files.set_write_enabled(not busy)
        self.branch_button.setEnabled(not busy and ready)
        no_commits = snapshot is not None and not snapshot.has_commits
        self.new_branch_action.setEnabled(not busy and ready and not no_commits)
        self.new_branch_action.setToolTip(
            TIP_NO_COMMITS if no_commits else shortcuts.tooltip("new_branch")
        )
        remote_ok = not busy and snapshot is not None and not snapshot.detached
        detached = snapshot is not None and snapshot.detached
        for action, shortcut_id in ((self.pull_action, "pull"), (self.push_action, "push")):
            action.setEnabled(remote_ok)
            action.setToolTip(TIP_DETACHED if detached else shortcuts.tooltip(shortcut_id))
        self.stage_all_action.setEnabled(not busy and self.files.stage_all_button.isEnabled())
        self.unstage_all_action.setEnabled(not busy and self.files.unstage_all_button.isEnabled())
        self.commit_action.setEnabled(not busy)
        reason = commit_block_reason(self.files.staged_count(), self.commit_box.toPlainText())
        self.commit_button.setEnabled(not busy and reason is None)
        self.commit_button.setToolTip(reason or shortcuts.tooltip("commit"))
        message = self.commit_box.toPlainText()
        self.commit_counter.setText(subject_counter_text(message))
        self.commit_counter.setProperty(
            "role", "error" if subject_length(message) > SUBJECT_LIMIT else "secondary"
        )
        self.commit_counter.style().unpolish(self.commit_counter)
        self.commit_counter.style().polish(self.commit_counter)
        self.commit_info.setText(staged_summary(self.files.staged_count()))
        push_reason = reason or (TIP_DETACHED if detached or snapshot is None else None)
        self.commit_push_action.setEnabled(not busy and push_reason is None)
        self.commit_push_action.setToolTip(
            shortcuts.tooltip("commit_push", push_reason)
            if push_reason
            else shortcuts.tooltip("commit_push")
        )
        self.daily.refresh_state()
        self.integration.update_state()
        self.repo.update_state()
        self.history_tools.update_state()
        self.amend.update_state()
        self.changes.update_state()
        self.hunks.update_state()
        self.rebase.update_state()
        self.bisect.update_state()
        self.identity.update_state()
        self.edit.update_state()
        self.conflicts.update_state()

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802 - Qt API
        if self.edit.has_unsaved and not self.edit.close():
            event.ignore()
            return
        wait_ms = READ_SHUTDOWN_WAIT_MS
        if self.tasks.write_busy:
            question = "Há uma operação em andamento. Sair mesmo assim?"
            if not self.ask_confirmation(self, question, "Sair", "Aguardar"):
                event.ignore()
                return
            wait_ms = WRITE_SHUTDOWN_WAIT_MS
        self._shutdown(wait_ms)
        event.accept()
        if self in MainWindow._windows:
            MainWindow._windows.remove(self)
        if not MainWindow._windows:
            self._quit_application()

    def _shutdown(self, wait_ms: int = READ_SHUTDOWN_WAIT_MS) -> None:
        if not self._closing:
            self._closing = True
            self.issues.shutdown(min(wait_ms, READ_SHUTDOWN_WAIT_MS))
            self.tasks.shutdown(wait_ms)

    @staticmethod
    def _quit_application() -> None:
        app = QCoreApplication.instance()
        if app is not None:
            app.quit()
