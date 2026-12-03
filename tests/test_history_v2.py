"""History v2: files per commit, history search and diff search."""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence
from pytestqt.qtbot import QtBot

from gitprism.git.errors import GitCommandError, InvalidSearchError
from gitprism.git.models import DiffResult, FileStat, LogFilter, LogFilterKind
from gitprism.git.service import GitService, merge_file_stats, parse_name_status, parse_numstat
from gitprism.gui.commit_diff import (
    MSG_SELECT_COMMIT_FILES,
    build_all_segments,
    default_selection,
    file_header_text,
    nav_text,
)
from gitprism.gui.diff_format import LineKind
from gitprism.gui.history_search import FIELDS, MSG_TRUNCATED, build_filter
from gitprism.gui.state import TAB_HISTORY
from tests.conftest import MakeWindow, commit_file, git
from tests.test_gui_window import load, settle


def _head(repo: Path) -> str:
    return git(repo, "rev-parse", "HEAD").strip()


def test_commit_files_status_rename_binary_and_counts(repo: Path, service: GitService) -> None:
    commit_file(repo, "old.txt", "a\nb\nc\nd\ne\nf\n")
    commit_file(repo, "gone.txt", "x\n")
    (repo / "bin.dat").write_bytes(b"\x00\x01\x02")
    git(repo, "mv", "old.txt", "new.txt")
    (repo / "new.txt").write_text("a\nb\nc\nd\ne\nf\ng\n")
    (repo / "added.txt").write_text("1\n2\n")
    git(repo, "rm", "-q", "gone.txt")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "mix")
    stats = {s.path: s for s in service.commit_files(_head(repo))}
    assert stats["new.txt"] == FileStat("new.txt", "R", "old.txt", 1, 0, False)
    assert stats["gone.txt"].status == "D" and stats["gone.txt"].deletions == 1
    assert stats["added.txt"].status == "A" and stats["added.txt"].additions == 2
    assert stats["bin.dat"].binary and stats["bin.dat"].additions == 0


def test_commit_files_root_and_merge_first_parent(repo: Path, service: GitService) -> None:
    commit_file(repo, "root.txt", "r\n")
    root = service.commit_files(_head(repo))
    assert [(s.status, s.path) for s in root] == [("A", "root.txt")]
    assert service.parent_count(_head(repo)) == 0
    git(repo, "switch", "-q", "-c", "feat")
    commit_file(repo, "feat.txt", "f\n")
    git(repo, "switch", "-q", "main")
    commit_file(repo, "main.txt", "m\n")
    git(repo, "merge", "-q", "--no-ff", "-m", "merge", "feat")
    merge = _head(repo)
    assert service.parent_count(merge) == 2
    assert [s.path for s in service.commit_files(merge)] == ["feat.txt"]
    diff = service.commit_full_diff(merge).text
    assert "feat.txt" in diff and "main.txt" not in diff


def test_commit_file_diff_only_that_file_and_literal_paths(repo: Path, service: GitService) -> None:
    (repo / "a.txt").write_text("A\n")
    (repo / "-weird*.txt").write_text("W\n")
    (repo / "b.txt").write_text("B\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "files")
    files = {s.path: s for s in service.commit_files(_head(repo))}
    text = service.commit_file_diff(_head(repo), files["-weird*.txt"]).text
    assert "+W" in text and "+A" not in text and "+B" not in text


def test_commit_apis_reject_bad_hash(committed_service: GitService) -> None:
    for bad in ("HEAD", "--output=/tmp/x", "abc", "zz" * 20):
        with pytest.raises(GitCommandError):
            committed_service.commit_files(bad)
        with pytest.raises(GitCommandError):
            committed_service.commit_full_diff(bad)
        with pytest.raises(GitCommandError):
            committed_service.parent_count(bad)
    with pytest.raises(GitCommandError):
        committed_service.commit_file_diff(_head_of(committed_service), FileStat("", "M"))


def _head_of(service: GitService) -> str:
    return service.log(0, 1)[0].full_hash


def test_parsers_handle_rename_copy_and_binary() -> None:
    names = parse_name_status("R100\0old\0new\0M\0m.py\0C90\0src\0copy\0")
    assert names == [("R", "new", "old"), ("M", "m.py", None), ("A", "copy", None)]
    numbers = parse_numstat("1\t2\t\0old\0new\0-\t-\tbin\0")
    assert numbers == [("new", 1, 2, False), ("bin", 0, 0, True)]
    merged = merge_file_stats(names[:1], numbers[:1])
    assert merged == [FileStat("new", "R", "old", 1, 2, False)]


def _make_history(repo: Path) -> None:
    (repo / "src").mkdir()
    (repo / "src" / "app.py").write_text("1\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "Corrige parser [x]", "--author=Ana Dev <ana@e.com>")
    commit_file(repo, "other.txt", "o\n")
    git(repo, "commit", "-q", "--allow-empty", "-m", "regex .* literal")


def _subjects(service: GitService, kind: LogFilterKind, text: str) -> list[str]:
    return [c.subject for c in service.log(0, 200, LogFilter(kind, text))]


def test_log_filters(repo: Path, service: GitService) -> None:
    _make_history(repo)
    assert _subjects(service, LogFilterKind.MESSAGE, "CORRIGE") == ["Corrige parser [x]"]
    assert _subjects(service, LogFilterKind.MESSAGE, "[x]") == ["Corrige parser [x]"]
    assert _subjects(service, LogFilterKind.MESSAGE, ".*") == ["regex .* literal"]
    assert _subjects(service, LogFilterKind.AUTHOR, "ana@e") == ["Corrige parser [x]"]
    assert _subjects(service, LogFilterKind.AUTHOR, "A.a") == []
    assert _subjects(service, LogFilterKind.PATH, "src/app.py") == ["Corrige parser [x]"]
    assert _subjects(service, LogFilterKind.PATH, "src/*") == []  # literal, no glob
    assert _subjects(service, LogFilterKind.MESSAGE, "   ") != []  # empty = no filter
    assert _subjects(service, LogFilterKind.PATH, "-n1") == []  # does not become an option


def test_log_filter_hash_prefix(repo: Path, service: GitService) -> None:
    _make_history(repo)
    full = _head(repo)
    assert [c.full_hash for c in service.log(0, 200, LogFilter(LogFilterKind.HASH, full[:8]))] == [
        full
    ]
    assert service.log(0, 200, LogFilter(LogFilterKind.HASH, full[:8].upper()))[0].full_hash == full
    assert service.log(1, 200, LogFilter(LogFilterKind.HASH, full[:8])) == []
    assert service.log(0, 200, LogFilter(LogFilterKind.HASH, "deadbeef")) == []
    for bad in ("zzzz", "abc", "--all", "a" * 65, "12 34"):
        with pytest.raises(InvalidSearchError):
            service.log(0, 200, LogFilter(LogFilterKind.HASH, bad))


def test_log_filter_on_empty_repo(service: GitService) -> None:
    assert service.log(0, 200, LogFilter(LogFilterKind.MESSAGE, "x")) == []


def test_log_filter_pagination(repo: Path, service: GitService) -> None:
    for i in range(5):
        git(repo, "commit", "-q", "--allow-empty", "-m", f"alvo {i}")
    git(repo, "commit", "-q", "--allow-empty", "-m", "outro")
    flt = LogFilter(LogFilterKind.MESSAGE, "alvo")
    assert len(service.log(0, 3, flt)) == 3
    assert len(service.log(3, 3, flt)) == 2


def test_build_filter_rules() -> None:
    assert build_filter(LogFilterKind.MESSAGE, "   ") == (None, "")
    assert build_filter(LogFilterKind.MESSAGE, " abc ") == (
        LogFilter(LogFilterKind.MESSAGE, "abc"),
        "",
    )
    flt, notice = build_filter(LogFilterKind.AUTHOR, "x" * 300)
    assert flt is not None and len(flt.text) == 200 and notice == MSG_TRUNCATED
    assert build_filter(LogFilterKind.HASH, "xyz")[1].startswith("Hash inválido")
    assert build_filter(LogFilterKind.HASH, "AbC123")[0] is not None


def test_commit_diff_presentation() -> None:
    files = [
        FileStat("src/a.py", "M", None, 12, 3),
        FileStat("new.py", "R", "old.py", 1, 1),
        FileStat("logo.png", "A", None, 0, 0, True),
    ]
    assert file_header_text(files[1]) == "── [R] old.py → new.py  +1 −1 ──"
    assert "bin bin" in file_header_text(files[2])
    assert nav_text(None, 3) == "3 arquivos" and nav_text(None, 1) == "1 arquivo"
    assert nav_text(2, 3) == "2 de 3"
    assert default_selection(files, None) == 0
    assert default_selection(files, "new.py") == 2
    big = [FileStat("big", "M", None, 6000, 0)]
    assert default_selection(big, None) == 1


def test_build_all_segments_headers_and_binary() -> None:
    text = (
        "diff --git a/a b/a\n--- a/a\n+++ b/a\n@@ -1 +1 @@\n-x\n+y\n"
        "diff --git a/b b/b\nBinary files a/b and b/b differ\n"
    )
    files = [FileStat("a", "M", None, 1, 1), FileStat("b", "M", None, 0, 0, True)]
    segments = build_all_segments(files, DiffResult(text))
    headers = [s.text for s in segments if s.kind is LineKind.FILE_HEADER]
    assert headers == ["── [M] a  +1 −1 ──\n", "── [M] b  bin bin ──\n"]
    assert any("binário" in s.text for s in segments)
    assert build_all_segments([], DiffResult(""))[0].kind is LineKind.INFO


def _open_history(qtbot: QtBot, service: GitService, make_window: MakeWindow):  # type: ignore[no-untyped-def]
    window, rec = make_window(service)
    load(qtbot, window)
    window.tabs.setCurrentIndex(TAB_HISTORY)
    settle(qtbot, window)
    return window, rec


def _tree_paths(window) -> list[str]:  # type: ignore[no-untyped-def]
    return [row[1] for row in window.history.commit_files.row_texts()]


def _select_commit(qtbot: QtBot, window, row: int) -> None:  # type: ignore[no-untyped-def]
    window.history.table.selectRow(row)
    settle(qtbot, window)


def test_gui_files_list_and_per_file_diff(
    qtbot: QtBot, repo: Path, service: GitService, make_window: MakeWindow
) -> None:
    commit_file(repo, "old.txt", "a\nb\n")
    (repo / "bin.dat").write_bytes(b"\x00\x01")
    (repo / "z.txt").write_text("zzz\n")
    git(repo, "mv", "old.txt", "new.txt")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "tudo")
    window, rec = _open_history(qtbot, service, make_window)
    _select_commit(qtbot, window, 0)
    panel = window.history.commit_files
    paths = _tree_paths(window)
    assert paths[0] == "Todos os arquivos (3)"
    assert "old.txt → new.txt" in paths
    rows = {r[1]: r for r in panel.row_texts()}
    assert rows["bin.dat"][2:] == ("bin", "bin") and rows["bin.dat"][0] == "A"
    assert rows["old.txt → new.txt"][0] == "R"
    # All: one highlighted header per file
    text = window.history.diff_view.toPlainText()
    assert window.history.diff_view.file_header_count == 3
    assert text.count("── [") == 3 and "+zzz" in text
    # single file: only its diff
    panel.select_row(paths.index("z.txt"))
    settle(qtbot, window)
    one = window.history.diff_view.toPlainText()
    assert "+zzz" in one and "bin.dat" not in one and "── [" not in one
    panel.select_row(paths.index("bin.dat"))
    settle(qtbot, window)
    assert "binário" in window.history.diff_view.toPlainText()
    assert rec.errors == []


def test_gui_file_navigation_shortcuts_and_toggle(
    qtbot: QtBot, repo: Path, service: GitService, make_window: MakeWindow
) -> None:
    for name in ("a.txt", "b.txt", "c.txt"):
        (repo / name).write_text(f"{name}\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "tres")
    window, _ = _open_history(qtbot, service, make_window)
    _select_commit(qtbot, window, 0)
    panel = window.history.commit_files
    nav = window.history.nav_bar
    assert panel.current_row() == 0 and nav.counter.text() == "3 arquivos"
    assert not nav.prev_button.isEnabled()
    window.next_file_action.trigger()
    settle(qtbot, window)
    assert panel.current_row() == 1 and nav.counter.text() == "1 de 3"
    assert "a.txt" in window.history.diff_view.toPlainText()
    window.next_file_action.trigger()
    window.next_file_action.trigger()
    settle(qtbot, window)
    assert panel.current_row() == 3 and not nav.next_button.isEnabled()
    window.next_file_action.trigger()
    assert window.status_label.text() == "Último arquivo"
    window.toggle_all_action.trigger()
    settle(qtbot, window)
    assert panel.current_row() == 0
    window.toggle_all_action.trigger()
    settle(qtbot, window)
    assert panel.current_row() == 3
    window.previous_file_action.trigger()
    window.previous_file_action.trigger()
    window.previous_file_action.trigger()
    settle(qtbot, window)
    assert panel.current_row() == 0
    window.previous_file_action.trigger()
    assert window.status_label.text() == "Primeiro arquivo"
    for action, key in (
        (window.next_file_action, "Alt+Down"),
        (window.previous_file_action, "Alt+Up"),
        (window.toggle_all_action, "Ctrl+D"),
    ):
        assert action.shortcut() == QKeySequence(key)
    window.tabs.setCurrentIndex(0)
    window.next_file_action.trigger()  # outside the history: ignored
    assert panel.current_row() == 0


def test_gui_merge_root_and_empty_commits(
    qtbot: QtBot, repo: Path, service: GitService, make_window: MakeWindow
) -> None:
    commit_file(repo, "root.txt", "r\n")
    git(repo, "switch", "-q", "-c", "feat")
    commit_file(repo, "feat.txt", "f\n")
    git(repo, "switch", "-q", "main")
    commit_file(repo, "main.txt", "m\n")
    git(repo, "merge", "-q", "--no-ff", "-m", "merge feat", "feat")
    git(repo, "commit", "-q", "--allow-empty", "-m", "vazio")
    window, _ = _open_history(qtbot, service, make_window)
    panel = window.history.commit_files
    subjects = [
        window.history.table.item(r, 1).text() for r in range(window.history.commit_count())
    ]
    _select_commit(qtbot, window, subjects.index("vazio"))
    assert "sem alterações" in window.history.diff_view.toPlainText()
    assert not panel.banner.isVisibleTo(window)
    _select_commit(qtbot, window, subjects.index("merge feat"))
    assert panel.banner.isVisibleTo(window)
    assert _tree_paths(window)[1:] == ["feat.txt"]
    _select_commit(qtbot, window, subjects.index("add root.txt"))
    assert not panel.banner.isVisibleTo(window)
    assert panel.row_texts()[1][0] == "A"


def test_gui_selection_keeps_same_path_between_commits(
    qtbot: QtBot, repo: Path, service: GitService, make_window: MakeWindow
) -> None:
    (repo / "a.txt").write_text("1\n")
    (repo / "b.txt").write_text("1\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "um")
    (repo / "a.txt").write_text("2\n")
    (repo / "b.txt").write_text("2\n")
    git(repo, "commit", "-q", "-a", "-m", "dois")
    window, _ = _open_history(qtbot, service, make_window)
    _select_commit(qtbot, window, 0)
    panel = window.history.commit_files
    panel.select_row(_tree_paths(window).index("b.txt"))
    settle(qtbot, window)
    _select_commit(qtbot, window, 1)
    assert panel.current_row() == _tree_paths(window).index("b.txt")
    assert "+1" in window.history.diff_view.toPlainText()


def test_gui_history_search_modes_and_empty_state(
    qtbot: QtBot, repo: Path, service: GitService, make_window: MakeWindow
) -> None:
    _make_history(repo)
    window, rec = _open_history(qtbot, service, make_window)
    bar = window.history.search_bar
    total = window.history.commit_count()
    assert total == 3

    def search(kind: LogFilterKind, text: str) -> None:
        bar.field.setCurrentIndex([k for _label, k, _hint in FIELDS].index(kind))
        bar.edit.setText(text)
        bar.submit()
        settle(qtbot, window)

    search(LogFilterKind.MESSAGE, "parser")
    assert window.history.commit_count() == 1
    assert window.history.footer.text() == "1 commit encontrado (fim)"
    search(LogFilterKind.AUTHOR, "Ana")
    assert window.history.commit_count() == 1
    search(LogFilterKind.PATH, "src/app.py")
    assert window.history.commit_count() == 1
    full = window.history.selected_commit()
    search(LogFilterKind.HASH, _head(repo)[:10])
    assert window.history.commit_count() == 1
    search(LogFilterKind.MESSAGE, "inexistente-xyz")
    assert window.history.stack.currentWidget() is window.history.empty_label
    assert window.history.empty_label.text().startswith(
        "Nenhum commit encontrado para 'inexistente-xyz'"
    )
    assert window.history.commit_files.row_texts() == [("", MSG_SELECT_COMMIT_FILES, "", "")]
    assert full is None or full.full_hash
    # Invalid hash neither calls git nor changes the list
    before = window.history.commit_count()
    search(LogFilterKind.HASH, "zzzz")
    assert "Hash inválido" in bar.result_label.text()
    assert window.history.commit_count() == before
    # Esc clears and restores everything
    search(LogFilterKind.MESSAGE, "parser")
    bar.edit.setFocus()
    qtbot.keyClick(bar.edit, Qt.Key.Key_Escape)  # type: ignore[no-untyped-call]
    settle(qtbot, window)
    assert bar.edit.text() == "" and window.history.commit_count() == total
    assert rec.errors == []


def test_gui_search_debounce_single_query_and_stale_discard(
    qtbot: QtBot,
    repo: Path,
    service: GitService,
    make_window: MakeWindow,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _make_history(repo)
    window, _ = _open_history(qtbot, service, make_window)
    calls: list[str] = []
    original = service.log

    def spy(skip: int = 0, count: int = 200, log_filter: LogFilter | None = None, **kw):  # type: ignore[no-untyped-def]
        calls.append(log_filter.text if log_filter else "")
        return original(skip, count, log_filter, **kw)

    monkeypatch.setattr(service, "log", spy)
    bar = window.history.search_bar
    for text in ("p", "pa", "par", "pars", "parse", "parser"):
        qtbot.keyClicks(bar.edit, text[-1])  # type: ignore[no-untyped-call]
    assert calls == []
    qtbot.waitUntil(lambda: bool(calls), timeout=5000)
    settle(qtbot, window)
    assert calls == ["parser"]
    assert window.history.commit_count() == 1

    # stale result: the second query wins even if the first finishes later
    calls.clear()
    bar.edit.setText("zzz-nada")
    bar.submit()
    bar.edit.setText("regex")
    bar.submit()
    settle(qtbot, window)
    assert window.history.commit_count() == 1
    assert window.history.table.item(0, 1).text() == "regex .* literal"


def test_gui_search_shortcuts_and_branch_reset(
    qtbot: QtBot, repo: Path, service: GitService, make_window: MakeWindow
) -> None:
    _make_history(repo)
    window, _ = _open_history(qtbot, service, make_window)
    assert window.find_action.shortcut() == QKeySequence("Ctrl+F")
    window.find_action.trigger()
    assert window.history.search_bar.edit.hasFocus() or window.history.search_bar.edit.isVisible()
    window.history.search_bar.edit.setText("parser")
    window.history.search_bar.submit()
    settle(qtbot, window)
    assert window.history.commit_count() == 1
    window.switch_branch("main")  # same branch: does not clear
    assert window.history.search_bar.edit.text() == "parser"
    git(repo, "branch", "outra")
    window.refresh()
    settle(qtbot, window)
    window.switch_branch("outra")
    settle(qtbot, window)
    assert window.history.search_bar.edit.text() == ""
    assert window.history.commit_count() == 3


def test_gui_diff_search_in_history_and_changes(
    qtbot: QtBot, repo: Path, service: GitService, make_window: MakeWindow
) -> None:
    (repo / "t.txt").write_text("alfa\nbeta\nALFA\nalfa beta\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "texto")
    window, _ = _open_history(qtbot, service, make_window)
    _select_commit(qtbot, window, 0)
    search = window.history.diff_pane.search
    assert not search.isVisibleTo(window)
    assert window.find_in_diff_action.shortcut() == QKeySequence("Ctrl+Shift+F")
    window.find_in_diff_action.trigger()
    assert search.isVisibleTo(window)
    search.edit.setText("alfa")
    search.search()
    assert search.match_count == 3 and search.count_label.text() == "1 de 3"
    assert len(window.history.diff_view.extraSelections()) == 3
    qtbot.keyClick(search.edit, Qt.Key.Key_Return)  # type: ignore[no-untyped-call]
    assert search.count_label.text() == "2 de 3"
    qtbot.keyClick(search.edit, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)  # type: ignore[no-untyped-call]
    assert search.count_label.text() == "1 de 3"
    qtbot.keyClick(search.edit, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)  # type: ignore[no-untyped-call]
    assert search.count_label.text() == "3 de 3"  # wraps around
    window.find_next_action.trigger()
    assert search.count_label.text() == "1 de 3"
    search.edit.setText("nada-aqui")
    search.search()
    assert search.count_label.text() == "0 resultados" and "border" in search.edit.styleSheet()
    qtbot.keyClick(search.edit, Qt.Key.Key_Escape)  # type: ignore[no-untyped-call]
    assert not search.isVisibleTo(window)
    assert window.history.diff_view.extraSelections() == []
    # Changes tab: Ctrl+Shift+F opens the local diff search (Ctrl+F filters files)
    (repo / "t.txt").write_text("alfa novo\n")
    window.tabs.setCurrentIndex(0)
    load(qtbot, window)
    window.find_in_diff_action.trigger()
    assert window.diff_pane.search.isVisibleTo(window)


def test_gui_diff_search_refreshes_when_file_changes(
    qtbot: QtBot, repo: Path, service: GitService, make_window: MakeWindow
) -> None:
    (repo / "a.txt").write_text("alvo\n")
    (repo / "b.txt").write_text("alvo\nalvo\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "dois")
    window, _ = _open_history(qtbot, service, make_window)
    _select_commit(qtbot, window, 0)
    search = window.history.diff_pane.search
    search.open_bar()
    search.edit.setText("alvo")
    search.search()
    assert search.match_count >= 3  # includes the All-mode headers
    paths = _tree_paths(window)
    window.history.commit_files.select_row(paths.index("a.txt"))
    settle(qtbot, window)
    assert search.match_count == 1 and search.count_label.text() == "1 de 1"


def test_commit_files_cleared_shows_select_hint(qtbot: QtBot) -> None:
    from gitprism.gui.commit_files import CommitFilesPanel

    panel = CommitFilesPanel()
    qtbot.addWidget(panel)
    panel.clear()
    assert panel.tree.topLevelItemCount() == 1
    assert panel.row_texts() == [("", MSG_SELECT_COMMIT_FILES, "", "")]
