from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QCoreApplication
from pytestqt.qtbot import QtBot

from gitprism.git.models import Commit
from gitprism.git.service import GitService
from gitprism.gui.graph_layout import build_layout
from gitprism.gui.main_window import MainWindow
from gitprism.gui.state import TAB_GRAPH
from tests.conftest import Recorder, commit_file, git


def _commit(name: str, *parents: str, refs: tuple[str, ...] = ()) -> Commit:
    return Commit(name, "ana", "agora", "2026-01-01", name, name, "", parents, refs)


def test_layout_branch_and_merge() -> None:
    # newest first: M merges F (feature) into main; B is the common base
    commits = [
        _commit("M", "A", "F", refs=("HEAD", "refs/heads/main")),
        _commit("F", "B"),
        _commit("A", "B"),
        _commit("B"),
    ]
    layout = build_layout(commits)
    nodes = {n.commit.full_hash: n for n in layout.nodes}
    assert [n.rank for n in layout.nodes] == [3, 2, 1, 0]  # oldest on the left
    assert nodes["M"].is_merge and nodes["M"].refs == ("main",)
    assert nodes["A"].lane == nodes["M"].lane == nodes["B"].lane
    assert nodes["F"].lane != nodes["A"].lane
    assert layout.lanes == 2
    pairs = {
        (layout.nodes[e.parent].commit.full_hash, layout.nodes[e.child].commit.full_hash): e
        for e in layout.edges
    }
    assert set(pairs) == {("A", "M"), ("F", "M"), ("B", "F"), ("B", "A")}
    assert pairs[("F", "M")].merge and not pairs[("A", "M")].merge


def test_layout_skips_parents_not_loaded_and_empty() -> None:
    layout = build_layout([_commit("N", "gone")])
    assert layout.edges == () and layout.lanes == 1
    empty = build_layout([])
    assert empty.nodes == () and empty.lanes == 0


def test_graph_tab_draws_and_selects_commit(
    qtbot: QtBot,
    committed_repo: Path,
    committed_service: GitService,
    make_window: Callable[[GitService], tuple[MainWindow, Recorder]],
) -> None:
    git(committed_repo, "switch", "-q", "-c", "feature")
    commit_file(committed_repo, "f.txt")
    git(committed_repo, "switch", "-q", "main")
    commit_file(committed_repo, "m.txt")
    git(committed_repo, "merge", "-q", "--no-ff", "-m", "merge feature", "feature")
    window, rec = make_window(committed_service)
    window.refresh()
    qtbot.waitUntil(window.is_idle, timeout=15000)
    assert window.tabs.tabText(TAB_GRAPH) == "Gráfico"
    window.graph_tab_action.trigger()
    qtbot.waitUntil(lambda: window.graph_panel.layout_data is not None, timeout=15000)
    QCoreApplication.processEvents()
    layout = window.graph_panel.layout_data
    assert layout is not None and len(layout.nodes) == 4 and layout.lanes == 2
    assert any(n.is_merge for n in layout.nodes)
    window.graph_panel.select_node(0)
    head = git(committed_repo, "rev-parse", "HEAD").strip()
    assert window.graph_panel.selected_hash == head
    assert "merge feature" in window.graph_panel.detail.title.text()
    assert rec.errors == []


def test_graph_tab_empty_repo_shows_message(
    qtbot: QtBot,
    service: GitService,
    make_window: Callable[[GitService], tuple[MainWindow, Recorder]],
) -> None:
    window, _rec = make_window(service)
    window.graph_tab_action.trigger()
    qtbot.waitUntil(lambda: window.graph_panel.layout_data is not None, timeout=15000)
    assert window.graph_panel.layout_data.nodes == ()  # type: ignore[union-attr]
    assert window.graph_panel.info.text() == ""


def test_legend_names_lines_and_filter_matches() -> None:
    from gitprism.gui.graph_layout import UNNAMED, build_legend, node_matches

    commits = [
        _commit("M", "A", "F", refs=("HEAD", "refs/heads/main")),
        _commit("F", "B", refs=("refs/heads/feature",)),
        _commit("A", "B"),
        _commit("B"),
    ]
    layout = build_layout(commits)
    legend = build_legend(layout)
    assert {e.name for e in legend if e.named} == {"main", "feature"}
    assert sum(e.commits for e in legend) == 4
    assert node_matches(layout.nodes[1], "FEATURE") and node_matches(layout.nodes[0], "ana")
    assert node_matches(layout.nodes[0], "m") and not node_matches(layout.nodes[3], "zzz")
    assert all(e.name != UNNAMED or not e.named for e in legend)


def test_graph_tab_filter_legend_and_detail(
    qtbot: QtBot,
    committed_repo: Path,
    committed_service: GitService,
    make_window: Callable[[GitService], tuple[MainWindow, Recorder]],
) -> None:
    git(committed_repo, "switch", "-q", "-c", "feature")
    commit_file(committed_repo, "f.txt", "ola\n")
    git(committed_repo, "switch", "-q", "main")
    window, rec = make_window(committed_service)
    window.graph_tab_action.trigger()
    panel = window.graph_panel
    qtbot.waitUntil(lambda: panel.layout_data is not None and panel.legend != [], timeout=15000)
    names = " ".join(e.name for e in panel.legend)
    assert "main" in names and "feature" in names
    # filter dims what does not match and counts the matches
    panel.filter_edit.setText("add f.txt")
    assert len(panel.matches) == 1 and panel.match_label.text() == "1 commits"
    panel.filter_edit.setText("zzz")
    assert panel.matches == [] and panel.match_label.text() == "nenhum commit"
    panel.filter_edit.setText("feature")
    panel.next_match()
    assert panel.detail.isVisibleTo(panel) and panel.match_label.text() == "1 de 1"
    # the click loads files and the diff of the first file
    qtbot.waitUntil(lambda: panel.detail.files.count() == 2, timeout=15000)
    qtbot.waitUntil(lambda: "ola" in panel.detail.diff.toPlainText(), timeout=15000)
    assert "f.txt" in panel.detail.files.item(1).text()
    assert "add f.txt" in panel.detail.title.text()
    # legend click highlights one line, second click goes back
    entry = next(e for e in panel.legend if "feature" in e.name)
    panel.toggle_highlight(entry)
    assert panel.highlighted == entry.ids
    panel.toggle_highlight(entry)
    assert panel.highlighted is None
    panel.close_detail()
    assert not panel.detail.isVisibleTo(panel) and panel.selected_hash is None
    assert rec.errors == []


def test_graph_marks_local_commits_and_offers_amend(
    qtbot: QtBot,
    tracked: tuple[Path, Path],
    service_for: Callable[[Path], GitService],
    make_window: Callable[[GitService], tuple[MainWindow, Recorder]],
) -> None:
    work, _remote = tracked
    commit_file(work, "novo.txt")
    window, _rec = make_window(service_for(work))
    window.graph_tab_action.trigger()
    panel = window.graph_panel
    qtbot.waitUntil(
        lambda: panel.layout_data is not None and panel.only_local.isEnabled(), timeout=15000
    )
    layout = panel.layout_data
    assert layout is not None
    local = [panel.is_local(n) for n in layout.nodes]
    assert local[0] and not any(local[1:])
    panel.only_local.setChecked(True)
    panel.filter_edit.setText("novo")
    panel.select_node(0)
    assert panel.detail.amend_button.isVisibleTo(panel.detail)
    assert "local, ainda não enviado" in panel.detail.meta.text()
    panel.select_node(1)
    assert not panel.detail.amend_button.isVisibleTo(panel.detail)
    assert "local" not in panel.detail.meta.text()


def test_each_branch_has_its_own_lane_and_color() -> None:
    from gitprism.gui.graph_layout import NEUTRAL, build_legend

    # main: M(merge) -> A -> B ; develop: D -> B ; hotfix (deleted) merged by M
    commits = [
        _commit("M", "A", "H", refs=("HEAD", "refs/heads/main", "refs/remotes/origin/main")),
        _commit("D", "B", refs=("refs/heads/develop",)),
        _commit("H", "A"),
        _commit("A", "B"),
        _commit("B"),
    ]
    layout = build_layout(commits)
    node = {n.commit.full_hash: n for n in layout.nodes}
    assert node["M"].lane == node["A"].lane == node["B"].lane == 0  # trunk on top
    assert node["D"].lane == 1 and node["D"].color != node["M"].color
    assert node["H"].color == NEUTRAL and node["H"].lane >= 2  # branch gone: gray
    names = [(label.name, label.lane) for label in layout.labels]
    assert names == [("main", 0), ("develop", 1)]  # origin/main is the same line as main
    legend = build_legend(layout)
    assert [e.name for e in legend if e.named] == ["main", "develop"]
    assert not legend[-1].named and legend[-1].commits == 1
    edge = next(
        e for e in layout.edges if layout.nodes[e.child].commit.full_hash == "M" and e.merge
    )
    assert edge.color == NEUTRAL  # the merged line keeps its own color


def test_divergence_lists_each_side_and_base(committed_repo: Path) -> None:
    from gitprism.git.history_tools import HistoryTools
    from gitprism.git.runner import GitRunner
    from tests.conftest import GIT

    base = git(committed_repo, "rev-parse", "HEAD").strip()
    git(committed_repo, "switch", "-q", "-c", "feature")
    commit_file(committed_repo, "f1.txt")
    commit_file(committed_repo, "f2.txt")
    git(committed_repo, "switch", "-q", "main")
    commit_file(committed_repo, "m.txt")
    tools = HistoryTools(GitRunner(GIT, committed_repo))
    result = tools.divergence("main", "feature")
    assert (result.left_count, result.right_count) == (1, 2)
    assert len(result.only_left) == 1 and len(result.only_right) == 2
    assert result.base == base
    same = tools.divergence("main", "main")
    assert same.left == same.right and same.left_count == same.right_count == 0


def test_divergence_text_mentions_fast_forward() -> None:
    from gitprism.git.history_tools import Divergence
    from gitprism.gui.commit_graph_compare import divergence_text

    a, b, c = "a" * 40, "b" * 40, "c" * 40
    text = divergence_text(Divergence(a, b, frozenset(), frozenset({b}), 0, 1, c), "main", "f", "x")
    assert "0 commits só nela" in text and "1 commit só nela" in text
    assert "base comum ccccccc “x”" in text and "main está atrás" in text
    unrelated = divergence_text(
        Divergence(a, b, frozenset(), frozenset(), 0, 0, None), "x", "y", None
    )
    assert "sem base comum" in unrelated


def test_graph_compare_highlights_sides_and_base(
    qtbot: QtBot,
    committed_repo: Path,
    committed_service: GitService,
    make_window: Callable[[GitService], tuple[MainWindow, Recorder]],
) -> None:
    base = git(committed_repo, "rev-parse", "HEAD").strip()
    git(committed_repo, "switch", "-q", "-c", "feature")
    commit_file(committed_repo, "f.txt")
    git(committed_repo, "switch", "-q", "main")
    commit_file(committed_repo, "m.txt")
    window, rec = make_window(committed_service)
    window.graph_tab_action.trigger()
    panel = window.graph_panel
    qtbot.waitUntil(lambda: panel.layout_data is not None, timeout=15000)
    panel.compare_toggle.setChecked(True)
    assert panel.compare_bar.isVisibleTo(panel)
    qtbot.waitUntil(lambda: panel.compare_bar.left.findText("feature") >= 0, timeout=15000)
    panel.start_compare("main", "feature")
    qtbot.waitUntil(lambda: panel.comparison is not None, timeout=15000)
    result = panel.comparison
    assert result is not None and result.base == base
    assert "1 commit só nela" in panel.compare_bar.summary.text()
    assert panel.compare_bar.files_button.isEnabled()
    panel.compare_bar.swap()
    qtbot.waitUntil(
        lambda: panel.comparison is not None and panel.comparison.left != result.left,
        timeout=15000,
    )
    panel.compare_bar.files_button.click()
    qtbot.waitUntil(lambda: window.history_tools.compare_dialog is not None, timeout=15000)
    panel.compare_toggle.setChecked(False)
    assert panel.comparison is None and not panel.compare_bar.isVisibleTo(panel)
    panel.start_compare("main", "nao-existe")
    qtbot.waitUntil(lambda: "nao-existe" in panel.compare_bar.summary.text(), timeout=15000)
    assert panel.comparison is None
    assert rec.errors == []
