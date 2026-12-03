"""Find which hosting service (GitHub or GitLab) the repository's remote points to.

Credentials embedded in a remote URL (`https://user:token@host/...`) are
discarded here and never leave this module.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from urllib.parse import urlsplit

from gitprism.git.errors import GitPrismError
from gitprism.git.runner import GitRunner

PREFERRED_REMOTE = "origin"
CONFIG_PROVIDER = "gitprism.provider"
_SCP_RE = re.compile(r"^(?:[^@/\s]+@)?(?P<host>[A-Za-z0-9.-]+):(?!//)(?P<path>[^\s]+)$")
_PATH_RE = re.compile(r"^[\w.\-]+(?:/[\w.\-]+)+$")
_HOST_RE = re.compile(r"^[a-z0-9]([a-z0-9.-]*[a-z0-9])?$")

MSG_NO_REMOTE = "Este repositório não tem remote configurado: não há issues para mostrar."
MSG_BAD_URL = "Não foi possível entender a URL do remote."
MSG_UNKNOWN = (
    "O remote ({host}) não é reconhecido como GitHub ou GitLab. Para forçar, rode: "
    "git config gitprism.provider github  (ou gitlab)"
)


class HostingError(GitPrismError):
    """The hosting service or its configuration prevents the operation."""


class Provider(Enum):
    GITHUB = "github"
    GITLAB = "gitlab"

    @property
    def label(self) -> str:
        return {"github": "GitHub", "gitlab": "GitLab"}[self.value]


@dataclass(frozen=True)
class RemoteRepo:
    provider: Provider
    host: str
    path: str  # "owner/repo" (GitHub) or "group/sub/repo" (GitLab)

    @property
    def api_base(self) -> str:
        if self.provider is Provider.GITHUB:
            return (
                "https://api.github.com"
                if self.host == "github.com"
                else (f"https://{self.host}/api/v3")
            )
        return f"https://{self.host}/api/v4"

    @property
    def web_url(self) -> str:
        return f"https://{self.host}/{self.path}"


def parse_remote_url(url: str) -> tuple[str, str] | None:
    """(host, path) of a remote URL, without credentials or the `.git` suffix."""
    text = url.strip()
    host: str | None
    if "://" in text:
        parts = urlsplit(text)
        if parts.scheme not in ("https", "http", "ssh", "git"):
            return None
        host, path = parts.hostname, parts.path
    else:
        match = _SCP_RE.match(text)
        if match is None:
            return None
        host, path = match.group("host"), match.group("path")
    if not host:
        return None
    host = host.lower()
    path = path.strip("/").removesuffix(".git").strip("/")
    if _HOST_RE.fullmatch(host) is None or _PATH_RE.fullmatch(path) is None:
        return None
    if any(part in (".", "..") for part in path.split("/")):
        return None
    return host, path


def detect_provider(host: str, override: str | None = None) -> Provider | None:
    if override:
        try:
            return Provider(override.strip().lower())
        except ValueError:
            return None
    if host == "github.com" or host.startswith("github."):
        return Provider.GITHUB
    if host == "gitlab.com" or "gitlab" in host:
        return Provider.GITLAB
    return None


def detect_remote(runner: GitRunner) -> RemoteRepo:
    """The hosting repository behind `origin` (or the first remote)."""
    names = runner.run(["remote"]).stdout.split()
    if not names:
        raise HostingError(MSG_NO_REMOTE)
    name = PREFERRED_REMOTE if PREFERRED_REMOTE in names else names[0]
    url = runner.run(["remote", "get-url", name]).stdout.strip()
    parsed = parse_remote_url(url)
    if parsed is None:
        raise HostingError(MSG_BAD_URL)
    host, path = parsed
    override = runner.run(["config", "--get", CONFIG_PROVIDER], ok_codes=(0, 1)).stdout.strip()
    provider = detect_provider(host, override or None)
    if provider is None:
        raise HostingError(MSG_UNKNOWN.format(host=host))
    if provider is Provider.GITHUB and path.count("/") != 1:
        raise HostingError(MSG_BAD_URL)
    return RemoteRepo(provider, host, path)
