"""Lays out the resume and cover letter as PDFs in the owner's format.

The engine wraps text itself, so the code that draws a line is the same code
that reports page count and how full each item's last line is.
"""
from __future__ import annotations

import hashlib
import unicodedata
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from fontTools.ttLib import TTFont
from fpdf import FPDF

from accio import fonts_dir
from accio.models import JobPosting
from accio.resume_model import ResumeDocument, ResumeEntry

_FONT = "Manrope"
_FONT_FILES = {"": "Manrope-Regular.ttf", "B": "Manrope-Bold.ttf", "I": "Manrope-Oblique.ttf"}

# One definition of a gap marker, shared by the message and the PDFs: any
# case, optional plural, ":" or a dash, may span lines, may contain one level
# of nested brackets.
_GAP_HEAD = r"\[\s*(?i:GAPS?)\b\s*[:\-–—]?\s*"
_GAP_BODY = r"(?:[^\[\]]|\[[^\[\]]*\])*"
_GAP_SOURCE = _GAP_HEAD + _GAP_BODY + r"\]"
GAP_PATTERN = re.compile(_GAP_HEAD + "(" + _GAP_BODY + r")\]")
# An unfilled template token like [Email]; not a gap, not a Markdown link.
_PLACEHOLDER_SOURCE = r"\[(?!\s*(?i:GAPS?)\b)[A-Z][A-Za-z0-9 /&'.-]{0,40}\](?!\()"
_PLACEHOLDER_PATTERN = re.compile(_PLACEHOLDER_SOURCE)
_ATTENTION_PATTERN = re.compile(f"({_GAP_SOURCE}|{_PLACEHOLDER_SOURCE})")

_ATTENTION_COLOR = (170, 0, 0)
# Stands for a space that word wrapping must keep (the engine collapses
# ordinary runs of spaces); drawn and measured as a normal space.
_HARD_SPACE = "\ue000"
_RULE_COLOR = (60, 60, 60)

RESUME_MARGIN = 28.8  # 0.4in
RESUME_BODY_SIZE = 10.5
RESUME_MIN_BODY_SIZE = 10.0
RESUME_LINE_HEIGHT = 1.32
BULLET_DOT_INDENT = 12.0
BULLET_TEXT_INDENT = 26.0
SHORT_LINE_FILL = 0.6

LETTER_MARGIN = 57.6  # 0.8in
LETTER_BODY_SIZE = 11.0
LETTER_MIN_BODY_SIZE = 10.5
LETTER_LINE_HEIGHT = 1.45
LETTER_GREETING = "Dear Hiring Team,"
LETTER_SIGN_OFF = "Best regards,"

# Typographic characters models emit that the font lacks, mapped to what a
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


@dataclass(frozen=True)
class ShortLine:
    """An item whose last line leaves most of the line empty."""

    section: str  # "tldr", "skills", "experience" or "education"
    entry_index: int
    item_index: int
    last_line: str
    fill: float


@dataclass(frozen=True)
class LayoutReport:
    pages: int
    body_size: float
    short_lines: list[ShortLine]
    # Lines that fall beyond the first page: how much has to go to fit one page.
    overflow_lines: int = 0


def find_gaps(text: str) -> list[str]:
    return [" ".join(match.group(1).split()) or "unspecified" for match in GAP_PATTERN.finditer(text)]


def find_placeholders(text: str) -> list[str]:
    return [match.group(0) for match in _PLACEHOLDER_PATTERN.finditer(text)]


def normalize_text(text: str) -> str:
    return text.translate(_NORMALIZE)


@lru_cache(maxsize=1)
def _glyphs() -> frozenset[int]:
    return frozenset(TTFont(str(fonts_dir() / _FONT_FILES[""])).getBestCmap())


def unrenderable_characters(text: str) -> list[str]:
    """Characters the PDF font can't draw (they print as "?"), each once, in order."""
    glyphs = _glyphs()
    seen: list[str] = []
    for ch in normalize_text(text):
        if ch not in "\n\r" and ord(ch) not in glyphs and ch not in seen:
            seen.append(ch)
    return seen


def _printable(text: str) -> str:
    glyphs = _glyphs()
    text = normalize_text(text)
    # A marker split across lines would otherwise lose its red styling.
    text = _ATTENTION_PATTERN.sub(lambda match: " ".join(match.group(0).split()), text)
    return "".join(ch if ch == "\n" or ord(ch) in glyphs else "?" for ch in text)


def _slug(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")[:40].strip("-")
    return slug or "untitled"


def outbox_folder(outbox_dir: Path, posting: JobPosting, now: str) -> Path:
    # The URL hash keeps two postings with the same company and title (e.g. one
    # role in two cities) out of each other's folder.
    url_hash = hashlib.sha1(posting.url.encode()).hexdigest()[:8]
    return outbox_dir / f"{now[:10]}-{_slug(posting.company)}-{_slug(posting.title)}-{url_hash}"


# ---------------------------------------------------------------- the engine

# A piece is (text, font style, needs_attention). A word is a list of pieces
# drawn with no space between them (e.g. a bold label followed by a colon).
_Piece = tuple[str, str, bool]
_Word = list[_Piece]


def _new_pdf() -> FPDF:
    pdf = FPDF(format="A4", unit="pt")
    pdf.set_auto_page_break(auto=False)
    for style, filename in _FONT_FILES.items():
        pdf.add_font(_FONT, style=style, fname=str(fonts_dir() / filename))
    return pdf


@lru_cache(maxsize=1)
def _measuring_pdf() -> FPDF:
    pdf = _new_pdf()
    pdf.add_page()
    return pdf


def measure_text(text: str, body_size: float = RESUME_BODY_SIZE, style: str = "") -> float:
    """Width in points of `text` in the resume font."""
    pdf = _measuring_pdf()
    pdf.set_font(_FONT, style, body_size)
    return pdf.get_string_width(text)


def resume_line_capacity(section: str, body_size: float = RESUME_BODY_SIZE) -> int:
    """Roughly how many characters fit on one line of a resume item."""
    width = _measuring_pdf().w - 2 * RESUME_MARGIN - (0 if section == "tldr" else BULLET_TEXT_INDENT)
    sample = "the quick brown fox jumps over the lazy dog, 120+ accounts in 10 markets"
    return int(width / (measure_text(sample, body_size) / len(sample)))


def _pieces(text: str, style: str) -> list[_Piece]:
    """Split text into plain pieces and red, bold attention markers."""
    pieces: list[_Piece] = []
    for part in _ATTENTION_PATTERN.split(_printable(text)):
        if not part:
            continue
        if _ATTENTION_PATTERN.fullmatch(part):
            pieces.append((part, "B", True))
        else:
            pieces.append((part, style, False))
    return pieces


def _separator(spaces: int, style: str) -> _Piece:
    return (_HARD_SPACE * spaces + "|" + _HARD_SPACE * spaces, style, False)


def _joined(parts: list[str], spaces: int, style: str) -> list[_Piece]:
    """The parts as pieces, with a spaced "|" between them."""
    pieces: list[_Piece] = []
    for index, part in enumerate(parts):
        if index:
            pieces.append(_separator(spaces, style))
        pieces.extend(_pieces(part, style))
    return pieces


def _words(pieces: list[_Piece]) -> list[_Word]:
    words: list[_Word] = []
    current: _Word = []
    for text, style, attention in pieces:
        for index, part in enumerate(text.split(" ")):
            if index > 0 and current:
                words.append(current)
                current = []
            if part:
                current.append((part, style, attention))
    if current:
        words.append(current)
    return words


def _segments(line: list[_Word]) -> list[_Piece]:
    """A line as runs of same-styled text, with the spaces between words."""
    segments: list[_Piece] = []
    for word_index, word in enumerate(line):
        for piece_index, (text, style, attention) in enumerate(word):
            if word_index > 0 and piece_index == 0:
                text = " " + text
            text = text.replace(_HARD_SPACE, " ")
            if segments and segments[-1][1:] == (style, attention):
                segments[-1] = (segments[-1][0] + text, style, attention)
            else:
                segments.append((text, style, attention))
    return segments


class _Canvas:
    """Draws wrapped, styled lines and tracks the vertical position."""

    def __init__(self, margin: float, size: float, line_height: float, draw: bool) -> None:
        self.pdf = _new_pdf() if draw else _measuring_pdf()
        self.draw = draw
        self.margin = margin
        self.size = size
        self.line = size * line_height
        self.page_width = self.pdf.w
        self.page_height = self.pdf.h
        self.width = self.page_width - 2 * margin
        self.pages = 1
        self.overflow_lines = 0
        self.y = margin
        if draw:
            self.pdf.add_page()

    def space(self, height: float) -> None:
        self.y += height

    def _ensure_room(self, height: float) -> None:
        if self.y + height > self.page_height - self.margin + 0.01:
            self.pages += 1
            self.y = self.margin
            if self.draw:
                self.pdf.add_page()

    def _width(self, segments: list[_Piece], size: float) -> float:
        total = 0.0
        for text, style, _attention in segments:
            self.pdf.set_font(_FONT, style, size)
            total += self.pdf.get_string_width(text)
        return total

    def wrap(self, pieces: list[_Piece], width: float, size: float) -> list[list[_Word]]:
        lines: list[list[_Word]] = []
        current: list[_Word] = []
        for word in _words(pieces):
            if current and self._width(_segments(current + [word]), size) > width + 0.01:
                lines.append(current)
                current = [word]
            else:
                current.append(word)
        if current:
            lines.append(current)
        return lines

    def paragraph(
        self, pieces: list[_Piece], x: float, width: float, size: float | None = None,
        align: str = "L", link: str = "",
    ) -> tuple[str, float]:
        """Draw wrapped text; return the last line's text and how full it is."""
        size = size or self.size
        line_height = self.line * (size / self.size)
        last_text, last_fill = "", 0.0
        for line in self.wrap(pieces, width, size):
            segments = _segments(line)
            line_width = self._width(segments, size)
            self._ensure_room(line_height)
            if self.pages > 1:
                self.overflow_lines += 1
            if self.draw:
                cursor = x + {"L": 0.0, "C": (width - line_width) / 2, "R": width - line_width}[align]
                for text, style, attention in segments:
                    self.pdf.set_font(_FONT, style, size)
                    self.pdf.set_text_color(*(_ATTENTION_COLOR if attention else (0, 0, 0)))
                    segment_width = self.pdf.get_string_width(text)
                    self.pdf.set_xy(cursor, self.y)
                    self.pdf.cell(segment_width, line_height, text, link=link)
                    cursor += segment_width
                self.pdf.set_text_color(0, 0, 0)
            self.y += line_height
            last_text = "".join(text for text, _style, _attention in segments)
            last_fill = line_width / width
        return last_text, last_fill

    def dotted_rule(self) -> None:
        if self.draw:
            self.pdf.set_draw_color(*_RULE_COLOR)
            self.pdf.set_line_width(0.5)
            self.pdf.set_dash_pattern(dash=0.6, gap=1.2)
            self.pdf.line(self.margin, self.y + 0.5, self.page_width - self.margin, self.y + 0.5)
            self.pdf.set_dash_pattern()

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.pdf.output(str(path))


# ------------------------------------------------------------------- resume

def layout_resume(doc: ResumeDocument, body_size: float = RESUME_BODY_SIZE, path: Path | None = None) -> LayoutReport:
    canvas = _Canvas(RESUME_MARGIN, body_size, RESUME_LINE_HEIGHT, draw=path is not None)
    left, width, line = canvas.margin, canvas.width, canvas.line
    short: list[ShortLine] = []

    def note(section: str, entry_index: int, item_index: int, last: tuple[str, float]) -> None:
        last_line, fill = last
        if fill < SHORT_LINE_FILL:
            short.append(ShortLine(section, entry_index, item_index, last_line.strip(), fill))

    def heading(title: str) -> None:
        canvas.space(line * 0.55)
        canvas.paragraph(_pieces(title, "B"), left, width, size=body_size + 1.5)
        canvas.dotted_rule()
        canvas.space(line * 0.3)

    def bullet(pieces: list[_Piece]) -> tuple[str, float]:
        if canvas.draw:
            canvas._ensure_room(line)
            canvas.pdf.set_font(_FONT, "", body_size)
            canvas.pdf.set_xy(left + BULLET_DOT_INDENT, canvas.y)
            canvas.pdf.cell(10, line, "•")
        return canvas.paragraph(pieces, left + BULLET_TEXT_INDENT, width - BULLET_TEXT_INDENT)

    def entries(section: str, items: list[ResumeEntry]) -> None:
        for entry_index, entry in enumerate(items):
            if entry_index:
                canvas.space(line * 0.45)
            dates_width = max((measure_text(_printable(text), body_size, "I") for text in entry.date_lines), default=0.0)
            start = canvas.y
            heading_parts = [entry.heading, entry.title] if entry.title else [entry.heading]
            canvas.paragraph(_joined(heading_parts, 2, "B"), left, width - dates_width - 12)
            after_heading = canvas.y
            canvas.y = start
            for date_line in entry.date_lines:
                canvas.paragraph(_pieces(date_line, "I"), left, width, align="R")
            canvas.y = max(canvas.y, after_heading) + (line * 0.12 if entry.bullets else 0.0)
            for item_index, text in enumerate(entry.bullets):
                note(section, entry_index, item_index, bullet(_pieces(text, "")))

    canvas.paragraph(_pieces(doc.name, "B"), left, width, size=body_size + 3.5, align="C", link=doc.link)
    canvas.paragraph(_joined(doc.contact, 3, ""), left, width, align="C")
    canvas.space(line * 0.45)
    note("tldr", 0, 0, canvas.paragraph([("TL;DR", "B", False)] + _pieces(": " + doc.tldr, ""), left, width))

    heading("Key Skills")
    for index, skill in enumerate(doc.skills):
        note("skills", 0, index, bullet([(skill.label, "B", False)] + _pieces(": " + skill.text, "")))
    heading("Work Experience")
    entries("experience", doc.experience)
    heading("Education")
    entries("education", doc.education)

    if path is not None:
        canvas.save(path)
    return LayoutReport(pages=canvas.pages, body_size=body_size, short_lines=short, overflow_lines=canvas.overflow_lines)


def _sizes(start: float, floor: float) -> list[float]:
    steps = round((start - floor) * 10)
    return [round(start - index * 0.1, 1) for index in range(steps + 1)]


def fit_resume(doc: ResumeDocument, path: Path | None = None) -> LayoutReport:
    """The largest body size from 10.5pt down to 10pt that fits one page."""
    report = None
    for size in _sizes(RESUME_BODY_SIZE, RESUME_MIN_BODY_SIZE):
        report = layout_resume(doc, size)
        if report.pages == 1:
            break
    if path is not None:
        layout_resume(doc, report.body_size, path)
    return report


# ------------------------------------------------------------- cover letter

def layout_cover_letter(
    subject: str, body: str, name: str, body_size: float = LETTER_BODY_SIZE, path: Path | None = None,
) -> LayoutReport:
    canvas = _Canvas(LETTER_MARGIN, body_size, LETTER_LINE_HEIGHT, draw=path is not None)
    left, width, gap = canvas.margin, canvas.width, canvas.line * 0.75

    canvas.paragraph(_pieces(subject, "B"), left, width)
    canvas.space(gap)
    canvas.paragraph(_pieces(LETTER_GREETING, ""), left, width)
    for paragraph in re.split(r"\n\s*\n", body.strip()):
        if paragraph.strip():
            canvas.space(gap)
            canvas.paragraph(_pieces(" ".join(paragraph.split()), ""), left, width)
    canvas.space(gap)
    canvas.paragraph(_pieces(LETTER_SIGN_OFF, ""), left, width)
    canvas.paragraph(_pieces(name, ""), left, width)

    if path is not None:
        canvas.save(path)
    return LayoutReport(pages=canvas.pages, body_size=body_size, short_lines=[], overflow_lines=canvas.overflow_lines)


def fit_cover_letter(subject: str, body: str, name: str, path: Path | None = None) -> LayoutReport:
    report = None
    for size in _sizes(LETTER_BODY_SIZE, LETTER_MIN_BODY_SIZE):
        report = layout_cover_letter(subject, body, name, size)
        if report.pages == 1:
            break
    if path is not None:
        layout_cover_letter(subject, body, name, report.body_size, path)
    return report


# --------------------------------------------------------------- both files

def material_file_names(owner_name: str) -> tuple[str, str]:
    """File names for the resume and cover letter, prefixed with the owner's name
    so they are ready to upload to an application form as they are."""
    plain = unicodedata.normalize("NFKD", owner_name).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", plain.lower()).strip("-")
    prefix = f"{slug}_" if slug else ""
    return f"{prefix}resume.pdf", f"{prefix}cover-letter.pdf"


def render_material_files(
    resume: ResumeDocument, cover_letter_subject: str, cover_letter_body: str, pick_folder: Path,
) -> MaterialFiles:
    """Write the resume and cover letter PDFs into the pick's folder.

    One version is kept: a revision replaces the files that were there. Each
    file is drawn beside its destination and swapped in whole, so a failed
    render leaves the previous one intact.
    """
    pick_folder.mkdir(parents=True, exist_ok=True)
    resume_name, cover_letter_name = material_file_names(resume.name)
    resume_path = (pick_folder / resume_name).resolve()
    cover_letter_path = (pick_folder / cover_letter_name).resolve()
    drafts = [resume_path.with_suffix(".pdf.tmp"), cover_letter_path.with_suffix(".pdf.tmp")]
    try:
        fit_resume(resume, drafts[0])
        fit_cover_letter(cover_letter_subject, cover_letter_body, resume.name, drafts[1])
        drafts[0].replace(resume_path)
        drafts[1].replace(cover_letter_path)
    finally:
        for draft in drafts:
            draft.unlink(missing_ok=True)
    return MaterialFiles(resume_pdf=str(resume_path), cover_letter_pdf=str(cover_letter_path))
