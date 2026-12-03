"""Commit graph lanes for the history list, gitk style (no Qt dependency).

Commits arrive in topological order, page by page; `GraphBuilder` keeps the
lane state between pages. Each `GraphRow` says where the node is and which
line segments to draw in the upper and lower half of the row.
"""

from __future__ import annotations

from dataclasses import dataclass

Edge = tuple[int, int, int]  # (column at the start, column at the end, color index)


@dataclass(frozen=True)
class GraphRow:
    column: int
    color: int
    top: tuple[Edge, ...]  # from the top border to the middle of the row
    bottom: tuple[Edge, ...]  # from the middle to the bottom border
    width: int  # number of columns used by this row

    @property
    def is_merge(self) -> bool:
        return len({end for start, end, _c in self.bottom if start == self.column}) > 1


class GraphBuilder:
    def __init__(self) -> None:
        self._lanes: list[str | None] = []
        self._colors: list[int] = []
        self._next_color = 0

    def reset(self) -> None:
        self._lanes = []
        self._colors = []
        self._next_color = 0

    def _new_color(self) -> int:
        color = self._next_color
        self._next_color += 1
        return color

    def _free_slot(self, avoid: int = -1) -> int:
        for index, value in enumerate(self._lanes):
            if value is None and index != avoid:
                return index
        self._lanes.append(None)
        self._colors.append(0)
        return len(self._lanes) - 1

    def add(self, commit: str, parents: tuple[str, ...]) -> GraphRow:
        before = list(self._lanes)
        before_colors = list(self._colors)
        if commit in self._lanes:
            column = self._lanes.index(commit)
        else:
            column = self._free_slot()
            self._lanes[column] = commit
            self._colors[column] = self._new_color()
        color = self._colors[column]

        top: list[Edge] = []
        for index, value in enumerate(before):
            if value is None:
                continue
            target = column if value == commit else index
            top.append((index, target, before_colors[index]))
        # Every other lane waiting for this commit ends here.
        for index, value in enumerate(self._lanes):
            if value == commit and index != column:
                self._lanes[index] = None

        parent_lanes: list[int] = []
        if parents:
            self._lanes[column] = parents[0]
            parent_lanes.append(column)
        else:
            self._lanes[column] = None
        for parent in parents[1:]:
            if parent in self._lanes:
                lane = self._lanes.index(parent)
            else:
                lane = self._free_slot(avoid=column)
                self._lanes[lane] = parent
                self._colors[lane] = self._new_color()
            parent_lanes.append(lane)

        bottom: list[Edge] = []
        for index, value in enumerate(self._lanes):
            passing = index < len(before) and before[index] not in (None, commit)
            if value is not None and passing and index != column:
                bottom.append((index, index, self._colors[index]))
        for lane in dict.fromkeys(parent_lanes):
            bottom.append((column, lane, self._colors[lane]))

        while self._lanes and self._lanes[-1] is None:
            self._lanes.pop()
            self._colors.pop()
        used = [column, *(e[0] for e in top), *(e[1] for e in top)]
        used += [e[1] for e in bottom]
        return GraphRow(column, color, tuple(top), tuple(bottom), max(used) + 1)


class RefKind:
    HEAD = "head"  # branch checked out (or detached HEAD)
    BRANCH = "branch"
    REMOTE = "remote"
    TAG = "tag"


def ref_labels(refs: tuple[str, ...]) -> list[tuple[str, str]]:
    """Short labels and kinds for the full ref names of a commit."""
    labels: list[tuple[str, str]] = []
    head_here = "HEAD" in refs
    head_branch = refs[refs.index("HEAD") + 1] if head_here and refs[-1] != "HEAD" else None
    if head_here and (head_branch is None or not head_branch.startswith("refs/heads/")):
        labels.append(("HEAD", RefKind.HEAD))
        head_branch = None
    for ref in refs:
        if ref == "HEAD":
            continue
        if ref.startswith("refs/heads/"):
            kind = RefKind.HEAD if ref == head_branch else RefKind.BRANCH
            labels.append((ref[len("refs/heads/") :], kind))
        elif ref.startswith("refs/remotes/"):
            labels.append((ref[len("refs/remotes/") :], RefKind.REMOTE))
        elif ref.startswith("refs/tags/"):
            labels.append((ref[len("refs/tags/") :], RefKind.TAG))
    return labels
