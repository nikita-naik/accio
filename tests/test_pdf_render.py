import re
from datetime import date
from pathlib import Path

from pypdf import PdfReader

from accio.models import JobPosting
from accio.pdf_render import (
    find_gaps,
    find_placeholders,
    normalize_text,
    outbox_folder,
    render_material_files,
    unrenderable_characters,
)
from accio.tailoring import TailoredMaterials


def _posting(company: str = "Anthropic", title: str = "Solutions Architect") -> JobPosting:
    return JobPosting(
        source="greenhouse", company=company, title=title,
        department="Solutions", location="London",
        url="https://example.com/1", posted_date=date(2026, 11, 26),
    )


def _materials() -> TailoredMaterials:
    return TailoredMaterials(
        resume_text="resume", cover_letter_text="letter",
        question_answers=[("Why us?", "Because...")],
    )


def _pdf_text(path) -> str:
    return "\n".join(page.extract_text() for page in PdfReader(str(path)).pages)


def test_find_gaps_returns_inner_text_in_order():
    text = "Led X [GAP: no Spark experience in archive] and Y [GAP] done"
    assert find_gaps(text) == ["no Spark experience in archive", "unspecified"]


def test_find_gaps_returns_empty_list_when_none():
    assert find_gaps("plain text") == []






def test_render_material_files_writes_exactly_named_pdfs(tmp_path):
    files = render_material_files(_materials(), tmp_path / "pick")
    assert Path(files.resume_pdf).name == "resume.pdf"
    assert Path(files.cover_letter_pdf).name == "cover_letter.pdf"
    assert Path(files.resume_pdf).is_absolute()
    assert Path(files.resume_pdf).read_bytes().startswith(b"%PDF")
    assert Path(files.cover_letter_pdf).read_bytes().startswith(b"%PDF")


def test_rendered_resume_keeps_text_and_gap_markers_and_drops_markdown_symbols(tmp_path):
    materials = TailoredMaterials(
        resume_text="# Jane Doe\n\n## Experience\n- Led **platform** work\n- [GAP: no Spark experience in archive]",
        cover_letter_text="Dear team,\n\nHello.", question_answers=[],
    )
    text = _pdf_text(render_material_files(materials, tmp_path / "p").resume_pdf)
    assert "Jane Doe" in text and "Led platform work" in text
    assert "[GAP: no Spark experience in archive]" in text
    assert "**" not in text and "#" not in text


def test_rendered_cover_letter_holds_the_cover_letter_text(tmp_path):
    materials = TailoredMaterials("resume body", "Dear team,\n\nHello there.", [])
    text = _pdf_text(render_material_files(materials, tmp_path / "p").cover_letter_pdf)
    assert "Dear team," in text and "Hello there." in text and "resume body" not in text


def test_render_survives_characters_the_font_lacks(tmp_path):
    materials = TailoredMaterials(resume_text="Shipped it 🚀 for 東京 team", cover_letter_text="Hi", question_answers=[])
    text = _pdf_text(render_material_files(materials, tmp_path / "p").resume_pdf)
    assert "Shipped it" in text and "team" in text


def test_long_resume_spans_pages_without_losing_lines(tmp_path):
    lines = [f"- bullet number {i}" for i in range(300)]
    materials = TailoredMaterials(resume_text="\n".join(lines), cover_letter_text="Hi", question_answers=[])
    path = render_material_files(materials, tmp_path / "p").resume_pdf
    assert len(PdfReader(path).pages) > 1
    text = _pdf_text(path)
    assert "bullet number 0" in text and "bullet number 299" in text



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
    new_york = JobPosting(
        source=london.source, company=london.company, title=london.title, department=london.department,
        location="New York", url="https://example.com/2", posted_date=london.posted_date,
    )
    now = "2026-11-29T09:00:00+00:00"
    assert outbox_folder(tmp_path, london, now) != outbox_folder(tmp_path, new_york, now)


def test_rendering_again_into_the_same_folder_never_overwrites_earlier_pdfs(tmp_path):
    folder = tmp_path / "p"
    first = render_material_files(TailoredMaterials("first version", "a", []), folder)
    second = render_material_files(TailoredMaterials("second version", "a", []), folder)
    assert second != first
    assert Path(second.resume_pdf).name == "resume.pdf" and Path(second.cover_letter_pdf).name == "cover_letter.pdf"
    assert "first version" in _pdf_text(first.resume_pdf)
    assert "second version" in _pdf_text(second.resume_pdf)


def test_find_gaps_matches_marker_variants():
    text = "[GAP - dash] [GAPS: plural] [gap: lower] [ GAP: spaced ] [GAP: see [1] note]"
    assert find_gaps(text) == ["dash", "plural", "lower", "spaced", "see [1] note"]


def test_find_gaps_joins_a_marker_that_spans_lines():
    assert find_gaps("x [GAP: first half\nsecond half] y") == ["first half second half"]


def test_find_placeholders_finds_unfilled_brackets_but_not_gaps_or_links():
    text = "[Email] · [Phone] · [GAP: x] and [the docs](https://example.com) and [1]"
    assert find_placeholders(text) == ["[Email]", "[Phone]"]


def test_normalize_text_replaces_typographic_characters_the_font_lacks():
    assert normalize_text("state\u2011of\u2011the\u2011art 20\u202f%\tdone\ufeff") == "state-of-the-art 20 % done"


def test_unrenderable_characters_lists_each_once_after_normalizing():
    assert unrenderable_characters("ok 🚀 and 東 and 🚀 state\u2011of") == ["🚀", "東"]


def test_gap_wrapped_in_emphasis_renders_without_stray_asterisks(tmp_path):
    materials = TailoredMaterials("Did **[GAP: team size]** and *[GAP: budget]* work", "a", [])
    text = _pdf_text(render_material_files(materials, tmp_path / "p").resume_pdf)
    assert "[GAP: team size]" in text and "[GAP: budget]" in text and "*" not in text


def test_gap_spanning_lines_renders_as_one_marker(tmp_path):
    materials = TailoredMaterials("Led it [GAP: first half\nsecond half] done", "a", [])
    text = " ".join(_pdf_text(render_material_files(materials, tmp_path / "p").resume_pdf).split())
    assert "[GAP: first half second half]" in text


def test_tab_indented_bullet_keeps_its_text_without_question_marks(tmp_path):
    materials = TailoredMaterials("\t- Shipped the thing", "a", [])
    text = _pdf_text(render_material_files(materials, tmp_path / "p").resume_pdf)
    assert "Shipped the thing" in text and "?" not in text


def test_styled_words_are_never_split_across_lines(tmp_path):
    words = "Led the Kubernetes platform migration across several regions with measurable impact".split()
    lines = []
    for i in range(40):
        picked = [words[(i * 7 + j * 3) % len(words)] for j in range(22)]
        lines.append("- " + " ".join(f"**{w}**" if j % 3 == 0 else w for j, w in enumerate(picked)))
    materials = TailoredMaterials("\n".join(lines), "a", [])
    text = _pdf_text(render_material_files(materials, tmp_path / "p").resume_pdf)
    tokens = text.replace("•", " ").split()
    assert len(tokens) == 40 * 22
    assert set(tokens) <= set(words)
