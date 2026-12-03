from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest
from PySide6.QtCore import QCoreApplication
from pytestqt.qtbot import QtBot

from gitprism.git.amend import AmendError, AmendService
from gitprism.git.errors import GitCommandError
from gitprism.git.runner import GitRunner
from gitprism.git.service import GitService
from gitprism.gui.main_window import MainWindow
from tests.conftest import GIT, Recorder, commit_file, git, init_repo


def amend_for(repo: Path) -> AmendService:
    return AmendService(GitRunner(GIT, repo))


def test_amend_message_and_staged_files(committed_repo: Path) -> None:
    commit_file(committed_repo, "b.txt")
    (committed_repo / "c.txt").write_text("c\n")
    git(committed_repo, "add", "c.txt")
    (committed_repo / "d.txt").write_text("fora do stage\n")
    service = amend_for(committed_repo)
    target = service.target()
    assert target.staged == ("c.txt",) and target.subject == "add b.txt"
    before = git(committed_repo, "rev-list", "--count", "HEAD").strip()
    service.amend("mensagem nova\n\ncorpo", target.full_hash)
    assert git(committed_repo, "rev-list", "--count", "HEAD").strip() == before
    assert git(committed_repo, "log", "-1", "--format=%B").strip() == "mensagem nova\n\ncorpo"
    files = git(committed_repo, "show", "--name-only", "--format=", "HEAD").split()
    assert sorted(files) == ["b.txt", "c.txt"]
    assert not (git(committed_repo, "status", "--porcelain").startswith("A"))
    assert "d.txt" in git(committed_repo, "status", "--porcelain")  # untouched
    old = target.full_hash
    assert old[:7] in git(committed_repo, "reflog", "--no-color")


def test_amend_blocked_cases(tracked: tuple[Path, Path], tmp_path: Path) -> None:
    work, _remote = tracked
    assert "enviado" in (amend_for(work).block_reason() or "")  # on origin/main
    with pytest.raises(AmendError):
        amend_for(work).target()
    empty = amend_for(init_repo(tmp_path / "vazio"))
    assert empty.block_reason() == "O repositório ainda não tem commits."


def test_amend_blocked_for_merge_and_in_progress(committed_repo: Path) -> None:
    git(committed_repo, "switch", "-q", "-c", "f")
    commit_file(committed_repo, "f.txt")
    git(committed_repo, "switch", "-q", "main")
    commit_file(committed_repo, "m.txt")
    git(committed_repo, "merge", "-q", "--no-ff", "-m", "merge", "f")
    assert "merge" in (amend_for(committed_repo).block_reason() or "")


def test_amend_refuses_empty_message_and_changed_head(committed_repo: Path) -> None:
    commit_file(committed_repo, "b.txt")
    service = amend_for(committed_repo)
    target = service.target()
    with pytest.raises(GitCommandError):
        service.amend("   ", target.full_hash)
    with pytest.raises(AmendError):
        service.amend("x", "0" * 40)
    assert git(committed_repo, "rev-parse", "HEAD").strip() == target.full_hash


def test_amend_dialog_flow(
    qtbot: QtBot,
    committed_repo: Path,
    committed_service: GitService,
    make_window: Callable[[GitService], tuple[MainWindow, Recorder]],
) -> None:
    commit_file(committed_repo, "b.txt")
    window, rec = make_window(committed_service)
    window.refresh()
    qtbot.waitUntil(window.is_idle, timeout=15000)
    assert "Ctrl+Alt+E" in window.amend.action.toolTip()
    window.amend.action.trigger()
    qtbot.waitUntil(lambda: window.amend.dialog is not None, timeout=15000)
    dialog = window.amend.dialog
    assert dialog is not None and dialog.edit.toPlainText() == "add b.txt"
    dialog.edit.setPlainText("   ")
    assert not dialog.ok_button.isEnabled()
    dialog.edit.setPlainText("mensagem corrigida")
    dialog.submit()
    qtbot.waitUntil(window.is_idle, timeout=15000)
    QCoreApplication.processEvents()
    assert git(committed_repo, "log", "-1", "--format=%s").strip() == "mensagem corrigida"
    assert rec.errors == []


def test_amend_blocked_reports_error(
    qtbot: QtBot,
    tracked: tuple[Path, Path],
    service_for: Callable[[Path], GitService],
    make_window: Callable[[GitService], tuple[MainWindow, Recorder]],
) -> None:
    work, _remote = tracked
    window, rec = make_window(service_for(work))
    window.refresh()
    qtbot.waitUntil(window.is_idle, timeout=15000)
    window.amend.action.trigger()
    qtbot.waitUntil(lambda: bool(rec.errors), timeout=15000)
    assert window.amend.dialog is None
    assert "enviado" in rec.errors[0][1]
