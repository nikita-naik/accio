import json
import sys
import types
from dataclasses import replace
from datetime import date

import pytest

import accio.tailoring as tailoring
from accio.applications import QUESTIONS_UNAVAILABLE_LABEL
from accio.models import ApplicationQuestion, JobPosting
from accio.pdf_render import LayoutReport, ShortLine
from accio.resume_model import ResumeDocument, ResumeEntry, SkillLine, resume_to_dict
from accio.scoring import ScoredPosting
from accio.tailoring import (
    ANSWERS_GENERATION_FAILED_LABEL,
    ANTI_FABRICATION_INSTRUCTION,
    RESUME_TOOL,
    TailoredMaterials,
    apply_resume_edit,
    attention_facts,
    build_answers_prompt,
    build_cover_letter_prompt,
    build_resume_prompt,
    clean_letter_body,
    cover_letter_subject,
    fallback_attention_summary,
    fit_cover_letter_to_page,
    fit_resume_to_page,
    gap_total,
    generate_answers,
    generate_cover_letter,
    generate_resume,
    load_voice_samples,
    parse_answer_judgments,
    revise_answers,
    revise_cover_letter,
    revise_resume,
    summarize_attention,
    tailor_top_pick,
)
from accio.tailoring import _default_resume_api_call as _original_default_resume_api_call
from accio.tailoring import _default_summary_api_call as _original_default_summary_api_call


def _posting() -> JobPosting:
    return JobPosting(
        source="greenhouse", company="Anthropic", title="Solutions Architect",
        department="Solutions", location="London", url="https://example.com/1",
        posted_date=date(2026, 11, 26), description="Deploy Claude with enterprise customers.",
    )


def _base() -> ResumeDocument:
    return ResumeDocument(
        name="Jane Doe",
        link="https://example.com/in/jane",
        contact=["jane@example.com", "+1 555 0100"],
        tldr="Strategist with 8 years of experience.",
        skills=[SkillLine("Engagement Ownership", "discovery workshops, scoping")],
        experience=[
            ResumeEntry("Acme", "Analytics Lead", ["Analytics Lead", "Solutions Lead"], ["New York, 2024 — Present"], ["Built a thing", "Ran a thing"]),
            ResumeEntry("Beta", "Analyst", ["Analyst"], ["London, 2020 — 2024"], ["Did a thing"]),
        ],
        education=[ResumeEntry("Example University", "BSc Economics", ["BSc Economics"], ["UK, 2015 — 2018"], [])],
    )


def _edit(first_bullet: str = "Built a thing", tldr: str = "New tldr", first_title: str = "Solutions Lead") -> dict:
    return {
        "tldr": tldr,
        "skills": [{"label": "A", "text": "b"}],
        "experience": [
            {"heading": "Acme", "dates": "New York, 2024 — Present", "title": first_title, "bullets": [first_bullet]},
            {"heading": "Beta", "dates": "London, 2020 — 2024", "title": "Analyst", "bullets": ["y"]},
        ],
        "education": [{"bullets": []}],
        "gaps": [],
    }


class _FakeTextBlock:
    def __init__(self, text: str):
        self.type = "text"
        self.text = text


class _FakeTextResponse:
    def __init__(self, text: str, stop_reason: str = "end_turn"):
        self.content = [_FakeTextBlock(text)]
        self.stop_reason = stop_reason


class _FakeToolUseBlock:
    def __init__(self, input_data: dict):
        self.type = "tool_use"
        self.input = input_data


class _FakeToolResponse:
    def __init__(self, content: list, stop_reason: str = "tool_use"):
        self.content = content
        self.stop_reason = stop_reason


def _tool_response(input_data: dict) -> _FakeToolResponse:
    return _FakeToolResponse([_FakeToolUseBlock(input_data)])


def _must_not_be_called(*args, **kwargs):
    raise AssertionError("should not be called")


def _clean(*args, **kwargs) -> LayoutReport:
    return LayoutReport(1, 10.5, [])


def _materials(resume_text_gap: str = "", letter: str = "letter", answers=None, summary: str = "", notes=None) -> TailoredMaterials:
    resume = _base()
    if resume_text_gap:
        resume = replace(resume, tldr=resume.tldr + " " + resume_text_gap)
    return TailoredMaterials(
        resume=resume, cover_letter_subject="Subject: X", cover_letter_text=letter,
        question_answers=answers or [], attention_summary=summary, layout_notes=notes or [],
    )


def _stub_anthropic(monkeypatch) -> dict:
    captured: dict = {}

    class _Messages:
        def create(self, **kwargs):
            captured.update(kwargs)
            return "response"

    class _Client:
        def __init__(self, *args, **kwargs):
            self.messages = _Messages()

    monkeypatch.setitem(sys.modules, "anthropic", types.SimpleNamespace(Anthropic=_Client))
    return captured


def _all_objects_forbid_extra_properties(schema: dict) -> bool:
    if schema.get("type") == "object":
        if schema.get("additionalProperties") is not False:
            return False
        return all(_all_objects_forbid_extra_properties(value) for value in schema["properties"].values())
    if schema.get("type") == "array":
        return _all_objects_forbid_extra_properties(schema["items"])
    return True


# ---- materials

def test_tailored_materials_exposes_the_resume_as_text():
    materials = _materials()
    assert "Built a thing" in materials.resume_text and "Acme | Analytics Lead" in materials.resume_text
    assert materials.attention_summary == "" and materials.layout_notes == []


# ---- structured resume

def test_resume_tool_is_strict_everywhere():
    assert RESUME_TOOL["strict"] is True
    assert _all_objects_forbid_extra_properties(RESUME_TOOL["input_schema"])
    assert set(RESUME_TOOL["input_schema"]["required"]) == {"tldr", "skills", "experience", "education", "gaps"}
    role = RESUME_TOOL["input_schema"]["properties"]["experience"]["items"]
    assert set(role["required"]) == {"heading", "dates", "title", "bullets"}


def test_default_resume_api_call_uses_auto_tool_choice(monkeypatch):
    captured = _stub_anthropic(monkeypatch)
    _original_default_resume_api_call("system", "prompt")
    assert captured["tool_choice"] == {"type": "auto"}
    assert captured["tools"] == [RESUME_TOOL] and captured["system"] == "system"


def test_resume_prompt_carries_baseline_posting_titles_and_anti_fabrication():
    prompt = build_resume_prompt(_posting(), _base(), "ARCHIVE-TEXT")
    assert ANTI_FABRICATION_INSTRUCTION in prompt and "ARCHIVE-TEXT" in prompt
    assert "Solutions Lead" in prompt and "Built a thing" in prompt
    assert "Solutions Architect at Anthropic" in prompt and "Deploy Claude" in prompt
    assert "write_resume tool exactly once" in prompt


def test_generate_resume_keeps_identity_and_dates_from_the_baseline():
    base = _base()
    doc = generate_resume(_posting(), base, "archive", api_call=lambda s, p: _tool_response(_edit("x")))
    assert (doc.name, doc.contact, doc.link) == (base.name, base.contact, base.link)
    assert [e.date_lines for e in doc.experience] == [e.date_lines for e in base.experience]
    assert [e.heading for e in doc.experience] == [e.heading for e in base.experience]
    assert [e.title_options for e in doc.experience] == [e.title_options for e in base.experience]
    assert doc.education[0].heading == "Example University" and doc.education[0].title == "BSc Economics"
    assert doc.tldr == "New tldr" and doc.experience[0].bullets == ["x"] and doc.experience[0].title == "Solutions Lead"


def test_apply_resume_edit_rejects_a_dropped_role():
    edit = _edit()
    edit["experience"] = edit["experience"][:1]
    with pytest.raises(ValueError, match="experience"):
        apply_resume_edit(_base(), edit)


def test_apply_resume_edit_rejects_a_dropped_school():
    edit = _edit()
    edit["education"] = []
    with pytest.raises(ValueError, match="education"):
        apply_resume_edit(_base(), edit)


def test_apply_resume_edit_keeps_the_baseline_title_when_the_model_returns_none():
    assert apply_resume_edit(_base(), _edit(first_title="  ")).experience[0].title == "Analytics Lead"


def test_generate_resume_raises_on_early_stop_reason():
    with pytest.raises(ValueError):
        generate_resume(_posting(), _base(), "archive", api_call=lambda s, p: _FakeToolResponse([], stop_reason="max_tokens"))


def test_generate_resume_raises_when_no_tool_call():
    with pytest.raises(ValueError):
        generate_resume(_posting(), _base(), "archive", api_call=lambda s, p: _FakeTextResponse("no tool"))


# ---- fit loop

def test_fit_loop_makes_no_call_when_layout_is_clean():
    doc, notes = fit_resume_to_page(_base(), _posting(), "archive", api_call=_must_not_be_called, layout=_clean)
    assert doc == _base() and notes == []


def test_fit_loop_sends_the_short_lines_and_accepts_the_fix():
    reports = iter([LayoutReport(1, 10.5, [ShortLine("experience", 0, 0, "tail", 0.1)]), LayoutReport(1, 10.5, [])])
    prompts = []

    def api_call(system, prompt):
        prompts.append(prompt)
        return _tool_response(_edit("longer bullet"))

    doc, notes = fit_resume_to_page(_base(), _posting(), "archive", api_call=api_call, layout=lambda d: next(reports))
    assert len(prompts) == 1 and "tail" in prompts[0] and "Built a thing" in prompts[0]
    assert ANTI_FABRICATION_INSTRUCTION in prompts[0]
    assert doc.experience[0].bullets[0] == "longer bullet" and notes == []


def test_fit_loop_tells_the_model_when_the_resume_is_too_long():
    reports = iter([LayoutReport(2, 10.0, []), LayoutReport(1, 10.2, [])])
    prompts = []

    def api_call(system, prompt):
        prompts.append(prompt)
        return _tool_response(_edit("shorter"))

    fit_resume_to_page(_base(), _posting(), "archive", api_call=api_call, layout=lambda d: next(reports))
    assert "2 pages" in prompts[0] and "one page" in prompts[0]


def test_fit_loop_stops_after_three_rounds_and_keeps_the_best_attempt():
    reports = iter([
        LayoutReport(3, 10.0, []), LayoutReport(2, 10.0, []), LayoutReport(3, 10.0, []),
        LayoutReport(2, 10.0, [ShortLine("skills", 0, 0, "x", 0.1)]),
    ])
    calls = []

    def api_call(system, prompt):
        calls.append(1)
        return _tool_response(_edit(f"attempt {len(calls)}"))

    doc, notes = fit_resume_to_page(_base(), _posting(), "archive", api_call=api_call, layout=lambda d: next(reports))
    assert len(calls) == 3 and doc.experience[0].bullets[0] == "attempt 1"
    assert notes == ["resume still runs to 2 pages"]


def test_fit_loop_notes_lines_that_still_end_short():
    short = [ShortLine("skills", 0, 0, "x", 0.1), ShortLine("tldr", 0, 0, "y", 0.2)]
    doc, notes = fit_resume_to_page(
        _base(), _posting(), "archive", api_call=lambda s, p: _tool_response(_edit()),
        layout=lambda d: LayoutReport(1, 10.5, short),
    )
    assert notes == ["2 lines still end short"]


def test_fit_loop_keeps_going_when_one_round_returns_a_broken_edit():
    reports = iter([LayoutReport(1, 10.5, [ShortLine("tldr", 0, 0, "x", 0.1)]), LayoutReport(1, 10.5, [])])
    responses = iter([_tool_response({**_edit(), "experience": []}), _tool_response(_edit("fixed"))])
    doc, notes = fit_resume_to_page(_base(), _posting(), "archive", api_call=lambda s, p: next(responses), layout=lambda d: next(reports))
    assert doc.tldr == "New tldr" and notes == []


def test_revise_resume_prompt_has_previous_version_and_feedback():
    captured = {}

    def api_call(system, prompt):
        captured["prompt"] = prompt
        return _tool_response(_edit("revised"))

    previous = replace(_base(), tldr="PREVIOUS-TLDR")
    doc = revise_resume(_posting(), _base(), "archive", previous, "lead with pricing work", api_call=api_call)
    assert "PREVIOUS-TLDR" in captured["prompt"] and "lead with pricing work" in captured["prompt"]
    assert ANTI_FABRICATION_INSTRUCTION in captured["prompt"]
    assert doc.experience[0].bullets == ["revised"] and doc.name == "Jane Doe"


# ---- cover letter

def test_load_voice_samples_reads_text_files_in_name_order(tmp_path):
    (tmp_path / "b.md").write_text("second")
    (tmp_path / "a.txt").write_text("first")
    (tmp_path / "c.pdf").write_bytes(b"x")
    assert load_voice_samples(tmp_path) == ["first", "second"]


def test_load_voice_samples_is_empty_for_a_missing_folder(tmp_path):
    assert load_voice_samples(tmp_path / "none") == []


def test_cover_letter_prompt_includes_samples_and_voice_rules():
    prompt = build_cover_letter_prompt(_posting(), "RESUME-ARCHIVE", "ANSWERS-ARCHIVE", _base(), ["MY-OLD-LETTER"])
    assert "MY-OLD-LETTER" in prompt and "do not reuse sentences" in prompt.lower()
    assert "British spelling" in prompt and ANTI_FABRICATION_INSTRUCTION in prompt
    assert "RESUME-ARCHIVE" in prompt and "ANSWERS-ARCHIVE" in prompt and "Built a thing" in prompt
    assert "300" in prompt and "350" in prompt


def test_cover_letter_prompt_works_without_samples():
    prompt = build_cover_letter_prompt(_posting(), "a", "b", _base(), [])
    assert "British spelling" in prompt and "Solutions Architect" in prompt


def test_cover_letter_subject_names_role_and_company():
    assert cover_letter_subject(_posting()) == "Subject: Application for the Solutions Architect role at Anthropic"


def test_clean_letter_body_strips_subject_greeting_and_sign_off():
    raw = "Subject: Application\n\nDear Hiring Team,\n\nFirst para.\n\nSecond para.\n\nBest regards,\nJane Doe"
    assert clean_letter_body(raw, "Jane Doe") == "First para.\n\nSecond para."


def test_clean_letter_body_leaves_a_plain_body_alone():
    assert clean_letter_body("First para.\n\nSecond para.", "Jane Doe") == "First para.\n\nSecond para."


def test_generate_cover_letter_returns_the_cleaned_body():
    body = generate_cover_letter(
        _posting(), "a", "b", _base(), [],
        api_call=lambda s, p: _FakeTextResponse("Dear Hiring Team,\n\nThe body.\n\nBest regards,\nJane Doe"),
    )
    assert body == "The body."


def test_generate_cover_letter_raises_on_early_stop_reason():
    with pytest.raises(ValueError):
        generate_cover_letter(_posting(), "a", "b", _base(), [], api_call=lambda s, p: _FakeTextResponse("", stop_reason="max_tokens"))


def test_letter_fit_loop_makes_no_call_when_it_fits():
    body, notes = fit_cover_letter_to_page("body", "Subject: X", "Jane Doe", _posting(), [], api_call=_must_not_be_called, layout=_clean)
    assert body == "body" and notes == []


def test_letter_fit_loop_asks_for_a_shorter_letter_when_over_a_page():
    reports = iter([LayoutReport(2, 10.5, []), LayoutReport(1, 11.0, [])])
    prompts = []

    def api_call(system, prompt):
        prompts.append(prompt)
        return _FakeTextResponse("shorter body")

    body, notes = fit_cover_letter_to_page("long body", "Subject: X", "Jane Doe", _posting(), ["SAMPLE"], api_call=api_call, layout=lambda *a, **k: next(reports))
    assert body == "shorter body" and notes == []
    assert "one page" in prompts[0] and "long body" in prompts[0]


def test_letter_fit_loop_gives_up_after_three_rounds_with_a_note():
    calls = []

    def api_call(system, prompt):
        calls.append(1)
        return _FakeTextResponse(f"attempt {len(calls)}")

    body, notes = fit_cover_letter_to_page("long", "Subject: X", "Jane Doe", _posting(), [], api_call=api_call, layout=lambda *a, **k: LayoutReport(2, 10.5, []))
    assert len(calls) == 3 and notes == ["cover letter still runs to 2 pages"]


def test_revise_cover_letter_includes_previous_draft_feedback_and_samples():
    captured = {}

    def api_call(system, prompt):
        captured["prompt"] = prompt
        return _FakeTextResponse("Revised letter.")

    result = revise_cover_letter(_posting(), "a", "b", _base(), "PREVIOUS LETTER", "make it warmer", ["VOICE-SAMPLE"], api_call=api_call)
    assert result == "Revised letter."
    for expected in ("PREVIOUS LETTER", "make it warmer", "VOICE-SAMPLE", ANTI_FABRICATION_INSTRUCTION):
        assert expected in captured["prompt"]


# ---- answers (unchanged behaviour)

def test_build_answers_prompt_includes_every_question_by_index():
    questions = [ApplicationQuestion(label="Why us?"), ApplicationQuestion(label="Biggest challenge?")]
    prompt = build_answers_prompt(_posting(), questions, "resume archive", "answers archive", "drafted resume", "drafted cover letter")
    assert "[0] Why us?" in prompt and "[1] Biggest challenge?" in prompt
    assert "drafted resume" in prompt and "drafted cover letter" in prompt


def test_parse_answer_judgments_extracts_tool_use_input():
    response = _tool_response({"answers": [{"index": 0, "answer": "Because..."}]})
    assert parse_answer_judgments(response) == [{"index": 0, "answer": "Because..."}]


def test_parse_answer_judgments_raises_on_early_stop_reason():
    with pytest.raises(ValueError):
        parse_answer_judgments(_FakeToolResponse(content=[], stop_reason="max_tokens"))


def test_parse_answer_judgments_raises_when_no_tool_use_block():
    with pytest.raises(ValueError):
        parse_answer_judgments(_FakeToolResponse(content=[]))


def test_generate_answers_maps_answers_back_to_question_labels_by_index():
    questions = [ApplicationQuestion(label="Why us?"), ApplicationQuestion(label="Biggest challenge?")]
    response = _tool_response({"answers": [
        {"index": 0, "answer": "Because of X."},
        {"index": 1, "answer": "[GAP: no failure story in the archive]"},
    ]})
    result = generate_answers(_posting(), questions, "a", "b", "drafted resume", "drafted cover letter", api_call=lambda s, p: response)
    assert result == [("Why us?", "Because of X."), ("Biggest challenge?", "[GAP: no failure story in the archive]")]


def test_generate_answers_returns_empty_list_for_no_questions():
    assert generate_answers(_posting(), [], "a", "b", "r", "c", api_call=_must_not_be_called) == []


def test_revise_answers_includes_previous_answers_and_feedback_in_prompt():
    captured = {}

    def api_call(system, prompt):
        captured["prompt"] = prompt
        return _tool_response({"answers": [{"index": 0, "answer": "Revised answer."}]})

    result = revise_answers(
        _posting(), [ApplicationQuestion(label="Why us?")], "a", "b", "drafted resume", "drafted cover letter",
        [("Why us?", "PREVIOUS ANSWER")], "be more specific", api_call=api_call,
    )
    assert result == [("Why us?", "Revised answer.")]
    assert "PREVIOUS ANSWER" in captured["prompt"] and "be more specific" in captured["prompt"]


# ---- attention summary

def test_attention_facts_collects_gaps_placeholders_and_notes():
    materials = _materials(
        resume_text_gap="[GAP: no Spark] for [Client]", letter="Dear [GAP: why Paris] 🚀",
        answers=[("Why us?", "[GAP: no reason]")], notes=["resume still runs to 2 pages"],
    )
    facts = attention_facts(materials)
    assert facts["gaps"] == {"resume": ["no Spark"], "cover letter": ["why Paris"], "answers": ["no reason"], "requirements": []}
    assert facts["placeholders"] == ["[Client]"] and facts["unprintable"] == ["🚀"]
    assert facts["layout_notes"] == ["resume still runs to 2 pages"]
    assert gap_total(facts) == 3


def test_summarize_attention_makes_no_call_when_nothing_to_report():
    assert summarize_attention(attention_facts(_materials()), api_call=_must_not_be_called) == ""


def test_summarize_attention_prompt_lists_every_gap_in_full():
    long_gap = "x" * 300
    prompts = []

    def api_call(system, prompt):
        prompts.append(prompt)
        return _FakeTextResponse("  Summary sentence.  ")

    summary = summarize_attention(attention_facts(_materials(resume_text_gap=f"[GAP: {long_gap}]")), api_call=api_call)
    assert long_gap in prompts[0] and summary == "Summary sentence."


def test_default_summary_api_call_sends_no_tools(monkeypatch):
    captured = _stub_anthropic(monkeypatch)
    _original_default_summary_api_call("system", "prompt")
    assert "tools" not in captured and captured["messages"] == [{"role": "user", "content": "prompt"}]


def test_fallback_summary_counts_each_kind():
    materials = _materials(resume_text_gap="[GAP: a] [GAP: b] [Email]", letter="[GAP: c]")
    assert fallback_attention_summary(attention_facts(materials)) == \
        "2 gaps in the resume and 1 in the cover letter; 1 unfilled placeholder."


def test_fallback_summary_handles_one_gap_and_notes():
    materials = _materials(resume_text_gap="[GAP: a]", notes=["resume still runs to 2 pages"])
    assert fallback_attention_summary(attention_facts(materials)) == "1 gap in the resume; resume still runs to 2 pages."


def test_fallback_summary_is_empty_when_nothing_to_report():
    assert fallback_attention_summary(attention_facts(_materials())) == ""


# ---- orchestration

def _scored_posting() -> ScoredPosting:
    return ScoredPosting(posting=_posting(), score=16.0, reasons=["list match: +5.0"])


def _write_inputs(tmp_path):
    (tmp_path / "resume.md").write_text("resume archive")
    (tmp_path / "answers.md").write_text("answers archive")
    (tmp_path / "baseline.json").write_text(json.dumps(resume_to_dict(_base())))
    voice = tmp_path / "voice"
    voice.mkdir()
    (voice / "letter.md").write_text("VOICE-SAMPLE")
    return tmp_path / "resume.md", tmp_path / "answers.md", tmp_path / "baseline.json", voice


def _patch_clean_layout(monkeypatch):
    monkeypatch.setattr(tailoring, "fit_resume", _clean)
    monkeypatch.setattr(tailoring, "fit_cover_letter", _clean)


def test_tailor_top_pick_returns_structured_materials(tmp_path, monkeypatch):
    resume_path, answers_path, baseline_path, voice = _write_inputs(tmp_path)
    _patch_clean_layout(monkeypatch)
    monkeypatch.setattr(tailoring, "fetch_application_questions", lambda posting: [ApplicationQuestion(label="Why us?")])
    letter_prompts = []

    def letter_call(system, prompt):
        letter_prompts.append(prompt)
        return _FakeTextResponse("Letter body with [GAP: why London].")

    materials = tailor_top_pick(
        _scored_posting(), resume_path, answers_path, baseline_path, voice,
        resume_api_call=lambda s, p: _tool_response(_edit("Tailored bullet")),
        cover_letter_api_call=letter_call,
        answers_api_call=lambda s, p: _tool_response({"answers": [{"index": 0, "answer": "Because."}]}),
        summary_api_call=lambda s, p: _FakeTextResponse("One gap about London."),
    )
    assert materials.resume.name == "Jane Doe" and materials.resume.experience[0].bullets == ["Tailored bullet"]
    assert materials.cover_letter_subject == "Subject: Application for the Solutions Architect role at Anthropic"
    assert materials.cover_letter_text == "Letter body with [GAP: why London]."
    assert materials.question_answers == [("Why us?", "Because.")]
    assert materials.attention_summary == "One gap about London." and materials.layout_notes == []
    assert "VOICE-SAMPLE" in letter_prompts[0] and "Tailored bullet" in letter_prompts[0]


def test_tailor_top_pick_survives_a_failed_summary(tmp_path, monkeypatch):
    resume_path, answers_path, baseline_path, voice = _write_inputs(tmp_path)
    _patch_clean_layout(monkeypatch)
    monkeypatch.setattr(tailoring, "fetch_application_questions", lambda posting: [])

    def failing_summary(system, prompt):
        raise RuntimeError("summary down")

    materials = tailor_top_pick(
        _scored_posting(), resume_path, answers_path, baseline_path, voice,
        resume_api_call=lambda s, p: _tool_response(_edit("x [GAP: something]")),
        cover_letter_api_call=lambda s, p: _FakeTextResponse("Letter."),
        summary_api_call=failing_summary,
    )
    assert materials.attention_summary == "" and materials.resume.experience[0].bullets == ["x [GAP: something]"]


def test_tailor_top_pick_carries_layout_notes(tmp_path, monkeypatch):
    resume_path, answers_path, baseline_path, voice = _write_inputs(tmp_path)
    monkeypatch.setattr(tailoring, "fit_resume", lambda doc: LayoutReport(2, 10.0, []))
    monkeypatch.setattr(tailoring, "fit_cover_letter", _clean)
    monkeypatch.setattr(tailoring, "fetch_application_questions", lambda posting: [])
    materials = tailor_top_pick(
        _scored_posting(), resume_path, answers_path, baseline_path, voice,
        resume_api_call=lambda s, p: _tool_response(_edit()),
        cover_letter_api_call=lambda s, p: _FakeTextResponse("Letter."),
        summary_api_call=lambda s, p: _FakeTextResponse("Too long."),
    )
    assert materials.layout_notes == ["resume still runs to 2 pages"]


def test_tailor_top_pick_converts_fetch_failure_to_marker(tmp_path, monkeypatch):
    resume_path, answers_path, baseline_path, voice = _write_inputs(tmp_path)
    _patch_clean_layout(monkeypatch)
    monkeypatch.setattr(tailoring, "fetch_application_questions", lambda posting: None)
    materials = tailor_top_pick(
        _scored_posting(), resume_path, answers_path, baseline_path, voice,
        resume_api_call=lambda s, p: _tool_response(_edit()),
        cover_letter_api_call=lambda s, p: _FakeTextResponse("Letter."),
        summary_api_call=lambda s, p: _FakeTextResponse(""),
    )
    assert materials.question_answers[0][0] == QUESTIONS_UNAVAILABLE_LABEL


def test_tailor_top_pick_keeps_resume_and_cover_letter_when_answers_generation_fails(tmp_path, monkeypatch):
    resume_path, answers_path, baseline_path, voice = _write_inputs(tmp_path)
    _patch_clean_layout(monkeypatch)
    monkeypatch.setattr(tailoring, "fetch_application_questions", lambda posting: [ApplicationQuestion(label="Why us?")])

    def failing_answers(system, prompt):
        raise RuntimeError("answers down")

    materials = tailor_top_pick(
        _scored_posting(), resume_path, answers_path, baseline_path, voice,
        resume_api_call=lambda s, p: _tool_response(_edit("kept")),
        cover_letter_api_call=lambda s, p: _FakeTextResponse("Kept letter."),
        answers_api_call=failing_answers,
        summary_api_call=lambda s, p: _FakeTextResponse(""),
    )
    assert materials.resume.experience[0].bullets == ["kept"] and materials.cover_letter_text == "Kept letter."
    assert materials.question_answers[0][0] == ANSWERS_GENERATION_FAILED_LABEL


def test_tailor_top_pick_propagates_resume_generation_failure(tmp_path, monkeypatch):
    resume_path, answers_path, baseline_path, voice = _write_inputs(tmp_path)

    def failing(system, prompt):
        raise RuntimeError("resume down")

    with pytest.raises(RuntimeError, match="resume down"):
        tailor_top_pick(_scored_posting(), resume_path, answers_path, baseline_path, voice, resume_api_call=failing)


def test_tailor_top_pick_names_a_missing_baseline(tmp_path):
    resume_path, answers_path, _baseline, voice = _write_inputs(tmp_path)
    with pytest.raises(FileNotFoundError, match="baseline"):
        tailor_top_pick(_scored_posting(), resume_path, answers_path, tmp_path / "missing-baseline.json", voice)


# ---- backstops

def test_conftest_blocks_real_text_api_call():
    with pytest.raises(RuntimeError, match="real Anthropic API call"):
        tailoring._default_text_api_call("System.", "Prompt.")


def test_conftest_blocks_real_answers_api_call():
    with pytest.raises(RuntimeError, match="real Anthropic API call"):
        tailoring._default_answers_api_call("System.", "Prompt.")


def test_conftest_blocks_real_resume_api_call():
    with pytest.raises(RuntimeError, match="real Anthropic API call"):
        tailoring._default_resume_api_call("System.", "Prompt.")


def test_conftest_blocks_real_summary_api_call():
    with pytest.raises(RuntimeError, match="real Anthropic API call"):
        tailoring._default_summary_api_call("System.", "Prompt.")


# ---- review fixes: the guard between model output and the resume

def test_apply_resume_edit_rejects_roles_returned_in_a_different_order():
    edit = _edit()
    edit["experience"] = list(reversed(edit["experience"]))
    with pytest.raises(ValueError, match="order"):
        apply_resume_edit(_base(), edit)


def test_apply_resume_edit_tells_same_employer_roles_apart_by_dates():
    base = _base()
    base = replace(base, experience=[base.experience[0], replace(base.experience[1], heading="Acme")])
    edit = _edit()
    edit["experience"][1]["heading"] = "Acme"
    edit["experience"] = list(reversed(edit["experience"]))
    with pytest.raises(ValueError, match="order"):
        apply_resume_edit(base, edit)


def test_apply_resume_edit_rejects_an_empty_skills_list():
    with pytest.raises(ValueError, match="skills"):
        apply_resume_edit(_base(), {**_edit(), "skills": []})


def test_apply_resume_edit_rejects_a_role_stripped_of_all_bullets():
    edit = _edit()
    edit["experience"][0]["bullets"] = []
    with pytest.raises(ValueError, match="bullets"):
        apply_resume_edit(_base(), edit)


@pytest.mark.parametrize("title", ["x" * 81, "Lead\nArchitect"])
def test_apply_resume_edit_rejects_an_implausible_title(title):
    with pytest.raises(ValueError, match="title"):
        apply_resume_edit(_base(), _edit(first_title=title))


def test_apply_resume_edit_collapses_whitespace_inside_fields():
    doc = apply_resume_edit(_base(), _edit(first_bullet="one.\nSecond   part", tldr="A\n\nB"))
    assert doc.experience[0].bullets == ["one. Second part"] and doc.tldr == "A B"


def test_generate_resume_carries_gaps_that_have_no_place_on_the_page():
    edit = {**_edit(), "gaps": ["Paris relocation", "  French work authorisation  ", ""]}
    doc = generate_resume(_posting(), _base(), "archive", api_call=lambda s, p: _tool_response(edit))
    assert doc.unplaced_gaps == ["Paris relocation", "French work authorisation"]


def test_resume_prompt_asks_for_location_and_work_authorisation_gaps():
    prompt = build_resume_prompt(_posting(), _base(), "archive")
    assert "work authorisation" in prompt and "gaps" in prompt and "London" in prompt


# ---- review fixes: the fit loop

def test_fit_loop_takes_only_the_flagged_item_from_a_polish_round():
    reports = iter([LayoutReport(1, 10.5, [ShortLine("experience", 0, 0, "thing", 0.1)]), LayoutReport(1, 10.5, [])])
    candidate = _edit(first_bullet="Built a much longer thing", tldr="REWRITTEN TLDR", first_title="Chief Wizard")
    doc, notes = fit_resume_to_page(_base(), _posting(), "archive", api_call=lambda s, p: _tool_response(candidate), layout=lambda d: next(reports))
    assert doc.experience[0].bullets == ["Built a much longer thing", "Ran a thing"]
    assert doc.tldr == _base().tldr and doc.experience[0].title == "Analytics Lead" and doc.skills == _base().skills
    assert notes == []


def test_fit_loop_rejects_a_polish_that_drops_a_gap_marker():
    base = _base()
    base = replace(base, tldr="Strategist. [GAP: sector depth]")
    reports = iter([LayoutReport(1, 10.5, [ShortLine("experience", 0, 0, "thing", 0.1)])] + [LayoutReport(1, 10.5, [])] * 3)
    over_long = iter([LayoutReport(2, 10.0, [], 4)] + [LayoutReport(1, 10.5, [])] * 3)
    without_gap = _edit(tldr="Strategist.")
    doc, notes = fit_resume_to_page(base, _posting(), "archive", api_call=lambda s, p: _tool_response(without_gap), layout=lambda d: next(over_long))
    assert doc == base and notes == ["resume still runs to 2 pages"]


def test_fit_loop_does_not_ask_the_model_to_polish_an_item_holding_a_gap_marker():
    base = _base()
    base = replace(base, skills=[SkillLine("Delivery", "roadmaps, [GAP: formal PRDs, agile backlogs]")])
    short = [ShortLine("skills", 0, 0, "backlogs]", 0.1)]
    doc, notes = fit_resume_to_page(base, _posting(), "archive", api_call=_must_not_be_called, layout=lambda d: LayoutReport(1, 10.5, short))
    assert doc == base and notes == ["1 line still ends short"]


def test_fit_prompt_gives_a_character_budget_for_each_short_line():
    reports = iter([LayoutReport(1, 10.5, [ShortLine("experience", 0, 0, "thing", 0.1)]), LayoutReport(1, 10.5, [])])
    prompts = []

    def api_call(system, prompt):
        prompts.append(prompt)
        return _tool_response(_edit("longer"))

    fit_resume_to_page(_base(), _posting(), "archive", api_call=api_call, layout=lambda d: next(reports))
    assert "characters" in prompts[0] and "add about" in prompts[0].lower() and "cut at least" in prompts[0].lower()


def test_fit_loop_tells_the_model_how_many_lines_too_long_and_keeps_partial_progress():
    reports = iter([LayoutReport(2, 10.0, [], 12), LayoutReport(2, 10.0, [], 5), LayoutReport(2, 10.0, [], 9), LayoutReport(1, 10.1, [], 0)])
    prompts = []

    def api_call(system, prompt):
        prompts.append(prompt)
        return _tool_response(_edit(f"attempt {len(prompts)}"))

    doc, notes = fit_resume_to_page(_base(), _posting(), "archive", api_call=api_call, layout=lambda d: next(reports))
    assert "12 lines" in prompts[0] and "5 lines" in prompts[1] and "5 lines" in prompts[2]
    assert doc.experience[0].bullets[0] == "attempt 3" and notes == []


def test_fit_loop_keeps_the_best_resume_when_a_call_fails():
    reports = iter([LayoutReport(1, 10.5, [ShortLine("experience", 0, 0, "thing", 0.1)])])

    def failing(system, prompt):
        raise ConnectionError("network down")

    doc, notes = fit_resume_to_page(_base(), _posting(), "archive", api_call=failing, layout=lambda d: next(reports))
    assert doc == _base() and notes == ["1 line still ends short"]


def test_letter_fit_loop_keeps_the_letter_when_a_call_fails():
    def failing(system, prompt):
        raise ConnectionError("network down")

    body, notes = fit_cover_letter_to_page("long body", "Subject: X", "Jane Doe", _posting(), [], api_call=failing, layout=lambda *a, **k: LayoutReport(2, 10.5, [], 3))
    assert body == "long body" and notes == ["cover letter still runs to 2 pages"]


# ---- review fixes: gaps stay visible and counted

def test_cover_letter_prompt_requires_markers_for_known_gaps():
    resume = replace(_base(), tldr="Strategist. [GAP: Spark experience]", unplaced_gaps=["Paris relocation"])
    prompt = build_cover_letter_prompt(_posting(), "a", "b", resume, [])
    assert "Spark experience" in prompt and "Paris relocation" in prompt
    assert "[GAP: ...]" in prompt and "not in prose" in prompt.lower()


def test_attention_facts_count_gaps_with_no_place_on_the_page():
    materials = replace(_materials(), resume=replace(_base(), unplaced_gaps=["Paris relocation", "French work authorisation"]))
    facts = attention_facts(materials)
    assert facts["gaps"]["requirements"] == ["Paris relocation", "French work authorisation"] and gap_total(facts) == 2
    assert fallback_attention_summary(facts) == "2 gaps in the requirements."


# ---- facts the owner has confirmed

def test_read_resume_archive_appends_confirmed_facts_as_settled(tmp_path):
    archive = tmp_path / "resume.md"
    archive.write_text("ARCHIVE BODY\n[GAP: work authorisation unknown]")
    facts = tmp_path / "facts.md"
    facts.write_text("- (2026-11-28) I am a British citizen.\n")
    text = tailoring.read_resume_archive(archive, facts)
    assert text.startswith("ARCHIVE BODY") and "I am a British citizen." in text
    assert "settled facts" in text and "take precedence over any GAP" in text


def test_read_resume_archive_without_a_facts_file_is_just_the_archive(tmp_path):
    archive = tmp_path / "resume.md"
    archive.write_text("ARCHIVE BODY")
    assert tailoring.read_resume_archive(archive, tmp_path / "none.md") == "ARCHIVE BODY"
    assert tailoring.read_resume_archive(archive, None) == "ARCHIVE BODY"


def test_append_confirmed_facts_dates_new_facts_and_skips_known_ones(tmp_path):
    facts = tmp_path / "facts.md"
    added = tailoring.append_confirmed_facts(facts, ["I am a British citizen.", "  "], "2026-11-28")
    again = tailoring.append_confirmed_facts(facts, ["i am a british citizen.", "I have written PRDs."], "2026-11-29")
    assert added == ["I am a British citizen."] and again == ["I have written PRDs."]
    assert facts.read_text() == "- (2026-11-28) I am a British citizen.\n- (2026-11-29) I have written PRDs.\n"


def test_tailor_top_pick_gives_confirmed_facts_to_the_model(tmp_path, monkeypatch):
    resume_path, answers_path, baseline_path, voice = _write_inputs(tmp_path)
    (tmp_path / "facts.md").write_text("- (2026-11-28) I am a British citizen.\n")
    _patch_clean_layout(monkeypatch)
    monkeypatch.setattr(tailoring, "fetch_application_questions", lambda posting: [])
    prompts = []

    def resume_call(system, prompt):
        prompts.append(prompt)
        return _tool_response(_edit())

    def letter_call(system, prompt):
        prompts.append(prompt)
        return _FakeTextResponse("Letter.")

    tailor_top_pick(
        _scored_posting(), resume_path, answers_path, baseline_path, voice,
        resume_api_call=resume_call, cover_letter_api_call=letter_call,
        summary_api_call=lambda s, p: _FakeTextResponse(""), facts_path=tmp_path / "facts.md",
    )
    assert all("I am a British citizen." in prompt for prompt in prompts) and len(prompts) == 2


# ---- titles come only from the owner's list

def test_apply_resume_edit_replaces_a_title_outside_the_list_with_the_owners_own():
    assert apply_resume_edit(_base(), _edit(first_title="Chief Wizard")).experience[0].title == "Analytics Lead"


def test_apply_resume_edit_uses_the_listed_spelling_of_a_chosen_title():
    assert apply_resume_edit(_base(), _edit(first_title="  solutions   lead ")).experience[0].title == "Solutions Lead"


def test_resume_prompt_forbids_titles_outside_the_list():
    prompt = tailoring.build_resume_prompt(_scored_posting().posting, _base(), "ARCHIVE")
    assert "Never write a title that is not in the list" in prompt and "Propose a title" not in prompt
