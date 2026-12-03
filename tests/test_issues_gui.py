"""GUI: Issues tab, issue detail, token dialog (no real network)."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from pathlib import Path

import pytest
from PySide6.QtCore import QCoreApplication, QUrl
from pytestqt.qtbot import QtBot

from gitprism.git.service import GitService
from gitprism.gui.issue_render import issue_html, text_on
from gitprism.gui.issues_panel import matches
from gitprism.gui.main_window import MainWindow
from gitprism.gui.state import TAB_ISSUES
from gitprism.hosting import client as client_module
from gitprism.hosting.client import Comment, Issue, Response
from gitprism.hosting.remote import Provider
from gitprism.hosting.tokens import TokenStore
from tests.conftest import Recorder, git

ISSUES = [
    {
        "number": 1,
        "title": "Botão quebrado",
        "state": "open",
        "user": {"login": "ana"},
        "labels": [{"name": "bug"}],
        "assignees": [],
        "milestone": None,
        "created_at": "2026-01-01T00:00:00Z",
        "updated_at": "2026-01-05T00:00:00Z",
        "comments": 1,
        "html_url": "https://github.com/dono/repo/issues/1",
        "body": "Ao clicar **nada** acontece.",
    },
    {
        "number": 2,
        "title": "Melhorar docs",
        "state": "open",
        "user": {"login": "bia"},
        "labels": [],
        "assignees": [],
        "milestone": None,
        "created_at": "2026-01-02T00:00:00Z",
        "updated_at": "2026-01-04T00:00:00Z",
        "comments": 0,
        "html_url": "https://github.com/dono/repo/issues/2",
        "body": "",
    },
]
COMMENTS = [{"user": {"login": "caio"}, "created_at": "2026-01-06T00:00:00Z", "body": "Confirmo"}]


class Server:
    """Fake GitHub API that records every request."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, str]]] = []
        self.status = 200

    def __call__(self, url: str, headers: Mapping[str, str]) -> Response:
        self.calls.append((url, dict(headers)))
        if self.status != 200:
            return Response(self.status, b"{}")
        if "/comments" in url:
            return Response(200, json.dumps(COMMENTS).encode())
        if "state=closed" in url:
            return Response(200, b"[]")
        return Response(200, json.dumps(ISSUES).encode())


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> Server:
    fake = Server()
    monkeypatch.setattr(client_module, "http_transport", fake)
    monkeypatch.setattr(client_module.IssueClient.__init__, "__defaults__", (None, fake))
    return fake


def settle(qtbot: QtBot, window: MainWindow) -> None:
    qtbot.waitUntil(window.is_idle, timeout=15000)
    QCoreApplication.processEvents()
    qtbot.waitUntil(window.is_idle, timeout=15000)


def make(
    qtbot: QtBot, service: GitService, tmp_path: Path, env: Mapping[str, str] | None = None
) -> tuple[MainWindow, Recorder, TokenStore]:
    store = TokenStore(tmp_path / "cfg" / "tokens.json", env or {}, use_keyring=False)
    window = MainWindow(service, tokens=store)
    rec = Recorder()
    window.show_error_dialog = lambda _p, s, d: rec.errors.append((s, d))
    window.ask_confirmation = lambda *_a: True
    qtbot.addWidget(window)
    window.show()
    window.refresh()
    settle(qtbot, window)
    return window, rec, store


@pytest.fixture
def github_repo(committed_repo: Path) -> Path:
    git(committed_repo, "remote", "add", "origin", "git@github.com:dono/repo.git")
    return committed_repo


def open_tab(qtbot: QtBot, window: MainWindow) -> None:
    window.issues_tab_action.trigger()
    assert window.tabs.currentIndex() == TAB_ISSUES
    settle(qtbot, window)


def test_issues_tab_lists_and_shows_full_issue(
    qtbot: QtBot, github_repo: Path, committed_service: GitService, tmp_path: Path, server: Server
) -> None:
    window, rec, _ = make(qtbot, committed_service, tmp_path)
    assert window.tabs.tabText(TAB_ISSUES) == "Issues" and server.calls == []
    open_tab(qtbot, window)
    panel = window.issues_panel
    assert panel.visible_numbers() == [1, 2]
    assert "GitHub · github.com/dono/repo · sem token" in panel.repo_label.text()
    assert "Authorization" not in server.calls[0][1]
    panel.table.selectRow(0)
    settle(qtbot, window)
    text = panel.detail.toPlainText()
    for piece in ("Botão quebrado #1", "Aberta", "ana", "bug", "nada", "caio", "Confirmo"):
        assert piece in text, piece
    assert panel.browser_button.isEnabled()
    panel.state_buttons[client_module.IssueState.CLOSED].click()
    settle(qtbot, window)
    assert "state=closed" in server.calls[-1][0]
    assert "Nenhuma issue fechada" in panel.message.text()
    assert rec.errors == []


def test_fast_clicks_show_the_last_issue_and_cache_comments(
    qtbot: QtBot, github_repo: Path, committed_service: GitService, tmp_path: Path, server: Server
) -> None:
    window, rec, _ = make(qtbot, committed_service, tmp_path)
    open_tab(qtbot, window)
    panel = window.issues_panel
    for row in (0, 1, 0, 1, 0):
        panel.table.selectRow(row)
    settle(qtbot, window)
    text = panel.detail.toPlainText()
    assert "Botão quebrado" in text and "Confirmo" in text and "Melhorar docs" not in text
    comment_calls = [u for u, _h in server.calls if "/comments" in u]
    panel.table.selectRow(1)
    panel.table.selectRow(0)
    settle(qtbot, window)
    assert [u for u, _h in server.calls if "/comments" in u] == comment_calls
    assert "Confirmo" in panel.detail.toPlainText() and rec.errors == []


def test_issues_filter(
    qtbot: QtBot, github_repo: Path, committed_service: GitService, tmp_path: Path, server: Server
) -> None:
    window, _, _ = make(qtbot, committed_service, tmp_path)
    open_tab(qtbot, window)
    window.find_action.trigger()
    window.issues_panel.filter_edit.setText("docs")
    assert window.issues_panel.visible_numbers() == [2]
    window.issues_panel.filter_edit.setText("#1")
    assert window.issues_panel.visible_numbers() == [1]


def test_saved_token_is_sent_only_to_its_host(
    qtbot: QtBot, github_repo: Path, committed_service: GitService, tmp_path: Path, server: Server
) -> None:
    window, _, store = make(qtbot, committed_service, tmp_path)
    store.save("github.com", "ghp_segredo")
    store.save("gitlab.com", "glpat_outro")
    open_tab(qtbot, window)
    url, headers = server.calls[0]
    assert url.startswith("https://api.github.com/")
    assert headers["Authorization"] == "Bearer ghp_segredo"
    assert all("glpat_outro" not in str(h) for _u, h in server.calls)
    assert "token salvo" in window.issues_panel.repo_label.text()
    config = git(github_repo, "config", "--list")
    assert "ghp_segredo" not in config and "ghp_segredo" not in window.status_label.text()


def test_token_dialog_saves_and_removes(
    qtbot: QtBot, github_repo: Path, committed_service: GitService, tmp_path: Path, server: Server
) -> None:
    window, _, store = make(qtbot, committed_service, tmp_path)
    open_tab(qtbot, window)
    window.issues_panel.token_button.click()
    qtbot.waitUntil(lambda: window.issues.token_dialog is not None, timeout=15000)
    dialog = window.issues.token_dialog
    assert dialog is not None and "github.com" in dialog.findChildren(type(dialog.error))[0].text()
    assert dialog.edit.echoMode() == dialog.edit.EchoMode.Password
    dialog.edit.setText("tem espaço")
    dialog.save_button.click()
    assert "inválido" in dialog.error.text() and store.get(*_gh()) is None
    dialog.edit.setText("ghp_novo")
    dialog.save_button.click()
    assert store.get(*_gh()) == "ghp_novo" and dialog.edit.text() == ""
    assert "Token salvo" in window.status_label.text()
    settle(qtbot, window)
    assert server.calls[-1][1]["Authorization"] == "Bearer ghp_novo"
    saved = (tmp_path / "cfg" / "tokens.json").stat().st_mode & 0o777
    assert saved == 0o600
    window.issues_panel.token_button.click()
    qtbot.waitUntil(lambda: window.issues.token_dialog is not dialog, timeout=15000)
    second = window.issues.token_dialog
    assert second is not None and second.remove_button.isEnabled()
    second.remove_button.click()
    assert store.get(*_gh()) is None


def _gh() -> tuple[Provider, str]:
    return Provider.GITHUB, "github.com"


def test_issues_errors_are_shown_in_the_tab(
    qtbot: QtBot,
    committed_repo: Path,
    committed_service: GitService,
    tmp_path: Path,
    server: Server,
) -> None:
    window, rec, _ = make(qtbot, committed_service, tmp_path)
    open_tab(qtbot, window)
    assert "não tem remote" in window.issues_panel.message.text() and server.calls == []
    git(committed_repo, "remote", "add", "origin", "https://github.com/dono/privado.git")
    server.status = 404
    window.issues_panel.refresh_button.click()
    settle(qtbot, window)
    assert "não encontrado" in window.issues_panel.message.text()
    assert rec.errors == []


def test_gitlab_remote_uses_project_api(
    qtbot: QtBot,
    committed_repo: Path,
    committed_service: GitService,
    tmp_path: Path,
    server: Server,
) -> None:
    git(committed_repo, "remote", "add", "origin", "git@gitlab.empresa.com:time/app.git")
    window, _, store = make(qtbot, committed_service, tmp_path, env={"GITLAB_TOKEN": "env"})
    store.save("gitlab.empresa.com", "glpat-x")
    open_tab(qtbot, window)
    url, headers = server.calls[0]
    assert url.startswith("https://gitlab.empresa.com/api/v4/projects/time%2Fapp/issues?")
    assert headers["PRIVATE-TOKEN"] == "glpat-x"


def _issue(**changes: object) -> Issue:
    base: dict[str, object] = dict(
        number=5,
        title="x",
        state="closed",
        author="ana",
        created="2026-01-01",
        updated="2026-01-02",
        comments=0,
        url="",
    )
    base.update(changes)
    return Issue(**base)  # type: ignore[arg-type]


def test_issue_html_escapes_fields_and_renders_body() -> None:
    page = issue_html(
        _issue(
            title="<script>x</script>",
            body="**negrito**",
            labels=("bug",),
            label_colors=("#d73a4a",),
        ),
        [],
    )
    assert "<script>" not in page and "&lt;script&gt;" in page
    assert "<b>negrito</b>" in page and "background-color:#d73a4a" in page
    assert "Fechada" in page and "#5" in page


def test_issue_html_comment_states() -> None:
    issue = _issue(comments=1)
    assert "Carregando comentários" in issue_html(issue, None)
    done = issue_html(issue, [Comment("bia", "2026-01-03", "ok")])
    assert "<b>bia</b>" in done and "comentou" in done and "1 comentário" in done
    assert "falhou" in issue_html(issue, [], comments_note="falhou")


def test_text_on_picks_readable_color() -> None:
    assert text_on("#ffffff") == "#1f1e24" and text_on("#000000") == "#ffffff"
    assert text_on("ruim") == "#ffffff"


def test_matches() -> None:
    issue = _issue(title="Erro no Login", labels=("bug",))
    assert matches(issue, "login") and matches(issue, "#5") and matches(issue, "BUG")
    assert not matches(issue, "docs") and matches(issue, " ")


def test_detail_links_only_open_web_urls(monkeypatch: pytest.MonkeyPatch, qtbot: QtBot) -> None:
    from PySide6.QtGui import QDesktopServices

    from gitprism.gui.issues_panel import IssuesPanel

    opened: list[str] = []

    def fake_open(url: QUrl) -> bool:
        opened.append(url.toString())
        return True

    monkeypatch.setattr(QDesktopServices, "openUrl", fake_open)
    panel = IssuesPanel()
    qtbot.addWidget(panel)
    open_url: Callable[[str], bool] = panel._open_url
    assert not open_url("file:///etc/passwd") and not open_url("javascript:alert(1)")
    assert open_url("https://github.com/x") and opened == ["https://github.com/x"]
