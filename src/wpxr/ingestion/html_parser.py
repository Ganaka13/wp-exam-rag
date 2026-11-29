"""Generic HTML/XHTML extraction (EUR-Lex CELLAR documents, WPK pages, ...)."""

from __future__ import annotations

from dataclasses import dataclass, field

from bs4 import BeautifulSoup

from ..util import normalize_space, truncate

DROP_TAGS = [
    "script",
    "style",
    "noscript",
    "nav",
    "footer",
    "header",
    "form",
    "svg",
    "button",
    "aside",
]
HEADING_TAGS = {"h1": 1, "h2": 2, "h3": 3, "h4": 4, "h5": 5, "h6": 6}


@dataclass
class Block:
    kind: str  # heading | paragraph | table
    text: str
    level: int = 0


@dataclass
class ParsedHtml:
    title: str
    blocks: list[Block] = field(default_factory=list)
    language: str | None = None

    @property
    def text(self) -> str:
        return "\n\n".join(block.text for block in self.blocks if block.text)


def _clean(node_text: str) -> str:
    return normalize_space(node_text.replace("\u00ad", ""))


def parse_html(html: bytes | str, max_block_chars: int = 4000) -> ParsedHtml:
    soup = BeautifulSoup(html, "html.parser")
    for tag in DROP_TAGS:
        for node in soup.find_all(tag):
            node.decompose()

    title = ""
    if soup.title and soup.title.string:
        title = _clean(soup.title.string)
    if not title:
        h1 = soup.find("h1")
        if h1:
            title = _clean(h1.get_text(" ", strip=True))

    root = soup.find("main") or soup.find("article") or soup.body or soup
    blocks: list[Block] = []
    seen: set[str] = set()

    for node in root.find_all(list(HEADING_TAGS) + ["p", "li", "table"]):
        name = node.name.lower()
        if name in HEADING_TAGS:
            text = _clean(node.get_text(" ", strip=True))
            if text and len(text) < 500:
                blocks.append(Block("heading", text, HEADING_TAGS[name]))
            continue
        if name == "table":
            rows = []
            for tr in node.find_all("tr"):
                cells = [_clean(c.get_text(" ", strip=True)) for c in tr.find_all(["td", "th"])]
                if any(cells):
                    rows.append(" | ".join(cells))
            text = "\n".join(rows)
            kind = "table"
        elif name == "li":
            text = _clean(node.get_text(" ", strip=True))
            text = f"- {text}" if text else ""
            kind = "paragraph"
        else:
            text = _clean(node.get_text(" ", strip=True))
            kind = "paragraph"
        if not text or len(text) < 2:
            continue
        key = text[:160]
        if key in seen:
            continue
        seen.add(key)
        for piece in _split_long(text, max_block_chars):
            blocks.append(Block(kind, piece))

    lang = None
    html_node = soup.find("html")
    if html_node and html_node.get("lang"):
        lang = str(html_node["lang"])[:2].lower()
    return ParsedHtml(title=title, blocks=blocks, language=lang)


def _split_long(text: str, max_chars: int) -> list[str]:
    if len(text) <= max_chars:
        return [text]
    out: list[str] = []
    sentences = text.replace(". ", ".\n").split("\n")
    buf = ""
    for sentence in sentences:
        if len(buf) + len(sentence) + 1 > max_chars and buf:
            out.append(buf.strip())
            buf = ""
        buf += sentence + " "
    if buf.strip():
        out.append(buf.strip())
    return [truncate(piece, max_chars) for piece in out]
