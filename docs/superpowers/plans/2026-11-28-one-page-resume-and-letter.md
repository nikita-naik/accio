# One-Page Resume and Cover Letter Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The pipeline produces a one-page resume in the owner's layout and a one-page cover letter in their voice, with gaps summarised in the message.

**Architecture:** The resume becomes structured data (`ResumeDocument`) that starts from a local baseline and is edited per role by a strict tool call. A new layout engine draws it with its own word wrapping, so the same code that draws a line also reports page count and short last lines; tailoring feeds that report back to the model in a bounded loop. The cover letter gets voice samples and the same one-page check. The message swaps its gap list for a model-written summary.

**Tech Stack:** Python 3.14, fpdf2, fontTools (already installed with fpdf2), pypdf (tests), anthropic, pytest.

**Spec:** `docs/superpowers/specs/2026-11-28-one-page-resume-and-letter-design.md`

## Global Constraints

- Resume: A4, 0.4in (28.8pt) margins, body 10.5pt, line height 1.32, name +3.5pt, section headings +1.5pt with a dotted rule beneath, bullet dot at 12pt indent, bullet text at 26pt. Body may step down in 0.1pt steps to 10.0pt, never lower.
- Cover letter: A4, 0.8in (57.6pt) margins, 11pt, line height 1.45, may step down to 10.5pt. Bold subject line, "Dear Hiring Team,", "Best regards," then the name.
- One font family, Manrope: regular, bold, and an 11-degree slanted regular for dates. Bullets use Manrope's own `•`.
- A resume line is "short" when its last line is under 60% of the available width. At most 3 fit rounds.
- `[GAP...]` markers and unfilled `[Placeholder]` tokens render bold in red (170, 0, 0) in both PDFs. Gap matching uses the existing shared `GAP_PATTERN`.
- Roles stay newest first. Dates, employers and education are never changed by tailoring. A title is one of the role's `title_options`, or a new one that the message marks "new".
- Every generation and revision prompt carries `ANTI_FABRICATION_INSTRUCTION`. Structured output uses the strict tool pattern: `"strict": True`, `"additionalProperties": False` on every object, `tool_choice={"type": "auto"}`, and a prompt line telling the model to call the tool.
- No test may call the Anthropic API, run `osascript`, read the Messages database, or write under the real `~/Pictures`. Each new real-call default gets a block in `tests/conftest.py` and a test proving it fires.
- PDFs already rendered are never overwritten (existing `vN` folder rule). Filenames stay exactly `resume.pdf` and `cover_letter.pdf`.
- Message text is never truncated.

## Review Focus

1. A baseline role with one bullet, or a resume with no gaps and no short lines: the fit loop makes no model call and returns the document unchanged. Pinned in Task 4.
2. The model keeps returning an over-long resume: the loop stops after 3 rounds, the best attempt (fewest pages, then fewest short lines) is kept, and `layout_notes` says what is still off. Pinned in Task 4.
3. The model changes a date, drops a role, or reorders roles: the change is rejected and the baseline's value kept. Pinned in Task 4.
4. A very long single word or URL in a bullet, and a bullet exactly one line long: layout neither loops nor reports a one-line bullet as short unless it is under 60%. Pinned in Task 3.
5. The summary call fails or returns nothing: the message still has an accurate, untruncated "Needs your attention" line built from counts. Pinned in Task 6.

---

### Task 1: Resume data model and baseline file

**Files:**
- Create: `src/accio/resume_model.py`, `tests/test_resume_model.py`, `data/.example/baseline-resume.json`

**Interfaces:**
- Produces (all frozen dataclasses):
  - `SkillLine(label: str, text: str)`
  - `ResumeEntry(heading: str, title: str, title_options: list[str], date_lines: list[str], bullets: list[str])` where `heading` is the employer or school
  - `ResumeDocument(name: str, link: str, contact: list[str], tldr: str, skills: list[SkillLine], experience: list[ResumeEntry], education: list[ResumeEntry])`
  - `resume_to_dict(doc) -> dict`, `resume_from_dict(data) -> ResumeDocument`, `load_baseline(path: Path) -> ResumeDocument`
  - `resume_to_text(doc) -> str`: plain text, one item per line, used in prompts and for gap finding
  - `changed_titles(baseline, doc) -> list[tuple[str, str, bool]]`: `(heading, title, is_new)` for each experience entry whose title differs from the baseline's, `is_new` when it is not in that role's `title_options`

- [ ] **Step 1: Write the failing tests**

```python
def test_resume_round_trips_through_dict():
    assert resume_from_dict(resume_to_dict(_doc())) == _doc()

def test_load_baseline_reads_the_example_file():
    doc = load_baseline(Path("data/.example/baseline-resume.json"))
    assert doc.name and doc.experience and doc.experience[0].title in doc.experience[0].title_options

def test_load_baseline_names_the_missing_file(tmp_path):
    with pytest.raises(FileNotFoundError, match="baseline-resume.json"):
        load_baseline(tmp_path / "baseline-resume.json")

def test_resume_to_text_contains_every_bullet_and_skill():
    text = resume_to_text(_doc())
    for entry in _doc().experience:
        for bullet in entry.bullets:
            assert bullet in text
    assert "Engagement Ownership: discovery workshops" in text

def test_changed_titles_reports_known_and_new_titles():
    base = _doc()
    known = replace(base.experience[0], title=base.experience[0].title_options[1])
    new = replace(base.experience[1], title="Chief Wizard")
    doc = replace(base, experience=[known, new])
    assert changed_titles(base, doc) == [
        (known.heading, known.title, False), (new.heading, "Chief Wizard", True),
    ]

def test_changed_titles_is_empty_when_nothing_changed():
    assert changed_titles(_doc(), _doc()) == []
```

`_doc()` builds a two-role, one-school document with placeholder content; the first role has two `title_options`.

- [ ] **Step 2:** Run `python -m pytest tests/test_resume_model.py -v`. Expected: FAIL, module not found.
- [ ] **Step 3:** Implement, and write the example file with placeholder content ("Jane Doe", example.com).
- [ ] **Step 4:** Run `python -m pytest -q`. Expected: pass.
- [ ] **Step 5:** Commit: `Add structured resume model and baseline file`.

---

### Task 2: Bundled Manrope fonts

**Files:**
- Create: `scripts/build_fonts.py`, `src/accio/fonts/Manrope-Regular.ttf`, `Manrope-Bold.ttf`, `Manrope-Oblique.ttf`, `src/accio/fonts/OFL.txt`, `tests/test_fonts.py`
- Modify: `pyproject.toml` (package data for `accio/fonts/*`)

**Interfaces:**
- Produces: `accio.fonts_dir() -> Path` in `src/accio/__init__.py`.

`scripts/build_fonts.py` documents how the three files are made, so they can be regenerated: download the variable font from the Google Fonts repository (`ofl/manrope/Manrope[wght].ttf`), instantiate weight 400 and 700 with `fontTools.varLib.instancer`, and produce the oblique by shearing every glyph of the regular by `tan(11°)` (simple glyph coordinates `x += y * slant`; composite component offsets likewise), then `recalcBounds`. Set each file's family and full name records to match its style. The generated files are committed with the licence text.

- [ ] **Step 1: Write the failing tests**

```python
@pytest.mark.parametrize("name", ["Manrope-Regular.ttf", "Manrope-Bold.ttf", "Manrope-Oblique.ttf"])
def test_bundled_font_has_the_characters_the_resume_needs(name):
    cmap = TTFont(str(fonts_dir() / name)).getBestCmap()
    for ch in "•→—–’‘“”é&|":
        assert ord(ch) in cmap, ch

def test_licence_ships_with_the_fonts():
    assert "SIL Open Font License" in (fonts_dir() / "OFL.txt").read_text()

def test_oblique_is_slanted_relative_to_regular():
    regular = TTFont(str(fonts_dir() / "Manrope-Regular.ttf"))["glyf"]["l"]
    oblique = TTFont(str(fonts_dir() / "Manrope-Oblique.ttf"))["glyf"]["l"]
    assert oblique.xMax > regular.xMax
```

- [ ] **Step 2:** Run `python -m pytest tests/test_fonts.py -v`. Expected: FAIL.
- [ ] **Step 3:** Write the script, run it, commit the outputs, add the package data entry, reinstall with `pip install -e ".[dev]"`.
- [ ] **Step 4:** Run `python -m pytest -q`. Expected: pass.
- [ ] **Step 5:** Commit: `Bundle Manrope with a generated oblique`.

---

### Task 3: Layout engine

**Files:**
- Modify: `src/accio/pdf_render.py` (the Markdown renderer is replaced), `tests/test_pdf_render.py`

**Interfaces:**
- Consumes: `ResumeDocument` (Task 1), `fonts_dir()` (Task 2).
- Keeps unchanged: `MaterialFiles`, `GAP_PATTERN`, `find_gaps`, `find_placeholders`, `normalize_text`, `outbox_folder`. `unrenderable_characters` now checks against Manrope.
- Produces:
  - `ShortLine(section: str, entry_index: int, item_index: int, last_line: str, fill: float)` with `section` one of `"tldr"`, `"skills"`, `"experience"`, `"education"`
  - `LayoutReport(pages: int, body_size: float, short_lines: list[ShortLine])`
  - `layout_resume(doc: ResumeDocument, body_size: float = 10.5, path: Path | None = None) -> LayoutReport`: lays out at exactly that size; writes the PDF when `path` is given
  - `fit_resume(doc: ResumeDocument, path: Path | None = None) -> LayoutReport`: the largest size from 10.5 down to 10.0 in 0.1 steps that gives one page; if none does, the 10.0 result
  - `layout_cover_letter(subject: str, body: str, name: str, body_size: float = 11.0, path: Path | None = None) -> LayoutReport` and `fit_cover_letter(...)` stepping 11.0 to 10.5; `short_lines` is always empty for letters
  - `render_material_files(resume: ResumeDocument, cover_letter_subject: str, cover_letter_body: str, pick_folder: Path) -> MaterialFiles`: a new `vN` folder, both files written with the fitted sizes
- `pdf_render.py` no longer imports `accio.tailoring`.

The engine wraps text itself: split each item into styled runs (bold label, plain text, red attention marker), measure words with the font and size they will be drawn in, break greedily, and draw line by line. The last line's measured width over the available width is `fill`. A word wider than the line is placed alone on its own line. A one-line item is reported short only if under 60%. The TL;DR is one item; each skills line and each bullet is one item; role headings and date lines are never reported.

- [ ] **Step 1: Write the failing tests**

```python
def test_resume_pdf_has_every_part_in_order(tmp_path):
    report = layout_resume(_doc(), path=tmp_path / "r.pdf")
    text = _pdf_text(tmp_path / "r.pdf")
    order = ["Jane Doe", "TL;DR", "Key Skills", "Work Experience", "Education"]
    assert [text.index(part) for part in order] == sorted(text.index(part) for part in order)
    assert report.pages == 1

def test_resume_uses_only_manrope(tmp_path):
    layout_resume(_doc(), path=tmp_path / "r.pdf")
    assert all("Manrope" in name for name in _font_names(tmp_path / "r.pdf"))

def test_page_is_a4_with_narrow_margins(tmp_path):
    layout_resume(_doc(), path=tmp_path / "r.pdf")
    page = PdfReader(str(tmp_path / "r.pdf")).pages[0]
    assert (round(float(page.mediabox.width)), round(float(page.mediabox.height))) == (595, 842)

def test_short_last_line_is_reported_with_its_location():
    doc = _doc_with_bullet("word " * 21 + "tail")       # wraps, leaving one word on the last line
    short = layout_resume(doc).short_lines
    assert [(s.section, s.entry_index, s.item_index) for s in short] == [("experience", 0, 0)]
    assert short[0].last_line == "tail" and short[0].fill < 0.6

def test_full_last_line_is_not_reported():
    assert layout_resume(_doc_with_bullet("word " * 19)).short_lines == []

def test_one_line_bullet_over_sixty_percent_is_not_short():
    assert layout_resume(_doc_with_bullet("word " * 14)).short_lines == []

def test_overlong_word_gets_its_own_line_and_layout_terminates():
    report = layout_resume(_doc_with_bullet("see https://example.com/" + "a" * 400 + " end"))
    assert report.pages >= 1

def test_measured_lines_match_drawn_lines(tmp_path):
    doc = _doc_with_bullet("word " * 21 + "tail")
    report = layout_resume(doc, path=tmp_path / "r.pdf")
    assert report.short_lines[0].last_line in [line.strip() for line in _pdf_text(tmp_path / "r.pdf").splitlines()]

def test_fit_resume_steps_down_until_one_page():
    report = fit_resume(_doc_that_needs_a_smaller_size())
    assert report.pages == 1 and 10.0 <= report.body_size < 10.5

def test_fit_resume_never_goes_below_ten_points():
    report = fit_resume(_doc_with_many_bullets(80))
    assert report.body_size == 10.0 and report.pages > 1

def test_gap_marker_is_kept_in_the_pdf(tmp_path):
    layout_resume(_doc_with_bullet("Led it [GAP: team size]"), path=tmp_path / "r.pdf")
    assert "[GAP: team size]" in _pdf_text(tmp_path / "r.pdf")

def test_cover_letter_has_subject_greeting_body_and_sign_off(tmp_path):
    report = layout_cover_letter("Subject: Application for X", "First para.\n\nSecond para.", "Jane Doe", path=tmp_path / "c.pdf")
    text = _pdf_text(tmp_path / "c.pdf")
    for part in ["Subject: Application for X", "Dear Hiring Team,", "First para.", "Second para.", "Best regards,", "Jane Doe"]:
        assert part in text
    assert report.pages == 1 and report.short_lines == []

def test_render_material_files_writes_a_new_version_each_time(tmp_path):
    first = render_material_files(_doc(), "Subject: X", "Body.", tmp_path / "pick")
    second = render_material_files(_doc(), "Subject: X", "Body.", tmp_path / "pick")
    assert first != second and Path(first.resume_pdf).name == "resume.pdf" and Path(second.cover_letter_pdf).name == "cover_letter.pdf"
```

Existing tests for `find_gaps`, `find_placeholders`, `normalize_text` and `outbox_folder` stay. Tests of the removed Markdown renderer are deleted.

- [ ] **Step 2:** Run `python -m pytest tests/test_pdf_render.py -v`. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Render the example baseline to the scratch folder, convert to an image with `sips`, and compare by eye against `data/previews/databricks-resume-preview.pdf`: same heading rules, two-column role lines, slanted dates, bullet indents. Note the result in the report.
- [ ] **Step 5:** Run `python -m pytest -q`. Other modules will fail to import until Task 5; run `python -m pytest tests/test_pdf_render.py tests/test_resume_model.py tests/test_fonts.py -q` and expect pass.
- [ ] **Step 6:** Commit: `Replace Markdown rendering with the owner's resume layout`.

---

### Task 4: Structured resume tailoring and the fit loop

**Files:**
- Modify: `src/accio/tailoring.py`, `tests/test_tailoring.py`, `tests/conftest.py`

**Interfaces:**
- Consumes: Task 1 and Task 3.
- Produces:
  - `RESUME_TOOL: dict`: strict tool `write_resume` whose input has `tldr`, `skills` (array of `{label, text}`), `experience` (array of `{title, bullets}`, same length and order as the baseline), `education` (array of `{bullets}`)
  - `generate_resume(posting, baseline: ResumeDocument, resume_archive: str, api_call=None) -> ResumeDocument`
  - `apply_resume_edit(baseline: ResumeDocument, tool_input: dict) -> ResumeDocument`: builds the document from the baseline plus the model's fields. Name, link, contact, headings, date lines and education headings always come from the baseline. If `experience` or `education` has a different length than the baseline, raise `ValueError`.
  - `fit_resume_to_page(doc, posting, resume_archive, api_call=None, layout=fit_resume, max_rounds: int = 3) -> tuple[ResumeDocument, list[str]]`: returns the document and `layout_notes` (empty when it fits and has no short lines)
  - `revise_resume(posting, baseline, resume_archive, previous: ResumeDocument, feedback: str, api_call=None) -> ResumeDocument`: same tool, with the previous version and the feedback in the prompt
  - `_default_resume_api_call(system, prompt) -> object`: `TAILORING_MODEL`, `max_tokens=16000`, `tools=[RESUME_TOOL]`, `tool_choice={"type": "auto"}`

Fit loop rules: call `layout(doc)`; if one page and no short lines, stop. Otherwise send the model the current document and a list of what is wrong, by location ("experience 1, bullet 3 ends with only: 'days to 10 minutes'", "the resume runs to 2 pages; cut about N lines"), with the instruction to extend each short item with relevant, supported detail or tighten it, change nothing else, and call the tool. Keep the best attempt seen (fewest pages, then fewest short lines). After `max_rounds`, return the best with notes such as `"resume still runs to 2 pages"` and `"2 lines still end short"`.

- [ ] **Step 1: Write the failing tests**

```python
def test_resume_tool_is_strict_everywhere():
    assert RESUME_TOOL["strict"] is True
    assert _all_objects_forbid_extra_properties(RESUME_TOOL["input_schema"])

def test_default_resume_api_call_uses_auto_tool_choice(monkeypatch): ...
    # stub anthropic via sys.modules as the existing classification test does; assert tool_choice == {"type": "auto"}, tools == [RESUME_TOOL]

def test_generate_resume_keeps_identity_and_dates_from_the_baseline():
    response = _tool_response({"tldr": "New tldr", "skills": [{"label": "A", "text": "b"}],
        "experience": [{"title": base.experience[0].title_options[1], "bullets": ["x"]}, {"title": base.experience[1].title, "bullets": ["y"]}],
        "education": [{"bullets": []}]})
    doc = generate_resume(_posting(), base, "archive", api_call=lambda s, p: response)
    assert (doc.name, doc.contact, doc.link) == (base.name, base.contact, base.link)
    assert [e.date_lines for e in doc.experience] == [e.date_lines for e in base.experience]
    assert [e.heading for e in doc.experience] == [e.heading for e in base.experience]
    assert doc.tldr == "New tldr" and doc.experience[0].bullets == ["x"]

def test_apply_resume_edit_rejects_a_dropped_role():
    with pytest.raises(ValueError):
        apply_resume_edit(base, {"tldr": "t", "skills": [], "experience": [{"title": "T", "bullets": []}], "education": [{"bullets": []}]})

def test_resume_prompt_carries_baseline_posting_titles_and_anti_fabrication():
    prompt = build_resume_prompt(_posting(), base, "ARCHIVE-TEXT")
    assert ANTI_FABRICATION_INSTRUCTION in prompt and "ARCHIVE-TEXT" in prompt
    assert base.experience[0].title_options[1] in prompt and base.experience[0].bullets[0] in prompt

def test_fit_loop_makes_no_call_when_layout_is_clean():
    doc, notes = fit_resume_to_page(base, _posting(), "archive", api_call=_must_not_be_called, layout=lambda d: LayoutReport(1, 10.5, []))
    assert doc == base and notes == []

def test_fit_loop_sends_the_short_lines_and_accepts_the_fix():
    reports = iter([LayoutReport(1, 10.5, [ShortLine("experience", 0, 0, "tail", 0.1)]), LayoutReport(1, 10.5, [])])
    prompts = []
    def api_call(system, prompt):
        prompts.append(prompt)
        return _tool_response(_edit_with_first_bullet("longer bullet"))
    doc, notes = fit_resume_to_page(base, _posting(), "archive", api_call=api_call, layout=lambda d: next(reports))
    assert "tail" in prompts[0] and doc.experience[0].bullets[0] == "longer bullet" and notes == []

def test_fit_loop_stops_after_three_rounds_and_keeps_the_best_attempt():
    reports = iter([LayoutReport(3, 10.0, []), LayoutReport(2, 10.0, []), LayoutReport(3, 10.0, []), LayoutReport(2, 10.0, [ShortLine("skills", 0, 0, "x", 0.1)])])
    calls = []
    def api_call(system, prompt):
        calls.append(1)
        return _tool_response(_edit_with_first_bullet(f"attempt {len(calls)}"))
    doc, notes = fit_resume_to_page(base, _posting(), "archive", api_call=api_call, layout=lambda d: next(reports))
    assert len(calls) == 3 and doc.experience[0].bullets[0] == "attempt 1"
    assert notes == ["resume still runs to 2 pages"]

def test_revise_resume_prompt_has_previous_version_and_feedback(): ...
    # capture the prompt; assert the previous TL;DR text, the feedback string and ANTI_FABRICATION_INSTRUCTION are in it

def test_conftest_blocks_real_resume_api_call():
    with pytest.raises(RuntimeError, match="real Anthropic API call"):
        tailoring._default_resume_api_call("s", "p")
```

- [ ] **Step 2:** Run `python -m pytest tests/test_tailoring.py -v`. Expected: FAIL.
- [ ] **Step 3:** Implement; add the conftest block. The old text-based `generate_resume`, `build_resume_prompt` and `revise_resume` are replaced, and their tests rewritten or removed.
- [ ] **Step 4:** Run `python -m pytest tests/test_tailoring.py -q`. Expected: pass.
- [ ] **Step 5:** Commit: `Tailor a structured resume and fit it to one page`.

---

### Task 5: Cover letter voice, materials, and saved state

**Files:**
- Modify: `src/accio/tailoring.py`, `src/accio/messaging_state.py`, `src/accio/pipeline.py`, their tests
- Create: `data/.example/voice-samples/example-letter.md`

**Interfaces:**
- Produces:
  - `TailoredMaterials(resume: ResumeDocument, cover_letter_subject: str, cover_letter_text: str, question_answers: list[tuple[str, str]], attention_summary: str = "", layout_notes: list[str] = [])` (frozen; `layout_notes` via `field(default_factory=list)`), with a read-only property `resume_text` returning `resume_to_text(self.resume)`
  - `load_voice_samples(directory: Path) -> list[str]`: the text of every `.md` and `.txt` file, sorted by name; an empty or missing directory gives `[]`
  - `generate_cover_letter(posting, resume_archive, answers_archive, resume: ResumeDocument, voice_samples: list[str], api_call=None) -> str` returning the body only (no subject, greeting or sign-off)
  - `fit_cover_letter_to_page(body, subject, name, posting, voice_samples, api_call=None, layout=fit_cover_letter, max_rounds: int = 3) -> tuple[str, list[str]]`
  - `cover_letter_subject(posting) -> str`: `"Subject: Application for the <title> role at <company>"`
  - `revise_cover_letter(...)` gains `voice_samples` and takes `resume: ResumeDocument`
  - `tailor_top_pick(top_pick, resume_archive_path, answers_archive_path, baseline_path: Path, voice_samples_dir: Path, resume_api_call=None, cover_letter_api_call=None, answers_api_call=None, summary_api_call=None) -> TailoredMaterials`: generate resume, fit it, generate letter, fit it, answers as today, then the attention summary (Task 6 supplies `summarize_attention`; until then pass `""`)
- State: `_materials_to_dict`/`_materials_from_dict` carry the structured resume, the subject, the summary and the notes. A saved file whose materials have no `"resume"` key makes `load_state` raise `ValueError` with the message `"<path> was written by an older version and cannot be read. Move it aside (for example to <path>.old) and run again."`
- `pipeline.py` prints `materials.resume_text` and the letter as before, and gains `--baseline` (default `data/baseline-resume.json`) and `--voice-samples` (default `data/voice-samples`).

The letter prompt gives the voice samples under a heading saying they are examples of how the owner writes, and instructs: write in this voice; do not reuse sentences from the samples; open differently from every sample; first person; British spelling; short paragraphs each making one point; concrete numbers from the resume; 300 to 350 words; no greeting or sign-off; `ANTI_FABRICATION_INSTRUCTION`.

- [ ] **Step 1: Write the failing tests**

```python
def test_load_voice_samples_reads_text_files_in_name_order(tmp_path):
    (tmp_path / "b.md").write_text("second"); (tmp_path / "a.txt").write_text("first"); (tmp_path / "c.pdf").write_bytes(b"x")
    assert load_voice_samples(tmp_path) == ["first", "second"]

def test_load_voice_samples_is_empty_for_a_missing_folder(tmp_path):
    assert load_voice_samples(tmp_path / "none") == []

def test_cover_letter_prompt_includes_samples_and_voice_rules():
    prompt = build_cover_letter_prompt(_posting(), "archive", "answers", base, ["MY-OLD-LETTER"])
    assert "MY-OLD-LETTER" in prompt and "do not reuse sentences" in prompt.lower()
    assert "British spelling" in prompt and ANTI_FABRICATION_INSTRUCTION in prompt

def test_cover_letter_subject_names_role_and_company():
    assert cover_letter_subject(_posting()) == "Subject: Application for the Solutions Architect role at Anthropic"

def test_letter_fit_loop_asks_for_a_shorter_letter_when_over_a_page():
    reports = iter([LayoutReport(2, 10.5, []), LayoutReport(1, 11.0, [])])
    prompts = []
    def api_call(system, prompt):
        prompts.append(prompt); return _text_response("shorter body")
    body, notes = fit_cover_letter_to_page("long body", "Subject: X", "Jane Doe", _posting(), [], api_call=api_call, layout=lambda *a, **k: next(reports))
    assert body == "shorter body" and notes == [] and "one page" in prompts[0]

def test_tailor_top_pick_returns_structured_materials(tmp_path, monkeypatch): ...
    # baseline and archives written to tmp_path; fake api calls; layout functions patched to clean reports;
    # assert materials.resume.name == baseline name, materials.cover_letter_subject startswith "Subject: Application for the",
    # materials.resume_text contains the first bullet

def test_materials_round_trip_through_saved_state(tmp_path): ...
    # save a state whose pending materials have layout_notes and a summary; load; assert equal

def test_state_from_an_older_version_fails_with_instructions(tmp_path):
    path = tmp_path / "state.json"
    path.write_text(json.dumps({"pending": {"posting": _posting_dict(), "materials": {"resume_text": "old", "cover_letter_text": "old", "question_answers": []},
        "remaining_pool": [], "kind": "top_pick", "sent_at": "2026-11-28T00:00:00+00:00"}, "backlog": [], "queued_offers": [], "last_checked_at": None}))
    with pytest.raises(ValueError, match="older version.*Move it aside"):
        load_state(path)
```

Every existing test that builds `TailoredMaterials(resume_text=..., ...)` is updated to the new constructor through one shared helper per test file.

- [ ] **Step 2:** Run `python -m pytest tests/test_tailoring.py tests/test_messaging_state.py -v`. Expected: FAIL.
- [ ] **Step 3:** Implement. `messaging.py` call sites that construct `TailoredMaterials` or call `render_material_files` are updated just enough to import and pass their existing tests; behaviour changes are Task 6.
- [ ] **Step 4:** Run `python -m pytest -q -W error`. Expected: the whole suite passes.
- [ ] **Step 5:** Commit: `Write cover letters in the owner's voice and carry structured materials`.

---

### Task 6: The message, edits, and command-line options

**Files:**
- Modify: `src/accio/tailoring.py` (summary), `src/accio/messaging.py`, `tests/test_tailoring.py`, `tests/test_messaging.py`, `tests/conftest.py`, `README.md`

**Interfaces:**
- Produces:
  - `attention_facts(materials) -> dict`: `{"gaps": {"resume": [...], "cover letter": [...], "answers": [...]}, "placeholders": [...], "unprintable": [...], "layout_notes": [...]}`
  - `summarize_attention(facts: dict, api_call=None) -> str`: one or two sentences from `CLASSIFICATION_MODEL`-class model via `_default_summary_api_call`; returns `""` when there is nothing to report, without calling the model
  - `fallback_attention_summary(facts) -> str`: counts only, for example `"7 gaps in the resume and 4 in the cover letter; 3 unfilled placeholders."`
  - Message block: `"Needs your attention (<n> gaps): <summary>"`, or with no gaps but other items `"Needs your attention: <summary>"`; omitted when there is nothing. `<summary>` is `materials.attention_summary`, or the fallback when that is empty.
  - `"Titles used: <heading> as <title>; <heading> as <title> (new)"` block after the attention block, present only when `changed_titles(baseline, resume)` is non-empty
  - `run_send_step` and `run_check_replies_step` gain keyword parameters `baseline_path: Path | None = None` and `voice_samples_dir: Path | None = None` (defaults `data/baseline-resume.json`, `data/voice-samples`); `main()` gains `--baseline` and `--voice-samples`
- An edit to the resume calls `revise_resume` then `fit_resume_to_page`; an edit to the cover letter calls `revise_cover_letter` then `fit_cover_letter_to_page`; either recomputes the summary before resending.
- `_GAP_LINE_LIMIT` and the per-gap list are removed.

- [ ] **Step 1: Write the failing tests**

```python
def test_summarize_attention_makes_no_call_when_nothing_to_report():
    assert summarize_attention(_no_facts(), api_call=_must_not_be_called) == ""

def test_summarize_attention_prompt_lists_every_gap_in_full():
    long_gap = "x" * 300
    prompts = []
    summarize_attention(_facts(resume_gaps=[long_gap]), api_call=lambda s, p: (prompts.append(p), _text_response("Summary."))[1])
    assert long_gap in prompts[0]

def test_fallback_summary_counts_each_kind():
    assert fallback_attention_summary(_facts(resume_gaps=["a", "b"], letter_gaps=["c"], placeholders=["[Email]"])) == \
        "2 gaps in the resume and 1 in the cover letter; 1 unfilled placeholder."

def test_message_shows_summary_and_count_not_a_list():
    materials = _materials_with(resume_gaps=["no Spark", "no Java"], summary="Mostly missing platform experience.")
    message = format_decision_message(_scored(), materials, _baseline())
    assert "Needs your attention (2 gaps): Mostly missing platform experience." in message
    assert "- resume:" not in message

def test_message_uses_fallback_when_summary_is_empty():
    message = format_decision_message(_scored(), _materials_with(resume_gaps=["a"], summary=""), _baseline())
    assert "Needs your attention (1 gap): 1 gap in the resume." in message

def test_message_never_truncates():
    summary = "word " * 200
    assert summary.strip() in format_decision_message(_scored(), _materials_with(resume_gaps=["a"], summary=summary.strip()), _baseline())

def test_message_names_changed_titles_and_marks_new_ones(): ...
    # resume whose first title is a known option and second is new;
    # assert "Titles used: Acme as Solutions Lead; Beta as Chief Wizard (new)" in message

def test_message_has_no_titles_line_when_unchanged():
    assert "Titles used" not in format_decision_message(_scored(), _materials_with(), _baseline())

def test_resume_edit_is_refitted_before_resend(tmp_path, monkeypatch): ...
    # classify -> edit resume; revise_resume and fit_resume_to_page patched to record calls;
    # assert both called in that order and the resent files exist

def test_conftest_blocks_real_summary_api_call():
    with pytest.raises(RuntimeError, match="real Anthropic API call"):
        tailoring._default_summary_api_call("s", "p")

def test_main_passes_baseline_and_voice_samples(monkeypatch): ...
```

The four materials formatters gain a `baseline` parameter. Existing message-layout tests are updated to the new attention block.

- [ ] **Step 2:** Run `python -m pytest tests/test_messaging.py tests/test_tailoring.py -v`. Expected: the new tests FAIL.
- [ ] **Step 3:** Implement; wire `summarize_attention` into `tailor_top_pick`; a failure in the summary call is caught and leaves `attention_summary` empty.
- [ ] **Step 4:** Update `README.md`: the baseline file, the voice-samples folder, the one-page layout, the fonts and their licence, and the two new options.
- [ ] **Step 5:** Run `python -m pytest -q -W error`. Expected: pass.
- [ ] **Step 6:** Commit: `Summarise gaps in the message and refit edited documents`.

---

## After this plan

1. Create the owner's real files, outside git: `data/baseline-resume.json` from their Google Doc, including the title variants recorded in `data/repository-resume.md`, and a file in `data/voice-samples/` from the text of their existing cover letter.
2. Dry run without sending: tailor the Databricks posting from the saved state's posting, render both PDFs to `data/previews/`, and compare with the two approved previews. This costs API calls.
3. With the owner's go-ahead: move `data/messaging_state.json` aside (it is in the old format) and run `python -m accio.messaging send`.
