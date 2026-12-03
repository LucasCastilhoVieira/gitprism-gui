"""Markdown to HTML used by the Issues tab."""

from __future__ import annotations

import pytest

from gitprism.gui.markdown_html import render_markdown, resolve_url, strip_html

BASE = "https://gitlab.com/grupo/app"


def test_html_comments_and_tags_do_not_leak() -> None:
    out = render_markdown("<!-- modelo\n\nescreva aqui -->\n## Passos\n\nfim <b>x</b>")
    assert "modelo" not in out and "--&gt;" not in out and "-->" not in out
    assert "Passos" in out and "fim x" in out and "<b>x</b>" not in out


def test_details_summary_and_br() -> None:
    out = strip_html("<details><summary>Log</summary>\nlinha<br>outra</details>")
    assert "**▸ Log**" in out and "linha\noutra" in out and "<" not in out


def test_script_and_raw_html_are_escaped_in_code_and_text() -> None:
    out = render_markdown("`<script>`\n\n```\n<script>alert(1)</script>\n```")
    assert "<script>" not in out and out.count("&lt;script&gt;") == 2


def test_inline_formatting() -> None:
    out = render_markdown("**b** *i* ~~s~~ `c` @ana e-mail a@b.com")
    for piece in ("<b>b</b>", "<i>i</i>", "<s>s</s>", "&nbsp;c&nbsp;", "@ana</b>"):
        assert piece in out, piece
    assert "@b.com</b>" not in out


def test_links_images_and_urls() -> None:
    out = render_markdown(
        "[doc](https://x.dev/a) ![tela](/uploads/abc/t.png) https://y.dev/b. "
        "[ruim](javascript:alert(1))",
        BASE,
    )
    assert 'href="https://x.dev/a"' in out and ">doc</a>" in out
    assert 'href="https://gitlab.com/grupo/app/uploads/abc/t.png"' in out and "🖼 tela" in out
    assert 'href="https://y.dev/b"' in out and "javascript" not in out.split("ruim")[0][-60:]
    assert 'href="javascript' not in out


def test_autolink_label_is_not_linked_twice() -> None:
    out = render_markdown("<https://a.dev/x>")
    assert out.count("<a ") == 1


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://a.b/c", "https://a.b/c"),
        ("mailto:x@y.z", "mailto:x@y.z"),
        ("/uploads/1/a.png", BASE + "/uploads/1/a.png"),
        ("/outro/proj", "https://gitlab.com/outro/proj"),
        ("docs/a.md", BASE + "/docs/a.md"),
        ("javascript:alert(1)", None),
        ("file:///etc/passwd", None),
        ("//evil.com/x", None),
        ("#ancora", None),
    ],
)
def test_resolve_url(url: str, expected: str | None) -> None:
    assert resolve_url(url, BASE) == expected


def test_blocks_headings_lists_tasks_quote_table_hr() -> None:
    text = (
        "# Título\n\n"
        "- um\n- [x] feito\n  - filho\n\n"
        "1. primeiro\n2. segundo\n\n"
        "> citado\n\n"
        "| a | b |\n|---|:-:|\n| 1 | 2 \\| 3 |\n\n"
        "---\n\n"
        "linha 1\nlinha 2"
    )
    out = render_markdown(text)
    assert "font-size:15pt" in out and ">Título</p>" in out
    assert out.count("<ul") == 2 and "<ol" in out and "☑ feito" in out and "filho" in out
    assert "citado" in out and "<th" in out and "<td" in out and "2 \\| 3" not in out
    assert "<hr" in out and "linha 1<br>linha 2" in out


def test_task_list_has_no_bullets() -> None:
    assert "list-style-type:none" in render_markdown("- [ ] a\n- [x] b")
    assert "list-style-type:none" not in render_markdown("- a\n- [x] b")


def test_unclosed_fence_and_empty_input() -> None:
    assert "&lt;x&gt;" in render_markdown("```\n<x>")
    assert render_markdown("") == ""
