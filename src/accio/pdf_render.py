from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from fontTools.ttLib import TTFont
from fpdf import FPDF

from accio.models import JobPosting
from accio.tailoring import TailoredMaterials

_FONT_DIR = Path("/System/Library/Fonts/Supplemental")
_FONT_FILES = {"": "Arial.ttf", "B": "Arial Bold.ttf", "I": "Arial Italic.ttf", "BI": "Arial Bold Italic.ttf"}
_FONT = "Arial"

# One definition of a gap marker, shared by the message's gap list and the
# PDF's highlighting: any case, optional plural, ":" or a dash, may span lines,
# may contain one level of nested brackets.
_GAP_HEAD = r"\[\s*(?i:GAPS?)\b\s*[:\-–—]?\s*"
_GAP_BODY = r"(?:[^\[\]]|\[[^\[\]]*\])*"
_GAP_SOURCE = _GAP_HEAD + _GAP_BODY + r"\]"
GAP_PATTERN = re.compile(_GAP_HEAD + "(" + _GAP_BODY + r")\]")
# An unfilled template token like [Email]; not a gap, not a Markdown link.
_PLACEHOLDER_SOURCE = r"\[(?!\s*(?i:GAPS?)\b)[A-Z][A-Za-z0-9 /&'.-]{0,40}\](?!\()"
_PLACEHOLDER_PATTERN = re.compile(_PLACEHOLDER_SOURCE)
_ATTENTION_SOURCE = f"(?:{_GAP_SOURCE}|{_PLACEHOLDER_SOURCE})"

_EMPHASIS_AROUND_ATTENTION = re.compile(r"\*{1,3}(" + _ATTENTION_SOURCE + r")\*{1,3}")
_INLINE_PATTERN = re.compile(
    f"(?P<attention>{_ATTENTION_SOURCE})"
    r"|\*\*(?P<bold>.+?)\*\*"
    r"|\*(?P<italic>[^*\s](?:[^*]*[^*\s])?)\*"
)
_HEADING_PATTERN = re.compile(r"^(#{1,3})\s+(.*)$")
_BULLET_PATTERN = re.compile(r"^\s*[-*]\s+(.*)$")
_RULE_PATTERN = re.compile(r"^\s*(-{3,}|\*{3,}|_{3,})\s*$")

_ATTENTION_COLOR = (150, 0, 0)
_HEADING_SIZES = {1: 18, 2: 12.5, 3: 11}
_LINE_HEIGHT = 1.4

# Typographic characters models emit that Arial lacks, mapped to what a
# reader would expect to see instead of "?".
_NORMALIZE = str.maketrans({
    "\t": " ", " ": " ", " ": " ", " ": " ", " ": " ", " ": " ",
    "‐": "-", "‑": "-", "‒": "-",
    "﻿": None, "​": None, "‌": None, "‍": None, "⁠": None,
})


@dataclass(frozen=True)
class MaterialFiles:
    resume_pdf: str
    cover_letter_pdf: str


def find_gaps(text: str) -> list[str]:
    return [" ".join(match.group(1).split()) or "unspecified" for match in GAP_PATTERN.finditer(text)]


def find_placeholders(text: str) -> list[str]:
    return [match.group(0) for match in _PLACEHOLDER_PATTERN.finditer(text)]


def normalize_text(text: str) -> str:
    return text.translate(_NORMALIZE)


@lru_cache(maxsize=1)
def _glyphs() -> frozenset[int]:
    return frozenset(TTFont(str(_FONT_DIR / _FONT_FILES[""])).getBestCmap())


def unrenderable_characters(text: str) -> list[str]:
    """Characters the PDF font can't draw (they print as "?"), each once, in order."""
    glyphs = _glyphs()
    seen: list[str] = []
    for ch in normalize_text(text):
        if ch not in "\n\r" and ord(ch) not in glyphs and ch not in seen:
            seen.append(ch)
    return seen


def _slug(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")[:40].strip("-")
    return slug or "untitled"


def outbox_folder(outbox_dir: Path, posting: JobPosting, now: str) -> Path:
    # The URL hash keeps two postings with the same company and title (e.g. one
    # role in two cities) out of each other's folder.
    url_hash = hashlib.sha1(posting.url.encode()).hexdigest()[:8]
    return outbox_dir / f"{now[:10]}-{_slug(posting.company)}-{_slug(posting.title)}-{url_hash}"


def render_material_files(materials: TailoredMaterials, pick_folder: Path) -> MaterialFiles:
    """Write resume.pdf and cover_letter.pdf into a new version subfolder.

    Nothing already rendered is ever overwritten, so paths recorded for an
    earlier message or an approval keep pointing at exactly what was sent.
    """
    pick_folder.mkdir(parents=True, exist_ok=True)
    version = 1
    while (pick_folder / f"v{version}").exists():
        version += 1
    folder = pick_folder / f"v{version}"
    folder.mkdir()
    resume_path = (folder / "resume.pdf").resolve()
    cover_letter_path = (folder / "cover_letter.pdf").resolve()
    _render(materials.resume_text, resume_path, body_size=10.5)
    _render(materials.cover_letter_text, cover_letter_path, body_size=11)
    return MaterialFiles(resume_pdf=str(resume_path), cover_letter_pdf=str(cover_letter_path))


def _prepare(text: str) -> str:
    text = normalize_text(text)
    # A marker split across lines would otherwise be rendered as plain text.
    text = re.sub(_ATTENTION_SOURCE, lambda match: " ".join(match.group(0).split()), text)
    text = _EMPHASIS_AROUND_ATTENTION.sub(lambda match: match.group(1), text)
    glyphs = _glyphs()
    return "".join(ch if ch == "\n" or ord(ch) in glyphs else "?" for ch in text)


def _render(text: str, path: Path, body_size: float) -> None:
    pdf = FPDF(format="Letter", unit="pt")
    pdf.set_margins(54, 54, 54)
    pdf.set_auto_page_break(auto=True, margin=54)
    for style, filename in _FONT_FILES.items():
        pdf.add_font(_FONT, style=style, fname=str(_FONT_DIR / filename))
    pdf.add_page()
    pdf.set_font(_FONT, "", body_size)
    body_line = body_size * _LINE_HEIGHT

    for raw_line in _prepare(text).splitlines():
        line = raw_line.rstrip()
        if not line.strip():
            pdf.ln(body_line * 0.5)
            continue
        if _RULE_PATTERN.match(line):
            _rule(pdf)
            continue
        heading = _HEADING_PATTERN.match(line)
        if heading:
            level = len(heading.group(1))
            size = _HEADING_SIZES[level]
            pdf.ln(size * 0.35)
            _write_block(pdf, heading.group(2), size, base_style="B")
            if level == 2:
                _rule(pdf)
            continue
        bullet = _BULLET_PATTERN.match(line)
        if bullet:
            if pdf.get_y() + body_line > pdf.h - pdf.b_margin:
                pdf.add_page()
            y = pdf.get_y()
            pdf.set_font(_FONT, "", body_size)
            pdf.set_xy(pdf.l_margin + 8, y)
            pdf.cell(12, body_line, "•")
            pdf.set_xy(pdf.l_margin, y)
            _write_block(pdf, bullet.group(1), body_size, indent=20)
            continue
        _write_block(pdf, line.strip(), body_size)

    pdf.output(str(path))


def _rule(pdf: FPDF) -> None:
    y = pdf.get_y() + 2
    pdf.set_draw_color(150, 150, 150)
    pdf.set_line_width(0.5)
    pdf.line(pdf.l_margin, y, pdf.w - pdf.r_margin, y)
    pdf.ln(6)


def _runs(text: str, base_style: str) -> list[tuple[str, str, bool]]:
    """Split a line into (text, font style, needs_attention) runs."""
    runs: list[tuple[str, str, bool]] = []
    position = 0
    for match in _INLINE_PATTERN.finditer(text):
        if match.start() > position:
            runs.append((text[position:match.start()], base_style, False))
        if match.group("attention") is not None:
            runs.append((match.group("attention"), "B", True))
        elif match.group("bold") is not None:
            runs.append((match.group("bold"), "B", False))
        else:
            runs.append((match.group("italic"), "BI" if base_style == "B" else "I", False))
        position = match.end()
    if position < len(text):
        runs.append((text[position:], base_style, False))
    return runs


def _write_block(pdf: FPDF, text: str, size: float, base_style: str = "", indent: float = 0) -> None:
    # One text region per block, so wrapping happens at word boundaries even
    # where the style changes mid-line.
    pdf.set_font(_FONT, base_style, size)
    with pdf.text_columns(l_margin=pdf.l_margin + indent) as columns:
        with columns.paragraph(line_height=_LINE_HEIGHT) as paragraph:
            for run_text, style, needs_attention in _runs(text, base_style):
                pdf.set_font(_FONT, style, size)
                if needs_attention:
                    pdf.set_text_color(*_ATTENTION_COLOR)
                paragraph.write(run_text)
                pdf.set_text_color(0, 0, 0)
    pdf.set_font(_FONT, base_style, size)
