"""Everyday shortcuts: single table, copy, discard, open and navigation."""

from __future__ import annotations

import re
import subprocess
from collections import Counter
from pathlib import Path

import pytest
from PySide6.QtCore import QUrl
from PySide6.QtGui import QAction, QGuiApplication, QKeySequence
from pytestqt.qtbot import QtBot

from gitprism.git.errors import DiscardNotAllowedError
from gitprism.git.models import FileChange, Group
from gitprism.git.service import GitService, discard_block_reason
from gitprism.gui import shortcuts
from gitprism.gui.daily_actions import discard_question, resolve_repo_file
from gitprism.gui.dialogs import HELP_TEXT
from gitprism.gui.main_window import MainWindow
from gitprism.gui.shortcuts import Context
from tests.conftest import MakeWindow, Recorder, commit_file, git
from tests.test_gui_window import load, select, settle
from tests.test_history_v2 import _open_history, _select_commit

ROOT = Path(__file__).resolve().parents[1]

# Shortcuts that existed before the shortcut table: none of them may disappear.
PREVIOUS_KEYS = (
    "F5", "Ctrl+R", "Ctrl+1", "Ctrl+2", "Ctrl+Shift+A", "Ctrl+Shift+U", "Ctrl+Enter", "Ctrl+L",
    "Ctrl+F", "Ctrl+Shift+F", "Enter", "Shift+Enter", "F3", "Shift+F3", "Alt+Down", "Alt+Up",
    "Ctrl+D", "Esc", "Ctrl+B", "Ctrl+Shift+N", "Ctrl+Shift+L", "Ctrl+Shift+P", "F1", "Ctrl+Q",
)  # fmt: skip


def _change(group: Group, path: str = "a.txt", code: str = " M") -> FileChange:
    return FileChange(path, code, group)


def _all_keys() -> set[str]:
    return {key for item in shortcuts.SHORTCUTS for key in item.all_keys}


def _clipboard() -> str:
    return QGuiApplication.clipboard().text()


def test_no_duplicate_shortcut_in_same_context() -> None:
    ids = [item.id for item in shortcuts.SHORTCUTS]
    assert len(ids) == len(set(ids))
    for context in Context:
        # GENERAL applies on every tab, so it competes with each context.
        scope = (context, Context.GENERAL) if context is not Context.GENERAL else (context,)
        keys = [
            QKeySequence(key).toString()
            for item in shortcuts.SHORTCUTS
            if any(c in scope for c in item.contexts)
            for key in item.all_keys
        ]
        repeated = [key for key, count in Counter(keys).items() if count > 1]
        assert repeated == [], (context, repeated)


def test_table_keeps_previous_shortcuts_and_integration_keys() -> None:
    assert set(PREVIOUS_KEYS) <= _all_keys()
    assert shortcuts.get("cherry_pick").keys == ("Ctrl+Shift+K",)
    assert shortcuts.get("merge").keys == ("Ctrl+Shift+M",)
    assert not shortcuts.get("cherry_pick").reserved and not shortcuts.get("merge").reserved
    for key in (
        "Ctrl+Shift+C", "Ctrl+Alt+C", "Ctrl+Shift+Delete", "Ctrl+O", "Ctrl+Shift+O",
        "Ctrl+Tab", "Ctrl+Shift+Tab",
    ):  # fmt: skip
        assert key in _all_keys()
    for item in shortcuts.SHORTCUTS:
        for key in item.keys:
            assert not QKeySequence(key).isEmpty(), key


def test_window_actions_match_table(
    qtbot: QtBot, committed_service: GitService, make_window: MakeWindow
) -> None:
    window, _ = make_window(committed_service)
    registered = {
        QKeySequence(key).toString()
        for item in shortcuts.SHORTCUTS
        if item.registered and not item.reserved
        for key in item.keys
    }
    in_window = [
        seq.toString()
        for a in {*window.actions(), *window.toolbar.actions()}
        for seq in a.shortcuts()
    ]
    assert registered == set(in_window)
    assert len(in_window) == len(set(in_window)), "shortcut repeated across window actions"
    for key in ("Ctrl+Shift+K", "Ctrl+Shift+M"):
        assert key in in_window


def test_tooltips_show_shortcut(
    qtbot: QtBot, committed_service: GitService, make_window: MakeWindow
) -> None:
    window, _ = make_window(committed_service)
    load(qtbot, window)
    assert window.push_action.toolTip() == "Push (Ctrl+Shift+P)"
    assert window.pull_action.toolTip() == "Pull --ff-only (Ctrl+Shift+L)"
    assert window.refresh_action.toolTip() == "Atualizar (F5)"
    for action in window.actions() + window.toolbar.actions():
        item_keys = [k.toString() for k in action.shortcuts()]
        if item_keys and action.toolTip():
            assert f"({item_keys[0]}" in action.toolTip(), action.text()
    for button, key in (
        (window.branch_button, "Ctrl+B"),
        (window.files.stage_all_button, "Ctrl+Shift+A"),
        (window.files.unstage_all_button, "Ctrl+Shift+U"),
        (window.files.toggle_button, "Space"),
        (window.history.nav_bar.next_button, "Alt+Down"),
        (window.history.nav_bar.prev_button, "Alt+Up"),
        (window.diff_pane.search.next_button, "F3"),
        (window.diff_pane.search.prev_button, "Shift+F3"),
        (window.diff_pane.search.close_button, "Esc"),
    ):
        assert key in button.toolTip(), button.accessibleName() or button
    assert shortcuts.tooltip("commit") == "Criar commit (Ctrl+Enter)"
    for action in window.daily.actions:
        if action.shortcuts():
            assert action.shortcuts()[0].toString() in action.toolTip() or not action.isEnabled()


def test_help_text_generated_from_table() -> None:
    for title in ("Geral", "Alterações", "Histórico", "Diff"):
        assert re.search(rf"^{title}$", HELP_TEXT, re.M), title
    order = [HELP_TEXT.index(f"\n{c.value}\n") for c in Context]
    assert order == sorted(order)
    for item in shortcuts.SHORTCUTS:
        if item.reserved:
            assert item.keys[0] not in HELP_TEXT
            continue
        assert item.description in HELP_TEXT
        for key in item.all_keys:
            assert key in HELP_TEXT
    assert "--force" in HELP_TEXT and "Ctrl+Shift+P" in HELP_TEXT


def test_readme_lists_every_shortcut() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    for key in sorted(_all_keys()):
        assert key in readme, key


def test_discard_unstaged_modification_and_deletion(
    committed_repo: Path, committed_service: GitService
) -> None:
    commit_file(committed_repo, "b.txt", "b\n")
    (committed_repo / "a.txt").write_text("mudou\n")
    (committed_repo / "b.txt").unlink()
    snap = committed_service.status()
    for change in snap.unstaged:
        committed_service.discard(change, has_commits=True)
    assert (committed_repo / "a.txt").read_text() == "um\n"
    assert (committed_repo / "b.txt").read_text() == "b\n"
    assert committed_service.status().changes == ()


def test_discard_unstaged_keeps_staged_part(
    committed_repo: Path, committed_service: GitService
) -> None:
    (committed_repo / "a.txt").write_text("staged\n")
    git(committed_repo, "add", "a.txt")
    (committed_repo / "a.txt").write_text("staged\nworktree\n")
    unstaged = [c for c in committed_service.status().changes if c.group is Group.UNSTAGED]
    committed_service.discard(unstaged[0], has_commits=True)
    assert (committed_repo / "a.txt").read_text() == "staged\n"
    snap = committed_service.status()
    assert [c.group for c in snap.changes] == [Group.STAGED]


def test_discard_staged_restores_head_for_index_and_worktree(
    committed_repo: Path, committed_service: GitService
) -> None:
    (committed_repo / "a.txt").write_text("staged\n")
    git(committed_repo, "add", "a.txt")
    (committed_repo / "a.txt").write_text("staged\nmais\n")
    (committed_repo / "novo.txt").write_text("novo\n")
    git(committed_repo, "add", "novo.txt")
    staged = {c.path: c for c in committed_service.status().changes if c.group is Group.STAGED}
    committed_service.discard(staged["a.txt"], has_commits=True)
    committed_service.discard(staged["novo.txt"], has_commits=True)
    assert (committed_repo / "a.txt").read_text() == "um\n"
    assert not (committed_repo / "novo.txt").exists()
    assert committed_service.status().changes == ()


def test_discard_staged_rename_restores_original(
    committed_repo: Path, committed_service: GitService
) -> None:
    git(committed_repo, "mv", "a.txt", "b.txt")
    rename = next(c for c in committed_service.status().changes if c.group is Group.STAGED)
    assert rename.orig_path == "a.txt"
    committed_service.discard(rename, has_commits=True)
    assert (committed_repo / "a.txt").exists() and not (committed_repo / "b.txt").exists()
    assert committed_service.status().changes == ()


def test_discard_paths_are_literal_and_after_double_dash(
    committed_repo: Path, committed_service: GitService
) -> None:
    for name in ("-x.txt", "com espaço.txt", "*.md", "a.md"):
        commit_file(committed_repo, name, "orig\n")
    for name in ("-x.txt", "com espaço.txt", "*.md"):
        (committed_repo / name).write_text("alterado\n")
    (committed_repo / "a.md").write_text("alterado\n")
    star = next(c for c in committed_service.status().changes if c.path == "*.md")
    committed_service.discard(star, has_commits=True)
    assert (committed_repo / "*.md").read_text() == "orig\n"
    assert (committed_repo / "a.md").read_text() == "alterado\n"  # glob was not expanded
    for change in committed_service.status().changes:
        if change.path in ("-x.txt", "com espaço.txt"):
            committed_service.discard(change, has_commits=True)
    assert (committed_repo / "-x.txt").read_text() == "orig\n"
    assert (committed_repo / "com espaço.txt").read_text() == "orig\n"


def test_discard_refuses_untracked_conflict_and_staged_without_commits(
    repo: Path, service: GitService
) -> None:
    (repo / "u.txt").write_text("u\n")
    untracked = service.status().changes[0]
    assert untracked.group is Group.UNTRACKED
    with pytest.raises(DiscardNotAllowedError):
        service.discard(untracked, has_commits=False)
    git(repo, "add", "u.txt")
    staged = service.status().changes[0]
    assert discard_block_reason(staged, has_commits=False) is not None
    with pytest.raises(DiscardNotAllowedError):
        service.discard(staged, has_commits=False)
    assert (repo / "u.txt").read_text() == "u\n"
    with pytest.raises(DiscardNotAllowedError):
        service.discard(_change(Group.CONFLICT, code="UU"), has_commits=True)
    assert discard_block_reason(_change(Group.UNSTAGED), has_commits=False) is None


def test_resolve_repo_file_inside_missing_and_outside(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    (root / "ok.txt").write_text("x")
    outside = tmp_path / "fora.txt"
    outside.write_text("y")
    (root / "link.txt").symlink_to(outside)
    assert resolve_repo_file(root, "ok.txt") == (root / "ok.txt").resolve()
    assert resolve_repo_file(root, "nao-existe.txt") is None
    assert resolve_repo_file(root, "../fora.txt") is None
    assert resolve_repo_file(root, "link.txt") is None
    assert resolve_repo_file(root, ".") is None


def test_discard_question_text() -> None:
    assert (
        discard_question(_change(Group.UNSTAGED, "src/a.py"))
        == "Descartar alterações de src/a.py? Isso não pode ser desfeito."
    )


def test_copy_hash_shortcut_and_context_menu_actions(
    qtbot: QtBot, repo: Path, service: GitService, make_window: MakeWindow
) -> None:
    commit_file(repo, "a.txt")
    commit_file(repo, "b.txt")
    window, rec = _open_history(qtbot, service, make_window)
    daily = window.daily
    assert not daily.copy_hash_action.isEnabled()
    _select_commit(qtbot, window, 0)
    full = git(repo, "rev-parse", "HEAD").strip()
    assert daily.copy_hash_action.shortcut() == QKeySequence("Ctrl+Shift+C")
    daily.copy_hash_action.trigger()
    assert _clipboard() == full
    assert full in window.status_label.text()
    daily.copy_short_hash_action.trigger()
    assert _clipboard() == full[:7]
    assert full[:7] in window.status_label.text()
    texts = [a.text() for a in window.history.context_actions]
    assert texts == [
        "Copiar hash",
        "Copiar hash curto",
        "↶ Reverter commit…",
        "⎇ Criar branch aqui…",
        "🏷 Criar tag…",
        "↶ Desfazer commits locais até aqui…",
    ]
    assert rec.errors == []


def test_copy_hash_ignored_on_changes_tab(
    qtbot: QtBot, committed_service: GitService, make_window: MakeWindow
) -> None:
    window, _ = _open_history(qtbot, committed_service, make_window)
    _select_commit(qtbot, window, 0)
    window.tabs.setCurrentIndex(0)
    assert not window.daily.copy_hash_action.isEnabled()
    QGuiApplication.clipboard().setText("antes")
    window.daily.copy_hash()
    assert _clipboard() == "antes"


def test_copy_path_in_changes_and_history(
    qtbot: QtBot, committed_repo: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    (committed_repo / "a.txt").write_text("mudou\n")
    window, _ = make_window(committed_service)
    load(qtbot, window)
    select(window, Group.UNSTAGED, "a.txt")
    assert window.daily.copy_path_action.shortcut() == QKeySequence("Ctrl+Alt+C")
    assert window.daily.copy_path_action.isEnabled()
    window.daily.copy_path_action.trigger()
    assert _clipboard() == "a.txt" and "a.txt" in window.status_label.text()
    window.tabs.setCurrentIndex(1)
    settle(qtbot, window)
    _select_commit(qtbot, window, 0)
    panel = window.history.commit_files
    panel.select_row(0)
    assert not window.daily.copy_path_action.isEnabled()  # "Todos os arquivos" row
    panel.select_row(1)
    settle(qtbot, window)
    assert window.daily.copy_path_action.isEnabled()
    QGuiApplication.clipboard().setText("")
    window.daily.copy_path_action.trigger()
    assert _clipboard() == "a.txt"


def test_alt_down_up_walks_changes_list_by_active_tab(
    qtbot: QtBot, committed_repo: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    for name in ("b.txt", "c.txt"):
        (committed_repo / name).write_text("n\n")
    (committed_repo / "a.txt").write_text("mudou\n")
    window, _ = make_window(committed_service)
    load(qtbot, window)
    select(window, Group.UNSTAGED, "a.txt")

    def current() -> str:
        change = window.files.selected_change()
        assert change is not None
        return f"{change.group.value}:{change.path}"

    assert current() == "unstaged:a.txt"
    window.next_file_action.trigger()
    assert current() == "untracked:b.txt"
    window.next_file_action.trigger()
    assert current() == "untracked:c.txt"
    window.next_file_action.trigger()
    assert window.status_label.text() == "Último arquivo" and current() == "untracked:c.txt"
    window.previous_file_action.trigger()
    window.previous_file_action.trigger()
    assert current() == "unstaged:a.txt"
    window.previous_file_action.trigger()
    assert window.status_label.text() == "Primeiro arquivo"
    window.tabs.setCurrentIndex(1)  # on the History tab it does not touch the changes list
    window.next_file_action.trigger()
    assert current() == "unstaged:a.txt"


def test_ctrl_tab_cycles_tabs(
    qtbot: QtBot, committed_service: GitService, make_window: MakeWindow
) -> None:
    window, _ = make_window(committed_service)
    assert window.next_tab_action.shortcut() == QKeySequence("Ctrl+Tab")
    assert window.previous_tab_action.shortcut() == QKeySequence("Ctrl+Shift+Tab")
    assert window.tabs.currentIndex() == 0
    window.next_tab_action.trigger()
    assert window.tabs.currentIndex() == 1
    window.next_tab_action.trigger()
    assert window.tabs.currentIndex() == 2
    window.next_tab_action.trigger()
    assert window.tabs.currentIndex() == 3
    window.next_tab_action.trigger()
    assert window.tabs.currentIndex() == 4
    window.next_tab_action.trigger()
    assert window.tabs.currentIndex() == 0
    window.previous_tab_action.trigger()
    assert window.tabs.currentIndex() == 4
    window.changes_tab_action.trigger()
    assert window.tabs.currentIndex() == 0
    settle(qtbot, window)


def _discard_window(
    qtbot: QtBot, service: GitService, make_window: MakeWindow
) -> tuple[MainWindow, Recorder]:
    window, rec = make_window(service)
    load(qtbot, window)
    return window, rec


def test_discard_unstaged_with_confirmation(
    qtbot: QtBot, committed_repo: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    (committed_repo / "a.txt").write_text("mudou\n")
    window, rec = _discard_window(qtbot, committed_service, make_window)
    select(window, Group.UNSTAGED, "a.txt")
    action = window.daily.discard_action
    assert action.shortcut() == QKeySequence("Ctrl+Shift+Delete") and action.isEnabled()
    assert action in window.files.context_actions
    assert action.text() == "Descartar alterações…"
    rec.answer = False
    action.trigger()
    settle(qtbot, window)
    assert rec.confirms == ["Descartar alterações de a.txt? Isso não pode ser desfeito."]
    assert (committed_repo / "a.txt").read_text() == "mudou\n"
    assert window.status_label.text() == "Descarte cancelado"
    rec.answer = True
    action.trigger()
    qtbot.waitUntil(lambda: (committed_repo / "a.txt").read_text() == "um\n", timeout=5000)
    settle(qtbot, window)
    assert window.snapshot is not None and window.snapshot.changes == ()
    assert "descartadas" in window.status_label.text() and rec.errors == []


def test_discard_staged_with_confirmation(
    qtbot: QtBot, committed_repo: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    (committed_repo / "a.txt").write_text("staged\n")
    git(committed_repo, "add", "a.txt")
    window, rec = _discard_window(qtbot, committed_service, make_window)
    select(window, Group.STAGED, "a.txt")
    assert window.daily.discard_action.isEnabled()
    window.daily.discard_action.trigger()
    qtbot.waitUntil(lambda: (committed_repo / "a.txt").read_text() == "um\n", timeout=5000)
    settle(qtbot, window)
    assert window.snapshot is not None and window.snapshot.changes == ()
    assert len(rec.confirms) == 1 and rec.errors == []


def test_discard_disabled_for_untracked_conflict_and_no_commits(
    qtbot: QtBot, committed_repo: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    (committed_repo / "novo.txt").write_text("n\n")
    window, rec = _discard_window(qtbot, committed_service, make_window)
    select(window, Group.UNTRACKED, "novo.txt")
    action = window.daily.discard_action
    assert not action.isEnabled() and "não rastreado" in action.toolTip()
    action.trigger()
    window.daily.discard()
    assert rec.confirms == [] and (committed_repo / "novo.txt").exists()
    assert "não rastreado" in window.status_label.text()


def test_discard_disabled_for_conflict(
    qtbot: QtBot, committed_repo: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    git(committed_repo, "switch", "-q", "-c", "outra")
    (committed_repo / "a.txt").write_text("outra\n")
    git(committed_repo, "commit", "-qam", "outra")
    git(committed_repo, "switch", "-q", "main")
    (committed_repo / "a.txt").write_text("main\n")
    git(committed_repo, "commit", "-qam", "main")
    merge = subprocess.run(  # noqa: S603
        ["git", "merge", "outra"],  # noqa: S607
        cwd=committed_repo,
        capture_output=True,
        check=False,
    )
    assert merge.returncode != 0
    window, rec = _discard_window(qtbot, committed_service, make_window)
    select(window, Group.CONFLICT, "a.txt")
    action = window.daily.discard_action
    assert not action.isEnabled() and "conflito" in action.toolTip()
    window.daily.discard()
    assert rec.confirms == []


def test_discard_disabled_for_staged_in_repo_without_commits(
    qtbot: QtBot, repo: Path, service: GitService, make_window: MakeWindow
) -> None:
    (repo / "u.txt").write_text("u\n")
    git(repo, "add", "u.txt")
    window, rec = _discard_window(qtbot, service, make_window)
    select(window, Group.STAGED, "u.txt")
    assert not window.daily.discard_action.isEnabled()
    assert "sem commits" in window.daily.discard_action.toolTip()
    window.daily.discard()
    assert rec.confirms == [] and (repo / "u.txt").exists()


def test_discard_disabled_on_history_tab_and_without_selection(
    qtbot: QtBot, committed_repo: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    (committed_repo / "a.txt").write_text("mudou\n")
    window, rec = _discard_window(qtbot, committed_service, make_window)
    select(window, Group.UNSTAGED, "a.txt")
    window.tabs.setCurrentIndex(1)
    assert not window.daily.discard_action.isEnabled()
    window.daily.discard()
    assert rec.confirms == []
    settle(qtbot, window)


def test_open_file_and_folder_use_default_app(
    qtbot: QtBot, committed_repo: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    (committed_repo / "a.txt").write_text("mudou\n")
    window, _ = _discard_window(qtbot, committed_service, make_window)
    opened: list[QUrl] = []

    def fake_open(url: QUrl) -> bool:
        opened.append(url)
        return True

    window.daily.open_url = fake_open
    select(window, Group.UNSTAGED, "a.txt")
    assert window.daily.open_file_action.shortcut() == QKeySequence("Ctrl+O")
    window.daily.open_file_action.trigger()
    assert opened == [QUrl.fromLocalFile(str((committed_repo / "a.txt").resolve()))]
    assert window.daily.open_folder_action.shortcut() == QKeySequence("Ctrl+Shift+O")
    window.daily.open_folder_action.trigger()
    assert opened[-1] == QUrl.fromLocalFile(str(committed_repo.resolve()))


def test_open_file_refuses_missing_and_outside(
    qtbot: QtBot,
    tmp_path: Path,
    committed_repo: Path,
    committed_service: GitService,
    make_window: MakeWindow,
) -> None:
    (committed_repo / "a.txt").unlink()
    outside = tmp_path / "fora.txt"
    outside.write_text("y")
    (committed_repo / "link.txt").symlink_to(outside)
    window, _ = _discard_window(qtbot, committed_service, make_window)
    opened: list[QUrl] = []

    def fake_open(url: QUrl) -> bool:
        opened.append(url)
        return True

    window.daily.open_url = fake_open
    select(window, Group.UNSTAGED, "a.txt")
    window.daily.open_file()
    assert opened == [] and "não existe" in window.status_label.text()
    select(window, Group.UNTRACKED, "link.txt")
    window.daily.open_file()
    assert opened == [] and "fora do repositório" in window.status_label.text()


def test_open_failure_reports_status(
    qtbot: QtBot, committed_service: GitService, make_window: MakeWindow
) -> None:
    window, _ = _discard_window(qtbot, committed_service, make_window)
    window.daily.open_url = lambda _url: False
    window.daily.open_folder()
    assert "aplicativo padrão" in window.status_label.text()


def test_context_menu_actions_are_the_window_actions(
    qtbot: QtBot, committed_service: GitService, make_window: MakeWindow
) -> None:
    window, _ = make_window(committed_service)
    texts: list[str] = [a.text() for a in window.files.context_actions]
    assert "Descartar alterações…" in texts
    assert all(isinstance(a, QAction) for a in window.files.context_actions)
