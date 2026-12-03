"""GUI: undo last commit, reflog, compare, blame, file at a commit, conflicts, repositories."""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest
from PySide6.QtCore import QCoreApplication, QSettings
from pytestqt.qtbot import QtBot

from gitprism.git.models import Group
from gitprism.git.service import GitService
from gitprism.gui.blame_dialog import BlameDialog
from gitprism.gui.file_version_dialog import FileVersionDialog
from gitprism.gui.main_window import MainWindow
from gitprism.gui.repo_windows import RecentRepos
from gitprism.gui.state import TAB_CHANGES, TAB_HISTORY
from tests.conftest import MakeWindow, commit_file, git, init_repo


def settle(qtbot: QtBot, window: MainWindow) -> None:
    qtbot.waitUntil(window.is_idle, timeout=15000)
    QCoreApplication.processEvents()
    qtbot.waitUntil(window.is_idle, timeout=15000)


def load(qtbot: QtBot, window: MainWindow) -> None:
    window.refresh()
    settle(qtbot, window)


def head(repo: Path) -> str:
    return git(repo, "rev-parse", "HEAD").strip()


def test_undo_commit_keeps_staged_changes_and_restores_message(
    qtbot: QtBot, committed_repo: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    commit_file(committed_repo, "b.txt", "dois\n")
    first = git(committed_repo, "rev-parse", "HEAD~1").strip()
    window, rec = make_window(committed_service)
    load(qtbot, window)
    assert window.history_tools.undo_action.isEnabled()
    window.history_tools.undo()
    qtbot.waitUntil(lambda: bool(rec.confirms), timeout=15000)
    assert "add b.txt" in rec.confirms[-1] and "Reflog" in rec.confirms[-1]
    settle(qtbot, window)
    assert head(committed_repo) == first
    assert git(committed_repo, "diff", "--cached", "--name-only").strip() == "b.txt"
    assert window.commit_box.toPlainText() == "add b.txt"
    assert rec.errors == []


def test_undo_commit_cancelled_changes_nothing(
    qtbot: QtBot, committed_repo: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    commit_file(committed_repo, "b.txt")
    before = head(committed_repo)
    window, rec = make_window(committed_service)
    load(qtbot, window)
    rec.answer = False
    window.history_tools.undo()
    qtbot.waitUntil(lambda: bool(rec.confirms), timeout=15000)
    settle(qtbot, window)
    assert head(committed_repo) == before and window.commit_box.toPlainText() == ""


def test_undo_commit_refused_for_published_commit(
    qtbot: QtBot,
    tracked: tuple[Path, Path],
    service_for: Callable[[Path], GitService],
    make_window: MakeWindow,
) -> None:
    repo, _remote = tracked
    commit_file(repo, "b.txt")
    git(repo, "push", "-q")
    before = head(repo)
    window, rec = make_window(service_for(repo))
    load(qtbot, window)
    window.history_tools.undo()
    qtbot.waitUntil(lambda: bool(rec.errors), timeout=15000)
    assert "--force" in rec.errors[-1][1]
    assert head(repo) == before


def test_undo_disabled_without_commits(
    qtbot: QtBot, service: GitService, make_window: MakeWindow
) -> None:
    window, _ = make_window(service)
    load(qtbot, window)
    assert not window.history_tools.undo_action.isEnabled()
    assert "(Ctrl+Alt+Z)" in window.history_tools.undo_action.toolTip()


def test_reflog_dialog_goes_back_to_lost_commit(
    qtbot: QtBot, committed_repo: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    commit_file(committed_repo, "b.txt")
    lost = head(committed_repo)
    git(committed_repo, "reset", "-q", "--hard", "HEAD~1")
    window, rec = make_window(committed_service)
    load(qtbot, window)
    dialog = window.history_tools.open_reflog()
    assert dialog is not None
    qtbot.waitUntil(lambda: dialog.table.rowCount() >= 3, timeout=15000)
    row = next(
        r
        for r in range(dialog.table.rowCount())
        if dialog.table.item(r, 1).text() == lost[:7]  # type: ignore[union-attr]
    )
    dialog.table.selectRow(row)
    assert dialog.selected_hash() == lost and dialog.reset_button.isEnabled()
    dialog.reset_button.click()
    assert "Reflog" in rec.confirms[-1]
    settle(qtbot, window)
    assert head(committed_repo) == lost and (committed_repo / "b.txt").exists()
    assert rec.errors == []


def test_reflog_create_branch_from_entry(
    qtbot: QtBot, committed_repo: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    from gitprism.gui.dialogs import NameAnswer

    commit_file(committed_repo, "b.txt")
    lost = head(committed_repo)
    git(committed_repo, "reset", "-q", "--hard", "HEAD~1")
    window, rec = make_window(committed_service)
    window.ask_name = lambda *_a, **_k: NameAnswer("resgate", False)
    load(qtbot, window)
    dialog = window.history_tools.open_reflog()
    assert dialog is not None
    qtbot.waitUntil(lambda: dialog.table.rowCount() >= 3, timeout=15000)
    dialog.branch_requested.emit(lost)
    settle(qtbot, window)
    assert git(committed_repo, "rev-parse", "resgate").strip() == lost
    assert git(committed_repo, "branch", "--show-current").strip() == "main"
    assert rec.errors == []


def test_compare_dialog_lists_files_and_diff(
    qtbot: QtBot, committed_repo: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    git(committed_repo, "switch", "-q", "-c", "feat")
    commit_file(committed_repo, "n.txt", "novo\n")
    git(committed_repo, "switch", "-q", "main")
    window, rec = make_window(committed_service)
    load(qtbot, window)
    window.history_tools.open_compare()
    qtbot.waitUntil(lambda: window.history_tools.compare_dialog is not None, timeout=15000)
    dialog = window.history_tools.compare_dialog
    assert dialog is not None
    assert dialog.left_combo.currentText() == "main" and dialog.right_combo.currentText() == "feat"
    dialog.compare()
    qtbot.waitUntil(lambda: dialog.files.listed_count() == 1, timeout=15000)
    assert "1 arquivo(s)" in dialog.summary.text()
    qtbot.waitUntil(lambda: "+novo" in dialog.diff_view.toPlainText(), timeout=15000)
    dialog.right_combo.setCurrentText("--output=x")
    dialog.compare()
    qtbot.waitUntil(lambda: "inválida" in dialog.summary.text(), timeout=15000)
    assert not (committed_repo / "x").exists() and rec.errors == []


def _select_change(window: MainWindow, group: Group, path: str) -> None:
    for leaf in window.files._leaves:
        change = window.files._change_of(leaf)
        if change is not None and change.group is group and change.path == path:
            window.files.tree.setCurrentItem(leaf)
            return
    raise AssertionError(f"{group} {path} not found")


def test_blame_from_changes_tab(
    qtbot: QtBot, committed_repo: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    (committed_repo / "a.txt").write_text("um\nnovo\n")
    window, rec = make_window(committed_service)
    load(qtbot, window)
    action = window.history_tools.blame_action
    assert not action.isEnabled() or window.files.selected_change() is not None
    _select_change(window, Group.UNSTAGED, "a.txt")
    assert action.isEnabled()
    action.trigger()
    dialog = window.findChild(BlameDialog)
    assert dialog is not None
    qtbot.waitUntil(lambda: dialog.table.rowCount() == 2, timeout=15000)
    assert dialog.table.item(0, 2).text() == "Teste"  # type: ignore[union-attr]
    assert dialog.table.item(1, 2).text() == "Não commitado"  # type: ignore[union-attr]
    dialog.table.selectRow(0)
    assert "inicial" in dialog.detail.text() and dialog.copy_button.isEnabled()
    assert rec.errors == []


def test_blame_disabled_for_untracked_file(
    qtbot: QtBot, committed_repo: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    (committed_repo / "novo.txt").write_text("x\n")
    window, _ = make_window(committed_service)
    load(qtbot, window)
    _select_change(window, Group.UNTRACKED, "novo.txt")
    assert not window.history_tools.blame_action.isEnabled()
    assert "(Ctrl+Alt+B)" in window.history_tools.blame_action.toolTip()


def _open_history_file(qtbot: QtBot, window: MainWindow, path: str) -> None:
    window.tabs.setCurrentIndex(TAB_HISTORY)
    settle(qtbot, window)
    window.history.table.selectRow(0)
    settle(qtbot, window)
    panel = window.history.commit_files
    paths = [row[1] for row in panel.row_texts()]
    panel.select_row(paths.index(path))
    settle(qtbot, window)


def test_file_at_commit_view_and_restore(
    qtbot: QtBot, committed_repo: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    (committed_repo / "a.txt").write_text("versao dois\n")
    git(committed_repo, "commit", "-q", "-am", "muda a")
    window, rec = make_window(committed_service)
    load(qtbot, window)
    _open_history_file(qtbot, window, "a.txt")
    tools = window.history_tools
    assert tools.file_version_action.isEnabled() and tools.blame_action.isEnabled()
    tools.file_version_action.trigger()
    dialog = window.findChild(FileVersionDialog)
    assert dialog is not None
    qtbot.waitUntil(lambda: "versao dois" in dialog.view.toPlainText(), timeout=15000)
    (committed_repo / "a.txt").write_text("sujo\n")
    load(qtbot, window)
    dialog.restore_button.click()
    assert "alterações não commitadas" in rec.confirms[-1]
    settle(qtbot, window)
    assert (committed_repo / "a.txt").read_text() == "versao dois\n"
    assert window.tabs.currentIndex() == TAB_CHANGES
    assert git(committed_repo, "log", "--format=%s", "-1").strip() == "muda a"
    assert rec.errors == []


def test_file_at_commit_for_deleted_file_uses_parent(
    qtbot: QtBot, committed_repo: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    git(committed_repo, "rm", "-q", "a.txt")
    git(committed_repo, "commit", "-q", "-m", "remove a")
    window, rec = make_window(committed_service)
    load(qtbot, window)
    _open_history_file(qtbot, window, "a.txt")
    window.history_tools.file_version_action.trigger()
    dialog = window.findChild(FileVersionDialog)
    assert dialog is not None
    qtbot.waitUntil(lambda: dialog.view.toPlainText().strip() == "um", timeout=15000)
    assert "excluído" in dialog.header.text() and rec.errors == []


def _make_conflict(repo: Path) -> None:
    (repo / "c.txt").write_text("linha 1\nbase\nlinha 3\n")
    git(repo, "add", "c.txt")
    git(repo, "commit", "-q", "-m", "base")
    git(repo, "switch", "-q", "-c", "topo")
    (repo / "c.txt").write_text("linha 1\ntopo\nlinha 3\n")
    git(repo, "commit", "-q", "-am", "topo")
    git(repo, "switch", "-q", "main")
    (repo / "c.txt").write_text("linha 1\nmain\nlinha 3\n")
    git(repo, "commit", "-q", "-am", "main")
    subprocess.run(["git", "merge", "topo"], cwd=repo, capture_output=True, check=False)


def test_conflict_resolver_resolves_and_stages(
    qtbot: QtBot, committed_repo: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    _make_conflict(committed_repo)
    window, rec = make_window(committed_service)
    load(qtbot, window)
    assert window.integration.banner.resolve_button.isVisibleTo(window)
    assert window.conflicts.action.isEnabled()
    dialog = window.conflicts.open()
    assert dialog is not None
    qtbot.waitUntil(lambda: dialog.selected_path() == "c.txt", timeout=15000)
    qtbot.waitUntil(lambda: len(dialog.hunk_widgets()) == 1, timeout=15000)
    assert not dialog.save_button.isEnabled()
    hunk = dialog.hunk_widgets()[0]
    assert hunk.ours_view.toPlainText().strip() == "main"
    assert hunk.theirs_view.toPlainText().strip() == "topo"
    hunk.both_button.click()
    assert dialog.save_button.isEnabled()
    dialog.save_button.click()
    settle(qtbot, window)
    qtbot.waitUntil(lambda: not dialog.isVisible(), timeout=15000)
    assert (committed_repo / "c.txt").read_text() == "linha 1\nmain\ntopo\nlinha 3\n"
    assert git(committed_repo, "diff", "--name-only", "--diff-filter=U").strip() == ""
    assert not window.conflicts.action.isEnabled()
    window.integration.continue_operation()
    settle(qtbot, window)
    assert window.integration.operation is None and rec.errors == []


def test_conflict_resolver_takes_whole_file_side(
    qtbot: QtBot, committed_repo: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    _make_conflict(committed_repo)
    window, rec = make_window(committed_service)
    load(qtbot, window)
    dialog = window.conflicts.open()
    assert dialog is not None
    qtbot.waitUntil(lambda: len(dialog.hunk_widgets()) == 1, timeout=15000)
    dialog.theirs_requested.emit()
    assert "recebida" in rec.confirms[-1]
    settle(qtbot, window)
    assert (committed_repo / "c.txt").read_text() == "linha 1\ntopo\nlinha 3\n"
    assert rec.errors == []


def test_conflict_action_disabled_without_conflicts(
    qtbot: QtBot, committed_service: GitService, make_window: MakeWindow
) -> None:
    window, _ = make_window(committed_service)
    load(qtbot, window)
    assert not window.conflicts.action.isEnabled()
    assert window.conflicts.open() is None


def test_recent_repos_persist_order_and_limit(tmp_path: Path) -> None:
    settings = QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat)
    recent = RecentRepos(settings, limit=3)
    for name in ("a", "b", "c", "a", "d"):
        recent.add(tmp_path / name)
    assert recent.paths() == [str(tmp_path / n) for n in ("d", "a", "c")]
    settings.sync()
    again = RecentRepos(QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat), limit=3)
    assert again.paths() == recent.paths()
    again.remove(str(tmp_path / "a"))
    assert str(tmp_path / "a") not in again.paths()
    again.clear()
    assert again.paths() == []


def test_recent_repos_ignores_corrupt_settings(tmp_path: Path) -> None:
    settings = QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat)
    settings.setValue("repos/recent", "{nao e lista")
    assert RecentRepos(settings).paths() == []
    settings.setValue("repos/recent", '[1, "ok", ""]')
    assert RecentRepos(settings).paths() == ["ok"]


def test_switch_repository_in_the_same_window(
    qtbot: QtBot,
    tmp_path: Path,
    committed_repo: Path,
    committed_service: GitService,
    make_window: MakeWindow,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    quits: list[int] = []
    monkeypatch.setattr(MainWindow, "_quit_application", staticmethod(lambda: quits.append(1)))
    other = init_repo(tmp_path / "outro")
    commit_file(other, "x.txt")
    window, rec = make_window(committed_service)
    load(qtbot, window)
    window.setGeometry(120, 90, 1000, 640)
    window.tabs.setCurrentIndex(TAB_HISTORY)
    open_before = len(MainWindow._windows)
    window.repos.open_path(str(other))
    qtbot.waitUntil(lambda: not window.isVisible(), timeout=15000)
    current = MainWindow.current()
    assert current is not None and current is not window
    qtbot.addWidget(current)
    settle(qtbot, current)
    # Only one gitprism screen, now showing the other repository; the app keeps running.
    assert len(MainWindow._windows) == open_before and quits == []
    assert current._service.root == other.resolve()
    assert "outro" in current.windowTitle()
    assert current.geometry() == window.geometry()
    assert current.tabs.currentIndex() == TAB_HISTORY
    assert str(other.resolve()) == current.repos.recent.paths()[0]
    assert rec.errors == []


def test_switch_repository_same_repo_busy_and_typed_message(
    qtbot: QtBot,
    tmp_path: Path,
    committed_repo: Path,
    committed_service: GitService,
    make_window: MakeWindow,
) -> None:
    other = init_repo(tmp_path / "outro")
    commit_file(other, "x.txt")
    window, rec = make_window(committed_service)
    load(qtbot, window)
    window.repos.open_path(str(committed_repo))
    qtbot.waitUntil(lambda: "já está aberto" in window.status_label.text(), timeout=15000)
    assert MainWindow.current() is window
    window.commit_box.setPlainText("mensagem digitada")
    rec.answer = False
    window.repos.open_path(str(other))
    qtbot.waitUntil(lambda: bool(rec.confirms), timeout=15000)
    settle(qtbot, window)
    assert "mensagem de commit" in rec.confirms[-1]
    assert window.isVisible() and MainWindow.current() is window
    assert window._service.root == committed_repo.resolve()


def test_open_path_reports_non_repository_and_missing_folder(
    qtbot: QtBot, tmp_path: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    window, rec = make_window(committed_service)
    plain = tmp_path / "plain"
    plain.mkdir()
    window.repos.open_path(str(plain))
    qtbot.waitUntil(lambda: bool(rec.errors), timeout=15000)
    assert "Não foi possível abrir" in rec.errors[-1][0]
    window.repos.recent.add(tmp_path / "sumiu")
    window.repos.open_path(str(tmp_path / "sumiu"))
    assert str(tmp_path / "sumiu") not in window.repos.recent.paths()
    assert "não existe" in window.status_label.text()


def test_repositories_menu_lists_recents(
    qtbot: QtBot, tmp_path: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    window, _ = make_window(committed_service)
    window.repos.recent.add(tmp_path / "um")
    window.repos.rebuild_menu()
    texts = [a.text() for a in window.repos.menu.actions() if a.text()]
    assert texts[0] == "Abrir repositório…" and any("um" in t for t in texts)
    assert texts[-1] == "Limpar a lista"


def test_repositories_tab_lists_branches_and_switches(
    qtbot: QtBot,
    tmp_path: Path,
    committed_repo: Path,
    committed_service: GitService,
    make_window: MakeWindow,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from gitprism.gui.state import TAB_REPOS

    monkeypatch.setattr(MainWindow, "_quit_application", staticmethod(lambda: None))
    other = init_repo(tmp_path / "outro")
    commit_file(other, "x.txt")
    git(other, "switch", "-q", "-c", "feature/y")
    window, rec = make_window(committed_service)
    load(qtbot, window)
    window.repos.recent.add(other.resolve())
    window.repos.recent.add(tmp_path / "sumiu")
    window.repos.recent.add(committed_repo.resolve())
    assert window.tabs.tabText(TAB_REPOS) == "Repositórios"
    window.repos_tab_action.trigger()
    settle(qtbot, window)
    panel = window.repos_panel
    rows = {
        panel.table.item(r, 2).text(): panel.table.item(r, 1).text()  # type: ignore[union-attr]
        for r in range(panel.table.rowCount())
    }
    assert rows[str(other.resolve())] == "⎇ feature/y"
    assert rows[str(committed_repo.resolve())] == "⎇ main"
    assert rows[str(tmp_path / "sumiu")] == "pasta não existe mais"
    current_row = panel.paths().index(str(committed_repo.resolve()))
    assert "(atual)" in panel.table.item(current_row, 0).text()  # type: ignore[union-attr]
    panel.table.selectRow(current_row)
    assert not panel.open_button.isEnabled()
    panel.table.selectRow(panel.paths().index(str(tmp_path / "sumiu")))
    panel.remove_button.click()
    assert str(tmp_path / "sumiu") not in panel.paths()
    panel.table.selectRow(panel.paths().index(str(other.resolve())))
    panel.open_button.click()
    qtbot.waitUntil(lambda: not window.isVisible(), timeout=15000)
    current = MainWindow.current()
    assert current is not None and current is not window
    qtbot.addWidget(current)
    settle(qtbot, current)
    assert current._service.root == other.resolve()
    assert current.tabs.currentIndex() == TAB_CHANGES and rec.errors == []


def _history(qtbot: QtBot, window: MainWindow) -> None:
    load(qtbot, window)
    window.tabs.setCurrentIndex(TAB_HISTORY)
    settle(qtbot, window)


def test_local_commits_are_marked_and_filtered(
    qtbot: QtBot,
    tracked: tuple[Path, Path],
    service_for: Callable[[Path], GitService],
    make_window: MakeWindow,
) -> None:
    repo, _remote = tracked
    commit_file(repo, "b.txt")
    commit_file(repo, "c.txt")
    window, rec = make_window(service_for(repo))
    _history(qtbot, window)
    panel = window.history
    hashes = [panel.table.item(r, 0).text() for r in range(panel.table.rowCount())]  # type: ignore[union-attr]
    assert hashes[0].startswith("↑ ") and hashes[1].startswith("↑ ")
    assert not hashes[2].startswith("↑")
    assert "commit local, ainda não enviado (2)" in panel.footer.text()
    assert panel.search_bar.only_local.isEnabled()
    panel.search_bar.only_local.setChecked(True)
    settle(qtbot, window)
    assert panel.commit_count() == 2
    git(repo, "push", "-q")
    window.refresh()
    settle(qtbot, window)
    assert panel.commit_count() == 0 and "Nenhum commit local" in panel.empty_label.text()
    assert rec.errors == []


def test_only_local_disabled_without_remote(
    qtbot: QtBot, committed_service: GitService, make_window: MakeWindow
) -> None:
    window, _ = make_window(committed_service)
    _history(qtbot, window)
    assert not window.history.search_bar.only_local.isEnabled()
    assert "Sem remote" in window.history.search_bar.only_local.toolTip()


def test_undo_up_to_a_local_commit(
    qtbot: QtBot,
    tracked: tuple[Path, Path],
    service_for: Callable[[Path], GitService],
    make_window: MakeWindow,
) -> None:
    repo, _remote = tracked
    published = head(repo)
    commit_file(repo, "b.txt")
    commit_file(repo, "c.txt")
    window, rec = make_window(service_for(repo))
    _history(qtbot, window)
    action = window.history_tools.undo_range_action
    window.history.table.selectRow(2)  # the published commit
    settle(qtbot, window)
    assert not action.isEnabled() and "↑" in action.toolTip()
    window.history.table.selectRow(1)  # oldest local commit
    settle(qtbot, window)
    assert action.isEnabled()
    action.trigger()
    qtbot.waitUntil(lambda: bool(rec.confirms), timeout=15000)
    assert "2 commit(s)" in rec.confirms[-1] and "add b.txt" in rec.confirms[-1]
    settle(qtbot, window)
    assert head(repo) == published
    assert git(repo, "diff", "--cached", "--name-only").split() == ["b.txt", "c.txt"]
    assert rec.errors == []


def test_repositories_search(
    qtbot: QtBot, tmp_path: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    from gitprism.gui.state import TAB_REPOS

    window, _ = make_window(committed_service)
    load(qtbot, window)
    for name in ("api-pagamentos", "site", "app-mobile"):
        folder = init_repo(tmp_path / name)
        commit_file(folder, "x.txt")
        window.repos.recent.add(folder.resolve())
    window.tabs.setCurrentIndex(TAB_REPOS)
    settle(qtbot, window)
    panel = window.repos_panel
    window.find_action.trigger()
    panel.filter_edit.setText("APP")
    assert [Path(p).name for p in panel.visible_paths()] == ["app-mobile"]
    assert "1 de" in panel.filter_info.text()
    panel.filter_edit.setText("main")
    assert len(panel.visible_paths()) == len(panel.paths())
    panel.filter_edit.setText("zzz")
    assert panel.visible_paths() == [] and "Nenhum repositório" in panel.filter_info.text()
    assert not panel.open_button.isEnabled()
    panel.filter_edit.clear()
    assert panel.filter_info.text() == ""
