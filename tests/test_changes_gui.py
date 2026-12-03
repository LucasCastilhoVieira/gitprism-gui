"""Changes tab: rows, groups, commit panel, hunks, ignore and clean (offscreen)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest
from PySide6.QtCore import QCoreApplication, QPoint, QRect, Qt, QUrl
from PySide6.QtGui import QTextCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QTreeWidgetItem
from pytestqt.qtbot import QtBot

from gitprism.git.changes import LineStat
from gitprism.git.models import FileChange, Group
from gitprism.git.service import GitService
from gitprism.gui.changes_ui import CleanDialog, move_to_trash
from gitprism.gui.file_rows import (
    inline_actions,
    row_regions,
    split_path,
    stat_text,
    status_letter,
)
from gitprism.gui.main_window import MainWindow
from gitprism.gui.state import staged_summary, subject_counter_text, subject_length
from tests.conftest import Recorder, git

MakeWindow = Callable[[GitService], tuple[MainWindow, Recorder]]
ORIGINAL = "".join(f"linha {n}\n" for n in range(1, 31))


def settle(qtbot: QtBot, window: MainWindow) -> None:
    qtbot.waitUntil(window.is_idle, timeout=15000)
    QCoreApplication.processEvents()
    qtbot.waitUntil(window.is_idle, timeout=15000)


def load(qtbot: QtBot, window: MainWindow) -> None:
    window.refresh()
    settle(qtbot, window)


def leaf_of(window: MainWindow, group: Group, path: str) -> QTreeWidgetItem:
    for leaf in window.files._leaves:  # noqa: SLF001
        change = window.files._change_of(leaf)  # noqa: SLF001
        if change is not None and change.group is group and change.path == path:
            return leaf
    raise AssertionError(f"{group} {path} not found")


def select(qtbot: QtBot, window: MainWindow, group: Group, path: str) -> None:
    window.files.tree.setCurrentItem(leaf_of(window, group, path))
    settle(qtbot, window)


def click_region(window: MainWindow, item: QTreeWidgetItem, name: str) -> None:
    """Click the checkbox/button `name` of a row, like the mouse would."""
    tree = window.files.tree
    tree.scrollToItem(item)
    rect = tree.visualRect(tree.indexFromItem(item))
    change = window.files._change_of(item)  # noqa: SLF001
    group = item.data(0, Qt.ItemDataRole.UserRole)
    if change is not None:
        regions = row_regions(rect, change, None, hovered=True)
    else:
        regions = row_regions(rect, None, group, hovered=False)
    box = (
        regions.group_button
        if name == "group"
        else (regions.checkbox if name == "checkbox" else regions.actions[name])
    )
    assert box is not None
    QTest.mouseMove(tree.viewport(), box.center())
    QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=box.center())


# -- pure helpers ---------------------------------------------------------------------------


def test_split_path_and_status_letter() -> None:
    assert split_path(FileChange("src/app/main.py", " M", Group.UNSTAGED)) == ("main.py", "src/app")
    assert split_path(FileChange("a.txt", "??", Group.UNTRACKED)) == ("a.txt", "")
    renamed = FileChange("new/b.py", "R ", Group.STAGED, "old/a.py")
    assert split_path(renamed) == ("b.py", "new  ← old/a.py")
    assert split_path(FileChange("b.py", "R ", Group.STAGED, "a.py")) == ("b.py", "← a.py")
    assert status_letter(FileChange("a", " M", Group.UNSTAGED)) == "M"
    assert status_letter(FileChange("a", "A ", Group.STAGED)) == "A"
    assert status_letter(FileChange("a", "??", Group.UNTRACKED)) == "?"
    assert status_letter(FileChange("a", "UU", Group.CONFLICT)) == "!"
    assert status_letter(FileChange("a", " D", Group.UNSTAGED)) == "D"


def test_stat_text() -> None:
    assert stat_text(None) == ("", "")
    assert stat_text(LineStat(3, 0)) == ("+3", "")
    assert stat_text(LineStat(0, 4)) == ("", "−4")
    assert stat_text(LineStat(2, 1)) == ("+2", "−1")
    assert stat_text(LineStat(binary=True)) == ("bin", "")
    assert stat_text(LineStat(0, 0)) == ("", "")


def test_inline_actions_depend_on_the_kind_of_file() -> None:
    assert inline_actions(FileChange("a", " M", Group.UNSTAGED)) == ("open", "copy", "discard")
    assert inline_actions(FileChange("a", "M ", Group.STAGED)) == ("open", "copy", "discard")
    assert inline_actions(FileChange("a", "??", Group.UNTRACKED)) == ("open", "copy", "ignore")
    assert inline_actions(FileChange("a", "UU", Group.CONFLICT)) == ("open", "copy")


def test_row_regions_geometry() -> None:
    rect = QRect(0, 100, 400, 30)
    change = FileChange("a", " M", Group.UNSTAGED)
    idle = row_regions(rect, change, None, hovered=False)
    assert idle.checkbox is not None and idle.actions == {}
    hot = row_regions(rect, change, None, hovered=True)
    assert list(hot.actions) == ["open", "copy", "discard"]
    boxes = list(hot.actions.values())
    assert all(rect.contains(box) for box in boxes)
    assert boxes[0].right() < boxes[1].left() < boxes[1].right() < boxes[2].left()
    assert hot.hit(hot.actions["copy"].center()) == "copy"
    assert hot.hit(hot.checkbox.center()) == "checkbox"  # type: ignore[union-attr]
    assert hot.hit(QPoint(200, 115)) is None
    conflict = row_regions(rect, FileChange("a", "UU", Group.CONFLICT), None, hovered=False)
    assert conflict.checkbox is None
    header = row_regions(rect, None, Group.STAGED, hovered=False)
    assert header.group_button is not None and header.hit(header.group_button.center()) == "group"
    assert row_regions(rect, None, Group.CONFLICT, hovered=False).group_button is None


def test_commit_panel_texts() -> None:
    assert subject_length("abc\ncorpo") == 3 and subject_length("") == 0
    assert subject_length("ab\r\ncorpo") == 2
    assert subject_counter_text("Olá") == "Assunto: 3/72"
    assert "⚠" in subject_counter_text("x" * 73) and "⚠" not in subject_counter_text("x" * 72)
    assert staged_summary(0) == "Nada em stage"
    assert staged_summary(1) == "1 arquivo em stage"
    assert staged_summary(3) == "3 arquivos em stage"


# -- list ---------------------------------------------------------------------------------------


@pytest.fixture
def mixed(committed_repo: Path) -> Path:
    (committed_repo / "a.txt").write_text("um\ndois\ntres\n")  # +2 unstaged
    (committed_repo / "novo.txt").write_text("x\n")
    (committed_repo / "sub").mkdir()
    (committed_repo / "sub" / "dentro.py").write_text("1\n2\n3\n")
    (committed_repo / "staged.txt").write_text("s\n")
    git(committed_repo, "add", "staged.txt")
    return committed_repo


def test_list_shows_summary_and_line_counts(
    qtbot: QtBot, mixed: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    window, _ = make_window(committed_service)
    load(qtbot, window)
    qtbot.waitUntil(lambda: "+7" in window.files.summary_text(), timeout=15000)
    text = window.files.summary_text()
    assert "4 arquivos" in text and "1 em stage" in text
    assert "+7" in text and "−0" in text  # 2 + 1 + 3 + 1 added lines
    stat = leaf_of(window, Group.UNSTAGED, "a.txt").data(0, Qt.ItemDataRole.UserRole + 1)
    assert stat == LineStat(2, 0)
    assert leaf_of(window, Group.UNTRACKED, "sub/dentro.py").data(
        0, Qt.ItemDataRole.UserRole + 1
    ) == LineStat(3, 0)
    # the plain text of the rows is unchanged (filter, accessibility)
    assert any("a.txt" in t for t in window.files.leaf_texts())


def test_summary_hidden_when_clean(
    qtbot: QtBot, committed_service: GitService, make_window: MakeWindow
) -> None:
    window, _ = make_window(committed_service)
    load(qtbot, window)
    assert window.files.summary_text() == ""


def test_checkbox_click_stages_and_unstages(
    qtbot: QtBot, mixed: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    window, rec = make_window(committed_service)
    load(qtbot, window)
    click_region(window, leaf_of(window, Group.UNSTAGED, "a.txt"), "checkbox")
    settle(qtbot, window)
    assert git(mixed, "diff", "--cached", "--name-only").split() == ["a.txt", "staged.txt"]
    click_region(window, leaf_of(window, Group.STAGED, "staged.txt"), "checkbox")
    settle(qtbot, window)
    assert git(mixed, "diff", "--cached", "--name-only").split() == ["a.txt"]
    assert rec.errors == []


def test_group_link_stages_only_that_group(
    qtbot: QtBot, mixed: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    window, rec = make_window(committed_service)
    load(qtbot, window)
    header = window.files._headers()[0]  # noqa: SLF001
    assert header.text(0).startswith("Não staged")
    click_region(window, header, "group")
    settle(qtbot, window)
    staged = git(mixed, "diff", "--cached", "--name-only").split()
    assert staged == ["a.txt", "staged.txt"]  # the untracked files stayed out
    untracked = [c.path for c in committed_service.status().untracked]
    assert untracked == ["novo.txt", "sub/dentro.py"]
    headers = {h.text(0).split(" (")[0]: h for h in window.files._headers()}  # noqa: SLF001
    click_region(window, headers["Não rastreados"], "group")
    settle(qtbot, window)
    assert committed_service.status().untracked == ()
    click_region(window, window.files._headers()[0], "group")  # Staged: unstage everything
    settle(qtbot, window)
    assert git(mixed, "diff", "--cached", "--name-only").strip() == ""
    assert rec.errors == []


def test_inline_buttons_act_on_the_row(
    qtbot: QtBot, mixed: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    window, rec = make_window(committed_service)
    load(qtbot, window)
    opened: list[str] = []

    def fake_open(url: QUrl) -> bool:
        opened.append(url.toLocalFile())
        return True

    window.daily.open_url = fake_open
    click_region(window, leaf_of(window, Group.UNSTAGED, "a.txt"), "open")
    assert opened == [str(mixed / "a.txt")]
    click_region(window, leaf_of(window, Group.UNSTAGED, "a.txt"), "discard")
    settle(qtbot, window)
    assert rec.confirms and "a.txt" in rec.confirms[-1]
    assert (mixed / "a.txt").read_text() == "um\n"  # discarded (the fixture confirms by default)
    click_region(window, leaf_of(window, Group.UNTRACKED, "novo.txt"), "ignore")
    settle(qtbot, window)
    assert (mixed / ".gitignore").read_text() == "/novo.txt\n"
    assert rec.errors == []


def test_more_menu_expand_collapse(
    qtbot: QtBot, mixed: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    window, _ = make_window(committed_service)
    load(qtbot, window)
    window.files.collapse_action.trigger()
    assert all(not h.isExpanded() for h in window.files._headers())  # noqa: SLF001
    window.files.expand_action.trigger()
    assert all(h.isExpanded() for h in window.files._headers())  # noqa: SLF001
    assert window.changes.clean_action in window.files.more_menu.actions()


# -- commit panel ---------------------------------------------------------------------------------


def test_commit_counter_and_staged_info(
    qtbot: QtBot, mixed: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    window, _ = make_window(committed_service)
    load(qtbot, window)
    assert window.commit_counter.text() == "Assunto: 0/72"
    assert window.commit_info.text() == "1 arquivo em stage"
    window.commit_box.setPlainText("x" * 80 + "\ncorpo")
    assert "80/72" in window.commit_counter.text() and "⚠" in window.commit_counter.text()
    assert window.commit_counter.property("role") == "error"
    window.commit_box.setPlainText("curto")
    assert window.commit_counter.text() == "Assunto: 5/72"
    assert window.commit_counter.property("role") == "secondary"


def test_commit_menu_has_the_everyday_actions(
    qtbot: QtBot, committed_service: GitService, make_window: MakeWindow
) -> None:
    window, _ = make_window(committed_service)
    load(qtbot, window)
    actions = window.commit_menu.actions()
    assert window.commit_push_action in actions
    assert window.amend.action in actions
    assert window.history_tools.undo_action in actions
    assert window.recent_menu.menuAction() in actions
    assert "Ctrl+Shift+Return" in window.commit_push_action.toolTip()


def test_recent_messages_menu_reuses_a_message(
    qtbot: QtBot, committed_repo: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    for number in range(1, 4):
        (committed_repo / f"f{number}.txt").write_text("x\n")
        git(committed_repo, "add", ".")
        git(committed_repo, "commit", "-q", "-m", f"assunto {number}\n\ncorpo {number}")
    window, _ = make_window(committed_service)
    load(qtbot, window)
    qtbot.waitUntil(lambda: len(window._recent_messages) == 4, timeout=15000)  # noqa: SLF001
    window._fill_recent_menu()  # noqa: SLF001
    labels = [a.text() for a in window.recent_menu.actions()]
    assert labels == ["assunto 3", "assunto 2", "assunto 1", "inicial"]
    window.recent_menu.actions()[1].trigger()
    assert window.commit_box.toPlainText() == "assunto 2\n\ncorpo 2"


def test_recent_messages_empty_repository(
    qtbot: QtBot, service: GitService, make_window: MakeWindow
) -> None:
    window, _ = make_window(service)
    load(qtbot, window)
    window._fill_recent_menu()  # noqa: SLF001
    assert not window.recent_menu.isEnabled() and window.recent_menu.actions() == []


def test_commit_and_push(
    qtbot: QtBot,
    tracked: tuple[Path, Path],
    service_for: Callable[[Path], GitService],
    make_window: MakeWindow,
) -> None:
    work, remote = tracked
    (work / "n.txt").write_text("n\n")
    git(work, "add", "n.txt")
    window, rec = make_window(service_for(work))
    load(qtbot, window)
    assert not window.commit_push_action.isEnabled()  # no message yet
    window.commit_box.setPlainText("feat: novo")
    assert window.commit_push_action.isEnabled()
    window.commit_push_action.trigger()
    qtbot.waitUntil(
        lambda: git(remote, "log", "-1", "--format=%s", "main").strip() == "feat: novo",
        timeout=20000,
    )
    settle(qtbot, window)
    assert window.commit_box.toPlainText() == "" and rec.errors == []


def test_commit_and_push_without_upstream_asks_first(
    qtbot: QtBot,
    committed_repo: Path,
    tmp_path: Path,
    make_window: MakeWindow,
    service_for: Callable[[Path], GitService],
) -> None:
    from tests.conftest import make_remote

    remote = make_remote(tmp_path, committed_repo)
    (committed_repo / "n.txt").write_text("n\n")
    git(committed_repo, "add", "n.txt")
    window, rec = make_window(service_for(committed_repo))
    rec.answer = False  # the user declines the upstream question
    load(qtbot, window)
    window.commit_box.setPlainText("feat: sem upstream")
    window.commit_push_action.trigger()
    qtbot.waitUntil(lambda: bool(rec.confirms), timeout=20000)
    settle(qtbot, window)
    assert "upstream" in rec.confirms[0]
    assert git(committed_repo, "log", "-1", "--format=%s").strip() == "feat: sem upstream"
    assert git(remote, "branch", "--list").strip() == ""  # nothing was pushed


def test_commit_and_push_is_blocked_on_detached_head(
    qtbot: QtBot, committed_repo: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    git(committed_repo, "checkout", "-q", "--detach")
    (committed_repo / "n.txt").write_text("n\n")
    git(committed_repo, "add", "n.txt")
    window, _ = make_window(committed_service)
    load(qtbot, window)
    window.commit_box.setPlainText("x")
    assert not window.commit_push_action.isEnabled()
    assert "desanexado" in window.commit_push_action.toolTip()


# -- hunks and lines ---------------------------------------------------------------------------


@pytest.fixture
def three_hunks(committed_repo: Path) -> Path:
    (committed_repo / "f.txt").write_text(ORIGINAL)
    git(committed_repo, "add", "f.txt")
    git(committed_repo, "commit", "-q", "-m", "f")
    lines = ORIGINAL.splitlines(keepends=True)
    lines[1], lines[14], lines[27] = "linha 2 MUDOU\n", "linha 15 MUDOU\n", "linha 28 MUDOU\n"
    (committed_repo / "f.txt").write_text("".join(lines))
    return committed_repo


def put_cursor(window: MainWindow, text: str, *, to: str | None = None) -> None:
    """Cursor on the diff line containing `text` (selection up to the line with `to`)."""
    view = window.diff_view
    blocks = [view.document().findBlockByNumber(i) for i in range(view.document().blockCount())]
    first = next(b for b in blocks if text in b.text())
    cursor = QTextCursor(first)
    if to is not None:
        last = next(b for b in blocks if to in b.text())
        cursor.setPosition(first.position())
        cursor.setPosition(last.position() + len(last.text()), QTextCursor.MoveMode.KeepAnchor)
    view.setTextCursor(cursor)


def test_hunk_buttons_follow_the_selected_file(
    qtbot: QtBot, three_hunks: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    window, _ = make_window(committed_service)
    load(qtbot, window)
    assert not window.hunks.hunk_action.isEnabled()  # nothing selected
    select(qtbot, window, Group.UNSTAGED, "f.txt")
    assert window.hunks.hunk_action.isEnabled() and window.hunks.lines_action.isEnabled()
    assert window.hunks.hunk_action.text() == "＋ Trecho"
    assert "Ctrl+Alt+H" in window.hunks.hunk_action.toolTip()
    assert window.hunks.indicator.text() == "3 trecho(s)"
    put_cursor(window, "linha 15 MUDOU")
    assert window.hunks.indicator.text() == "Trecho 2 de 3"
    assert window.diff_view._active is not None  # noqa: SLF001


def test_stage_the_hunk_under_the_cursor(
    qtbot: QtBot, three_hunks: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    window, rec = make_window(committed_service)
    load(qtbot, window)
    select(qtbot, window, Group.UNSTAGED, "f.txt")
    put_cursor(window, "linha 15 MUDOU")
    window.hunks.hunk_action.trigger()
    settle(qtbot, window)
    staged = git(three_hunks, "show", ":f.txt")
    assert "linha 15 MUDOU" in staged and "linha 2 MUDOU" not in staged
    assert "linha 2 MUDOU" in (three_hunks / "f.txt").read_text()
    # the file stays selected in the unstaged group so the next hunk is one click away
    assert window.files.selected_change() is not None
    assert window.files.selected_change().group is Group.UNSTAGED  # type: ignore[union-attr]
    qtbot.waitUntil(lambda: window.hunks.indicator.text() == "2 trecho(s)", timeout=15000)
    assert rec.errors == []


def test_stage_selected_lines_and_unstage_them_again(
    qtbot: QtBot, three_hunks: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    window, rec = make_window(committed_service)
    load(qtbot, window)
    select(qtbot, window, Group.UNSTAGED, "f.txt")
    put_cursor(window, "+linha 2 MUDOU")  # only the added line of the first hunk
    window.hunks.lines_action.trigger()
    settle(qtbot, window)
    staged = git(three_hunks, "show", ":f.txt").splitlines()
    assert "linha 2 MUDOU" in staged and "linha 2" in staged  # the old line is still there
    select(qtbot, window, Group.STAGED, "f.txt")
    assert window.hunks.hunk_action.text() == "－ Trecho"
    put_cursor(window, "+linha 2 MUDOU")
    window.hunks.lines_action.trigger()
    settle(qtbot, window)
    assert "linha 2 MUDOU" not in git(three_hunks, "show", ":f.txt")
    assert rec.errors == []


def test_selection_across_hunks_is_refused(
    qtbot: QtBot, three_hunks: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    window, rec = make_window(committed_service)
    load(qtbot, window)
    select(qtbot, window, Group.UNSTAGED, "f.txt")
    put_cursor(window, "+linha 2 MUDOU", to="+linha 15 MUDOU")
    window.hunks.lines_action.trigger()
    settle(qtbot, window)
    assert "mais de um trecho" in window.status_label.text()
    assert git(three_hunks, "show", ":f.txt") == ORIGINAL and rec.errors == []


def test_line_action_on_a_context_line_does_nothing(
    qtbot: QtBot, three_hunks: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    window, _ = make_window(committed_service)
    load(qtbot, window)
    select(qtbot, window, Group.UNSTAGED, "f.txt")
    put_cursor(window, " linha 1")
    window.hunks.lines_action.trigger()
    settle(qtbot, window)
    assert "linha" in window.status_label.text() and git(three_hunks, "show", ":f.txt") == ORIGINAL


def test_hunk_action_on_the_header_asks_for_a_hunk(
    qtbot: QtBot, three_hunks: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    window, _ = make_window(committed_service)
    load(qtbot, window)
    select(qtbot, window, Group.UNSTAGED, "f.txt")
    put_cursor(window, "diff --git")
    window.hunks.hunk_action.trigger()
    assert "cursor" in window.status_label.text()
    assert git(three_hunks, "show", ":f.txt") == ORIGINAL


def test_hunk_actions_are_disabled_where_they_cannot_work(
    qtbot: QtBot, three_hunks: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    (three_hunks / "novo.txt").write_text("n\n")
    (three_hunks / "bin.dat").write_bytes(b"\x00\x01")
    git(three_hunks, "add", "bin.dat")
    git(three_hunks, "commit", "-q", "-m", "bin")
    (three_hunks / "bin.dat").write_bytes(b"\x00\x02")
    window, _ = make_window(committed_service)
    load(qtbot, window)
    select(qtbot, window, Group.UNTRACKED, "novo.txt")
    assert not window.hunks.hunk_action.isEnabled()
    assert "modificados" in window.hunks.hunk_action.toolTip()
    select(qtbot, window, Group.UNSTAGED, "bin.dat")
    assert not window.hunks.lines_action.isEnabled()
    assert "binário" in window.hunks.lines_action.toolTip()
    window.hunks.hunk_action.trigger()  # disabled: nothing happens
    assert git(three_hunks, "diff", "--cached", "--name-only").strip() == ""


def test_hunk_action_with_a_stale_diff_reports_and_changes_nothing(
    qtbot: QtBot, three_hunks: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    window, rec = make_window(committed_service)
    load(qtbot, window)
    select(qtbot, window, Group.UNSTAGED, "f.txt")
    put_cursor(window, "linha 15 MUDOU")
    (three_hunks / "f.txt").write_text((three_hunks / "f.txt").read_text() + "mais uma\n")
    window.hunks.hunk_action.trigger()
    qtbot.waitUntil(lambda: bool(rec.errors), timeout=15000)
    settle(qtbot, window)
    assert "mudou" in rec.errors[0][1]
    assert git(three_hunks, "show", ":f.txt") == ORIGINAL


# -- ignore and clean ------------------------------------------------------------------------------


def test_context_menu_offers_ignore_only_for_untracked_files(
    qtbot: QtBot, mixed: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    window, _ = make_window(committed_service)
    load(qtbot, window)
    provider = window.changes.context_actions
    assert provider(FileChange("a.txt", " M", Group.UNSTAGED)) == []
    offered = provider(FileChange("sub/dentro.py", "??", Group.UNTRACKED))
    assert [a.text() for a in offered] == [
        "Ignorar este arquivo",
        "Ignorar todos os arquivos com esta extensão",
        "Ignorar a pasta deste arquivo",
    ]
    assert "/sub/dentro.py" in offered[0].toolTip()
    root_file = provider(FileChange("novo.txt", "??", Group.UNTRACKED))
    assert [a.text() for a in root_file][-1] != "Ignorar a pasta deste arquivo"
    assert len(root_file) == 2  # no folder to ignore at the root


@pytest.mark.parametrize(
    ("action", "rule"),
    [
        ("ignore_file_action", "/sub/dentro.py\n"),
        ("ignore_ext_action", "*.py\n"),
        ("ignore_folder_action", "/sub/\n"),
    ],
)
def test_ignore_actions_write_the_rule_and_hide_the_file(
    qtbot: QtBot,
    mixed: Path,
    committed_service: GitService,
    make_window: MakeWindow,
    action: str,
    rule: str,
) -> None:
    window, rec = make_window(committed_service)
    load(qtbot, window)
    select(qtbot, window, Group.UNTRACKED, "sub/dentro.py")
    getattr(window.changes, action).trigger()
    settle(qtbot, window)
    assert (mixed / ".gitignore").read_text() == rule
    paths = [c.path for c in committed_service.status().untracked]
    assert "sub/dentro.py" not in paths and ".gitignore" in paths
    assert rec.errors == []
    assert "adicionada" in window.status_label.text()


def test_ignoring_a_file_reuses_an_existing_rule_line(
    qtbot: QtBot, mixed: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    (mixed / ".gitignore").write_text("/outro.txt\n")
    (mixed / "outro.txt").write_text("o\n")  # already ignored: not listed
    (mixed / "terceiro.txt").write_text("t\n")
    window, _ = make_window(committed_service)
    load(qtbot, window)
    select(qtbot, window, Group.UNTRACKED, "terceiro.txt")
    window.changes.ignore_file_action.trigger()
    settle(qtbot, window)
    assert (mixed / ".gitignore").read_text() == "/outro.txt\n/terceiro.txt\n"


def test_ignore_is_refused_for_tracked_files(
    qtbot: QtBot, mixed: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    window, _ = make_window(committed_service)
    load(qtbot, window)
    select(qtbot, window, Group.UNSTAGED, "a.txt")
    window.changes.ignore_file_action.trigger()
    settle(qtbot, window)
    assert not (mixed / ".gitignore").exists()


@pytest.fixture
def trash_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    (home / ".local" / "share").mkdir(parents=True)  # Qt needs the parent of Trash to exist
    monkeypatch.setenv("XDG_DATA_HOME", str(home / ".local" / "share"))
    return home


def test_move_to_trash_only_touches_allowed_files(
    mixed: Path, committed_service: GitService, trash_home: Path
) -> None:
    moved, problems = move_to_trash(
        mixed,
        ["novo.txt", "sub/dentro.py", "a.txt", "nao-existe.txt"],
        {"novo.txt", "sub/dentro.py"},
    )
    assert moved == 2
    assert not (mixed / "novo.txt").exists() and not (mixed / "sub").exists()  # empty folder gone
    assert (mixed / "a.txt").read_text() == "um\ndois\ntres\n"  # tracked: refused
    assert len(problems) == 2 and all("não rastreado" in p for p in problems)
    trashed = list((trash_home / ".local" / "share" / "Trash" / "files").iterdir())
    assert sorted(p.name for p in trashed) == ["dentro.py", "novo.txt"]


def test_move_to_trash_refuses_a_path_that_leaves_the_repository(
    mixed: Path, trash_home: Path, tmp_path: Path
) -> None:
    outside = tmp_path / "fora.txt"
    outside.write_text("f\n")
    moved, problems = move_to_trash(mixed, ["../fora.txt"], {"../fora.txt"})
    assert moved == 0 and "fora do repositório" in problems[0] and outside.exists()


def test_clean_dialog_selection() -> None:
    dialog = CleanDialog(["a.txt", "b/c.txt", "d.txt"])
    assert dialog.checked_paths() == ["a.txt", "b/c.txt", "d.txt"]
    assert dialog.clean_button.isEnabled() and "3 de 3" in dialog.summary.text()
    assert dialog.cancel_button.isDefault() and not dialog.clean_button.isDefault()
    dialog.set_all(False)
    assert dialog.checked_paths() == [] and not dialog.clean_button.isEnabled()
    item = dialog.list.item(1)
    assert item is not None
    item.setCheckState(Qt.CheckState.Checked)
    assert dialog.checked_paths() == ["b/c.txt"] and "1 de 3" in dialog.summary.text()


def test_clean_flow_sends_checked_files_to_the_trash(
    qtbot: QtBot,
    mixed: Path,
    committed_service: GitService,
    make_window: MakeWindow,
    trash_home: Path,
) -> None:
    window, rec = make_window(committed_service)
    load(qtbot, window)
    window.changes.clean_action.trigger()
    qtbot.waitUntil(lambda: window.changes.dialog is not None, timeout=15000)
    dialog = window.changes.dialog
    assert dialog is not None
    assert dialog.checked_paths() == ["novo.txt", "sub/dentro.py"]
    item = dialog.list.item(0)
    assert item is not None
    item.setCheckState(Qt.CheckState.Unchecked)  # keep novo.txt
    dialog.clean_button.click()
    settle(qtbot, window)
    assert (mixed / "novo.txt").exists() and not (mixed / "sub").exists()
    assert "1 arquivo(s) movidos" in window.status_label.text() and rec.errors == []
    assert (mixed / "staged.txt").exists() and (mixed / "a.txt").exists()


def test_clean_with_nothing_untracked_says_so(
    qtbot: QtBot, committed_service: GitService, make_window: MakeWindow
) -> None:
    window, _ = make_window(committed_service)
    load(qtbot, window)
    window.changes.clean_action.trigger()
    qtbot.waitUntil(
        lambda: "Nenhum arquivo não rastreado" in window.status_label.text(), timeout=15000
    )
    assert window.changes.dialog is None


def test_clean_skips_a_file_that_got_tracked_meanwhile(
    qtbot: QtBot,
    mixed: Path,
    committed_service: GitService,
    make_window: MakeWindow,
    trash_home: Path,
) -> None:
    window, rec = make_window(committed_service)
    load(qtbot, window)
    window.changes.clean_action.trigger()
    qtbot.waitUntil(lambda: window.changes.dialog is not None, timeout=15000)
    dialog = window.changes.dialog
    assert dialog is not None
    git(mixed, "add", "novo.txt")  # the user stages it while the preview is open
    dialog.clean_button.click()
    settle(qtbot, window)
    assert (mixed / "novo.txt").exists()
    assert rec.errors and "novo.txt" in rec.errors[0][1]


def test_new_shortcuts_are_wired(
    qtbot: QtBot, committed_service: GitService, make_window: MakeWindow
) -> None:
    window, _ = make_window(committed_service)
    load(qtbot, window)
    for action, key in (
        (window.hunks.hunk_action, "Ctrl+Alt+H"),
        (window.hunks.lines_action, "Ctrl+Alt+J"),
        (window.changes.clean_action, "Ctrl+Alt+X"),
        (window.commit_push_action, "Ctrl+Shift+Return"),
    ):
        assert key in [s.toString() for s in action.shortcuts()], key
        assert action in window.actions()
