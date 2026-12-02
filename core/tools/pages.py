"""Чтение HTML-страниц для инструмента browser: текст без скриптов, меню и подвалов.

Осталось после удаления веб-поиска: поиск теперь только через Алису (`alice ask`),
а здесь — минимальная «читалка», на которую опирается browser.py (snapshot/read).
"""
from __future__ import annotations

import re
from html.parser import HTMLParser
from typing import Any

from ..util import clip


def first_line(exc: BaseException) -> str:
    text = re.sub(r"\s+", " ", str(exc).strip().split("\n")[0])
    return clip(text, 300) or type(exc).__name__


class Extractor(HTMLParser):
    """Readability-lite: visible text with headings and lists, preferring <article>/<main>."""

    SKIP = {"script", "style", "noscript", "svg", "template", "iframe", "canvas", "button", "select",
            "nav", "footer", "aside", "object"}
    BLOCK = {"p", "div", "section", "article", "main", "li", "tr", "br", "hr", "pre", "blockquote", "table",
             "ul", "ol", "dd", "dt", "figcaption", "header", "h1", "h2", "h3", "h4", "h5", "h6"}
    HEAD = {"h1": "# ", "h2": "## ", "h3": "### ", "h4": "#### "}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.skip = 0
        self.title = ""
        self.description = ""
        self.parts: list[str] = []
        self.main: list[str] = []
        self._in_title = False
        self._main_depth = 0

    def _emit(self, text: str) -> None:
        self.parts.append(text)
        if self._main_depth:
            self.main.append(text)

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag == "meta":
            meta = {k: v or "" for k, v in attrs}
            if (meta.get("name") or meta.get("property") or "").lower() in ("description", "og:description"):
                self.description = self.description or meta.get("content", "")
            return
        if tag in self.SKIP:
            self.skip += 1
            return
        if self.skip:
            return
        if tag == "title":
            self._in_title = True
        elif tag in ("article", "main"):
            self._main_depth += 1
        if tag in self.BLOCK:
            self._emit("\n")
        if tag in self.HEAD:
            self._emit(self.HEAD[tag])
        elif tag == "li":
            self._emit("• ")
        elif tag in ("td", "th"):
            self._emit(" | ")

    def handle_endtag(self, tag: str) -> None:
        if tag in self.SKIP:
            self.skip = max(0, self.skip - 1)
            return
        if self.skip:
            return
        if tag == "title":
            self._in_title = False
        elif tag in ("article", "main"):
            self._main_depth = max(0, self._main_depth - 1)
        if tag in self.BLOCK:
            self._emit("\n")

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data
        elif not self.skip:
            self._emit(data)


def clean(text: str) -> str:
    lines = []
    for raw in text.split("\n"):
        line = re.sub(r"[ \t\r\f\v\u00a0\u200b]+", " ", raw).strip()
        line = re.sub(r"^(\|\s*)+", "", line)
        if line in ("•", "#", "##", "###", "####"):
            continue
        lines.append(line)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def extract(markup: str) -> tuple[str, str]:
    parser = Extractor()
    try:
        parser.feed(markup)
        parser.close()
    except Exception:  # noqa: BLE001 - html.parser is lenient; a broken tail must not fail the read
        pass
    main = clean("".join(parser.main))
    body = main if len(main) >= 400 else clean("".join(parser.parts))
    description = " ".join(parser.description.split())
    if description and description[:60] not in body:
        body = f"{description}\n\n{body}".strip()
    return " ".join(parser.title.split()), body
