"""History tab: Diff / new version / old version of the selected file."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QCoreApplication
from pytestqt.qtbot import QtBot

from gitprism.git.models import FileStat
from gitprism.git.service import GitService
from gitprism.gui.commit_diff import MSG_NO_NEW, MSG_NO_OLD, ViewMode, version_target
from gitprism.gui.diff_format import LineKind
from gitprism.gui.diff_render import render_file
from gitprism.gui.main_window import MainWindow
from gitprism.gui.state import TAB_HISTORY
from tests.conftest import MakeWindow, git

C = "c" * 40
P = "p" * 40


def settle(qtbot: QtBot, window: MainWindow) -> None:
    qtbot.waitUntil(window.is_idle, timeout=15000)
    QCoreApplication.processEvents()
    qtbot.waitUntil(window.is_idle, timeout=15000)


def test_version_target_rules() -> None:
    modified = FileStat("a.py", "M")
    assert version_target(C, (P,), modified, ViewMode.NEW).revision == C
    old = version_target(C, (P,), modified, ViewMode.OLD)
    assert old.revision == P and "antes deste commit" in old.title
    renamed = FileStat("novo.py", "R", "velho.py")
    assert version_target(C, (P,), renamed, ViewMode.OLD).path == "velho.py"
    assert version_target(C, (P,), renamed, ViewMode.NEW).path == "novo.py"
    assert version_target(C, (P,), FileStat("x", "A"), ViewMode.OLD).missing == MSG_NO_OLD
    assert version_target(C, (), modified, ViewMode.OLD).missing == MSG_NO_OLD
    assert version_target(C, (P,), FileStat("x", "D"), ViewMode.NEW).missing == MSG_NO_NEW
    merge = version_target(C, (P, "q" * 40), modified, ViewMode.OLD)
    assert merge.revision == P


def test_render_file_numbers_lines_and_highlights() -> None:
    lines = render_file("a.py", "def f():\n    return 1\n", "── a.py ──")
    assert lines[0].kind is LineKind.FILE_HEADER
    assert [(line.new_no, line.text) for line in lines[1:]] == [
        (1, "def f():"),
        (2, "    return 1"),
    ]
    assert all(line.old_no is None for line in lines)
    assert any(span.role == "keyword" for span in lines[1].syntax)


def _open(qtbot: QtBot, window: MainWindow, path: str) -> None:
    window.refresh()
    settle(qtbot, window)
    window.tabs.setCurrentIndex(TAB_HISTORY)
    settle(qtbot, window)
    window.history.table.selectRow(0)
    settle(qtbot, window)
    panel = window.history.commit_files
    paths = [row[1] for row in panel.row_texts()]
    panel.select_row(next(i for i, p in enumerate(paths) if path in p))
    settle(qtbot, window)


def _mode(qtbot: QtBot, window: MainWindow, mode: ViewMode) -> str:
    window.history.nav_bar.mode_buttons[mode].click()
    settle(qtbot, window)
    return window.history.diff_view.toPlainText()


def test_switch_between_diff_new_and_old(
    qtbot: QtBot, committed_repo: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    (committed_repo / "a.txt").write_text("um\ndois\n")
    git(committed_repo, "commit", "-q", "-am", "segunda linha")
    window, rec = make_window(committed_service)
    _open(qtbot, window, "a.txt")
    view = window.history.diff_view
    assert "+dois" in view.toPlainText() and not view.showing_file
    new = _mode(qtbot, window, ViewMode.NEW)
    assert "versão nova" in new and "um\ndois" in new and "+dois" not in new
    assert view.showing_file
    old = _mode(qtbot, window, ViewMode.OLD)
    assert "versão antiga" in old and "dois" not in old.split("──", 2)[-1]
    # The mode stays when moving to another commit; "All files" always shows the diff.
    window.history.commit_files.select_row(0)
    settle(qtbot, window)
    assert not view.showing_file
    nav = window.history.nav_bar
    assert not nav.mode_buttons[ViewMode.NEW].isEnabled()
    assert nav.mode_buttons[ViewMode.DIFF].isEnabled()
    assert _mode(qtbot, window, ViewMode.DIFF) and rec.errors == []


def test_created_and_deleted_files(
    qtbot: QtBot, committed_repo: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    (committed_repo / "novo.txt").write_text("conteúdo\n")
    git(committed_repo, "add", "novo.txt")
    git(committed_repo, "rm", "-q", "a.txt")
    git(committed_repo, "commit", "-q", "-m", "troca")
    window, rec = make_window(committed_service)
    _open(qtbot, window, "novo.txt")
    assert MSG_NO_OLD in _mode(qtbot, window, ViewMode.OLD)
    assert "conteúdo" in _mode(qtbot, window, ViewMode.NEW)
    panel = window.history.commit_files
    paths = [row[1] for row in panel.row_texts()]
    panel.select_row(paths.index("a.txt"))
    settle(qtbot, window)
    assert MSG_NO_NEW in window.history.diff_view.toPlainText()
    assert "um" in _mode(qtbot, window, ViewMode.OLD) and rec.errors == []


def test_renamed_file_old_version_uses_source_path(
    qtbot: QtBot, committed_repo: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    git(committed_repo, "mv", "a.txt", "b.txt")
    git(committed_repo, "commit", "-q", "-m", "renomeia")
    window, rec = make_window(committed_service)
    _open(qtbot, window, "b.txt")
    old = _mode(qtbot, window, ViewMode.OLD)
    assert "a.txt · versão antiga" in old and "um" in old and rec.errors == []
