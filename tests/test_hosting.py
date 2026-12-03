"""Hosting layer: remote detection, issues client and token storage."""

from __future__ import annotations

import io
import json
import stat
import urllib.error
import urllib.request
from collections.abc import Mapping
from http.client import HTTPMessage
from pathlib import Path

import pytest

from gitprism.git.service import GitService
from gitprism.hosting.client import (
    PAGE_SIZE,
    IssueClient,
    IssueState,
    Response,
    _SameHostRedirect,
    http_transport,
)
from gitprism.hosting.remote import (
    HostingError,
    Provider,
    RemoteRepo,
    detect_provider,
    detect_remote,
    parse_remote_url,
)
from gitprism.hosting.tokens import TokenStore, clean_token
from tests.conftest import git

GH = RemoteRepo(Provider.GITHUB, "github.com", "dono/repo")
GL = RemoteRepo(Provider.GITLAB, "gitlab.com", "grupo/sub/repo")


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("git@github.com:dono/repo.git", ("github.com", "dono/repo")),
        ("https://github.com/dono/repo", ("github.com", "dono/repo")),
        ("https://user:s3cret@github.com/dono/repo.git/", ("github.com", "dono/repo")),
        ("ssh://git@gitlab.com:2222/grupo/sub/repo.git", ("gitlab.com", "grupo/sub/repo")),
        ("https://GitLab.Exemplo.com/a/b", ("gitlab.exemplo.com", "a/b")),
    ],
)
def test_parse_remote_url(url: str, expected: tuple[str, str]) -> None:
    assert parse_remote_url(url) == expected


@pytest.mark.parametrize(
    "url", ["", "/home/x/repo", "file:///tmp/r.git", "https://github.com/solo", "https://h/../x/y"]
)
def test_parse_remote_url_rejects_garbage(url: str) -> None:
    assert parse_remote_url(url) is None


def test_detect_provider() -> None:
    assert detect_provider("github.com") is Provider.GITHUB
    assert detect_provider("gitlab.com") is Provider.GITLAB
    assert detect_provider("gitlab.empresa.com") is Provider.GITLAB
    assert detect_provider("git.exemplo.com") is None
    assert detect_provider("git.exemplo.com", "GitLab") is Provider.GITLAB
    assert detect_provider("git.exemplo.com", "bitbucket") is None


def test_detect_remote_prefers_origin_and_hides_credentials(
    committed_repo: Path, committed_service: GitService
) -> None:
    git(committed_repo, "remote", "add", "outro", "https://github.com/x/y.git")
    git(committed_repo, "remote", "add", "origin", "https://me:tok@gitlab.com/g/p.git")
    repo = detect_remote(committed_service.runner)
    assert repo == RemoteRepo(Provider.GITLAB, "gitlab.com", "g/p")
    assert "tok" not in repr(repo)


def test_detect_remote_errors(committed_repo: Path, committed_service: GitService) -> None:
    with pytest.raises(HostingError, match="não tem remote"):
        detect_remote(committed_service.runner)
    git(committed_repo, "remote", "add", "origin", "https://git.exemplo.com/a/b.git")
    with pytest.raises(HostingError, match="git.exemplo.com"):
        detect_remote(committed_service.runner)
    git(committed_repo, "config", "gitprism.provider", "gitlab")
    assert detect_remote(committed_service.runner).provider is Provider.GITLAB


def test_api_bases() -> None:
    assert GH.api_base == "https://api.github.com"
    assert RemoteRepo(Provider.GITHUB, "ghe.x.com", "a/b").api_base == "https://ghe.x.com/api/v3"
    assert GL.api_base == "https://gitlab.com/api/v4"


class FakeTransport:
    def __init__(self, routes: dict[str, object] | None = None, status: int = 200) -> None:
        self.routes = routes or {}
        self.status = status
        self.calls: list[tuple[str, Mapping[str, str]]] = []

    def __call__(self, url: str, headers: Mapping[str, str]) -> Response:
        self.calls.append((url, dict(headers)))
        for suffix, payload in self.routes.items():
            if suffix in url:
                return Response(self.status, json.dumps(payload).encode())
        return Response(self.status, b"[]")


GH_ISSUE = {
    "number": 7,
    "title": "Quebra ao salvar",
    "state": "open",
    "user": {"login": "ana"},
    "labels": [{"name": "bug"}, {"name": "ui"}],
    "assignees": [{"login": "bia"}],
    "milestone": {"title": "v1"},
    "created_at": "2026-01-02T10:00:00Z",
    "updated_at": "2026-01-03T10:00:00Z",
    "comments": 2,
    "html_url": "https://github.com/dono/repo/issues/7",
    "body": "Passos:\n\n1. abrir",
}
GL_ISSUE = {
    "iid": 3,
    "title": "Erro no login",
    "state": "closed",
    "author": {"username": "caio", "name": "Caio"},
    "labels": ["bug"],
    "assignees": [{"username": "dani"}],
    "milestone": None,
    "created_at": "2026-02-02T10:00:00Z",
    "updated_at": "2026-02-03T10:00:00Z",
    "user_notes_count": 1,
    "web_url": "https://gitlab.com/grupo/sub/repo/-/issues/3",
    "description": "Descrição",
}


def test_github_list_skips_pull_requests_and_maps_fields() -> None:
    transport = FakeTransport(
        {"/issues?": [GH_ISSUE, {**GH_ISSUE, "number": 8, "pull_request": {}}]}
    )
    page = IssueClient(GH, "tok", transport).list_issues(IssueState.CLOSED, page=2)
    url, headers = transport.calls[0]
    assert url.startswith("https://api.github.com/repos/dono/repo/issues?state=closed")
    assert "page=2" in url and headers["Authorization"] == "Bearer tok"
    [issue] = page.issues
    assert (issue.number, issue.state, issue.author) == (7, "open", "ana")
    assert issue.labels == ("bug", "ui") and issue.assignees == ("bia",) and issue.milestone == "v1"
    assert issue.created == "2026-01-02" and issue.comments == 2 and not page.has_more


def test_gitlab_list_encodes_project_and_uses_private_token() -> None:
    transport = FakeTransport({"/issues?": [GL_ISSUE] * PAGE_SIZE})
    page = IssueClient(GL, "glpat", transport).list_issues(IssueState.OPEN)
    url, headers = transport.calls[0]
    assert "/projects/grupo%2Fsub%2Frepo/issues?state=opened" in url
    assert headers["PRIVATE-TOKEN"] == "glpat" and "Authorization" not in headers
    assert page.has_more and page.issues[0].state == "closed" and page.issues[0].number == 3
    assert page.issues[0].author == "caio" and page.issues[0].body == "Descrição"


def test_no_token_sends_no_credentials() -> None:
    transport = FakeTransport({"/issues?": []})
    IssueClient(GH, None, transport).list_issues(IssueState.ALL)
    assert "Authorization" not in transport.calls[0][1]


def test_comments_skip_system_notes_and_paginate() -> None:
    notes = [
        {"author": {"username": "a"}, "created_at": "2026-01-01T00:00:00Z", "body": "oi"},
        {
            "author": {"username": "b"},
            "created_at": "2026-01-02T00:00:00Z",
            "body": "x",
            "system": True,
        },
    ]
    client = IssueClient(GL, None, FakeTransport({"/notes?": notes}))
    assert [(c.author, c.body) for c in client.comments(3)] == [("a", "oi")]
    gh = IssueClient(
        GH,
        None,
        FakeTransport(
            {"/comments?": [{"user": {"login": "z"}, "body": "k", "created_at": "2026-03-04T0"}]}
        ),
    )
    assert gh.comments(7)[0].created == "2026-03-04"


def test_get_issue_rejects_pull_request() -> None:
    client = IssueClient(GH, None, FakeTransport({"/issues/9": {**GH_ISSUE, "pull_request": {}}}))
    with pytest.raises(HostingError, match="pull request"):
        client.get_issue(9)


@pytest.mark.parametrize(
    ("status", "text"),
    [(401, "recusou o token"), (404, "não encontrado"), (403, "Acesso negado"), (500, "erro 500")],
)
def test_http_errors_become_friendly_messages(status: int, text: str) -> None:
    client = IssueClient(GH, "SEGREDO123", FakeTransport({}, status=status))
    with pytest.raises(HostingError, match=text) as info:
        client.list_issues(IssueState.OPEN)
    assert "SEGREDO123" not in info.value.message


def test_401_without_token_asks_for_one() -> None:
    client = IssueClient(GL, None, FakeTransport({}, status=401))
    with pytest.raises(HostingError, match="exige um token"):
        client.comments(1)


def test_rate_limit_message() -> None:
    def transport(url: str, headers: Mapping[str, str]) -> Response:
        raise urllib.error.HTTPError(url, 403, "x", {"X-RateLimit-Remaining": "0"}, None)  # type: ignore[arg-type]

    with pytest.raises(HostingError, match="Limite"):
        IssueClient(GH, None, transport).list_issues(IssueState.OPEN)


def test_network_failure_and_bad_json() -> None:
    def offline(url: str, headers: Mapping[str, str]) -> Response:
        raise urllib.error.URLError("sem rede")

    with pytest.raises(HostingError, match="Sem conexão"):
        IssueClient(GH, None, offline).list_issues(IssueState.OPEN)

    def garbage(url: str, headers: Mapping[str, str]) -> Response:
        return Response(200, b"<html>")

    with pytest.raises(HostingError, match="inesperada"):
        IssueClient(GH, None, garbage).list_issues(IssueState.OPEN)


def test_transport_refuses_plain_http() -> None:
    with pytest.raises(HostingError, match="HTTPS"):
        http_transport("http://api.github.com/x", {"Authorization": "Bearer t"})


def test_redirect_to_other_host_is_refused() -> None:
    handler = _SameHostRedirect()
    request = urllib.request.Request("https://api.github.com/a", headers={"Authorization": "x"})
    headers = HTTPMessage()
    with pytest.raises(urllib.error.HTTPError):
        handler.redirect_request(
            request, io.BytesIO(), 302, "Found", headers, "https://evil.com/steal"
        )
    with pytest.raises(urllib.error.HTTPError):
        handler.redirect_request(
            request, io.BytesIO(), 302, "Found", headers, "http://api.github.com/b"
        )
    ok = handler.redirect_request(
        request, io.BytesIO(), 302, "Found", headers, "https://api.github.com/b"
    )
    assert ok is not None and ok.full_url == "https://api.github.com/b"


def store(tmp_path: Path, env: Mapping[str, str] | None = None) -> TokenStore:
    return TokenStore(tmp_path / "cfg" / "tokens.json", env or {}, use_keyring=False)


def test_token_saved_in_private_file(tmp_path: Path) -> None:
    tokens = store(tmp_path)
    assert tokens.get(Provider.GITLAB, "gitlab.com") is None
    assert tokens.save("gitlab.com", "  glpat-123 \n") == "file"
    path = tmp_path / "cfg" / "tokens.json"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert tokens.get(Provider.GITLAB, "gitlab.com") == "glpat-123"
    assert tokens.source(Provider.GITLAB, "gitlab.com") == "saved"
    assert store(tmp_path).get(Provider.GITLAB, "gitlab.com") == "glpat-123"
    tokens.delete("gitlab.com")
    assert tokens.get(Provider.GITLAB, "gitlab.com") is None


def test_token_is_per_host(tmp_path: Path) -> None:
    tokens = store(tmp_path)
    tokens.save("gitlab.empresa.com", "abc")
    assert tokens.get(Provider.GITLAB, "gitlab.com") is None
    assert tokens.get(Provider.GITLAB, "gitlab.empresa.com") == "abc"


def test_env_token_only_for_canonical_hosts(tmp_path: Path) -> None:
    tokens = store(tmp_path, {"GITHUB_TOKEN": "envtok", "GITLAB_TOKEN": "gltok"})
    assert tokens.get(Provider.GITHUB, "github.com") == "envtok"
    assert tokens.source(Provider.GITHUB, "github.com") == "env"
    assert tokens.get(Provider.GITHUB, "ghe.empresa.com") is None
    assert tokens.get(Provider.GITLAB, "gitlab.evil.example") is None


def test_corrupt_token_file_is_ignored(tmp_path: Path) -> None:
    path = tmp_path / "cfg" / "tokens.json"
    path.parent.mkdir()
    path.write_text("{ruim")
    assert store(tmp_path).get(Provider.GITHUB, "github.com") is None


@pytest.mark.parametrize("bad", ["", "   ", "a b", "a\nb", "x" * 600, "tok\x00"])
def test_bad_tokens_rejected(bad: str) -> None:
    with pytest.raises(HostingError):
        clean_token(bad)
