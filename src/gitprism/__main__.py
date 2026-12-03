"""Entry point of the `gitprism` command."""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping
from pathlib import Path

from gitprism.display import display_connectable, missing_xcb_cursor
from gitprism.git.errors import (
    BareRepositoryError,
    GitNotFoundError,
    GitPrismError,
    GitVersionError,
    NotARepositoryError,
)
from gitprism.git.runner import GitRunner, check_git_version, locate_git
from gitprism.git.service import open_repository

EXIT_ERROR = 1
EXIT_NOT_A_REPO = 2

NO_DISPLAY_MESSAGE = (
    "gitprism: nenhum display gráfico disponível "
    "(defina DISPLAY ou WAYLAND_DISPLAY). Execute em uma sessão gráfica."
)
NO_CONNECTION_MESSAGE = (
    "gitprism: não foi possível abrir o display "
    "(verifique DISPLAY/WAYLAND_DISPLAY e se o servidor gráfico está ativo)."
)
NO_XCB_CURSOR_MESSAGE = (
    "gitprism: falta a biblioteca libxcb-cursor0 exigida pelo Qt "
    "(Debian/Ubuntu: sudo apt install libxcb-cursor0)."
)


def display_available(env: Mapping[str, str], platform: str) -> bool:
    """Whether a graphical environment is available (always true on macOS and Windows)."""
    if platform in ("darwin", "win32", "cygwin"):
        return True
    if env.get("QT_QPA_PLATFORM"):
        return True
    return bool(env.get("DISPLAY") or env.get("WAYLAND_DISPLAY"))


def main() -> int:
    """Validate the environment and open the window. Returns the exit code."""
    try:
        git = locate_git()
        runner = GitRunner(git, Path.cwd())
        check_git_version(runner)
        service = open_repository(runner)
    except (NotARepositoryError, BareRepositoryError) as exc:
        print(exc.message, file=sys.stderr)
        return EXIT_NOT_A_REPO
    except (GitNotFoundError, GitVersionError, GitPrismError) as exc:
        print(f"gitprism: {exc.message}", file=sys.stderr)
        return EXIT_ERROR

    if not display_available(os.environ, sys.platform):
        print(NO_DISPLAY_MESSAGE, file=sys.stderr)
        return EXIT_ERROR

    if not display_connectable(os.environ, sys.platform):
        print(NO_CONNECTION_MESSAGE, file=sys.stderr)
        return EXIT_ERROR
    if missing_xcb_cursor(os.environ, sys.platform):
        print(NO_XCB_CURSOR_MESSAGE, file=sys.stderr)
        return EXIT_ERROR

    try:
        from gitprism.gui.app import run_gui
    except ImportError as exc:
        print(
            f"gitprism: PySide6 não está instalado ou não pôde ser carregado: {exc}",
            file=sys.stderr,
        )
        return EXIT_ERROR

    try:
        return run_gui(service)
    except Exception as exc:  # last line of defense: never show a traceback to the user
        print(f"gitprism: erro inesperado: {exc}", file=sys.stderr)
        return EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())
