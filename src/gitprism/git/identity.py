"""Commit identity (`user.name` / `user.email`) of the repository. No UI dependency.

Only the repository's own config (`--local`) is ever written; the global file
is read to show what applies when the local value is removed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from gitprism.git.errors import GitPrismError
from gitprism.git.runner import GitRunner

_EMAIL_RE = re.compile(r"[^@\s<>]+@[^@\s<>]+")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
MAX_LENGTH = 200

MSG_NAME_EMPTY = "Informe o nome."
MSG_EMAIL_EMPTY = "Informe o e-mail."
MSG_NAME_INVALID = "O nome não pode ter quebras de linha nem caracteres de controle."
MSG_EMAIL_INVALID = "E-mail inválido: use o formato nome@dominio."
MSG_TOO_LONG = "Texto longo demais (máximo de 200 caracteres)."


class IdentityError(GitPrismError):
    """The name or e-mail is not acceptable."""


@dataclass(frozen=True)
class Identity:
    name: str | None = None
    email: str | None = None

    @property
    def complete(self) -> bool:
        return bool(self.name) and bool(self.email)


@dataclass(frozen=True)
class IdentityInfo:
    local: Identity  # set in this repository
    inherited: Identity  # what applies without a local value (global/system)
    effective: Identity  # what the next commit will use


def validate_identity(name: str, email: str) -> tuple[str, str]:
    """Return the cleaned (name, email) or raise `IdentityError`."""
    name, email = name.strip(), email.strip()
    if not name:
        raise IdentityError(MSG_NAME_EMPTY)
    if not email:
        raise IdentityError(MSG_EMAIL_EMPTY)
    if len(name) > MAX_LENGTH or len(email) > MAX_LENGTH:
        raise IdentityError(MSG_TOO_LONG)
    if _CONTROL_RE.search(name):
        raise IdentityError(MSG_NAME_INVALID)
    if _CONTROL_RE.search(email) or _EMAIL_RE.fullmatch(email) is None:
        raise IdentityError(MSG_EMAIL_INVALID)
    return name, email


class IdentityService:
    def __init__(self, runner: GitRunner) -> None:
        self._runner = runner

    def _get(self, key: str, *scope: str) -> str | None:
        result = self._runner.run(["config", *scope, "--get", key], ok_codes=(0, 1))
        value = result.stdout.strip() if result.returncode == 0 else ""
        return value or None

    def _identity(self, *scope: str) -> Identity:
        return Identity(self._get("user.name", *scope), self._get("user.email", *scope))

    def _inherited(self, key: str, local: str | None) -> str | None:
        """The value of `key` that applies without the repository's own entry."""
        if local is None:
            return self._get(key)
        for scope in ("--global", "--system"):
            value = self._get(key, scope)
            if value is not None:
                return value
        return None

    def read(self) -> IdentityInfo:
        local = self._identity("--local")
        effective = self._identity()
        inherited = Identity(
            self._inherited("user.name", local.name), self._inherited("user.email", local.email)
        )
        return IdentityInfo(local, inherited, effective)

    def save_local(self, name: str, email: str) -> Identity:
        """Write the identity into this repository's config."""
        name, email = validate_identity(name, email)
        self._runner.run(["config", "--local", "--replace-all", "user.name", name])
        self._runner.run(["config", "--local", "--replace-all", "user.email", email])
        return Identity(name, email)

    def clear_local(self) -> None:
        """Remove the repository's own identity so the global one applies again."""
        for key in ("user.name", "user.email"):
            self._runner.run(["config", "--local", "--unset-all", key], ok_codes=(0, 5))
