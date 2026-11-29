"""Parser for the official gii-norm XML format (gesetze-im-internet.de).

Uses the standard library (`xml.etree.ElementTree`) on purpose: no compiled XML
dependency, no external entity resolution. Structure per `<norm>`:

  <metadaten><jurabk/><enbez>§ 253</enbez><titel/>[<gliederungseinheit/>]</metadaten>
  <textdaten><text><Content><P>...</P></Content></text></textdaten>

The XML carries no machine-readable `valid_from`. `standangabe` ("Zuletzt geaendert
durch ...") is preserved verbatim as version evidence; nothing is invented.
"""

from __future__ import annotations

import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from xml.etree import ElementTree as ET

from ..logging import get_logger
from ..util import normalize_space

log = get_logger(__name__)

ABSATZ_RE = re.compile(r"(?:^|(?<=\s))\((\d{1,2}[a-z]?)\)\s*")
ENBEZ_NUMBER_RE = re.compile(r"(?:§|Art\.?|Artikel)\s*(\d+[a-z]?)(?:\s|$)", re.I)


@dataclass
class LawNorm:
    jurabk: str
    enbez: str | None = None
    titel: str | None = None
    gliederung_path: str = ""
    text: str = ""
    absaetze: list[dict] = field(default_factory=list)
    fussnoten: list[str] = field(default_factory=list)
    doknr: str | None = None

    @property
    def section(self) -> str | None:
        if not self.enbez:
            return None
        match = ENBEZ_NUMBER_RE.search(self.enbez)
        if match:
            return match.group(1)
        return self.enbez.strip()

    @property
    def heading(self) -> str:
        parts = [self.enbez or "", self.titel or ""]
        return " ".join(p.strip() for p in parts if p.strip())


@dataclass
class ParsedLaw:
    jurabk: str
    title: str
    slug: str | None
    builddate: str | None
    ausfertigung_datum: str | None
    standangaben: list[str]
    norms: list[LawNorm]
    source_file: str
    language: str = "de"

    @property
    def version(self) -> str:
        if self.builddate:
            return f"gii-build-{self.builddate}"
        return "unknown"

    @property
    def version_evidence(self) -> str:
        return " | ".join(self.standangaben) if self.standangaben else ""


def _localname(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower() if isinstance(tag, str) else ""


def _render_text(elem: ET.Element | None) -> str:
    """Render legal text keeping list items and paragraph breaks readable."""
    if elem is None:
        return ""
    chunks: list[str] = []

    def walk(node: ET.Element) -> None:
        if node.text:
            chunks.append(node.text)
        for child in node:
            tag = _localname(child.tag)
            if tag == "br":
                chunks.append("\n")
            elif tag in {"p", "dt", "tr"}:
                chunks.append("\n")
            elif tag in {"dd", "td"}:
                chunks.append(" ")
            elif tag == "la":
                chunks.append(" ")
            walk(child)
            if child.tail:
                if tag in {"dd", "td", "la"}:
                    chunks.append(" ")
                chunks.append(child.tail)

    walk(elem)
    text = "".join(chunks).replace("\u00ad", "")
    return normalize_space(text)


def _absaetze(text: str) -> list[dict]:
    """Split by inline `(1)` `(2)` markers, only accepting a 1,2,3... sequence.

    The rendered GII text has no reliable line breaks, so `^` anchors are useless;
    requiring an increasing sequence avoids splitting on references like `(2007)`.
    """
    matches = []
    expected = 1
    for match in ABSATZ_RE.finditer(text):
        label = match.group(1)
        if label == str(expected) or (
            label.startswith(str(expected)) and label[len(str(expected)) :].isalpha()
        ):
            matches.append(match)
            expected += 1
    if not matches:
        return [{"label": None, "text": text}] if text else []
    out: list[dict] = []
    preamble = text[: matches[0].start()].strip()
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        body = text[match.end() : end].strip()
        if index == 0 and preamble:
            body = f"{preamble}\n{body}".strip()
        out.append({"label": match.group(1), "text": body})
    return out


def _child(node: ET.Element, name: str) -> ET.Element | None:
    for child in node:
        if _localname(child.tag) == name:
            return child
    return None


def _text_of(node: ET.Element | None, name: str) -> str | None:
    if node is None:
        return None
    for child in node:
        if _localname(child.tag) == name:
            return (child.text or "").strip()
    return None


def parse_gii_law(xml_bytes: bytes, source_file: str = "") -> ParsedLaw:
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError as exc:
        raise ValueError(f"unparsable gii XML ({source_file}): {exc}") from exc
    builddate = root.get("builddate")

    jurabk = ""
    title = ""
    ausfertigung: str | None = None
    standangaben: list[str] = []
    norms: list[LawNorm] = []
    hierarchy: list[tuple[str, str]] = []

    for norm in root.iter():
        if _localname(norm.tag) != "norm":
            continue
        meta = _child(norm, "metadaten")
        if meta is None:
            continue

        local_jurabk = _text_of(meta, "jurabk") or ""
        if local_jurabk and not jurabk:
            jurabk = local_jurabk
        if not title:
            title = _text_of(meta, "langue") or ""
        if ausfertigung is None:
            ausfertigung = _text_of(meta, "ausfertigung-datum") or None
        for child in meta:
            if _localname(child.tag) != "standangabe":
                continue
            comment = _text_of(child, "standkommentar") or ""
            label = _text_of(child, "standtyp") or ""
            if comment:
                standangaben.append(f"{label}: {comment}" if label else comment)

        gliederung = _child(meta, "gliederungseinheit")
        if gliederung is not None:
            kennzahl = _text_of(gliederung, "gliederungskennzahl") or ""
            bez = _text_of(gliederung, "gliederungsbez") or ""
            gl_title = _text_of(gliederung, "gliederungstitel") or ""
            label = " ".join(p for p in (bez, gl_title) if p)
            if kennzahl:
                hierarchy = [(k, b) for k, b in hierarchy if kennzahl.startswith(k)]
                if label:
                    hierarchy.append((kennzahl, label))
        path = " > ".join(label for _, label in hierarchy)

        textdaten = _child(norm, "textdaten")
        text_elem = None
        fussnoten: list[str] = []
        if textdaten is not None:
            text_node = _child(textdaten, "text")
            if text_node is not None:
                text_elem = _child(text_node, "content")
            footnote_node = _child(textdaten, "fussnoten")
            rendered = _render_text(footnote_node)
            if rendered:
                fussnoten.append(rendered)

        body = _render_text(text_elem)
        enbez = _text_of(meta, "enbez") or None
        titel = _text_of(meta, "titel") or None
        if not body and not enbez:
            continue
        norms.append(
            LawNorm(
                jurabk=local_jurabk or jurabk,
                enbez=enbez,
                titel=titel,
                gliederung_path=path,
                text=body,
                absaetze=_absaetze(body),
                fussnoten=fussnoten,
                doknr=norm.get("doknr"),
            )
        )

    return ParsedLaw(
        jurabk=jurabk or (Path(source_file).stem if source_file else "unknown"),
        title=title,
        slug=None,
        builddate=builddate,
        ausfertigung_datum=ausfertigung,
        standangaben=standangaben,
        norms=norms,
        source_file=source_file,
    )


def read_law_bytes(path: Path) -> tuple[bytes, str]:
    """Accept a .zip from GII or a plain gii-norm .xml file."""
    path = Path(path)
    if path.suffix.lower() == ".zip":
        with zipfile.ZipFile(path) as zf:
            names = [n for n in zf.namelist() if n.lower().endswith(".xml")]
            if not names:
                raise ValueError(f"no XML inside {path}")
            name = max(names, key=lambda n: zf.getinfo(n).file_size)
            return zf.read(name), name
    return path.read_bytes(), path.name


def parse_law_file(path: Path) -> ParsedLaw:
    data, name = read_law_bytes(path)
    return parse_gii_law(data, source_file=name)
