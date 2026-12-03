"""Issues tab wiring: detect the remote, call the API in threads, show the results.

The network is only used when the tab is first shown or the user asks to
refresh or load more. Everything is read-only.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from PySide6.QtCore import QObject, QThreadPool
from PySide6.QtWidgets import QWidget

from gitprism.git.errors import GitPrismError
from gitprism.git.runner import GitRunner
from gitprism.gui.issues_panel import IssuesPanel
from gitprism.gui.state import error_text
from gitprism.gui.tasks import TaskRunner
from gitprism.gui.token_dialog import TokenDialog
from gitprism.hosting.client import Comment, Issue, IssueClient, IssuePage
from gitprism.hosting.remote import HostingError, RemoteRepo, detect_remote
from gitprism.hosting.tokens import TokenStore

KIND_LIST = "issues_list"
KIND_COMMENTS = "issue_comments"
KIND_REPO = "issues_repo"
SOURCE_LABEL = {
    "env": "token da variável de ambiente",
    "saved": "token salvo",
    None: "sem token (só repositórios públicos)",
}
MSG_COMMENTS_FAILED = "Não foi possível carregar os comentários: {reason}"
MSG_SAVED = "Token salvo ({where})."
WHERE = {"keyring": "chaveiro do sistema", "file": "arquivo privado em ~/.config/gitprism"}


@dataclass(frozen=True)
class _Loaded:
    repo: RemoteRepo
    source: str | None
    page: IssuePage
    number: int
    client: IssueClient


class IssuesController(QObject):
    def __init__(
        self,
        parent: QWidget,
        *,
        panel: IssuesPanel,
        runner: GitRunner,
        store: TokenStore,
        set_status: Callable[[str], None],
        report: Callable[[str, BaseException], None],
    ) -> None:
        super().__init__(parent)
        self._parent = parent
        self._panel = panel
        self._runner = runner
        # Network calls get their own threads so a slow server never delays git reads,
        # and git reads never delay opening an issue.
        self._pool = QThreadPool(self)
        self._tasks = TaskRunner(self._pool, self)
        self._comments: dict[int, list[Comment]] = {}
        self._store = store
        self._set_status = set_status
        self._report = report
        self._repo: RemoteRepo | None = None
        self._client: IssueClient | None = None
        self._page = 1
        self._loaded_once = False
        self.token_dialog: TokenDialog | None = None

        panel.state_changed.connect(lambda _s: self.refresh())
        panel.refresh_requested.connect(self.refresh)
        panel.more_requested.connect(self.load_more)
        panel.token_requested.connect(self.open_token_dialog)
        panel.issue_selected.connect(self._on_issue)

    def on_shown(self) -> None:
        """Called whenever the tab becomes visible; loads only the first time."""
        if not self._loaded_once:
            self.refresh()

    @property
    def pending_count(self) -> int:
        return self._tasks.pending_count

    def shutdown(self, wait_ms: int) -> None:
        self._tasks.shutdown(wait_ms)

    def refresh(self) -> None:
        self._loaded_once = True
        self._comments.clear()
        self._page = 1
        self._panel.set_loading()
        self._load(1, append=False)

    def load_more(self) -> None:
        self._load(self._page + 1, append=True)

    def _load(self, page: int, *, append: bool) -> None:
        state = self._panel.state
        runner, store = self._runner, self._store

        def work() -> _Loaded:
            repo = detect_remote(runner)
            token = store.get(repo.provider, repo.host)
            client = IssueClient(repo, token)
            source = store.source(repo.provider, repo.host)
            return _Loaded(repo, source, client.list_issues(state, page), page, client)

        def ok(loaded: _Loaded) -> None:
            self._repo = loaded.repo
            self._client = loaded.client
            self._panel.set_base_url(loaded.repo.web_url)
            self._page = loaded.number
            self._panel.set_repo_info(
                f"{loaded.repo.provider.label} · {loaded.repo.host}/{loaded.repo.path} · "
                f"{SOURCE_LABEL[loaded.source]}"
            )
            self._panel.set_issues(
                list(loaded.page.issues), has_more=loaded.page.has_more, append=append
            )

        self._tasks.read(KIND_LIST, work, ok, self._on_list_error)

    def _on_list_error(self, exc: Exception) -> None:
        if isinstance(exc, GitPrismError):
            self._panel.show_message(exc.message)
            self._set_status("Não foi possível carregar as issues")
            return
        self._panel.show_message("Erro inesperado ao carregar as issues.")
        self._report("Falha ao carregar as issues", exc)

    def _on_issue(self, issue: object) -> None:
        self._tasks.invalidate(KIND_COMMENTS)
        if not isinstance(issue, Issue):
            return
        client = self._client
        if issue.comments == 0 or client is None:
            self._panel.show_issue(issue, [])
            return
        number = issue.number
        cached = self._comments.get(number)
        if cached is not None:
            self._panel.show_issue(issue, cached)
            return
        self._panel.show_issue(issue, None)

        def ok(comments: list[Comment]) -> None:
            self._comments[number] = comments
            current = self._panel.current_issue()
            if current is not None and current.number == number:
                self._panel.show_issue(current, comments)

        def failed(exc: Exception) -> None:
            current = self._panel.current_issue()
            if current is not None and current.number == number:
                reason = exc.message if isinstance(exc, GitPrismError) else error_text(exc)
                self._panel.show_issue(
                    current, [], comments_note=MSG_COMMENTS_FAILED.format(reason=reason)
                )

        self._tasks.read(KIND_COMMENTS, lambda: client.comments(number), ok, failed)

    def open_token_dialog(self) -> None:
        runner = self._runner
        self._tasks.read(
            KIND_REPO,
            lambda: detect_remote(runner),
            self._show_token_dialog,
            lambda exc: self._panel.show_message(
                exc.message if isinstance(exc, HostingError) else error_text(exc)
            ),
        )

    def _show_token_dialog(self, repo: RemoteRepo) -> None:
        dialog = TokenDialog(
            self._parent,
            provider=repo.provider,
            host=repo.host,
            source=self._store.source(repo.provider, repo.host),
        )
        self.token_dialog = dialog

        def save(token: str) -> None:
            try:
                where = self._store.save(repo.host, token)
            except HostingError as exc:
                dialog.show_error(exc.message)
                return
            except OSError:
                dialog.show_error("Não foi possível gravar o token neste computador.")
                return
            dialog.accept()
            self._set_status(MSG_SAVED.format(where=WHERE[where]))
            self.refresh()

        def remove() -> None:
            self._store.delete(repo.host)
            dialog.accept()
            self._set_status("Token removido deste computador.")
            self.refresh()

        dialog.save_requested.connect(save)
        dialog.remove_requested.connect(remove)
        dialog.open()
