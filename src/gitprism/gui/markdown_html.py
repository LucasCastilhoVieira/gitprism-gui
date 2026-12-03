"""Small GitHub/GitLab-flavoured Markdown to HTML converter for Qt rich text (no Qt here).

Everything coming from the issue is HTML-escaped. Raw HTML in the source is
reduced to text (`<details>`, `<br>`, `<img>` get a sensible equivalent), links
are kept only for http(s)/mailto, and images become links (nothing is fetched).
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from urllib.parse import urlsplit

_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})\s*([\w+#.-]*)")
_HEADING = re.compile(r"^ {0,3}(#{1,6})\s+(.*?)\s*#*\s*$")
_HR = re.compile(r"^ {0,3}([-*_])(\s*\1){2,}\s*$")
_QUOTE = re.compile(r"^ {0,3}> ?(.*)$")
_ITEM = re.compile(r"^(\s*)([-*+]|\d{1,9}[.)])\s+(.*)$")
_TASK = re.compile(r"^\[([ xX])\]\s+(.*)$")
_TABLE_SEP = re.compile(r"^\s*\|?\s*:?-{1,}:?\s*(\|\s*:?-{1,}:?\s*)*\|?\s*$")
_COMMENT = re.compile(r"<!--.*?(-->|\Z)", re.S)
_IMG_TAG = re.compile(r"<img\b[^>]*>", re.I)
_ATTR = re.compile(r"""(\w+)\s*=\s*("[^"]*"|'[^']*'|[^\s>]+)""")
_BR = re.compile(r"<br\s*/?>", re.I)
_SUMMARY = re.compile(r"<summary\b[^>]*>(.*?)</summary>", re.I | re.S)
_ANCHOR = re.compile(r"<a\b([^>]*)>(.*?)</a>", re.I | re.S)
_TAG = re.compile(r"</?[A-Za-z][\w-]*(\s[^<>]*)?/?>")
_CODE_SPAN = re.compile(r"(`+)(.+?)\1", re.S)
_IMAGE = re.compile(r"!\[([^\]]*)\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)")
_LINK = re.compile(r"\[([^\]]+)\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)")
_AUTOLINK = re.compile(r"&lt;((?:https?://|mailto:)[^\s&]+)&gt;")
_BARE_URL = re.compile(r"(?<![\w/\"'=])(https?://[^\s<>\"']+[^\s<>\"'.,;:!?)\]])")
_BOLD = re.compile(r"(\*\*|__)(?=\S)(.+?)(?<=\S)\1")
_ITALIC = re.compile(
    r"(?<![\w*])\*(?=\S)(.+?)(?<=\S)\*(?!\*)|(?<![\w_])_(?=\S)(.+?)(?<=\S)_(?![\w_])"
)
_STRIKE = re.compile(r"~~(?=\S)(.+?)(?<=\S)~~")
_MENTION = re.compile(r"(?<![\w@./])@([A-Za-z0-9][\w.-]*)")
_TOKEN = re.compile(r"\x00(\d+)\x00")
SAFE_SCHEMES = ("http", "https", "mailto")


@dataclass(frozen=True)
class Style:
    """Colors used inside the generated HTML (taken from the current theme)."""

    link: str = "#1f75cb"
    code_bg: str = "#f0f0f0"
    border: str = "#dcdcde"
    muted: str = "#737278"
    mention: str = "#1f75cb"
    quote_bar: str = "#dcdcde"


def resolve_url(url: str, base: str) -> str | None:
    """Absolute, safe URL (http/https/mailto) or None. `base` is the repository web URL."""
    text = html.unescape(url.strip())
    if not text or any(ch.isspace() for ch in text):
        return None
    parts = urlsplit(text)
    if parts.scheme:
        return text if parts.scheme.lower() in SAFE_SCHEMES else None
    if text.startswith("//") or not base:
        return None
    root = urlsplit(base)
    if text.startswith("/uploads/"):
        return base.rstrip("/") + text
    if text.startswith("/"):
        return f"{root.scheme}://{root.netloc}{text}"
    if text.startswith("#"):
        return None
    return base.rstrip("/") + "/" + text


def _attrs(tag: str) -> dict[str, str]:
    return {k.lower(): v.strip("\"'") for k, v in _ATTR.findall(tag)}


def strip_html(text: str) -> str:
    """Reduce raw HTML outside code (including `inline code`) to Markdown/text equivalents."""
    out: list[str] = []
    position = 0
    for match in _CODE_SPAN.finditer(text):
        out.append(_strip_html_plain(text[position : match.start()]))
        out.append(match.group(0))
        position = match.end()
    out.append(_strip_html_plain(text[position:]))
    return "".join(out)


def _strip_html_plain(text: str) -> str:
    text = _COMMENT.sub("", text)
    text = _BR.sub("\n", text)

    def image(match: re.Match[str]) -> str:
        attrs = _attrs(match.group(0))
        src = attrs.get("src", "")
        alt = attrs.get("alt") or "imagem"
        return f"![{alt}]({src})" if src else ""

    def anchor(match: re.Match[str]) -> str:
        href = _attrs(match.group(1)).get("href", "")
        label = _TAG.sub("", match.group(2)).strip() or href
        return f"[{label}]({href})" if href else label

    text = _IMG_TAG.sub(image, text)
    text = _ANCHOR.sub(anchor, text)
    text = _SUMMARY.sub(lambda m: f"\n**▸ {_TAG.sub('', m.group(1)).strip()}**\n", text)
    return _TAG.sub("", text)


class _Inline:
    def __init__(self, base: str, style: Style) -> None:
        self._base = base
        self._style = style
        self._tokens: list[str] = []

    def _keep(self, markup: str) -> str:
        self._tokens.append(markup)
        return f"\x00{len(self._tokens) - 1}\x00"

    def _link(self, label: str, url: str, *, image: bool = False) -> str:
        target = resolve_url(url, self._base)
        shown = ("🖼 " + (label or "imagem")) if image else label
        if target is None:
            return shown
        # One token for the whole anchor: nothing inside it is processed again.
        return self._keep(
            f'<a href="{html.escape(target, quote=True)}" '
            f'style="color:{self._style.link}; text-decoration:none;">{shown}</a>'
        )

    def render(self, text: str) -> str:
        self._tokens = []
        out: list[str] = []
        position = 0
        for match in _CODE_SPAN.finditer(text):
            out.append(self._plain(text[position : match.start()]))
            code = html.escape(match.group(2).strip("\n"))
            out.append(
                self._keep(
                    f'<code style="font-family:monospace; background-color:{self._style.code_bg};">'
                    f"&nbsp;{code}&nbsp;</code>"
                )
            )
            position = match.end()
        out.append(self._plain(text[position:]))
        rendered = "".join(out)
        while _TOKEN.search(rendered):
            rendered = _TOKEN.sub(lambda m: self._tokens[int(m.group(1))], rendered)
        return rendered

    def _plain(self, raw: str) -> str:
        text = html.escape(raw, quote=False)
        text = _IMAGE.sub(lambda m: self._link(m.group(1), m.group(2), image=True), text)
        text = _LINK.sub(lambda m: self._link(m.group(1), m.group(2)), text)
        text = _AUTOLINK.sub(lambda m: self._link(m.group(1), m.group(1)), text)
        text = _BARE_URL.sub(lambda m: self._link(m.group(1), m.group(1)), text)
        text = _BOLD.sub(r"<b>\2</b>", text)
        text = _ITALIC.sub(lambda m: f"<i>{m.group(1) or m.group(2)}</i>", text)
        text = _STRIKE.sub(r"<s>\1</s>", text)
        return _MENTION.sub(
            lambda m: self._keep(f'<b style="color:{self._style.mention};">@{m.group(1)}</b>'),
            text,
        )


def _split_row(line: str) -> list[str]:
    row = line.strip()
    row = row.removeprefix("|").removesuffix("|")
    cells: list[str] = []
    current = ""
    escaped = False
    for ch in row:
        if ch == "|" and not escaped:
            cells.append(current.strip())
            current = ""
            continue
        if ch == "|" and escaped:
            current = current[:-1]
        escaped = ch == "\\" and not escaped
        current += ch
    cells.append(current.strip())
    return cells


class MarkdownRenderer:
    def __init__(self, base: str = "", style: Style | None = None) -> None:
        self._base = base
        self._style = style or Style()
        self._inline = _Inline(base, self._style)

    def render(self, text: str) -> str:
        lines = self._prepare(text.replace("\r\n", "\n").replace("\r", "\n"))
        return self._blocks(lines)

    @staticmethod
    def _prepare(text: str) -> list[str]:
        """Strip raw HTML outside fenced code blocks."""
        out: list[str] = []
        chunk: list[str] = []
        fence: str | None = None
        for line in text.split("\n"):
            match = _FENCE.match(line)
            if fence is None and match is not None:
                out.extend(strip_html("\n".join(chunk)).split("\n") if chunk else [])
                chunk = []
                fence = match.group(1)[0] * 3
                out.append(line)
            elif fence is not None:
                out.append(line)
                if line.strip().startswith(fence):
                    fence = None
            else:
                chunk.append(line)
        if chunk:
            out.extend(strip_html("\n".join(chunk)).split("\n"))
        return out

    def _blocks(self, lines: list[str]) -> str:
        out: list[str] = []
        paragraph: list[str] = []
        index = 0

        def flush() -> None:
            if paragraph:
                body = "<br>".join(self._inline.render(p.strip()) for p in paragraph)
                out.append(f'<p style="margin-top:4px; margin-bottom:8px;">{body}</p>')
                paragraph.clear()

        while index < len(lines):
            line = lines[index]
            fence = _FENCE.match(line)
            if fence is not None:
                flush()
                marker = fence.group(1)
                code: list[str] = []
                index += 1
                while index < len(lines) and not lines[index].strip().startswith(marker[:3]):
                    code.append(lines[index])
                    index += 1
                index += 1
                out.append(self._code_block("\n".join(code)))
                continue
            if not line.strip():
                flush()
                index += 1
                continue
            heading = _HEADING.match(line)
            if heading is not None:
                flush()
                level = len(heading.group(1))
                size = {1: "15pt", 2: "13pt", 3: "11.5pt"}.get(level, "10.5pt")
                out.append(
                    f'<p style="margin-top:12px; margin-bottom:6px; font-size:{size}; '
                    f'font-weight:700;">{self._inline.render(heading.group(2))}</p>'
                )
                index += 1
                continue
            if _HR.match(line):
                flush()
                out.append(f'<hr style="color:{self._style.border};">')
                index += 1
                continue
            if _QUOTE.match(line):
                flush()
                quoted: list[str] = []
                while index < len(lines) and (match := _QUOTE.match(lines[index])):
                    quoted.append(match.group(1))
                    index += 1
                out.append(self._quote(self._blocks(quoted)))
                continue
            if (
                "|" in line
                and index + 1 < len(lines)
                and _TABLE_SEP.match(lines[index + 1])
                and "-" in lines[index + 1]
            ):
                flush()
                rows = [line]
                index += 2
                while index < len(lines) and "|" in lines[index] and lines[index].strip():
                    rows.append(lines[index])
                    index += 1
                out.append(self._table(rows))
                continue
            if (opening := _ITEM.match(line)) is not None:
                flush()
                first_kind = opening.group(2)[0]
                block: list[str] = []
                while index < len(lines):
                    current = lines[index]
                    if not current.strip():
                        following = lines[index + 1] if index + 1 < len(lines) else ""
                        nxt = _ITEM.match(following)
                        same_kind = (
                            nxt is not None
                            and not nxt.group(1)
                            and nxt.group(2)[0].isdigit() == first_kind.isdigit()
                        )
                        if following.startswith((" ", "\t")) or same_kind:
                            block.append(current)
                            index += 1
                            continue
                        break
                    if block and not _ITEM.match(current) and not current.startswith((" ", "\t")):
                        if not block[-1].strip():
                            break
                        block[-1] = block[-1] + "\n" + current
                        index += 1
                        continue
                    block.append(current)
                    index += 1
                out.append(self._list(block))
                continue
            paragraph.append(line)
            index += 1
        flush()
        return "".join(out)

    def _code_block(self, code: str) -> str:
        style = self._style
        return (
            f'<table width="100%" cellspacing="0" cellpadding="8" '
            f'style="background-color:{style.code_bg}; margin-top:4px; margin-bottom:8px;">'
            f'<tr><td><pre style="font-family:monospace; margin:0px;">{html.escape(code)}</pre>'
            "</td></tr></table>"
        )

    def _quote(self, inner: str) -> str:
        return (
            '<table width="100%" cellspacing="0" cellpadding="0" '
            'style="margin-top:4px; margin-bottom:8px;"><tr>'
            f'<td width="4" style="background-color:{self._style.quote_bar};"></td>'
            f'<td style="padding-left:10px; color:{self._style.muted};">{inner}</td>'
            "</tr></table>"
        )

    def _table(self, rows: list[str]) -> str:
        border = self._style.border
        parts = [
            f'<table cellspacing="0" cellpadding="6" border="1" '
            f'style="border-collapse:collapse; border-color:{border}; margin-bottom:8px;">'
        ]
        for number, row in enumerate(rows):
            tag = "th" if number == 0 else "td"
            cells = "".join(
                f'<{tag} style="border-color:{border};">{self._inline.render(cell)}</{tag}>'
                for cell in _split_row(row)
            )
            parts.append(f"<tr>{cells}</tr>")
        parts.append("</table>")
        return "".join(parts)

    def _list(self, block: list[str]) -> str:
        first = _ITEM.match(block[0])
        if first is None:
            return self._blocks(block)
        indent = len(first.group(1).expandtabs(4))
        ordered = first.group(2)[0].isdigit()
        items: list[list[str]] = []
        for line in block:
            match = _ITEM.match(line)
            if match is not None and len(match.group(1).expandtabs(4)) <= indent:
                items.append([match.group(3)])
            elif items:
                items[-1].append(line[indent + 2 :] if line.startswith(" ") else line)
        tag = "ol" if ordered else "ul"
        tasks = all(_TASK.match(item[0]) for item in items)
        bullet = " list-style-type:none;" if tasks and not ordered else ""
        parts = [f'<{tag} style="margin-top:2px; margin-bottom:8px;{bullet}">']
        for item in items:
            head, *rest = item
            task = _TASK.match(head)
            if task is not None:
                box = "☑" if task.group(1).lower() == "x" else "☐"
                head = f"{box} {task.group(2)}"
            body = self._inline.render(head.replace("\n", " "))
            nested = (
                self._blocks([r[2:] if r.startswith("  ") else r for r in rest]) if rest else ""
            )
            parts.append(f'<li style="margin-bottom:3px;">{body}{nested}</li>')
        parts.append(f"</{tag}>")
        return "".join(parts)


def render_markdown(text: str, base: str = "", style: Style | None = None) -> str:
    return MarkdownRenderer(base, style).render(text)
