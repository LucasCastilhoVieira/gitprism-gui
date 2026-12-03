"""GUI: file filter, Tools menu, cherry-pick, merge with preview and banner."""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import QCoreApplication
from pytestqt.qtbot import QtBot

from gitprism.git.integration import Operation
from gitprism.git.service import GitService
from gitprism.gui.cherry_pick_dialog import CherryPickDialog
from gitprism.gui.main_window import MainWindow
from gitprism.gui.merge_dialog import MergeDialog
from tests.conftest import MakeWindow, git


def settle(qtbot: QtBot, window: MainWindow) -> None:
    qtbot.waitUntil(window.is_idle, timeout=15000)
    QCoreApplication.processEvents()
    qtbot.waitUntil(window.is_idle, timeout=15000)


def load(qtbot: QtBot, window: MainWindow) -> None:
    window.refresh()
    settle(qtbot, window)


def _commit(repo: Path, name: str, text: str, message: str) -> None:
    (repo / name).write_text(text)
    git(repo, "add", "--", name)
    git(repo, "commit", "-qm", message)


@pytest.fixture
def two_branches(committed_repo: Path) -> Path:
    git(committed_repo, "switch", "-q", "-c", "dev")
    _commit(committed_repo, "b.txt", "b\n", "add b")
    _commit(committed_repo, "c.txt", "c\n", "add c")
    _commit(committed_repo, "a.txt", "dev\n", "dev muda a")
    git(committed_repo, "switch", "-q", "main")
    return committed_repo


def test_changes_filter_by_name_and_path(
    qtbot: QtBot, committed_repo: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    (committed_repo / "src").mkdir()
    (committed_repo / "src" / "App.py").write_text("x\n")
    (committed_repo / "notes.md").write_text("n\n")
    (committed_repo / "a.txt").write_text("mudou\n")
    window, _ = make_window(committed_service)
    load(qtbot, window)
    window.find_action.trigger()
    assert window.files.filter_edit.hasFocus() or window.files.filter_edit.isVisible()
    window.files.filter_edit.setText("SRC/app")
    visible = [leaf.text(0) for leaf in window.files.visible_leaves()]
    assert visible == ["?  src/App.py"]
    assert window.files.filter_info.text() == "1 de 3 arquivos"
    assert window.files.selected_change() is not None
    assert window.files.selected_change().path == "src/App.py"  # type: ignore[union-attr]
    window.files.filter_edit.setText("[*")
    assert window.files.visible_leaves() == []
    assert "Nenhum arquivo" in window.files.filter_info.text()
    window.files.clear_filter()
    assert len(window.files.visible_leaves()) == 3
    assert not window.files.filter_info.isVisible()


def test_tools_menu_has_integration_actions(
    qtbot: QtBot, committed_service: GitService, make_window: MakeWindow
) -> None:
    window, _ = make_window(committed_service)
    load(qtbot, window)
    texts = [a.text() for a in window.integration.menu.actions() if a.text()]
    assert texts[:2] == ["Todas as ferramentas…", "Buscar ação…"]
    assert any("Cherry-pick" in t for t in texts) and any("Merge com prévia" in t for t in texts)
    assert "Ctrl+Shift+K" in window.integration.cherry_pick_action.toolTip()
    assert window.integration.merge_action.isEnabled()
    assert not window.integration.continue_action.isEnabled()
    assert not window.integration.banner.isVisibleTo(window)


def test_cherry_pick_range_from_dialog(
    qtbot: QtBot, two_branches: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    window, rec = make_window(committed_service)
    load(qtbot, window)
    dialog = window.integration.open_cherry_pick()
    assert isinstance(dialog, CherryPickDialog)
    dialog.source.setCurrentText("dev")
    dialog.target.setCurrentText("main")
    qtbot.waitUntil(lambda: len(dialog.commits) == 3, timeout=15000)
    assert [c.subject for c in dialog.commits] == ["dev muda a", "add c", "add b"]
    dialog.select_rows([1, 2])
    assert [c.subject for c in dialog.selected_commits()] == ["add b", "add c"]
    assert "2 commits" in dialog.summary.text()
    assert dialog.apply_button.isEnabled()
    dialog.submit()
    settle(qtbot, window)
    assert "main" in rec.confirms[-1] and "add b" in rec.confirms[-1]
    assert git(two_branches, "log", "--format=%s", "-2").split("\n")[:2] == ["add c", "add b"]
    assert git(two_branches, "branch", "--show-current").strip() == "main"
    assert window.integration.dialog is None
    assert rec.errors == []


def test_cherry_pick_dialog_same_branch_blocked(
    qtbot: QtBot, two_branches: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    window, _ = make_window(committed_service)
    load(qtbot, window)
    dialog = window.integration.open_cherry_pick()
    assert dialog is not None
    dialog.target.setCurrentText(dialog.source.currentText())
    assert not dialog.apply_button.isEnabled()
    assert "diferentes" in dialog.summary.text()


def test_cherry_pick_conflict_shows_banner_then_abort(
    qtbot: QtBot, two_branches: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    _commit(two_branches, "a.txt", "main\n", "main muda a")
    window, rec = make_window(committed_service)
    load(qtbot, window)
    dialog = window.integration.open_cherry_pick()
    assert dialog is not None
    dialog.source.setCurrentText("dev")
    dialog.target.setCurrentText("main")
    qtbot.waitUntil(lambda: len(dialog.commits) == 3, timeout=15000)
    dialog.select_rows([0])
    dialog.submit()
    settle(qtbot, window)
    assert window.integration.operation is Operation.CHERRY_PICK
    assert window.integration.banner.isVisibleTo(window)
    assert "conflito" in window.integration.banner.label.text()
    assert window.tabs.currentIndex() == 0
    window.integration.abort_operation()
    settle(qtbot, window)
    assert "Abortar" in rec.confirms[-1]
    assert window.integration.operation is None
    assert not window.integration.banner.isVisibleTo(window)
    assert (two_branches / "a.txt").read_text() == "main\n"


def test_merge_dialog_preview_partial_and_full(
    qtbot: QtBot, two_branches: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    _commit(two_branches, "a.txt", "main\n", "main muda a")
    window, rec = make_window(committed_service)
    load(qtbot, window)
    dialog = window.integration.open_merge()
    assert isinstance(dialog, MergeDialog)
    qtbot.waitUntil(lambda: dialog.preview is not None, timeout=15000)
    preview = dialog.preview
    assert preview is not None and preview.conflicts == frozenset({"a.txt"})
    assert "1 arquivo(s) com conflito" in dialog.summary.text()
    assert sorted(dialog.checked_paths()) == ["a.txt", "b.txt", "c.txt"]
    assert dialog.apply_button.text() == "Mesclar tudo"
    qtbot.waitUntil(lambda: "a.txt" in dialog.diff_view.toPlainText(), timeout=15000)
    assert git(two_branches, "status", "--porcelain").strip() == ""

    dialog.set_checked("b.txt", False)
    assert dialog.is_partial()
    assert not dialog.apply_button.isEnabled()
    assert "desmarque a.txt" in dialog.mode_label.text()
    dialog.set_checked("a.txt", False)
    assert dialog.apply_button.isEnabled()
    assert dialog.apply_button.text() == "Criar commit com 1 arquivo(s)"
    assert "NÃO ficará marcada" in dialog.mode_label.text()
    assert dialog.message.isVisible()
    dialog.submit()
    settle(qtbot, window)
    assert "não ficará marcada" in rec.confirms[-1]
    assert (two_branches / "c.txt").exists() and not (two_branches / "b.txt").exists()
    assert git(two_branches, "rev-list", "--parents", "-1", "HEAD").count(" ") == 1

    second = window.integration.open_merge()
    assert second is not None
    qtbot.waitUntil(lambda: second.preview is not None, timeout=15000)
    second.submit()
    settle(qtbot, window)
    assert window.integration.operation is Operation.MERGE
    assert window.integration.banner.isVisibleTo(window)
    (two_branches / "a.txt").write_text("juntos\n")
    git(two_branches, "add", "a.txt")
    load(qtbot, window)
    assert window.integration.banner.continue_button.isEnabled()
    window.integration.continue_operation()
    settle(qtbot, window)
    assert window.integration.operation is None
    assert git(two_branches, "rev-list", "--parents", "-1", "HEAD").count(" ") == 2
    assert rec.errors == []


def test_merge_requires_clean_tree_reports_error(
    qtbot: QtBot, two_branches: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    window, rec = make_window(committed_service)
    load(qtbot, window)
    dialog = window.integration.open_merge()
    assert dialog is not None
    qtbot.waitUntil(lambda: dialog.preview is not None, timeout=15000)
    (two_branches / "a.txt").write_text("sujo\n")
    dialog.submit()
    settle(qtbot, window)
    assert rec.errors and "não commitadas" in rec.errors[-1][1]
    assert (two_branches / "a.txt").read_text() == "sujo\n"
