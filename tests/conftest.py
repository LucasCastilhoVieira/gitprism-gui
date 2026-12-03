from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest
from PySide6.QtWidgets import QWidget
from pytestqt.qtbot import QtBot

from gitprism.git.runner import GitRunner
from gitprism.git.service import GitService, open_repository
from gitprism.gui.main_window import MainWindow

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

GIT = shutil.which("git") or "git"


def git(cwd: Path, *args: str) -> str:
    done = subprocess.run(
        [GIT, *args], cwd=cwd, capture_output=True, text=True, check=True, stdin=subprocess.DEVNULL
    )
    return done.stdout


def init_repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    git(path, "init", "-q", "-b", "main")
    git(path, "config", "user.name", "Teste")
    git(path, "config", "user.email", "teste@example.com")
    git(path, "config", "commit.gpgsign", "false")
    return path


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return init_repo(tmp_path / "repo")


@pytest.fixture
def committed_repo(repo: Path) -> Path:
    (repo / "a.txt").write_text("um\n")
    git(repo, "add", "a.txt")
    git(repo, "commit", "-q", "-m", "inicial")
    return repo


@pytest.fixture
def service_for() -> Callable[[Path], GitService]:
    def make(path: Path) -> GitService:
        return open_repository(GitRunner(GIT, path))

    return make


@pytest.fixture
def service(repo: Path, service_for: Callable[[Path], GitService]) -> GitService:
    return service_for(repo)


@pytest.fixture
def committed_service(
    committed_repo: Path, service_for: Callable[[Path], GitService]
) -> GitService:
    return service_for(committed_repo)


def make_remote(tmp_path: Path, source: Path) -> Path:
    """Create a bare 'origin' remote for `source` and push the main branch."""
    remote = tmp_path / "remote.git"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
    git(source, "remote", "add", "origin", str(remote))
    return remote


def clone(tmp_path: Path, remote: Path, name: str) -> Path:
    target = tmp_path / name
    git(tmp_path, "clone", "-q", str(remote), str(target))
    git(target, "config", "user.name", "Outro")
    git(target, "config", "user.email", "outro@example.com")
    git(target, "config", "commit.gpgsign", "false")
    return target


def commit_file(repo: Path, name: str, content: str = "x\n") -> None:
    (repo / name).write_text(content)
    git(repo, "add", "--", name)
    git(repo, "commit", "-q", "-m", f"add {name}")


@pytest.fixture
def tracked(tmp_path: Path, committed_repo: Path) -> tuple[Path, Path]:
    """Repo with an upstream configured (origin/main) and the bare remote."""
    remote = make_remote(tmp_path, committed_repo)
    git(committed_repo, "push", "-q", "-u", "origin", "main")
    return committed_repo, remote


MakeWindow = Callable[[GitService], "tuple[MainWindow, Recorder]"]


class Recorder:
    def __init__(self) -> None:
        self.errors: list[tuple[str, str]] = []
        self.confirms: list[str] = []
        self.answer = True


@pytest.fixture
def make_window(qtbot: QtBot) -> Callable[[GitService], tuple[MainWindow, Recorder]]:
    def make(service: GitService) -> tuple[MainWindow, Recorder]:
        window = MainWindow(service)
        rec = Recorder()

        def on_error(_parent: QWidget, summary: str, details: str) -> None:
            rec.errors.append((summary, details))

        def on_confirm(_parent: QWidget, text: str, _a: str, _c: str) -> bool:
            rec.confirms.append(text)
            return rec.answer

        window.show_error_dialog = on_error
        window.ask_confirmation = on_confirm
        qtbot.addWidget(window)
        window.show()
        return window, rec

    return make
