"""Color tokens of the Light and Dark themes (single source; no Qt dependency).

Inspired by VS Code Light+ / Dark+. Every color used by the UI comes from here.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class SyntaxColors:
    text: str
    keyword: str
    string: str
    comment: str
    number: str
    function: str
    type: str


@dataclass(frozen=True)
class DiffColors:
    context_bg: str
    added_bg: str
    removed_bg: str
    added_word_bg: str
    removed_word_bg: str
    gutter_bg: str
    gutter_fg: str
    gutter_added_bg: str
    gutter_removed_bg: str
    gutter_separator: str
    hunk_bg: str
    hunk_fg: str
    file_bg: str
    file_fg: str
    header_fg: str
    warning_fg: str
    info_fg: str
    search_bg: str
    search_fg: str
    search_current_bg: str
    search_current_fg: str


@dataclass(frozen=True)
class Theme:
    name: str
    dark: bool
    window: str
    panel: str
    panel_alt: str
    border: str
    text: str
    text_secondary: str
    selection_bg: str
    selection_fg: str
    selection_inactive_bg: str
    selection_inactive_fg: str
    focus: str
    primary_bg: str
    primary_hover: str
    primary_fg: str
    primary_disabled_bg: str
    primary_disabled_fg: str
    secondary_bg: str
    secondary_hover: str
    secondary_fg: str
    secondary_border: str
    secondary_disabled_fg: str
    danger_bg: str
    danger_hover: str
    danger_fg: str
    danger_disabled_bg: str
    danger_disabled_fg: str
    error: str
    warning: str
    tooltip_bg: str
    tooltip_fg: str
    status: dict[str, str]
    diff: DiffColors
    syntax: SyntaxColors
    graph: tuple[str, ...]  # lane colors of the history graph

    def lane_color(self, index: int) -> str:
        return self.graph[index % len(self.graph)]

    def branch_color(self, index: int) -> str:
        """Color of a named branch; `index < 0` (no branch) is gray. Skips the palette's gray."""
        if index < 0:
            return self.text_secondary
        return self.graph[index % (len(self.graph) - 1)]

    def status_color(self, status: str) -> str:
        return self.status.get(status, self.text_secondary)


LIGHT = Theme(
    name="light",
    dark=False,
    window="#F3F3F3",
    panel="#FFFFFF",
    panel_alt="#ECECEC",
    border="#C8C8C8",
    text="#1F1F1F",
    text_secondary="#616161",
    selection_bg="#0060C0",
    selection_fg="#FFFFFF",
    selection_inactive_bg="#E4E6F1",
    selection_inactive_fg="#1F1F1F",
    focus="#005FB8",
    primary_bg="#0066B8",
    primary_hover="#005A9E",
    primary_fg="#FFFFFF",
    primary_disabled_bg="#CFE0F0",
    primary_disabled_fg="#7A8794",
    secondary_bg="#F8F8F8",
    secondary_hover="#E5E5E5",
    secondary_fg="#1F1F1F",
    secondary_border="#C8C8C8",
    secondary_disabled_fg="#A0A0A0",
    danger_bg="#C62828",
    danger_hover="#A81F1F",
    danger_fg="#FFFFFF",
    danger_disabled_bg="#F0D4D4",
    danger_disabled_fg="#A98A8A",
    error="#C62828",
    warning="#9A6700",
    tooltip_bg="#F8F8F8",
    tooltip_fg="#1F1F1F",
    status={"A": "#1A7F37", "M": "#9A6700", "D": "#CF222E", "R": "#8250DF", "T": "#0A7E8C"},
    diff=DiffColors(
        context_bg="#FFFFFF",
        added_bg="#E6FFEC",
        removed_bg="#FFEBE9",
        added_word_bg="#ABF2BC",
        removed_word_bg="#FFC1BD",
        gutter_bg="#F6F8FA",
        gutter_fg="#57606A",
        gutter_added_bg="#CCFFD8",
        gutter_removed_bg="#FFCECB",
        gutter_separator="#D0D7DE",
        hunk_bg="#DDF4FF",
        hunk_fg="#0550AE",
        file_bg="#DCE6F2",
        file_fg="#0B2540",
        header_fg="#57606A",
        warning_fg="#9A6700",
        info_fg="#616161",
        search_bg="#FFF2A8",
        search_fg="#1F1F1F",
        search_current_bg="#FFB74D",
        search_current_fg="#1F1F1F",
    ),
    syntax=SyntaxColors(
        text="#1F1F1F",
        keyword="#0000FF",
        string="#A31515",
        comment="#1E6B28",
        number="#0B6B4A",
        function="#795E26",
        type="#1B6580",
    ),
    graph=(
        "#0066B8",
        "#1A7F37",
        "#CF222E",
        "#8250DF",
        "#9A6700",
        "#0A7E8C",
        "#BF3989",
        "#57606A",
    ),  # fmt: skip
)

DARK = Theme(
    name="dark",
    dark=True,
    window="#252526",
    panel="#1E1E1E",
    panel_alt="#2D2D30",
    border="#3C3C3C",
    text="#D4D4D4",
    text_secondary="#9D9D9D",
    selection_bg="#094771",
    selection_fg="#FFFFFF",
    selection_inactive_bg="#37373D",
    selection_inactive_fg="#D4D4D4",
    focus="#3794FF",
    primary_bg="#0E639C",
    primary_hover="#1177BB",
    primary_fg="#FFFFFF",
    primary_disabled_bg="#2B3F4F",
    primary_disabled_fg="#7F8C99",
    secondary_bg="#3A3D41",
    secondary_hover="#45494E",
    secondary_fg="#E0E0E0",
    secondary_border="#4B4F55",
    secondary_disabled_fg="#6E6E6E",
    danger_bg="#B52A2A",
    danger_hover="#CF3636",
    danger_fg="#FFFFFF",
    danger_disabled_bg="#4A2A2A",
    danger_disabled_fg="#8A6A6A",
    error="#FF7B72",
    warning="#D29922",
    tooltip_bg="#3C3C3C",
    tooltip_fg="#D4D4D4",
    status={"A": "#3FB950", "M": "#D29922", "D": "#FF7B72", "R": "#BC8CFF", "T": "#56D4DD"},
    diff=DiffColors(
        context_bg="#1E1E1E",
        added_bg="#17331F",
        removed_bg="#3D1A1D",
        added_word_bg="#1F5C33",
        removed_word_bg="#7A2A30",
        gutter_bg="#252526",
        gutter_fg="#A8A8A8",
        gutter_added_bg="#1B3D26",
        gutter_removed_bg="#4A2024",
        gutter_separator="#3C3C3C",
        hunk_bg="#1F3A52",
        hunk_fg="#9CDCFE",
        file_bg="#24456B",
        file_fg="#E6F1FF",
        header_fg="#9D9D9D",
        warning_fg="#D29922",
        info_fg="#9D9D9D",
        search_bg="#5A4B00",
        search_fg="#FFFFFF",
        search_current_bg="#A15C00",
        search_current_fg="#FFFFFF",
    ),
    syntax=SyntaxColors(
        text="#D4D4D4",
        keyword="#569CD6",
        string="#CE9178",
        comment="#7DB36A",
        number="#B5CEA8",
        function="#DCDCAA",
        type="#4EC9B0",
    ),
    graph=(
        "#3794FF",
        "#3FB950",
        "#FF7B72",
        "#BC8CFF",
        "#D29922",
        "#56D4DD",
        "#F778BA",
        "#A8A8A8",
    ),  # fmt: skip
)

THEMES = {LIGHT.name: LIGHT, DARK.name: DARK}


def _channel(value: int) -> float:
    c = value / 255
    return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4


def luminance(color: str) -> float:
    """WCAG relative luminance of `#RRGGBB`."""
    value = color.lstrip("#")
    r, g, b = (int(value[i : i + 2], 16) for i in (0, 2, 4))
    return 0.2126 * _channel(r) + 0.7152 * _channel(g) + 0.0722 * _channel(b)


def contrast(foreground: str, background: str) -> float:
    """WCAG contrast ratio between two colors (1 to 21)."""
    a, b = luminance(foreground), luminance(background)
    light, dark = max(a, b), min(a, b)
    return (light + 0.05) / (dark + 0.05)
