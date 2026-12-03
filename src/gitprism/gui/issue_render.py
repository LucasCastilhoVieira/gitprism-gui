"""HTML of an issue and its comments, laid out like the GitHub/GitLab issue page."""

from __future__ import annotations

import hashlib
import html
from dataclasses import dataclass

from gitprism.gui.markdown_html import Style, render_markdown
from gitprism.hosting.client import Comment, Issue

MSG_NO_BODY = "Sem descrição."
MSG_LOADING_COMMENTS = "Carregando comentários…"
STATE_TEXT = {"open": "Aberta", "closed": "Fechada"}
AVATAR_COLORS = ("#6e49cb", "#1f75cb", "#108548", "#c17d10", "#dd2b0e", "#0b7a8a", "#a63d8b")


@dataclass(frozen=True)
class Palette:
    text: str = "#1f1e24"
    muted: str = "#737278"
    border: str = "#dcdcde"
    card_header: str = "#f6f6f8"
    card: str = "#ffffff"
    code_bg: str = "#ececef"
    link: str = "#1f75cb"
    open_bg: str = "#108548"
    closed_bg: str = "#1f75cb"
    badge_fg: str = "#ffffff"

    def markdown_style(self) -> Style:
        return Style(
            link=self.link,
            code_bg=self.code_bg,
            border=self.border,
            muted=self.muted,
            mention=self.link,
            quote_bar=self.border,
        )


def _esc(text: str) -> str:
    return html.escape(text, quote=True)


def text_on(color: str) -> str:
    """Black or white text, whichever reads better on `color` (#rrggbb)."""
    try:
        r, g, b = (int(color[i : i + 2], 16) for i in (1, 3, 5))
    except (ValueError, IndexError):
        return "#ffffff"
    return "#1f1e24" if (0.299 * r + 0.587 * g + 0.114 * b) > 160 else "#ffffff"


def avatar_color(name: str) -> str:
    digest = hashlib.sha1(name.encode("utf-8"), usedforsecurity=False).digest()
    return AVATAR_COLORS[digest[0] % len(AVATAR_COLORS)]


def _pill(text: str, bg: str, fg: str) -> str:
    return (
        f'<span style="background-color:{bg}; color:{fg}; font-weight:600;">'
        f"&nbsp;&nbsp;{_esc(text)}&nbsp;&nbsp;</span>"
    )


def _avatar(name: str) -> str:
    initial = (name.strip()[:1] or "?").upper()
    color = avatar_color(name)
    return _pill(initial, color, "#ffffff")


def _card(author: str, date: str, verb: str, body_html: str, p: Palette) -> str:
    who = _esc(author) or "alguém"
    return (
        f'<table width="100%" cellspacing="0" cellpadding="0" border="1" '
        f'style="border-collapse:collapse; border-color:{p.border}; margin-top:10px;">'
        f'<tr><td style="background-color:{p.card_header}; padding:7px 10px; '
        f'border-color:{p.border};">'
        f'{_avatar(author)}&nbsp; <b>{who}</b> <span style="color:{p.muted};">{verb} · '
        f"{_esc(date)}</span></td></tr>"
        f'<tr><td style="background-color:{p.card}; padding:6px 12px 6px 12px; '
        f'border-color:{p.border};">{body_html}</td></tr></table>'
    )


def _muted_line(text: str, p: Palette) -> str:
    return f'<p style="color:{p.muted}; margin-top:10px;"><i>{_esc(text)}</i></p>'


def issue_html(
    issue: Issue,
    comments: list[Comment] | None,
    *,
    base_url: str = "",
    palette: Palette | None = None,
    comments_note: str = "",
) -> str:
    """Whole issue page. `comments` None = still loading; `comments_note` replaces them."""
    p = palette or Palette()
    style = p.markdown_style()

    def md(text: str) -> str:
        rendered = render_markdown(text, base_url, style) if text.strip() else ""
        return rendered or f'<p style="color:{p.muted};"><i>{MSG_NO_BODY}</i></p>'

    state_bg = p.open_bg if issue.state == "open" else p.closed_bg
    state_icon = "●" if issue.state == "open" else "✔"
    parts = [
        f'<div style="color:{p.text};">',
        f'<p style="margin-top:2px; margin-bottom:6px; font-size:16pt; font-weight:700;">'
        f'{_esc(issue.title)} <span style="color:{p.muted}; font-weight:400;">'
        f"#{issue.number}</span></p>",
        f'<p style="margin-bottom:8px;">'
        f"{_pill(f'{state_icon} {STATE_TEXT.get(issue.state, issue.state)}', state_bg, p.badge_fg)}"
        f'&nbsp; <span style="color:{p.muted};">Aberta por</span> <b>{_esc(issue.author)}</b>'
        f' <span style="color:{p.muted};">em {_esc(issue.created)} · atualizada em '
        f"{_esc(issue.updated)}</span></p>",
    ]
    meta: list[str] = []
    if issue.labels:
        colors = issue.label_colors or ("",) * len(issue.labels)
        pills = []
        for name, color in zip(issue.labels, colors, strict=False):
            bg = color or p.code_bg
            pills.append(_pill(name, bg, text_on(bg) if color else p.text))
        meta.append(f'<span style="color:{p.muted};">Labels</span>&nbsp; ' + "&nbsp; ".join(pills))
    if issue.assignees:
        names = ", ".join(f"<b>{_esc(a)}</b>" for a in issue.assignees)
        meta.append(f'<span style="color:{p.muted};">Responsáveis</span>&nbsp; {names}')
    if issue.milestone:
        meta.append(
            f'<span style="color:{p.muted};">Milestone</span>&nbsp; <b>{_esc(issue.milestone)}</b>'
        )
    if meta:
        parts.append('<p style="margin-bottom:4px;">' + "<br>".join(meta) + "</p>")
    parts.append(_card(issue.author, issue.created, "escreveu", md(issue.body), p))

    total = issue.comments
    if total or comments:
        count = len(comments) if comments else total
        label = "1 comentário" if count == 1 else f"{count} comentários"
        parts.append(f'<p style="margin-top:16px; margin-bottom:0px; font-weight:700;">{label}</p>')
    if comments_note:
        parts.append(_muted_line(comments_note, p))
    elif comments is None:
        if total:
            parts.append(_muted_line(MSG_LOADING_COMMENTS, p))
    else:
        for comment in comments:
            parts.append(_card(comment.author, comment.created, "comentou", md(comment.body), p))
    parts.append("</div>")
    return "".join(parts)
