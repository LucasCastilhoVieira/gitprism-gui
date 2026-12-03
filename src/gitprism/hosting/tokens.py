"""Access tokens, kept only on this machine.

Lookup order for a host: environment variable (only for github.com / gitlab.com),
then the token saved by the user for that exact host. A token is never sent to
a host other than the one it was saved for, never written to git config, and
never logged. Saving uses the system keyring when the `keyring` package is
installed, otherwise a private file (`0600`) in the user's config directory.
"""

from __future__ import annotations

import importlib
import json
import os
import tempfile
from collections.abc import Mapping
from pathlib import Path
from types import ModuleType

from gitprism.hosting.remote import HostingError, Provider

SERVICE = "gitprism"
MAX_TOKEN_CHARS = 512
ENV_VARS = {
    Provider.GITHUB: ("GITHUB_TOKEN", "GH_TOKEN"),
    Provider.GITLAB: ("GITLAB_TOKEN",),
}
ENV_HOSTS = {Provider.GITHUB: "github.com", Provider.GITLAB: "gitlab.com"}
MSG_BAD_TOKEN = "Token inválido: cole só o token, sem espaços nem quebras de linha."  # noqa: S105


def config_dir(env: Mapping[str, str] | None = None) -> Path:
    environ = os.environ if env is None else env
    base = environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "gitprism"


def clean_token(raw: str) -> str:
    token = raw.strip()
    if not token or len(token) > MAX_TOKEN_CHARS:
        raise HostingError(MSG_BAD_TOKEN)
    if any(ch.isspace() or not ch.isprintable() for ch in token):
        raise HostingError(MSG_BAD_TOKEN)
    return token


def _load_keyring() -> ModuleType | None:
    try:
        return importlib.import_module("keyring")
    except ImportError:
        return None


class TokenStore:
    def __init__(
        self,
        path: Path | None = None,
        env: Mapping[str, str] | None = None,
        *,
        use_keyring: bool = True,
    ) -> None:
        self._env = os.environ if env is None else env
        self._path = path if path is not None else config_dir(self._env) / "tokens.json"
        self._keyring = _load_keyring() if use_keyring else None

    def _from_env(self, provider: Provider, host: str) -> str | None:
        if host != ENV_HOSTS[provider]:
            return None
        for name in ENV_VARS[provider]:
            value = self._env.get(name, "").strip()
            if value:
                return value
        return None

    def _from_keyring(self, host: str) -> str | None:
        if self._keyring is None:
            return None
        try:
            value = self._keyring.get_password(SERVICE, host)
        except Exception:  # a broken backend must not break the app
            return None
        return value if isinstance(value, str) and value else None

    def _read_file(self) -> dict[str, str]:
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if not isinstance(data, dict):
            return {}
        return {k: v for k, v in data.items() if isinstance(k, str) and isinstance(v, str)}

    def get(self, provider: Provider, host: str) -> str | None:
        return (
            self._from_env(provider, host)
            or self._from_keyring(host)
            or self._read_file().get(host)
            or None
        )

    def source(self, provider: Provider, host: str) -> str | None:
        """Where the token for `host` comes from: "env", "saved" or None."""
        if self._from_env(provider, host):
            return "env"
        if self._from_keyring(host) or self._read_file().get(host):
            return "saved"
        return None

    def save(self, host: str, raw_token: str) -> str:
        """Store the token for `host`. Returns where it went: "keyring" or "file"."""
        token = clean_token(raw_token)
        if self._keyring is not None:
            try:
                self._keyring.set_password(SERVICE, host, token)
            except Exception:  # noqa: S110 - fall back to the private file
                pass
            else:
                self._drop_from_file(host)
                return "keyring"
        data = self._read_file()
        data[host] = token
        self._write_file(data)
        return "file"

    def delete(self, host: str) -> None:
        if self._keyring is not None:
            try:
                self._keyring.delete_password(SERVICE, host)
            except Exception:  # noqa: S110 - not stored there
                pass
        self._drop_from_file(host)

    def _drop_from_file(self, host: str) -> None:
        data = self._read_file()
        if host in data:
            del data[host]
            self._write_file(data)

    def _write_file(self, data: dict[str, str]) -> None:
        directory = self._path.parent
        directory.mkdir(parents=True, exist_ok=True)
        os.chmod(directory, 0o700)
        fd, tmp = tempfile.mkstemp(dir=directory, prefix=".tokens-")
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(data, handle)
            os.replace(tmp, self._path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
