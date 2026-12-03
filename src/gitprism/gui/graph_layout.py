"""Layout of the graph tab: every branch gets its own lane and its own color.

Pure logic (no Qt). Commits arrive newest first (topological order); the graph
reads left to right, so the oldest commit gets x rank 0.

Each commit belongs to one branch: starting from the branch tips (the trunk
`main`/`master` first, then the current branch, then the others by recency)
the first-parent chain of each branch claims the commits nobody claimed yet.
Commits that no branch name reaches (merged and deleted branches) form
anonymous lines, drawn in a neutral color and packed into shared lanes.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import NamedTuple

from gitprism.git.models import Commit
from gitprism.gui.graph import RefKind, ref_labels

NEUTRAL = -1  # color index of lines that have no branch name anymore
TRUNK_NAMES = ("main", "master", "trunk")
UNNAMED = "linhas já mescladas (sem branch)"
MAX_BRANCH_NAMES = 3


@dataclass(frozen=True)
class GraphNode:
    commit: Commit
    rank: int  # 0 = oldest commit shown; grows to the right
    lane: int  # 0 = top lane
    color: int  # branch color index; `NEUTRAL` for lines with no branch
    branch: int  # id of the line this commit belongs to
    refs: tuple[str, ...]  # short labels (branches, tags, HEAD) pointing at the commit
    local_branches: tuple[str, ...] = ()
    remote_branches: tuple[str, ...] = ()
    is_head: bool = False  # the checked-out commit (tip of the current branch)

    @property
    def is_merge(self) -> bool:
        return len(self.commit.parents) > 1


@dataclass(frozen=True)
class GraphEdge:
    parent: int  # index in `GraphLayout.nodes`
    child: int
    color: int
    merge: bool  # True for the 2nd+ parent of a merge commit (a branch joining)


@dataclass(frozen=True)
class LaneLabel:
    lane: int
    name: str
    color: int
    start: int = 0  # first rank (x) where the branch line is drawn
    end: int = 0  # last rank


@dataclass(frozen=True)
class GraphLayout:
    nodes: tuple[GraphNode, ...]  # newest first, like the input
    edges: tuple[GraphEdge, ...]
    lanes: int
    labels: tuple[LaneLabel, ...] = ()  # one per named branch

    @property
    def columns(self) -> int:
        return len(self.nodes)


@dataclass
class _Line:
    """A branch (named) or a leftover line (anonymous) while the layout is built."""

    ident: int
    name: str | None
    tip: int
    current: bool = False
    members: list[int] = field(default_factory=list)
    lane: int = 0
    color: int = NEUTRAL


class _Refs(NamedTuple):
    labels: tuple[str, ...]
    local: tuple[str, ...]
    remote: tuple[str, ...]
    head_branch: str | None
    is_head: bool


def _node_refs(commit: Commit) -> _Refs:
    labels = [
        (label, kind) for label, kind in ref_labels(commit.refs) if not label.endswith("/HEAD")
    ]
    local = tuple(
        label
        for label, kind in labels
        if kind == RefKind.BRANCH or (kind == RefKind.HEAD and label != "HEAD")
    )
    remote = tuple(label for label, kind in labels if kind == RefKind.REMOTE)
    head_branch = next(
        (label for label, kind in labels if kind == RefKind.HEAD and label != "HEAD"), None
    )
    is_head = any(kind == RefKind.HEAD for _label, kind in labels)
    return _Refs(tuple(label for label, _kind in labels), local, remote, head_branch, is_head)


def _branch_key(name: str, local_names: set[str]) -> str | None:
    """Identity of a branch: a remote branch is the same line as its local namesake."""
    if name.endswith("/HEAD"):
        return None
    _remote, _slash, short = name.partition("/")
    if short and short in local_names:
        return short
    return name


def _find_lines(refs: Sequence[_Refs]) -> list[_Line]:
    local_names = {name for entry in refs for name in entry.local}
    tips: dict[str, int] = {}
    for index, entry in enumerate(refs):
        for name in (*entry.local, *entry.remote):
            key = _branch_key(name, local_names)
            if key is not None and key not in tips:
                tips[key] = index  # newest first: the first sighting is the newest tip
    current = next((entry.head_branch for entry in refs if entry.head_branch), None)

    def priority(item: tuple[str, int]) -> tuple[int, int]:
        key, tip = item
        if key in TRUNK_NAMES:
            return (0, tip)
        if key == current:
            return (1, tip)
        return (2 if key in local_names else 3, tip)

    ordered = sorted(tips.items(), key=priority)
    return [
        _Line(ident, key, tip, current=key == current) for ident, (key, tip) in enumerate(ordered)
    ]


def build_layout(commits: Sequence[Commit]) -> GraphLayout:
    """Place `commits` (newest first): one lane and one color per branch."""
    count = len(commits)
    position = {commit.full_hash: index for index, commit in enumerate(commits)}
    refs = [_node_refs(commit) for commit in commits]
    lines = _find_lines(refs)
    owner: list[int | None] = [None] * count

    def claim(line: _Line) -> None:
        index: int | None = line.tip
        while index is not None and owner[index] is None:
            owner[index] = line.ident
            line.members.append(index)
            parents = commits[index].parents
            index = position.get(parents[0]) if parents else None

    for line in lines:
        claim(line)
    for index in range(count):  # leftovers: merged branches whose name is gone
        if owner[index] is None:
            line = _Line(len(lines), None, index)
            lines.append(line)
            claim(line)

    named = [line for line in lines if line.name is not None and line.members]
    for number, line in enumerate(named):
        line.color = number
    edges: list[GraphEdge] = []
    reach: dict[int, list[int]] = {}  # ranks touched by each line, edges included
    for child, commit in enumerate(commits):
        for number, parent_hash in enumerate(commit.parents):
            parent = position.get(parent_hash)
            if parent is None:  # older than what was loaded
                continue
            merge = number > 0
            child_line, parent_line = lines[owner[child] or 0], lines[owner[parent] or 0]
            color = parent_line.color if merge else child_line.color
            edges.append(GraphEdge(parent, child, color, merge))
            for line, other in ((child_line, parent), (parent_line, child)):
                reach.setdefault(line.ident, []).append(count - 1 - other)
    spans = _pack_lanes(lines, reach, count)

    nodes = tuple(
        GraphNode(
            commit,
            rank=count - 1 - index,
            lane=lines[owner[index] or 0].lane,
            color=lines[owner[index] or 0].color,
            branch=owner[index] or 0,
            refs=refs[index].labels,
            local_branches=refs[index].local,
            remote_branches=refs[index].remote,
            is_head=refs[index].is_head,
        )
        for index, commit in enumerate(commits)
    )
    lane_labels = tuple(
        LaneLabel(line.lane, line.name or "", line.color, *spans[line.ident]) for line in named
    )
    lanes = max((node.lane for node in nodes), default=-1) + 1
    return GraphLayout(nodes, tuple(edges), lanes, lane_labels)


def _pack_lanes(
    lines: list[_Line], reach: dict[int, list[int]], count: int
) -> dict[int, tuple[int, int]]:
    """Give each line the topmost lane that is free over its whole x span.

    Named branches go first (trunk, current branch, then the others), so the
    trunk stays on top; lines that never overlap in time share a lane, which keeps
    the graph short and the curves between lanes small.
    """
    spans: dict[int, tuple[int, int]] = {}
    for line in lines:
        if not line.members:
            continue
        ranks = [count - 1 - m for m in line.members] + reach.get(line.ident, [])
        spans[line.ident] = (min(ranks), max(ranks))
    used: list[list[tuple[int, int]]] = []  # occupied spans of each lane
    ordered = [line for line in lines if line.members and line.name is not None]
    ordered += [line for line in lines if line.members and line.name is None]
    for line in ordered:
        start, end = spans[line.ident]
        for lane, taken in enumerate(used):
            if all(end < s or start > e for s, e in taken):
                taken.append((start, end))
                line.lane = lane
                break
        else:
            used.append([(start, end)])
            line.lane = len(used) - 1
    return spans


@dataclass(frozen=True)
class LegendEntry:
    """A branch line of the graph: its name and the line ids that draw it."""

    name: str
    ids: frozenset[int]
    color: int
    commits: int
    named: bool  # False for lines whose branch no longer exists (merged and deleted)


def build_legend(layout: GraphLayout) -> list[LegendEntry]:
    """One entry per named branch (top lane first), then one for the leftover lines."""
    by_color = {label.color: label for label in layout.labels}
    counts: dict[int, int] = {}
    ids: dict[int, set[int]] = {}
    for node in layout.nodes:
        counts[node.color] = counts.get(node.color, 0) + 1
        ids.setdefault(node.color, set()).add(node.branch)
    labels = sorted(layout.labels, key=lambda label: (label.lane, label.start))
    entries = [
        LegendEntry(label.name, frozenset(ids[label.color]), label.color, counts[label.color], True)
        for label in labels
        if label.color in counts
    ]
    other = [node for node in layout.nodes if node.color not in by_color]
    if other:
        entries.append(
            LegendEntry(UNNAMED, frozenset(n.branch for n in other), NEUTRAL, len(other), False)
        )
    return entries


def node_matches(node: GraphNode, query: str) -> bool:
    """Case-insensitive match on subject, author, e-mail, hash and branch/tag names."""
    needle = query.strip().casefold()
    if not needle:
        return True
    commit = node.commit
    haystacks = (commit.subject, commit.author, commit.author_email, *node.refs)
    if any(needle in text.casefold() for text in haystacks):
        return True
    return commit.full_hash.startswith(needle)
