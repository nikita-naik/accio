from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from fpdf import FPDF

from accio.models import JobPosting
from accio.tailoring import TailoredMaterials

_FONT_DIR = Path("/System/Library/Fonts/Supplemental")
_FONT_FILES = {"": "Arial.ttf", "B": "Arial Bold.ttf", "I": "Arial Italic.ttf", "BI": "Arial Bold Italic.ttf"}
_FONT = "Arial"

_GAP_PATTERN = re.compile(r"\[GAP(?::\s*([^\]]*))?\]")
_INLINE_PATTERN = re.compile(r"(\[GAP[^\]]*\]|\*\*.+?\*\*|\*[^*\s](?:[^*]*[^*\s])?\*)")
_HEADING_PATTERN = re.compile(r"^(#{1,3})\s+(.*)$")
_BULLET_PATTERN = re.compile(r"^\s*[-*]\s+(.*)$")
_RULE_PATTERN = re.compile(r"^\s*(-{3,}|\*{3,}|_{3,})\s*$")

_GAP_HIGHLIGHT = (255, 235, 59)
_GAP_TEXT = (150, 0, 0)
_HEADING_SIZES = {1: 18, 2: 12.5, 3: 11}


@dataclass(frozen=True)
class MaterialFiles:
    resume_pdf: str
    cover_letter_pdf: str


def find_gaps(text: str) -> list[str]:
    return [(match.group(1) or "").strip() or "unspecified" for match in _GAP_PATTERN.finditer(text)]


def _slug(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")[:40].strip("-")
    return slug or "untitled"


def outbox_folder(outbox_dir: Path, posting: JobPosting, now: str) -> Path:
    return outbox_dir / f"{now[:10]}-{_slug(posting.company)}-{_slug(posting.title)}"


def render_material_files(materials: TailoredMaterials, folder: Path) -> MaterialFiles:
    folder.mkdir(parents=True, exist_ok=True)
    resume_path = (folder / "resume.pdf").resolve()
    cover_letter_path = (folder / "cover_letter.pdf").resolve()
    _render(materials.resume_text, resume_path, body_size=10.5)
    _render(materials.cover_letter_text, cover_letter_path, body_size=11)
    return MaterialFiles(resume_pdf=str(resume_path), cover_letter_pdf=str(cover_letter_path))


def _render(text: str, path: Path, body_size: float) -> None:
    pdf = FPDF(format="Letter", unit="pt")
    pdf.set_margins(54, 54, 54)
    pdf.set_auto_page_break(auto=True, margin=54)
    for style, filename in _FONT_FILES.items():
        pdf.add_font(_FONT, style=style, fname=str(_FONT_DIR / filename))
    pdf.add_page()
    glyphs = pdf.fonts[_FONT.lower()].cmap
    line_height = body_size * 1.4

    for raw_line in text.splitlines():
        line = "".join(ch if ord(ch) in glyphs else "?" for ch in raw_line).rstrip()
        if not line.strip():
            pdf.ln(line_height * 0.5)
            continue
        if _RULE_PATTERN.match(line):
            _rule(pdf)
            continue
        heading = _HEADING_PATTERN.match(line)
        if heading:
            level = len(heading.group(1))
            size = _HEADING_SIZES[level]
            pdf.ln(size * 0.35)
            _write_inline(pdf, heading.group(2), size, size * 1.3, base_style="B")
            pdf.ln(size * 1.3)
            if level == 2:
                _rule(pdf)
            continue
        bullet = _BULLET_PATTERN.match(line)
        if bullet:
            pdf.set_font(_FONT, "", body_size)
            pdf.set_x(pdf.l_margin + 8)
            pdf.write(line_height, "•")
            pdf.set_left_margin(pdf.l_margin + 20)
            pdf.set_x(pdf.l_margin)
            _write_inline(pdf, bullet.group(1), body_size, line_height)
            pdf.ln(line_height)
            pdf.set_left_margin(pdf.l_margin - 20)
            pdf.set_x(pdf.l_margin)
            continue
        _write_inline(pdf, line.strip(), body_size, line_height)
        pdf.ln(line_height)

    pdf.output(str(path))


def _rule(pdf: FPDF) -> None:
    y = pdf.get_y() + 2
    pdf.set_draw_color(150, 150, 150)
    pdf.set_line_width(0.5)
    pdf.line(pdf.l_margin, y, pdf.w - pdf.r_margin, y)
    pdf.ln(6)


def _write_inline(pdf: FPDF, text: str, size: float, line_height: float, base_style: str = "") -> None:
    for part in _INLINE_PATTERN.split(text):
        if not part:
            continue
        if part.startswith("[GAP"):
            pdf.set_font(_FONT, "B", size)
            pdf.set_text_color(*_GAP_TEXT)
            with pdf.highlight("Gap: needs your attention", color=_GAP_HIGHLIGHT):
                pdf.write(line_height, part)
            pdf.set_text_color(0, 0, 0)
        elif part.startswith("**") and part.endswith("**") and len(part) > 4:
            pdf.set_font(_FONT, "B", size)
            pdf.write(line_height, part[2:-2])
        elif part.startswith("*") and part.endswith("*") and len(part) > 2:
            pdf.set_font(_FONT, base_style + "I" if base_style != "I" else "I", size)
            pdf.write(line_height, part[1:-1])
        else:
            pdf.set_font(_FONT, base_style, size)
            pdf.write(line_height, part)
