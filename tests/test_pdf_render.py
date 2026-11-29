import re
from dataclasses import replace
from datetime import date
from pathlib import Path

from pypdf import PdfReader

from accio.models import JobPosting
from accio.pdf_render import (
    BULLET_TEXT_INDENT,
    RESUME_MARGIN,
    LayoutReport,
    find_gaps,
    find_placeholders,
    fit_cover_letter,
    fit_resume,
    layout_cover_letter,
    layout_resume,
    measure_text,
    normalize_text,
    outbox_folder,
    render_material_files,
    unrenderable_characters,
)
from accio.resume_model import ResumeDocument, ResumeEntry, SkillLine

A4_WIDTH = 595.28
BULLET_WIDTH = A4_WIDTH - 2 * RESUME_MARGIN - BULLET_TEXT_INDENT


def _posting(company: str = "Anthropic", title: str = "Solutions Architect") -> JobPosting:
    return JobPosting(
        source="greenhouse", company=company, title=title,
        department="Solutions", location="London",
        url="https://example.com/1", posted_date=date(2026, 11, 26),
    )


def _filled(prefix: str, width: float, fraction: float, size: float = 10.5) -> str:
    """Text starting with `prefix`, padded with words to about `fraction` of `width`."""
    text = prefix
    while measure_text(text + " word", size) <= width * fraction:
        text += " word"
    return text


def _doc(bullets: list[str] | None = None) -> ResumeDocument:
    full = A4_WIDTH - 2 * RESUME_MARGIN
    bullet = _filled("Built a thing", BULLET_WIDTH, 0.9)
    return ResumeDocument(
        name="Jane Doe",
        link="https://example.com/in/jane",
        contact=["jane@example.com", "+1 555 0100"],
        tldr=_filled("Strategist with 8 years of experience", full - measure_text("TL;DR: ", 10.5, "B"), 0.85),
        skills=[SkillLine("Engagement Ownership", _filled("discovery workshops", BULLET_WIDTH - measure_text("Engagement Ownership: ", 10.5, "B"), 0.85))],
        experience=[
            ResumeEntry("Acme", "Analytics Lead", ["Analytics Lead", "Solutions Lead"], ["New York, 2024 — Present"], bullets if bullets is not None else [bullet]),
        ],
        education=[ResumeEntry("Example University", "BSc Economics", ["BSc Economics"], ["UK, 2015 — 2018"], [])],
    )


def _doc_with_bullet(text: str) -> ResumeDocument:
    return _doc([text])


def _pdf_text(path) -> str:
    return "\n".join(page.extract_text() for page in PdfReader(str(path)).pages)


def _font_names(path) -> set[str]:
    names = set()
    for page in PdfReader(str(path)).pages:
        for font in page["/Resources"]["/Font"].values():
            names.add(str(font.get_object().get("/BaseFont")))
    return names


# ---- gap, placeholder and text helpers

def test_find_gaps_returns_inner_text_in_order():
    text = "Led X [GAP: no Spark experience in archive] and Y [GAP] done"
    assert find_gaps(text) == ["no Spark experience in archive", "unspecified"]


def test_find_gaps_returns_empty_list_when_none():
    assert find_gaps("plain text") == []


def test_find_gaps_matches_marker_variants():
    text = "[GAP - dash] [GAPS: plural] [gap: lower] [ GAP: spaced ] [GAP: see [1] note]"
    assert find_gaps(text) == ["dash", "plural", "lower", "spaced", "see [1] note"]


def test_find_gaps_joins_a_marker_that_spans_lines():
    assert find_gaps("x [GAP: first half\nsecond half] y") == ["first half second half"]


def test_find_placeholders_finds_unfilled_brackets_but_not_gaps_or_links():
    text = "[Email] · [Phone] · [GAP: x] and [the docs](https://example.com) and [1]"
    assert find_placeholders(text) == ["[Email]", "[Phone]"]


def test_normalize_text_replaces_typographic_characters_the_font_lacks():
    assert normalize_text("state‑of‑the‑art 20 %\tdone﻿") == "state-of-the-art 20 % done"


def test_unrenderable_characters_lists_each_once_after_normalizing():
    assert unrenderable_characters("ok 🚀 and 東 and 🚀 state‑of") == ["🚀", "東"]


def test_unrenderable_characters_accepts_what_manrope_can_draw():
    assert unrenderable_characters("7 days → 10 minutes — L’Oréal & P&G • ‘quoted’") == []


# ---- outbox folders

def test_outbox_folder_slugs_unsafe_names_and_stays_inside_the_outbox(tmp_path):
    posting = _posting(company='A/B: "Co"', title="../Staff Eng (ML)")
    folder = outbox_folder(tmp_path, posting, "2026-11-29T09:00:00+00:00")
    assert folder.parent == tmp_path
    assert re.fullmatch(r"2026-11-29-a-b-co-staff-eng-ml-[0-9a-f]{8}", folder.name)


def test_outbox_folder_uses_untitled_for_empty_slugs(tmp_path):
    folder = outbox_folder(tmp_path, _posting(company="!!!", title=""), "2026-11-29T09:00:00+00:00")
    assert folder.name.startswith("2026-11-29-untitled-untitled-")


def test_outbox_folder_differs_for_same_company_and_title_at_different_urls(tmp_path):
    london = _posting()
    new_york = replace(london, location="New York", url="https://example.com/2")
    now = "2026-11-29T09:00:00+00:00"
    assert outbox_folder(tmp_path, london, now) != outbox_folder(tmp_path, new_york, now)


# ---- resume layout

def test_resume_pdf_has_every_part_in_order(tmp_path):
    report = layout_resume(_doc(), path=tmp_path / "r.pdf")
    text = _pdf_text(tmp_path / "r.pdf")
    order = ["Jane Doe", "TL;DR", "Key Skills", "Work Experience", "Education"]
    positions = [text.index(part) for part in order]
    assert positions == sorted(positions)
    assert report.pages == 1 and report.body_size == 10.5


def test_resume_pdf_keeps_role_line_dates_and_contact(tmp_path):
    layout_resume(_doc(), path=tmp_path / "r.pdf")
    text = _pdf_text(tmp_path / "r.pdf")
    assert "Acme" in text and "Analytics Lead" in text and "New York, 2024 — Present" in text
    assert "jane@example.com" in text and "+1 555 0100" in text
    assert "Engagement Ownership: discovery workshops" in text


def test_resume_uses_only_manrope(tmp_path):
    layout_resume(_doc(), path=tmp_path / "r.pdf")
    names = _font_names(tmp_path / "r.pdf")
    assert names and all("Manrope" in name for name in names)


def test_page_is_a4(tmp_path):
    layout_resume(_doc(), path=tmp_path / "r.pdf")
    page = PdfReader(str(tmp_path / "r.pdf")).pages[0]
    assert (round(float(page.mediabox.width)), round(float(page.mediabox.height))) == (595, 842)


def test_no_file_is_written_without_a_path(tmp_path):
    layout_resume(_doc())
    assert list(tmp_path.iterdir()) == []


def test_clean_document_reports_no_short_lines():
    assert layout_resume(_doc()).short_lines == []


def test_short_last_line_is_reported_with_its_location():
    bullet = _filled("Led a thing", BULLET_WIDTH, 0.97) + " word word tail"
    short = layout_resume(_doc_with_bullet(bullet)).short_lines
    assert [(s.section, s.entry_index, s.item_index) for s in short] == [("experience", 0, 0)]
    assert short[0].last_line.endswith("tail") and short[0].fill < 0.6


def test_full_last_line_is_not_reported():
    assert layout_resume(_doc_with_bullet(_filled("Led a thing", BULLET_WIDTH, 0.95))).short_lines == []


def test_one_line_bullet_over_sixty_percent_is_not_short():
    assert layout_resume(_doc_with_bullet(_filled("Led a thing", BULLET_WIDTH, 0.7))).short_lines == []


def test_one_line_bullet_under_sixty_percent_is_short():
    short = layout_resume(_doc_with_bullet("Led a thing")).short_lines
    assert [(s.section, s.item_index) for s in short] == [("experience", 0)]


def test_short_skills_line_and_tldr_are_reported_by_section():
    doc = replace(_doc(), tldr="Too short.", skills=[SkillLine("Build", "Python")])
    assert {s.section for s in layout_resume(doc).short_lines} == {"tldr", "skills"}


def test_overlong_word_gets_its_own_line_and_layout_terminates():
    report = layout_resume(_doc_with_bullet("see https://example.com/" + "a" * 400 + " end"))
    assert report.pages >= 1


def test_measured_lines_match_drawn_lines(tmp_path):
    bullet = _filled("Led a thing", BULLET_WIDTH, 0.97) + " word word tail"
    report = layout_resume(_doc_with_bullet(bullet), path=tmp_path / "r.pdf")
    drawn = [line.strip() for line in _pdf_text(tmp_path / "r.pdf").splitlines()]
    assert report.short_lines[0].last_line in drawn


def test_words_are_never_split_across_lines(tmp_path):
    words = "Led the Kubernetes platform migration across several regions with measurable impact".split()
    bullets = [" ".join(words[(i * 7 + j * 3) % len(words)] for j in range(24)) for i in range(20)]
    layout_resume(_doc(bullets), path=tmp_path / "r.pdf")
    text = _pdf_text(tmp_path / "r.pdf")
    body = text[text.index("Work Experience"):text.index("Education")]
    tokens = [t for t in body.replace("•", " ").split() if t not in {"Work", "Experience", "Acme", "|", "Analytics", "Lead", "New", "York,", "2024", "—", "Present"}]
    assert set(tokens) <= set(words)
    assert len(tokens) == 20 * 24


def test_fit_resume_steps_down_until_one_page():
    bullets = [_filled(f"Bullet {i}", BULLET_WIDTH, 0.9) for i in range(10)]
    at_full_size = layout_resume(_doc(bullets))
    while at_full_size.pages == 1:
        bullets.append(_filled("One more", BULLET_WIDTH, 0.9))
        at_full_size = layout_resume(_doc(bullets))
    report = fit_resume(_doc(bullets))
    assert report.pages == 1 and 10.0 <= report.body_size < 10.5


def test_fit_resume_never_goes_below_ten_points():
    bullets = [_filled(f"Bullet {i}", BULLET_WIDTH, 0.9) for i in range(120)]
    report = fit_resume(_doc(bullets))
    assert report.body_size == 10.0 and report.pages > 1


def test_fit_resume_writes_the_fitted_file(tmp_path):
    report = fit_resume(_doc(), path=tmp_path / "r.pdf")
    assert report.pages == len(PdfReader(str(tmp_path / "r.pdf")).pages) == 1


def test_gap_marker_and_placeholder_are_kept_in_the_pdf(tmp_path):
    layout_resume(_doc_with_bullet("Led it [GAP: team size] for [Client]"), path=tmp_path / "r.pdf")
    text = _pdf_text(tmp_path / "r.pdf")
    assert "[GAP: team size]" in text and "[Client]" in text


def test_unrenderable_characters_print_as_question_marks_without_breaking(tmp_path):
    layout_resume(_doc_with_bullet("Shipped it 🚀 for the team"), path=tmp_path / "r.pdf")
    text = _pdf_text(tmp_path / "r.pdf")
    assert "Shipped it ? for the team" in text


# ---- cover letter layout

def test_cover_letter_has_subject_greeting_body_and_sign_off(tmp_path):
    report = layout_cover_letter("Subject: Application for X", "First para.\n\nSecond para.", "Jane Doe", path=tmp_path / "c.pdf")
    text = _pdf_text(tmp_path / "c.pdf")
    parts = ["Subject: Application for X", "Dear Hiring Team,", "First para.", "Second para.", "Best regards,", "Jane Doe"]
    positions = [text.index(part) for part in parts]
    assert positions == sorted(positions)
    assert report.pages == 1 and report.short_lines == [] and report.body_size == 11.0


def test_cover_letter_uses_only_manrope(tmp_path):
    layout_cover_letter("Subject: X", "Body [GAP: something].", "Jane Doe", path=tmp_path / "c.pdf")
    assert all("Manrope" in name for name in _font_names(tmp_path / "c.pdf"))
    assert "[GAP: something]" in _pdf_text(tmp_path / "c.pdf")


def test_fit_cover_letter_reports_more_than_one_page_at_the_floor():
    body = "\n\n".join("word " * 120 for _ in range(12))
    report = fit_cover_letter("Subject: X", body, "Jane Doe")
    assert report.pages > 1 and report.body_size == 10.5


# ---- writing both files

def test_render_material_files_writes_exactly_named_pdfs(tmp_path):
    files = render_material_files(_doc(), "Subject: X", "Body.", tmp_path / "pick")
    assert Path(files.resume_pdf).name == "jane-doe_resume.pdf" and Path(files.cover_letter_pdf).name == "jane-doe_cover-letter.pdf"
    assert Path(files.resume_pdf).is_absolute()
    assert "Jane Doe" in _pdf_text(files.resume_pdf) and "Dear Hiring Team," in _pdf_text(files.cover_letter_pdf)


def test_render_material_files_keeps_only_the_latest_version(tmp_path):
    first = render_material_files(_doc(), "Subject: X", "First body.", tmp_path / "pick")
    second = render_material_files(_doc(), "Subject: X", "Second body.", tmp_path / "pick")
    assert first == second and Path(second.resume_pdf).parent == (tmp_path / "pick").resolve()
    assert "Second body." in _pdf_text(second.cover_letter_pdf)
    assert sorted(f.name for f in (tmp_path / "pick").iterdir()) == ["jane-doe_cover-letter.pdf", "jane-doe_resume.pdf"]


def test_layout_report_is_a_plain_value():
    assert LayoutReport(1, 10.5, []) == LayoutReport(1, 10.5, [])


def test_report_says_how_many_lines_run_past_the_first_page():
    bullets = [_filled(f"Bullet {i}", BULLET_WIDTH, 0.9) for i in range(70)]
    one_page = layout_resume(_doc())
    two_pages = layout_resume(_doc(bullets), 10.0)
    longer = layout_resume(_doc(bullets + bullets[:10]), 10.0)
    assert one_page.overflow_lines == 0
    assert two_pages.pages > 1 and two_pages.overflow_lines > 0
    assert longer.overflow_lines == two_pages.overflow_lines + 10


def test_resume_model_keeps_gaps_with_no_place_on_the_page():
    from accio.resume_model import resume_from_dict, resume_to_dict

    doc = replace(_doc(), unplaced_gaps=["Paris relocation"])
    assert resume_from_dict(resume_to_dict(doc)) == doc and resume_from_dict(resume_to_dict(_doc())).unplaced_gaps == []


def test_material_files_are_prefixed_with_the_owners_name(tmp_path):
    files = render_material_files(_doc(), "Subject: X", "Body.", tmp_path / "pick")
    assert Path(files.resume_pdf).name == "jane-doe_resume.pdf"
    assert Path(files.cover_letter_pdf).name == "jane-doe_cover-letter.pdf"


def test_material_file_names_fall_back_when_there_is_no_usable_name():
    from accio.pdf_render import material_file_names
    assert material_file_names("  ") == ("resume.pdf", "cover-letter.pdf")
    assert material_file_names("Zoë O'Neil-Smith") == ("zoe-o-neil-smith_resume.pdf", "zoe-o-neil-smith_cover-letter.pdf")
