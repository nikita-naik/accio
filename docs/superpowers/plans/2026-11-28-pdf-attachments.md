# PDF Attachments and a Readable Message: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every approval message becomes a short text plus `resume.pdf` and `cover_letter.pdf` attachments, with gaps called out.

**Architecture:** A new `pdf_render.py` turns the model's Markdown-style text into PDFs under a per-pick folder in `~/Pictures/accio-outbox/`. `messaging.py` gains a file-send seam next to the existing text-send seam, new short message formatters, and one helper that sends text then both files. The state dataclasses carry the PDF paths.

**Tech Stack:** Python 3.14, `fpdf2` (PDF writing), `pypdf` (dev only, reading PDFs back in tests), `osascript`/Messages.app, pytest.

**Spec:** `docs/superpowers/specs/2026-11-28-pdf-attachments-design.md`

## Global Constraints

- Attachment filenames are exactly `resume.pdf` and `cover_letter.pdf`.
- Outgoing PDFs live under `~/Pictures/accio-outbox/` by default. Verified live: Messages silently drops scripted attachments sent from the repo's `data/` folder and delivers them from under `~/Pictures`.
- A successful `osascript` exit is not proof of delivery.
- No test may run real `osascript`, read the real `chat.db`, call the Anthropic API, or write under the real `~/Pictures`. `tests/conftest.py` enforces this structurally; every new real-world default added by this plan gets a backstop there and a test proving it fires.
- Every `[GAP...]` marker in the text must appear in the PDF and in the message's gap list. A PDF's content must be the text held in `materials`, nothing else.
- Existing behaviour approved in the messaging plan must not change: no send while a decision is pending, user backlog requests before same-day offers, a pending decision is recorded only after its message is sent, the watermark is saved even when a later step fails.
- Injectable seams keep the existing style: an optional callable parameter defaulting to a module-level `_default_*` function.

## Review Focus

1. Text containing characters the font lacks (emoji, CJK): the PDF still renders and the rest of the text is intact. Pinned in Task 1.
2. A company or title containing `/`, `:`, quotes or leading dots: the folder name is safe and the files are still named exactly `resume.pdf` and `cover_letter.pdf`. Pinned in Task 1.
3. A resume long enough to need several pages: every line is present in the PDF. Pinned in Task 1.
4. A state file written before this change, and a backlog entry with no PDF paths: state loads, and the entry gets PDFs rendered when it is resurfaced. Pinned in Tasks 2 and 5.
5. An edit to the cover letter: both files are resent, `resume.pdf`'s content is unchanged, and a later approval records paths to files that exist. Pinned in Task 5.

---

### Task 1: PDF rendering

**Files:**
- Create: `src/accio/pdf_render.py`
- Test: `tests/test_pdf_render.py`
- Modify: `pyproject.toml` (add `fpdf2>=2.8` to `dependencies`, `pypdf>=5.0` to the `dev` extra)

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) class MaterialFiles: resume_pdf: str; cover_letter_pdf: str` (absolute paths as strings)
  - `find_gaps(text: str) -> list[str]`: the inner text of each `[GAP...]` marker, in order, e.g. `"[GAP: no Spark experience in archive]"` gives `"no Spark experience in archive"`; a bare `[GAP]` gives `"unspecified"`.
  - `outbox_folder(outbox_dir: Path, posting: JobPosting, now: str) -> Path`: `outbox_dir / "<YYYY-MM-DD>-<company-slug>-<title-slug>"`, date taken from the first 10 characters of `now`; slugs are lowercase, runs of anything outside `a-z0-9` become one `-`, trimmed of `-`, each capped at 40 characters, `"untitled"` if empty.
  - `render_material_files(materials: TailoredMaterials, folder: Path) -> MaterialFiles`: creates `folder`, writes `resume.pdf` and `cover_letter.pdf` into it (overwriting), returns their absolute paths.

Layout decisions: US Letter, 0.75in margins, Arial from `/System/Library/Fonts/Supplemental/` (`Arial.ttf`, `Arial Bold.ttf`, `Arial Italic.ttf`, `Arial Bold Italic.ttf`) registered as a Unicode font. Markdown subset: `#`/`##`/`###` headings, `-`/`*` bullets, `**bold**`, `*italic*`, blank-line paragraph breaks, `---` as a thin rule. `[GAP...]` markers render in bold on a yellow highlight. A character the font cannot draw is replaced with `?` rather than raising.

- [ ] **Step 1: Write the failing tests**

```python
from pypdf import PdfReader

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

def test_render_material_files_writes_exactly_named_pdfs(tmp_path):
    files = render_material_files(_materials(), tmp_path / "pick")
    assert Path(files.resume_pdf).name == "resume.pdf"
    assert Path(files.cover_letter_pdf).name == "cover_letter.pdf"
    assert Path(files.resume_pdf).read_bytes().startswith(b"%PDF")

def test_rendered_resume_keeps_text_and_gap_markers_and_drops_markdown_symbols(tmp_path):
    materials = TailoredMaterials(
        resume_text="# Jane Doe\n\n## Experience\n- Led **platform** work\n- [GAP: no Spark experience in archive]",
        cover_letter_text="Dear team,\n\nHello.", question_answers=[],
    )
    text = _pdf_text(render_material_files(materials, tmp_path / "p").resume_pdf)
    assert "Jane Doe" in text and "Led platform work" in text
    assert "[GAP: no Spark experience in archive]" in text
    assert "**" not in text and "#" not in text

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
    assert "second version" in _pdf_text(files.resume_pdf)
```

`_posting(company=..., title=...)` and `_materials()` are local helpers in this test file building a `JobPosting` and a `TailoredMaterials`; copy the field values used by the helpers of the same name in `tests/test_messaging.py`.

- [ ] **Step 2:** Run `python -m pytest tests/test_pdf_render.py -v`. Expected: FAIL, `ModuleNotFoundError: No module named 'accio.pdf_render'`.
- [ ] **Step 3:** Add the two dependencies to `pyproject.toml`, run `pip install -e ".[dev]"`, and implement the four names above in `src/accio/pdf_render.py`.
- [ ] **Step 4:** Run `python -m pytest tests/test_pdf_render.py -v`, then `python -m pytest -q`. Expected: all pass.
- [ ] **Step 5:** Open one rendered resume by eye (`open <path>`) and confirm headings, bullets, bold and the yellow gap highlight look right. Note the result in the report.
- [ ] **Step 6:** Commit: `git add pyproject.toml src/accio/pdf_render.py tests/test_pdf_render.py && git commit -m "Add PDF rendering for resume and cover letter"`

---

### Task 2: PDF paths in the saved state

**Files:**
- Modify: `src/accio/messaging_state.py`
- Test: `tests/test_messaging_state.py`

**Interfaces:**
- Consumes: `MaterialFiles` from `accio.pdf_render`.
- Produces: a trailing field `files: MaterialFiles | None = None` on `PendingDecision`, `BacklogEntry` and `ApprovedDecision`, round-tripped by `save_state`/`load_state`. A state file with no `files` key loads with `files=None`.

- [ ] **Step 1: Write the failing tests**

```python
def test_material_files_round_trip_on_pending_backlog_and_approved(tmp_path):
    files = MaterialFiles(resume_pdf="/x/resume.pdf", cover_letter_pdf="/x/cover_letter.pdf")
    state = MessagingState(
        pending=PendingDecision(_posting(), _materials(), [], "top_pick", "2026-11-29T09:00:00+00:00", files=files),
        backlog=[BacklogEntry(_posting("B"), _materials(), "2026-11-28T09:00:00+00:00", files=files)],
        queued_offers=[], last_checked_at=None,
        approved=[ApprovedDecision(_posting("C"), _materials(), "2026-11-28T10:00:00+00:00", files=files)],
    )
    path = tmp_path / "state.json"
    save_state(state, path)
    assert load_state(path) == state

def test_state_written_before_pdf_paths_existed_loads_with_files_none(tmp_path):
    path = tmp_path / "state.json"
    save_state(MessagingState(
        pending=PendingDecision(_posting(), _materials(), [], "top_pick", "2026-11-29T09:00:00+00:00"),
        backlog=[], queued_offers=[], last_checked_at=None,
    ), path)
    data = json.loads(path.read_text())
    data["pending"].pop("files", None)
    path.write_text(json.dumps(data))
    assert load_state(path).pending.files is None
```

- [ ] **Step 2:** Run `python -m pytest tests/test_messaging_state.py -v`. Expected: FAIL, unexpected keyword argument `files`.
- [ ] **Step 3:** Add the field to the three dataclasses and extend their `_to_dict`/`_from_dict` helpers.
- [ ] **Step 4:** Run `python -m pytest -q`. Expected: all pass.
- [ ] **Step 5:** Commit: `git commit -am "Persist PDF paths with pending, backlog and approved decisions"`

---

### Task 3: Sending a file through Messages

**Files:**
- Modify: `src/accio/messaging.py`, `tests/conftest.py`
- Test: `tests/test_messaging.py`

**Interfaces:**
- Produces:
  - `send_attachment(path: str, recipient: str, send_file_call: Callable[[str, str], None] | None = None) -> None`
  - `_default_send_file_call(path: str, recipient: str) -> None`
  - `DEFAULT_OUTBOX_DIR: Path = Path.home() / "Pictures" / "accio-outbox"`

`_default_send_file_call` runs this script through `subprocess.run(["osascript", "-e", script], check=True, capture_output=True, text=True)`. This exact form was verified to deliver on this Mac on 2026-11-28; `path` and `recipient` both go through `_applescript_string_literal`:

```applescript
set theFile to POSIX file <path literal>
tell application "Messages"
    set targetService to id of 1st account whose service type = iMessage
    set theBuddy to participant <recipient literal> of account id targetService
    send theFile to theBuddy
end tell
```

It raises `FileNotFoundError` before calling `osascript` if `path` does not exist.

`tests/conftest.py`: the autouse fixture also replaces `accio.messaging._default_send_file_call` with a function raising `RuntimeError("real osascript/Messages.app file send attempted in tests")`, and sets `accio.messaging.DEFAULT_OUTBOX_DIR` to a `tmp_path`-based folder so no test can write under the real `~/Pictures`.

- [ ] **Step 1: Write the failing tests**

```python
def test_send_attachment_calls_injected_send_file_call():
    captured = []
    messaging.send_attachment("/x/resume.pdf", "user@example.com", send_file_call=lambda p, r: captured.append((p, r)))
    assert captured == [("/x/resume.pdf", "user@example.com")]

def test_default_send_file_call_builds_script_with_escaped_path_and_recipient(tmp_path, monkeypatch):
    pdf = tmp_path / 'we "quote".pdf'
    pdf.write_bytes(b"%PDF-1.4")
    calls = []
    monkeypatch.setattr(messaging.subprocess, "run", lambda argv, **kw: calls.append((argv, kw)))
    _original_default_send_file_call(str(pdf), "user@example.com")
    argv, kwargs = calls[0]
    assert argv[:2] == ["osascript", "-e"]
    assert 'POSIX file "' in argv[2] and 'we \\"quote\\".pdf' in argv[2]
    assert 'participant "user@example.com" of account id targetService' in argv[2]
    assert "send theFile to theBuddy" in argv[2]
    assert kwargs["check"] is True

def test_default_send_file_call_raises_before_osascript_when_file_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(messaging.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(AssertionError("should not run")))
    with pytest.raises(FileNotFoundError):
        _original_default_send_file_call(str(tmp_path / "missing.pdf"), "user@example.com")

def test_conftest_blocks_real_send_file_call():
    with pytest.raises(RuntimeError, match="file send attempted"):
        messaging._default_send_file_call("/x/resume.pdf", "user@example.com")

def test_conftest_redirects_default_outbox_away_from_real_pictures():
    assert Path.home() / "Pictures" not in messaging.DEFAULT_OUTBOX_DIR.parents
```

`_original_default_send_file_call` is imported under that alias at the top of the test module, the same way the file already imports `_original_default_send_call`.

- [ ] **Step 2:** Run `python -m pytest tests/test_messaging.py -v -k "attachment or send_file or outbox"`. Expected: FAIL, `ImportError`.
- [ ] **Step 3:** Implement the three names and extend the conftest fixture.
- [ ] **Step 4:** Run `python -m pytest -q`. Expected: all pass.
- [ ] **Step 5:** Commit: `git add src/accio/messaging.py tests/ && git commit -m "Add file sending through Messages with a test backstop"`

---

### Task 4: The short message text

**Files:**
- Modify: `src/accio/messaging.py`
- Test: `tests/test_messaging.py`

**Interfaces:**
- Consumes: `find_gaps` from `accio.pdf_render`.
- Produces (same names and parameters as today, new output; none of them includes resume or cover-letter text any more):
  - `format_decision_message(scored: ScoredPosting, materials: TailoredMaterials) -> str`
  - `format_backlog_offer_message(scored: ScoredPosting, materials: TailoredMaterials) -> str`
  - `format_backlog_offer_message_from_entry(entry: BacklogEntry) -> str`
  - `format_revision_message(posting: JobPosting, materials: TailoredMaterials, edit_target: str) -> str` (new)
- Removes `_format_materials`.

Exact copy. `format_decision_message`:

```
Today's pick: <title>
<company> · <location>
<url>

Why: <tier>. <reason>

Needs your attention: <n> gap(s) in the resume, <m> in the cover letter
- resume: <gap text>
- cover letter: <gap text>

Your answers to the application questions:
<question>
<answer>

Reply: approve / reject / or tell me what to change
```

- `<tier>` is `scored.relevance_tier`; `<reason>` is the last entry of `scored.reasons` with a leading `relevance (<tier>): ` prefix removed. If `relevance_tier` is `None` the line is `Why: <reason>`; if `reasons` is empty the whole `Why:` block is omitted.
- The "Needs your attention" block is omitted when there are no gaps. A side with zero gaps is left out of the count line (`3 gaps in the resume`). Singular is `1 gap`. Each gap line's text is capped at 120 characters, ending in `…` when cut.
- The answers block is omitted when `question_answers` is empty.
- Blocks are separated by one blank line.

`format_backlog_offer_message`: identical, except the first line is `Also cleared the bar today: <title>` and the last line is `Reply: submit today / hold in backlog / or tell me what to change`.

`format_backlog_offer_message_from_entry`: first line `From your backlog: <title>`, no `Why:` block, last line as for the backlog offer.

`format_revision_message`: first line `Updated <what> for <title> at <company>` where `<what>` is `resume`, `cover letter` or `answers`; then the gap block and answers block by the same rules; then `Reply: approve / reject / or tell me what else to change`.

- [ ] **Step 1: Write the failing tests**

```python
def test_format_decision_message_matches_the_agreed_layout():
    scored = ScoredPosting(posting=_posting(), score=16.0, reasons=["relevance (strong fit): Great match."], relevance_tier="strong fit")
    materials = TailoredMaterials(
        resume_text="A [GAP: no Spark experience] B [GAP: team size unknown]",
        cover_letter_text="C [GAP: why this city]", question_answers=[],
    )
    posting = scored.posting
    assert format_decision_message(scored, materials) == (
        f"Today's pick: {posting.title}\n"
        f"{posting.company} · {posting.location}\n"
        f"{posting.url}\n\n"
        "Why: strong fit. Great match.\n\n"
        "Needs your attention: 2 gaps in the resume, 1 gap in the cover letter\n"
        "- resume: no Spark experience\n"
        "- resume: team size unknown\n"
        "- cover letter: why this city\n\n"
        "Reply: approve / reject / or tell me what to change"
    )

def test_format_decision_message_omits_gap_block_when_there_are_none():
    message = format_decision_message(_scored(), TailoredMaterials("clean", "clean", []))
    assert "Needs your attention" not in message

def test_format_decision_message_never_contains_resume_or_cover_letter_text():
    materials = TailoredMaterials("UNIQUE-RESUME-BODY", "UNIQUE-LETTER-BODY", [])
    message = format_decision_message(_scored(), materials)
    assert "UNIQUE-RESUME-BODY" not in message and "UNIQUE-LETTER-BODY" not in message

def test_format_decision_message_includes_answers_when_present():
    materials = TailoredMaterials("r", "c", [("Why us?", "Because.")])
    message = format_decision_message(_scored(), materials)
    assert "Your answers to the application questions:\nWhy us?\nBecause." in message

def test_format_decision_message_omits_why_block_without_reasons():
    scored = ScoredPosting(posting=_posting(), score=1.0, reasons=[], relevance_tier=None)
    assert "Why:" not in format_decision_message(scored, _materials())

def test_gap_line_is_capped_at_120_characters():
    materials = TailoredMaterials(f"[GAP: {'x' * 300}]", "c", [])
    line = next(l for l in format_decision_message(_scored(), materials).splitlines() if l.startswith("- resume:"))
    assert len(line) == len("- resume: ") + 120 and line.endswith("…")

def test_format_backlog_offer_message_offers_submit_or_hold():
    message = format_backlog_offer_message(_scored(), _materials())
    assert message.startswith("Also cleared the bar today: ")
    assert message.endswith("Reply: submit today / hold in backlog / or tell me what to change")

def test_format_backlog_offer_message_from_entry_has_no_why_block():
    entry = BacklogEntry(posting=_posting("Role B"), materials=_materials(), added_at="2026-11-28T09:00:00+00:00")
    message = format_backlog_offer_message_from_entry(entry)
    assert message.startswith("From your backlog: Role B") and "Why:" not in message

def test_format_revision_message_names_what_changed():
    message = format_revision_message(_posting(), _materials(), "cover_letter")
    assert message.startswith("Updated cover letter for ")
    assert message.endswith("Reply: approve / reject / or tell me what else to change")
```

`_scored()` is a new local helper returning the `scored` value built in the first test. Existing tests that assert the old inline-materials output are updated to the new copy; a test whose only purpose was `_format_materials` is deleted.

- [ ] **Step 2:** Run `python -m pytest tests/test_messaging.py -v -k format_`. Expected: FAIL.
- [ ] **Step 3:** Rewrite the formatters. Call sites in `run_check_replies_step` that used `_format_materials` switch to `format_revision_message`; attachments are wired in Task 5.
- [ ] **Step 4:** Run `python -m pytest -q`. Expected: all pass.
- [ ] **Step 5:** Commit: `git commit -am "Replace inline materials with a short, gap-aware message"`

---

### Task 5: Wire PDFs into the send and reply steps

**Files:**
- Modify: `src/accio/messaging.py`
- Test: `tests/test_messaging.py`

**Interfaces:**
- Consumes: `render_material_files`, `outbox_folder`, `MaterialFiles` (Task 1); the `files` field (Task 2); `send_attachment`, `DEFAULT_OUTBOX_DIR` (Task 3); the formatters (Task 4).
- Produces:
  - `send_materials_message(text: str, files: MaterialFiles, recipient: str, send_call=None, send_file_call=None) -> None`: sends the text, then `resume_pdf`, then `cover_letter_pdf`, in that order.
  - `run_send_step` and `run_check_replies_step` each gain two keyword parameters after the existing ones: `send_file_call: Callable[[str, str], None] | None = None` and `outbox_dir: Path | None = None` (`None` means `DEFAULT_OUTBOX_DIR`, read at call time).
  - `main()` gains `--outbox` (type `Path`, default `None`), passed to both steps as `outbox_dir`.

Rules:
- Every place that today sends a message presenting materials uses `send_materials_message`: the daily pick, the reject-cascade pick, a backlog entry actioned immediately, a promoted backlog request, a promoted same-day offer, and all three edit resends.
- For a newly tailored pick, the folder is `outbox_folder(outbox_dir, posting, now)` and files are rendered before anything is sent.
- An edit re-renders into the folder of the pending decision's existing `files` (so the paths do not change), then resends the text and both files. If the pending decision has no `files`, a folder is created as for a new pick.
- A backlog entry resurfaced with `files=None`, or whose files no longer exist on disk, has its PDFs rendered again from its `materials` before sending.
- `PendingDecision.files` is set whenever a pending decision is recorded. Approve copies it into `ApprovedDecision.files`; hold copies it into `BacklogEntry.files`.
- Ordering is unchanged from today: a pending decision is recorded only after its text and both files have been sent; if a file send raises, the existing failure path applies.
- When `outbox_dir` is not under `~/Pictures`, log one warning that Messages may silently drop the attachments.

- [ ] **Step 1: Write the failing tests**

```python
def _recorder():
    events = []
    return events, (lambda text, recipient: events.append(("text", text))), (lambda path, recipient: events.append(("file", Path(path).name)))

def test_send_materials_message_sends_text_then_resume_then_cover_letter():
    events, send_call, send_file_call = _recorder()
    files = MaterialFiles(resume_pdf="/x/resume.pdf", cover_letter_pdf="/x/cover_letter.pdf")
    messaging.send_materials_message("hello", files, "user@example.com", send_call, send_file_call)
    assert events == [("text", "hello"), ("file", "resume.pdf"), ("file", "cover_letter.pdf")]

def test_run_send_step_sends_pdfs_and_records_their_paths(tmp_path, monkeypatch):
    events, send_call, send_file_call = _recorder()
    monkeypatch.setattr(messaging, "run_pipeline", lambda *a, **k: [_scored()])
    monkeypatch.setattr(messaging, "tailor_top_pick", lambda *a, **k: _materials())
    messaging.run_send_step(
        tmp_path / "t", tmp_path / "l", tmp_path / "p", tmp_path / "r", tmp_path / "a",
        tmp_path / "state.json", "user@example.com",
        send_call=send_call, send_file_call=send_file_call, outbox_dir=tmp_path / "outbox",
        now="2026-11-29T09:00:00+00:00",
    )
    assert [e[0] for e in events] == ["text", "file", "file"]
    files = load_state(tmp_path / "state.json").pending.files
    assert Path(files.resume_pdf).exists() and Path(files.cover_letter_pdf).exists()
    assert Path(files.resume_pdf).parent.parent == tmp_path / "outbox"

def test_run_send_step_records_nothing_pending_when_a_file_send_fails(tmp_path, monkeypatch):
    monkeypatch.setattr(messaging, "run_pipeline", lambda *a, **k: [_scored()])
    monkeypatch.setattr(messaging, "tailor_top_pick", lambda *a, **k: _materials())
    def failing(path, recipient):
        raise RuntimeError("messages unavailable")
    with pytest.raises(RuntimeError):
        messaging.run_send_step(
            tmp_path / "t", tmp_path / "l", tmp_path / "p", tmp_path / "r", tmp_path / "a",
            tmp_path / "state.json", "user@example.com",
            send_call=lambda t, r: None, send_file_call=failing, outbox_dir=tmp_path / "outbox",
        )
    assert load_state(tmp_path / "state.json").pending is None

def test_cover_letter_edit_resends_both_files_and_leaves_resume_content_unchanged(tmp_path, monkeypatch):
    state_path, files = _save_pending_with_rendered_files(tmp_path)
    resume_before = _pdf_text(files.resume_pdf)
    events, send_call, send_file_call = _recorder()
    monkeypatch.setattr(messaging, "classify_reply", lambda *a, **k: {"category": "edit", "edit_target": "cover_letter", "feedback": "shorter", "backlog_index": -1})
    monkeypatch.setattr(messaging, "revise_cover_letter", lambda *a, **k: "REVISED LETTER")
    _write_archives(tmp_path)
    messaging.run_check_replies_step(
        state_path, tmp_path / "resume.md", tmp_path / "answers.md", "user@example.com",
        query_call=_one_reply("shorter please"), send_call=send_call, send_file_call=send_file_call,
        outbox_dir=tmp_path / "outbox", now="2026-11-29T10:00:00+00:00",
    )
    assert [e[0] for e in events] == ["text", "file", "file"]
    after = load_state(state_path).pending.files
    assert after == files
    assert _pdf_text(after.resume_pdf) == resume_before
    assert "REVISED LETTER" in _pdf_text(after.cover_letter_pdf)

def test_approve_records_paths_to_pdfs_that_exist(tmp_path, monkeypatch):
    state_path, files = _save_pending_with_rendered_files(tmp_path)
    monkeypatch.setattr(messaging, "classify_reply", lambda *a, **k: {"category": "approve", "edit_target": "", "feedback": "", "backlog_index": -1})
    messaging.run_check_replies_step(
        state_path, tmp_path / "resume.md", tmp_path / "answers.md", "user@example.com",
        query_call=_one_reply("yes"), send_call=lambda t, r: None, send_file_call=lambda p, r: None,
        outbox_dir=tmp_path / "outbox", now="2026-11-29T10:00:00+00:00",
    )
    approved = load_state(state_path).approved[-1]
    assert approved.files == files and Path(approved.files.resume_pdf).exists()

def test_hold_carries_pdf_paths_into_the_backlog(tmp_path, monkeypatch): ...
    # pending kind "backlog_offer" with files; classify -> "hold"; assert state.backlog[-1].files == files

def test_backlog_entry_without_files_gets_pdfs_rendered_when_resurfaced(tmp_path, monkeypatch): ...
    # nothing pending, one BacklogEntry(files=None); classify -> backlog_reference index 0;
    # assert events are text, file, file and state.pending.files paths exist

def test_reject_cascade_sends_pdfs_for_the_next_candidate(tmp_path, monkeypatch): ...
    # pending with one remaining_pool entry; classify -> reject; tailor_top_pick patched;
    # assert events are text, file, file and pending.files folder name contains the next candidate's title slug

def test_main_passes_outbox_to_both_steps(monkeypatch): ...
    # sys.argv [..., "send", "--outbox", "/tmp/o"]; assert captured kwargs["outbox_dir"] == Path("/tmp/o"); same for check-replies
```

The three-dot tests are specified by their comment; the implementer writes them in the style of the complete ones. `_save_pending_with_rendered_files(tmp_path)` saves a state whose pending decision has files rendered by `render_material_files` under `tmp_path / "outbox"` and returns `(state_path, files)`. `_one_reply(text)` returns a `query_call` yielding one row dated after the pending `sent_at`, shaped like the rows existing tests pass. `_write_archives` creates the two archive files the edit path reads. `_pdf_text` is as in Task 1. Existing tests that count sends are updated for the two extra file sends.

- [ ] **Step 2:** Run `python -m pytest tests/test_messaging.py -v`. Expected: the new tests FAIL.
- [ ] **Step 3:** Implement `send_materials_message`, the new parameters, the rules above, and `--outbox`.
- [ ] **Step 4:** Run `python -m pytest -q`. Expected: all pass, and nothing is created under the real `~/Pictures` (check `ls ~/Pictures/accio-outbox` is unchanged).
- [ ] **Step 5:** Update `README.md`: the messaging section describes the PDF attachments, the `~/Pictures/accio-outbox/` folder and why it must be under `~/Pictures`, and the `--outbox` flag.
- [ ] **Step 6:** Commit: `git commit -am "Send resume and cover letter as PDF attachments"`

---

### Task 6: Delivery check

**Files:**
- Modify: `src/accio/messaging.py`, `tests/conftest.py`
- Test: `tests/test_messaging.py`

**Interfaces:**
- Produces:
  - `confirm_attachments_delivered(filenames: list[str], sent_after: str, db_path: Path | None = None, status_call=None, sleep=time.sleep, attempts: int = 10, interval: float = 3.0) -> bool | None`
  - `_default_attachment_status_call(db_path: Path, filenames: list[str], sent_after_ns: int) -> list[tuple[str, int, int, int]]`: rows of `(transfer_name, transfer_state, is_sent, error)` for outgoing messages dated after `sent_after_ns`, read-only.
  - `_attachment_row_delivered(row) -> bool`: the single place that interprets a row.
  - `format_attachment_warning() -> str`: `"Heads up: I couldn't confirm the PDFs were delivered. If you don't see resume.pdf and cover_letter.pdf above, tell me."`

Behaviour:
- Returns `True` once every filename has a delivered row; polls up to `attempts` times, calling `sleep(interval)` between polls; returns `False` if still not all delivered.
- Returns `None` without retrying if the database cannot be opened (`sqlite3.OperationalError`, the case without Full Disk Access) and logs once that delivery is unconfirmed.
- `send_materials_message` gains a `confirm_call=None` parameter (default `confirm_attachments_delivered`), calls it after the files are sent, and on `False` sends `format_attachment_warning()` as a text. On `None` it only logs. Neither outcome raises or blocks recording the pending decision.
- `send_materials_message` records the UTC time just before the first file send and passes it as `sent_after`.
- `run_send_step` and `run_check_replies_step` gain a `confirm_call=None` keyword parameter, threaded to `send_materials_message` the same way as `send_file_call`.
- conftest replaces `_default_attachment_status_call` with a function raising `RuntimeError("real chat.db attachment read attempted in tests")`.

**Unverified guess, must be calibrated live:** `_attachment_row_delivered` starts as `transfer_state == 5 and is_sent == 1 and error == 0`. The real database on this Mac holds one known-failed attachment (sent from `data/outbox/spike/` at about 22:55 UTC on 2026-11-28) and one known-delivered one (sent from `~/Pictures/accio-outbox/spike/` a few minutes later), both named `resume.pdf`. Once the terminal has Full Disk Access, read those two rows and adjust the rule and query so it tells them apart. Until then the report must say the rule is uncalibrated.

- [ ] **Step 1: Write the failing tests**

```python
def test_confirm_returns_true_when_every_file_has_a_delivered_row():
    rows = [("resume.pdf", 5, 1, 0), ("cover_letter.pdf", 5, 1, 0)]
    assert messaging.confirm_attachments_delivered(
        ["resume.pdf", "cover_letter.pdf"], "2026-11-29T09:00:00+00:00",
        status_call=lambda db, names, ns: rows, sleep=lambda s: None) is True

def test_confirm_polls_until_delivered():
    answers = iter([[], [("resume.pdf", 5, 1, 0)]])
    sleeps = []
    assert messaging.confirm_attachments_delivered(
        ["resume.pdf"], "2026-11-29T09:00:00+00:00",
        status_call=lambda db, names, ns: next(answers), sleep=sleeps.append) is True
    assert len(sleeps) == 1

def test_confirm_returns_false_after_all_attempts():
    sleeps = []
    assert messaging.confirm_attachments_delivered(
        ["resume.pdf"], "2026-11-29T09:00:00+00:00",
        status_call=lambda db, names, ns: [("resume.pdf", 0, 0, 0)], sleep=sleeps.append, attempts=3) is False
    assert len(sleeps) == 2

def test_confirm_returns_none_when_database_cannot_be_opened(caplog):
    def denied(db, names, ns):
        raise sqlite3.OperationalError("authorization denied")
    assert messaging.confirm_attachments_delivered(
        ["resume.pdf"], "2026-11-29T09:00:00+00:00", status_call=denied, sleep=lambda s: None) is None
    assert "unconfirmed" in caplog.text.lower()

def test_send_materials_message_warns_user_when_delivery_is_not_confirmed():
    events, send_call, send_file_call = _recorder()
    files = MaterialFiles("/x/resume.pdf", "/x/cover_letter.pdf")
    messaging.send_materials_message("hello", files, "u@example.com", send_call, send_file_call, confirm_call=lambda *a, **k: False)
    assert events[-1] == ("text", messaging.format_attachment_warning())

def test_send_materials_message_stays_quiet_when_delivery_cannot_be_checked():
    events, send_call, send_file_call = _recorder()
    files = MaterialFiles("/x/resume.pdf", "/x/cover_letter.pdf")
    messaging.send_materials_message("hello", files, "u@example.com", send_call, send_file_call, confirm_call=lambda *a, **k: None)
    assert len(events) == 3

def test_default_attachment_status_call_reads_only_outgoing_rows_after_the_send(tmp_path): ...
    # build a throwaway SQLite file with message, attachment, message_attachment_join tables holding
    # one outgoing row after the cutoff, one outgoing before it, one incoming after it;
    # assert only the first is returned and the connection was opened with mode=ro

def test_conftest_blocks_real_attachment_status_call():
    with pytest.raises(RuntimeError, match="attachment read attempted"):
        messaging._default_attachment_status_call(Path("/x/chat.db"), ["resume.pdf"], 0)
```

Task 5's tests that call the two steps keep passing because the conftest backstop makes the real default raise; give the steps' internal call a `confirm_call` that those tests inject as `lambda *a, **k: None`, threaded through the same way as `send_file_call`.

- [ ] **Step 2:** Run `python -m pytest tests/test_messaging.py -v -k "confirm or attachment_status or warns or stays_quiet"`. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run `python -m pytest -q`. Expected: all pass.
- [ ] **Step 5:** Commit: `git commit -am "Check attachment delivery and warn when it cannot be confirmed"`

---

## After this plan

1. Supervised live test, with the user's go-ahead (it sends a real message and two real files): move `data/messaging_state.json` aside, run `python -m accio.messaging send`, and confirm on the phone that the text reads well and both PDFs open and look right.
2. With Full Disk Access granted to the terminal: calibrate Task 6's delivery rule against the two known rows, then run `check-replies` twice against a real reply and confirm it is seen once.
