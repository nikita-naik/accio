from datetime import date
from pathlib import Path

from pypdf import PdfReader

from accio.models import JobPosting
from accio.pdf_render import find_gaps, outbox_folder, render_material_files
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


def test_outbox_folder_slugs_unsafe_names(tmp_path):
    posting = _posting(company='A/B: "Co"', title="../Staff Eng (ML)")
    folder = outbox_folder(tmp_path, posting, "2026-11-29T09:00:00+00:00")
    assert folder == tmp_path / "2026-11-29-a-b-co-staff-eng-ml"


def test_outbox_folder_uses_untitled_for_empty_slugs(tmp_path):
    folder = outbox_folder(tmp_path, _posting(company="!!!", title=""), "2026-11-29T09:00:00+00:00")
    assert folder == tmp_path / "2026-11-29-untitled-untitled"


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


def test_render_overwrites_existing_files(tmp_path):
    folder = tmp_path / "p"
    render_material_files(TailoredMaterials("first version", "a", []), folder)
    files = render_material_files(TailoredMaterials("second version", "a", []), folder)
    text = _pdf_text(files.resume_pdf)
    assert "second version" in text and "first version" not in text
