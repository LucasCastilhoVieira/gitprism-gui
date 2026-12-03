"""Read-only issues client for GitHub and GitLab (standard library only).

Requests go over HTTPS to the repository's own host; redirects to another host
are refused so the token cannot leak. Responses are size-limited.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from enum import Enum
from http.client import HTTPMessage
from typing import IO
from urllib.parse import quote, urlsplit

from gitprism.hosting.remote import HostingError, Provider, RemoteRepo

PAGE_SIZE = 30
COMMENT_PAGE_SIZE = 100
MAX_COMMENT_PAGES = 5
MAX_RESPONSE_BYTES = 5_000_000
TIMEOUT_S = 15.0
USER_AGENT = "gitprism"

MSG_OFFLINE = "Sem conexão com {host}."
MSG_TIMEOUT = "{host} demorou demais para responder."
MSG_UNAUTHORIZED = "{host} recusou o token (inválido ou expirado). Configure um novo token."
MSG_NEEDS_TOKEN = "{host} exige um token para isso. Clique em Token… e cole uma chave."  # noqa: S105
MSG_FORBIDDEN = (
    "Acesso negado por {host}. O token precisa de permissão de leitura de issues, "
    "ou o limite de requisições foi atingido."
)
MSG_NOT_FOUND = (
    "Repositório não encontrado em {host}. Se ele é privado, configure um token com acesso."
)
MSG_RATE = "Limite de requisições de {host} atingido. Tente de novo mais tarde ou use um token."
MSG_BAD_REPLY = "Resposta inesperada de {host}."
MSG_TOO_BIG = "Resposta grande demais de {host}."
MSG_HTTPS_ONLY = "Só conexões HTTPS são permitidas."
MSG_IS_PR = "O número {number} é um pull request, não uma issue."


class IssueState(Enum):
    OPEN = "open"
    CLOSED = "closed"
    ALL = "all"


@dataclass(frozen=True)
class Comment:
    author: str
    created: str
    body: str


@dataclass(frozen=True)
class Issue:
    number: int
    title: str
    state: str  # "open" or "closed"
    author: str
    created: str
    updated: str
    comments: int
    url: str
    body: str = ""
    labels: tuple[str, ...] = ()
    label_colors: tuple[str, ...] = ()  # "#rrggbb" or "" for each label, same order
    assignees: tuple[str, ...] = ()
    milestone: str = ""


@dataclass(frozen=True)
class IssuePage:
    issues: tuple[Issue, ...]
    has_more: bool


@dataclass(frozen=True)
class Response:
    status: int
    body: bytes
    headers: Mapping[str, str] = field(default_factory=dict)


Transport = Callable[[str, Mapping[str, str]], Response]


class _SameHostRedirect(urllib.request.HTTPRedirectHandler):
    """Follow redirects only to HTTPS URLs on the same host."""

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: IO[bytes],
        code: int,
        msg: str,
        headers: HTTPMessage,
        newurl: str,
    ) -> urllib.request.Request | None:
        old, new = urlsplit(req.full_url), urlsplit(newurl)
        if new.scheme != "https" or new.hostname != old.hostname:
            raise urllib.error.HTTPError(req.full_url, 403, "redirect refused", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def http_transport(url: str, headers: Mapping[str, str]) -> Response:
    """GET `url` over HTTPS. Raises `HTTPError`/`URLError` like urllib."""
    if urlsplit(url).scheme != "https":
        raise HostingError(MSG_HTTPS_ONLY)
    request = urllib.request.Request(url, headers=dict(headers), method="GET")  # noqa: S310
    opener = urllib.request.build_opener(_SameHostRedirect)
    with opener.open(request, timeout=TIMEOUT_S) as reply:
        body = reply.read(MAX_RESPONSE_BYTES + 1)
        return Response(reply.status, body, {k.lower(): v for k, v in reply.headers.items()})


def _day(value: object) -> str:
    return value[:10] if isinstance(value, str) else ""


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""


def _name(user: object) -> str:
    if isinstance(user, dict):
        return _text(user.get("login") or user.get("username") or user.get("name"))
    return ""


class IssueClient:
    def __init__(
        self, repo: RemoteRepo, token: str | None = None, transport: Transport = http_transport
    ) -> None:
        self._repo = repo
        self._token = token
        self._transport = transport

    def _headers(self) -> dict[str, str]:
        headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
        if self._repo.provider is Provider.GITHUB:
            headers["Accept"] = "application/vnd.github+json"
            headers["X-GitHub-Api-Version"] = "2022-11-28"
            if self._token:
                headers["Authorization"] = f"Bearer {self._token}"
        elif self._token:
            headers["PRIVATE-TOKEN"] = self._token
        return headers

    def _get(self, path: str) -> object:
        host = self._repo.host
        url = f"{self._repo.api_base}{path}"
        try:
            reply = self._transport(url, self._headers())
        except urllib.error.HTTPError as exc:
            raise HostingError(self._http_message(exc.code, exc.headers)) from None
        except urllib.error.URLError as exc:
            reason = str(exc.reason).lower()
            text = MSG_TIMEOUT if "timed out" in reason else MSG_OFFLINE
            raise HostingError(text.format(host=host)) from None
        except TimeoutError:
            raise HostingError(MSG_TIMEOUT.format(host=host)) from None
        except OSError:
            raise HostingError(MSG_OFFLINE.format(host=host)) from None
        if reply.status != 200:
            raise HostingError(self._http_message(reply.status, reply.headers))
        if len(reply.body) > MAX_RESPONSE_BYTES:
            raise HostingError(MSG_TOO_BIG.format(host=host))
        try:
            return json.loads(reply.body)
        except ValueError:
            raise HostingError(MSG_BAD_REPLY.format(host=host)) from None

    def _http_message(self, status: int, headers: object) -> str:
        host = self._repo.host
        if status == 401:
            text = MSG_UNAUTHORIZED if self._token else MSG_NEEDS_TOKEN
            return text.format(host=host)
        if status == 429 or (status == 403 and _rate_limited(headers)):
            return MSG_RATE.format(host=host)
        if status == 403:
            return MSG_FORBIDDEN.format(host=host)
        if status == 404:
            return MSG_NOT_FOUND.format(host=host)
        return f"{host} respondeu com erro {status}."

    def _project(self) -> str:
        return quote(self._repo.path, safe="")

    def list_issues(self, state: IssueState, page: int = 1) -> IssuePage:
        """One page of issues, most recently updated first."""
        if self._repo.provider is Provider.GITHUB:
            query = f"state={state.value}&sort=updated&direction=desc"
            path = f"/repos/{self._repo.path}/issues?{query}&per_page={PAGE_SIZE}&page={page}"
        else:
            gl_state = {"open": "opened", "closed": "closed", "all": "all"}[state.value]
            query = f"state={gl_state}&order_by=updated_at&sort=desc&with_labels_details=true"
            path = f"/projects/{self._project()}/issues?{query}&per_page={PAGE_SIZE}&page={page}"
        data = self._get(path)
        if not isinstance(data, list):
            raise HostingError(MSG_BAD_REPLY.format(host=self._repo.host))
        items = [i for i in data if isinstance(i, dict)]
        issues = [self._issue(i) for i in items if "pull_request" not in i]
        return IssuePage(tuple(issues), len(data) >= PAGE_SIZE)

    def get_issue(self, number: int) -> Issue:
        if self._repo.provider is Provider.GITHUB:
            data = self._get(f"/repos/{self._repo.path}/issues/{int(number)}")
        else:
            data = self._get(
                f"/projects/{self._project()}/issues/{int(number)}?with_labels_details=true"
            )
        if not isinstance(data, dict):
            raise HostingError(MSG_BAD_REPLY.format(host=self._repo.host))
        if "pull_request" in data:
            raise HostingError(MSG_IS_PR.format(number=number))
        return self._issue(data)

    def comments(self, number: int) -> list[Comment]:
        """Comments of an issue, oldest first (system notes are left out)."""
        result: list[Comment] = []
        for page in range(1, MAX_COMMENT_PAGES + 1):
            if self._repo.provider is Provider.GITHUB:
                path = (
                    f"/repos/{self._repo.path}/issues/{int(number)}/comments"
                    f"?per_page={COMMENT_PAGE_SIZE}&page={page}"
                )
            else:
                path = (
                    f"/projects/{self._project()}/issues/{int(number)}/notes"
                    f"?sort=asc&order_by=created_at&per_page={COMMENT_PAGE_SIZE}&page={page}"
                )
            data = self._get(path)
            if not isinstance(data, list):
                raise HostingError(MSG_BAD_REPLY.format(host=self._repo.host))
            for item in data:
                if isinstance(item, dict) and not item.get("system"):
                    result.append(
                        Comment(
                            _name(item.get("user") or item.get("author")),
                            _day(item.get("created_at")),
                            _text(item.get("body")),
                        )
                    )
            if len(data) < COMMENT_PAGE_SIZE:
                break
        return result

    def _issue(self, item: dict[str, object]) -> Issue:
        github = self._repo.provider is Provider.GITHUB
        raw_labels = item.get("labels")
        pairs = [
            (_text(label.get("name")), _color(label.get("color")))
            if isinstance(label, dict)
            else (_text(label), "")
            for label in (raw_labels if isinstance(raw_labels, list) else [])
        ]
        pairs = [(name, color) for name, color in pairs if name]
        raw_assignees = item.get("assignees")
        assignees = tuple(
            _name(a) for a in (raw_assignees if isinstance(raw_assignees, list) else []) if a
        )
        milestone = item.get("milestone")
        number = item.get("number" if github else "iid")
        state = _text(item.get("state"))
        count = item.get("comments" if github else "user_notes_count")
        return Issue(
            number=number if isinstance(number, int) else 0,
            title=_text(item.get("title")),
            state="open" if state in ("open", "opened") else "closed",
            author=_name(item.get("user" if github else "author")),
            created=_day(item.get("created_at")),
            updated=_day(item.get("updated_at")),
            comments=count if isinstance(count, int) else 0,
            url=_text(item.get("html_url" if github else "web_url")),
            body=_text(item.get("body" if github else "description")),
            labels=tuple(name for name, _color in pairs),
            label_colors=tuple(color for _name, color in pairs),
            assignees=tuple(a for a in assignees if a),
            milestone=_text(milestone.get("title")) if isinstance(milestone, dict) else "",
        )


_HEX = re.compile(r"#?([0-9a-fA-F]{6})")


def _color(value: object) -> str:
    """Label color as `#rrggbb` (GitHub sends it without `#`), or "" when invalid."""
    match = _HEX.fullmatch(value) if isinstance(value, str) else None
    return f"#{match.group(1).lower()}" if match else ""


def _rate_limited(headers: object) -> bool:
    getter = getattr(headers, "get", None)
    if getter is None:
        return False
    remaining = getter("X-RateLimit-Remaining") or getter("RateLimit-Remaining")
    return bool(remaining == "0")
