from datetime import date

import pytest

from accio.applications import QUESTIONS_UNAVAILABLE_LABEL
from accio.models import ApplicationQuestion, JobPosting
from accio.scoring import ScoredPosting
from accio.tailoring import (
    ANSWERS_GENERATION_FAILED_LABEL,
    TailoredMaterials,
    build_answers_prompt,
    build_cover_letter_prompt,
    build_resume_prompt,
    generate_answers,
    generate_cover_letter,
    generate_resume,
    parse_answer_judgments,
    revise_answers,
    revise_cover_letter,
    revise_resume,
    tailor_top_pick,
)


def _posting() -> JobPosting:
    return JobPosting(
        source="greenhouse", company="Anthropic", title="Solutions Architect",
        department="Solutions", location="London",
        url="https://job-boards.greenhouse.io/anthropic/jobs/1",
        posted_date=date(2026, 11, 26), description="Customer-facing deployment role.",
    )


class _FakeTextBlock:
    def __init__(self, text: str):
        self.type = "text"
        self.text = text


class _FakeTextResponse:
    def __init__(self, text: str, stop_reason: str = "end_turn"):
        self.content = [_FakeTextBlock(text)]
        self.stop_reason = stop_reason


def test_tailored_materials_holds_all_three_pieces():
    materials = TailoredMaterials(
        resume_text="resume", cover_letter_text="letter",
        question_answers=[("Why us?", "Because...")],
    )
    assert materials.resume_text == "resume"
    assert materials.cover_letter_text == "letter"
    assert materials.question_answers == [("Why us?", "Because...")]


def test_build_resume_prompt_includes_posting_and_archive():
    prompt = build_resume_prompt(_posting(), "RESUME ARCHIVE CONTENT")

    assert "Solutions Architect" in prompt
    assert "Anthropic" in prompt
    assert "RESUME ARCHIVE CONTENT" in prompt


def test_generate_resume_returns_text_from_fake_api_call():
    def fake_api_call(system, prompt):
        return _FakeTextResponse("Tailored resume text.")

    result = generate_resume(_posting(), "archive", api_call=fake_api_call)

    assert result == "Tailored resume text."


def test_generate_resume_raises_on_early_stop_reason():
    def fake_api_call(system, prompt):
        return _FakeTextResponse("", stop_reason="max_tokens")

    with pytest.raises(ValueError):
        generate_resume(_posting(), "archive", api_call=fake_api_call)


def test_generate_resume_raises_on_api_call_failure():
    def failing_api_call(system, prompt):
        raise RuntimeError("simulated API failure")

    with pytest.raises(RuntimeError):
        generate_resume(_posting(), "archive", api_call=failing_api_call)


def test_generate_resume_raises_when_no_text_block_in_response():
    class _EmptyResponse:
        content = []
        stop_reason = "end_turn"

    def fake_api_call(system, prompt):
        return _EmptyResponse()

    with pytest.raises(ValueError):
        generate_resume(_posting(), "archive", api_call=fake_api_call)


def test_build_cover_letter_prompt_includes_posting_archives_and_drafted_resume():
    prompt = build_cover_letter_prompt(
        _posting(), "RESUME ARCHIVE", "ANSWERS ARCHIVE", "DRAFTED RESUME TEXT"
    )

    assert "Solutions Architect" in prompt
    assert "RESUME ARCHIVE" in prompt
    assert "ANSWERS ARCHIVE" in prompt
    assert "DRAFTED RESUME TEXT" in prompt


def test_generate_cover_letter_returns_text_from_fake_api_call():
    def fake_api_call(system, prompt):
        return _FakeTextResponse("Tailored cover letter text.")

    result = generate_cover_letter(
        _posting(), "resume archive", "answers archive", "drafted resume",
        api_call=fake_api_call,
    )

    assert result == "Tailored cover letter text."


def test_generate_cover_letter_raises_on_early_stop_reason():
    def fake_api_call(system, prompt):
        return _FakeTextResponse("", stop_reason="refusal")

    with pytest.raises(ValueError):
        generate_cover_letter(
            _posting(), "resume archive", "answers archive", "drafted resume",
            api_call=fake_api_call,
        )


class _FakeToolUseBlock:
    def __init__(self, input_data: dict):
        self.type = "tool_use"
        self.input = input_data


class _FakeToolResponse:
    def __init__(self, content: list, stop_reason: str = "tool_use"):
        self.content = content
        self.stop_reason = stop_reason


def test_build_answers_prompt_includes_every_question_by_index():
    questions = [ApplicationQuestion(label="Why us?"), ApplicationQuestion(label="Biggest challenge?")]

    prompt = build_answers_prompt(
        _posting(), questions, "resume archive", "answers archive",
        "drafted resume", "drafted cover letter",
    )

    assert "[0] Why us?" in prompt
    assert "[1] Biggest challenge?" in prompt
    assert "drafted resume" in prompt
    assert "drafted cover letter" in prompt


def test_parse_answer_judgments_extracts_tool_use_input():
    response = _FakeToolResponse(content=[
        _FakeToolUseBlock({"answers": [{"index": 0, "answer": "Because..."}]})
    ])

    answers = parse_answer_judgments(response)

    assert answers == [{"index": 0, "answer": "Because..."}]


def test_parse_answer_judgments_raises_on_early_stop_reason():
    response = _FakeToolResponse(content=[], stop_reason="max_tokens")

    with pytest.raises(ValueError):
        parse_answer_judgments(response)


def test_parse_answer_judgments_raises_when_no_tool_use_block():
    response = _FakeToolResponse(content=[])

    with pytest.raises(ValueError):
        parse_answer_judgments(response)


def test_generate_answers_maps_answers_back_to_question_labels_by_index():
    questions = [ApplicationQuestion(label="Why us?"), ApplicationQuestion(label="Biggest challenge?")]

    def fake_api_call(system, prompt):
        return _FakeToolResponse(content=[
            _FakeToolUseBlock({"answers": [
                {"index": 0, "answer": "Because of X."},
                {"index": 1, "answer": "[GAP: no failure story in the archive]"},
            ]})
        ])

    result = generate_answers(
        _posting(), questions, "resume archive", "answers archive",
        "drafted resume", "drafted cover letter", api_call=fake_api_call,
    )

    assert result == [
        ("Why us?", "Because of X."),
        ("Biggest challenge?", "[GAP: no failure story in the archive]"),
    ]


def test_generate_answers_returns_empty_list_for_no_questions():
    result = generate_answers(
        _posting(), [], "resume archive", "answers archive",
        "drafted resume", "drafted cover letter",
        api_call=lambda system, prompt: (_ for _ in ()).throw(AssertionError("should not be called")),
    )

    assert result == []


def _scored_posting() -> ScoredPosting:
    return ScoredPosting(posting=_posting(), score=10.0, reasons=["list match: +5.0"])


def test_tailor_top_pick_runs_all_three_generation_steps_in_sequence(tmp_path, monkeypatch):
    import accio.tailoring as tailoring_module

    resume_archive_path = tmp_path / "resume.md"
    resume_archive_path.write_text("RESUME ARCHIVE")
    answers_archive_path = tmp_path / "answers.md"
    answers_archive_path.write_text("ANSWERS ARCHIVE")

    monkeypatch.setattr(
        tailoring_module, "fetch_application_questions",
        lambda posting: [ApplicationQuestion(label="Why us?")],
    )

    def fake_resume_call(system, prompt):
        return _FakeTextResponse("DRAFTED RESUME")

    def fake_cover_letter_call(system, prompt):
        assert "DRAFTED RESUME" in prompt
        return _FakeTextResponse("DRAFTED COVER LETTER")

    def fake_answers_call(system, prompt):
        assert "DRAFTED RESUME" in prompt and "DRAFTED COVER LETTER" in prompt
        return _FakeToolResponse(content=[
            _FakeToolUseBlock({"answers": [{"index": 0, "answer": "Because of X."}]})
        ])

    result = tailor_top_pick(
        _scored_posting(), resume_archive_path, answers_archive_path,
        resume_api_call=fake_resume_call,
        cover_letter_api_call=fake_cover_letter_call,
        answers_api_call=fake_answers_call,
    )

    assert result.resume_text == "DRAFTED RESUME"
    assert result.cover_letter_text == "DRAFTED COVER LETTER"
    assert result.question_answers == [("Why us?", "Because of X.")]


def test_tailor_top_pick_converts_fetch_failure_to_marker(tmp_path, monkeypatch):
    import accio.tailoring as tailoring_module

    resume_archive_path = tmp_path / "resume.md"
    resume_archive_path.write_text("RESUME ARCHIVE")
    answers_archive_path = tmp_path / "answers.md"
    answers_archive_path.write_text("ANSWERS ARCHIVE")

    monkeypatch.setattr(tailoring_module, "fetch_application_questions", lambda posting: None)

    result = tailor_top_pick(
        _scored_posting(), resume_archive_path, answers_archive_path,
        resume_api_call=lambda system, prompt: _FakeTextResponse("DRAFTED RESUME"),
        cover_letter_api_call=lambda system, prompt: _FakeTextResponse("DRAFTED COVER LETTER"),
        answers_api_call=lambda system, prompt: (_ for _ in ()).throw(
            AssertionError("should not be called when questions are unavailable")
        ),
    )

    assert result.question_answers == [(QUESTIONS_UNAVAILABLE_LABEL, "Could not retrieve this posting's real application questions. Check the application page manually.")]


def test_tailor_top_pick_keeps_resume_and_cover_letter_when_answers_generation_fails(
    tmp_path, monkeypatch
):
    import accio.tailoring as tailoring_module

    resume_archive_path = tmp_path / "resume.md"
    resume_archive_path.write_text("RESUME ARCHIVE")
    answers_archive_path = tmp_path / "answers.md"
    answers_archive_path.write_text("ANSWERS ARCHIVE")

    monkeypatch.setattr(
        tailoring_module, "fetch_application_questions",
        lambda posting: [ApplicationQuestion(label="Why us?")],
    )

    # A plain-text reply with no tool_use block -- a realistic failure for
    # the answers step that makes parse_answer_judgments raise.
    result = tailor_top_pick(
        _scored_posting(), resume_archive_path, answers_archive_path,
        resume_api_call=lambda system, prompt: _FakeTextResponse("DRAFTED RESUME"),
        cover_letter_api_call=lambda system, prompt: _FakeTextResponse("DRAFTED COVER LETTER"),
        answers_api_call=lambda system, prompt: _FakeTextResponse("I'd rather not."),
    )

    assert result.resume_text == "DRAFTED RESUME"
    assert result.cover_letter_text == "DRAFTED COVER LETTER"
    assert len(result.question_answers) == 1
    label, detail = result.question_answers[0]
    assert label == ANSWERS_GENERATION_FAILED_LABEL == "[ANSWERS GENERATION FAILED]"
    assert "No tool_use block" in detail


def test_tailor_top_pick_propagates_cover_letter_generation_failure(tmp_path, monkeypatch):
    import accio.tailoring as tailoring_module

    resume_archive_path = tmp_path / "resume.md"
    resume_archive_path.write_text("RESUME ARCHIVE")
    answers_archive_path = tmp_path / "answers.md"
    answers_archive_path.write_text("ANSWERS ARCHIVE")

    monkeypatch.setattr(tailoring_module, "fetch_application_questions", lambda posting: [])

    with pytest.raises(ValueError):
        tailor_top_pick(
            _scored_posting(), resume_archive_path, answers_archive_path,
            resume_api_call=lambda system, prompt: _FakeTextResponse("DRAFTED RESUME"),
            cover_letter_api_call=lambda system, prompt: _FakeTextResponse("", stop_reason="refusal"),
        )


def test_tailor_top_pick_propagates_resume_generation_failure(tmp_path, monkeypatch):
    import accio.tailoring as tailoring_module

    resume_archive_path = tmp_path / "resume.md"
    resume_archive_path.write_text("RESUME ARCHIVE")
    answers_archive_path = tmp_path / "answers.md"
    answers_archive_path.write_text("ANSWERS ARCHIVE")

    monkeypatch.setattr(tailoring_module, "fetch_application_questions", lambda posting: [])

    def failing_resume_call(system, prompt):
        raise RuntimeError("simulated failure")

    with pytest.raises(RuntimeError):
        tailor_top_pick(
            _scored_posting(), resume_archive_path, answers_archive_path,
            resume_api_call=failing_resume_call,
        )


def test_revise_resume_includes_previous_draft_and_feedback_in_prompt():
    captured = {}

    def fake_api_call(system, prompt):
        captured["prompt"] = prompt
        return _FakeTextResponse("Revised resume text.")

    result = revise_resume(_posting(), "archive", "PREVIOUS RESUME TEXT", "make it shorter", api_call=fake_api_call)

    assert result == "Revised resume text."
    assert "PREVIOUS RESUME TEXT" in captured["prompt"]
    assert "make it shorter" in captured["prompt"]


def test_revise_resume_raises_on_early_stop_reason():
    def fake_api_call(system, prompt):
        return _FakeTextResponse("", stop_reason="max_tokens")

    with pytest.raises(ValueError):
        revise_resume(_posting(), "archive", "previous", "feedback", api_call=fake_api_call)


def test_revise_cover_letter_includes_previous_draft_and_feedback_in_prompt():
    captured = {}

    def fake_api_call(system, prompt):
        captured["prompt"] = prompt
        return _FakeTextResponse("Revised cover letter.")

    result = revise_cover_letter(
        _posting(), "resume archive", "answers archive", "drafted resume",
        "PREVIOUS COVER LETTER", "make it warmer", api_call=fake_api_call,
    )

    assert result == "Revised cover letter."
    assert "PREVIOUS COVER LETTER" in captured["prompt"]
    assert "make it warmer" in captured["prompt"]


def test_revise_answers_includes_previous_answers_and_feedback_in_prompt():
    questions = [ApplicationQuestion(label="Why us?")]
    captured = {}

    def fake_api_call(system, prompt):
        captured["prompt"] = prompt
        return _FakeToolResponse(content=[
            _FakeToolUseBlock({"answers": [{"index": 0, "answer": "Revised answer."}]})
        ])

    result = revise_answers(
        _posting(), questions, "resume archive", "answers archive",
        "drafted resume", "drafted cover letter", [("Why us?", "PREVIOUS ANSWER")],
        "be more specific", api_call=fake_api_call,
    )

    assert result == [("Why us?", "Revised answer.")]
    assert "PREVIOUS ANSWER" in captured["prompt"]
    assert "be more specific" in captured["prompt"]


def test_conftest_blocks_real_text_api_call():
    """The autouse fixture in conftest.py must stop any test that forgets to
    inject a fake api_call from reaching the real Anthropic API."""
    import accio.tailoring

    with pytest.raises(RuntimeError, match="real Anthropic API call"):
        accio.tailoring._default_text_api_call("System.", "Prompt.")


def test_conftest_blocks_real_answers_api_call():
    """The autouse fixture in conftest.py must stop any test that forgets to
    inject a fake api_call from reaching the real Anthropic API."""
    import accio.tailoring

    with pytest.raises(RuntimeError, match="real Anthropic API call"):
        accio.tailoring._default_answers_api_call("System.", "Prompt.")
