"""Git runner: the only layer that uses `subprocess`.

Every command runs with an argument list and without a shell.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess  # noqa: S404
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from gitprism.git.errors import (
    GitCommandError,
    GitNotFoundError,
    GitTimeoutError,
    GitVersionError,
)

LOCAL_TIMEOUT = 10.0
REMOTE_TIMEOUT = 120.0
MAX_ERROR_CHARS = 2000
MIN_GIT_VERSION = (2, 23)


@dataclass(frozen=True)
class GitResult:
    """Result of a git command."""

    returncode: int
    stdout: str
    stderr: str


def locate_git() -> str:
    """Return the path of the git binary or raise `GitNotFoundError`."""
    path = shutil.which("git")
    if path is None:
        raise GitNotFoundError("git não encontrado no PATH")
    return path


def truncate_error(text: str) -> str:
    """Limit the error message to `MAX_ERROR_CHARS` characters."""
    text = text.strip()
    if len(text) > MAX_ERROR_CHARS:
        return text[:MAX_ERROR_CHARS] + "…"
    return text


def _build_env(extra: Mapping[str, str] | None = None) -> dict[str, str]:
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["LC_ALL"] = "C"
    env["GIT_EDITOR"] = "true"
    env["GIT_LITERAL_PATHSPECS"] = "1"
    # Reads such as `git status` must not rewrite the index: the file watcher would
    # see it and refresh in a loop.
    env["GIT_OPTIONAL_LOCKS"] = "0"
    if extra:
        env.update(extra)
    return env


class GitRunner:
    """Run git commands in a fixed directory."""

    def __init__(self, git_binary: str, cwd: Path) -> None:
        self._git = git_binary
        self._cwd = cwd

    @property
    def cwd(self) -> Path:
        return self._cwd

    @property
    def binary(self) -> str:
        return self._git

    def with_cwd(self, cwd: Path) -> GitRunner:
        """Create an equivalent runner pointing at another directory."""
        return GitRunner(self._git, cwd)

    def run(
        self,
        args: Sequence[str],
        *,
        timeout: float = LOCAL_TIMEOUT,
        ok_codes: Collection[int] = (0,),
        env: Mapping[str, str] | None = None,
    ) -> GitResult:
        """Run `git <args>`.

        Raises `GitTimeoutError` on timeout and `GitCommandError` if the exit
        code is not in `ok_codes`.
        """
        command = [self._git, *args]
        try:
            completed = subprocess.run(  # noqa: S603
                command,
                cwd=self._cwd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                stdin=subprocess.DEVNULL,
                env=_build_env(env),
                timeout=timeout,
                shell=False,
                check=False,
                start_new_session=True,
            )
        except subprocess.TimeoutExpired as exc:
            raise GitTimeoutError("Operação excedeu o tempo limite") from exc
        except OSError as exc:
            raise GitCommandError(f"Não foi possível executar o git: {exc}") from exc

        result = GitResult(completed.returncode, completed.stdout, completed.stderr)
        if result.returncode not in ok_codes:
            detail = truncate_error(result.stderr) or truncate_error(result.stdout)
            raise GitCommandError(
                detail or f"git falhou com código {result.returncode}", result.returncode
            )
        return result


def check_git_version(runner: GitRunner) -> tuple[int, int]:
    """Check that the installed git is >= `MIN_GIT_VERSION`; returns (major, minor)."""
    output = runner.run(["--version"]).stdout
    match = re.search(r"(\d+)\.(\d+)", output)
    if match is None:
        raise GitVersionError(f"Não foi possível identificar a versão do git: {output.strip()}")
    version = (int(match.group(1)), int(match.group(2)))
    if version < MIN_GIT_VERSION:
        needed = ".".join(map(str, MIN_GIT_VERSION))
        raise GitVersionError(
            f"git {version[0]}.{version[1]} detectado; é necessário git >= {needed}"
        )
    return version
