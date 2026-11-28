from datetime import date

import pytest

from accio.models import JobPosting
from accio.tailoring import (
    TailoredMaterials,
    build_cover_letter_prompt,
    build_resume_prompt,
    generate_cover_letter,
    generate_resume,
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
