# tests/test_relevance.py
from datetime import date
from pathlib import Path

import pytest

from accio.models import JobPosting
from accio.relevance import (
    MAX_DESCRIPTION_LENGTH,
    TIER_ORDER,
    apply_relevance_judgments,
    build_relevance_prompt,
    call_relevance_api,
    parse_relevance_judgments,
    score_relevance,
    truncate_description,
)
from accio.scoring import ScoredPosting


def _posting(title: str, description: str | None = "A description.") -> JobPosting:
    return JobPosting(
        source="greenhouse", company="Anthropic", title=title,
        department="Solutions", location="London",
        url=f"https://example.com/{title}", posted_date=date(2026, 11, 26),
        description=description,
    )


def _scored(title: str, score: float, description: str | None = "A description.") -> ScoredPosting:
    return ScoredPosting(
        posting=_posting(title, description), score=score, reasons=["list match: +5.0"]
    )


def test_truncate_description_returns_empty_string_for_none():
    assert truncate_description(None) == ""


def test_truncate_description_returns_empty_string_for_empty_string():
    assert truncate_description("") == ""


def test_truncate_description_passes_short_text_through_unchanged():
    assert truncate_description("Short description.") == "Short description."


def test_truncate_description_truncates_long_text_to_max_length():
    long_text = "x" * (MAX_DESCRIPTION_LENGTH + 500)

    result = truncate_description(long_text)

    assert len(result) == MAX_DESCRIPTION_LENGTH


def test_apply_relevance_judgments_reorders_by_tier():
    shortlist = [
        _scored("Software Engineer, Deployment", score=13.0),
        _scored("Applied AI Engineer, Commercial", score=7.0),
    ]
    judgments = [
        {"index": 0, "tier": "not a fit", "reason": "Internal infra engineering."},
        {"index": 1, "tier": "strong fit", "reason": "Customer-facing deployment role."},
    ]

    reordered = apply_relevance_judgments(shortlist, judgments)

    assert [scored.posting.title for scored in reordered] == [
        "Applied AI Engineer, Commercial",
        "Software Engineer, Deployment",
    ]


def test_apply_relevance_judgments_breaks_ties_within_tier_by_original_score():
    shortlist = [
        _scored("Lower Scored Strong Fit", score=5.0),
        _scored("Higher Scored Strong Fit", score=9.0),
    ]
    judgments = [
        {"index": 0, "tier": "strong fit", "reason": "Good match."},
        {"index": 1, "tier": "strong fit", "reason": "Also a good match."},
    ]

    reordered = apply_relevance_judgments(shortlist, judgments)

    assert [scored.posting.title for scored in reordered] == [
        "Higher Scored Strong Fit",
        "Lower Scored Strong Fit",
    ]


def test_apply_relevance_judgments_appends_reason_without_losing_existing_reasons():
    shortlist = [_scored("Some Role", score=5.0)]
    judgments = [{"index": 0, "tier": "strong fit", "reason": "Matches well."}]

    reordered = apply_relevance_judgments(shortlist, judgments)

    assert reordered[0].reasons[0] == "list match: +5.0"
    assert "strong fit" in reordered[0].reasons[-1]
    assert "Matches well." in reordered[0].reasons[-1]


def test_apply_relevance_judgments_handles_missing_index_without_crashing():
    """A posting whose index never appears in the judgments list (the model
    skipped it, or the response is incomplete) must not crash -- it keeps
    its original score/reasons and sorts to the bottom tier rather than
    erroring."""
    shortlist = [
        _scored("Judged Role", score=5.0),
        _scored("Unjudged Role", score=9.0),
    ]
    judgments = [{"index": 0, "tier": "strong fit", "reason": "Matches well."}]

    reordered = apply_relevance_judgments(shortlist, judgments)

    assert [scored.posting.title for scored in reordered] == [
        "Judged Role",
        "Unjudged Role",
    ]
    assert reordered[1].reasons == ["list match: +5.0"]  # unchanged, no reason appended


def test_apply_relevance_judgments_handles_posting_with_no_description():
    """A posting that reached the relevance step with an empty/None
    description (fetch succeeded but no description text was available)
    must be handled like any other -- this function only manipulates the
    list, it never reads .description itself, so this is a sanity check
    that such a posting flows through unchanged when present in the input."""
    shortlist = [_scored("No Description Role", score=5.0, description=None)]
    judgments = [{"index": 0, "tier": "worth considering", "reason": "Unclear from the listing."}]

    reordered = apply_relevance_judgments(shortlist, judgments)

    assert reordered[0].posting.description is None
    assert len(reordered) == 1


def test_apply_relevance_judgments_handles_unrecognized_tier_without_crashing():
    shortlist = [
        _scored("Bad Tier Role", score=9.0),
        _scored("Good Tier Role", score=5.0),
    ]
    judgments = [
        {"index": 0, "tier": "maybe", "reason": "Not a recognized tier."},
        {"index": 1, "tier": "strong fit", "reason": "Matches well."},
    ]

    reordered = apply_relevance_judgments(shortlist, judgments)

    assert [scored.posting.title for scored in reordered] == [
        "Good Tier Role",
        "Bad Tier Role",
    ]
    assert reordered[1].score == 9.0
    assert reordered[1].reasons == ["list match: +5.0"]  # unchanged, no reason appended


def test_apply_relevance_judgments_handles_judgment_missing_reason_without_crashing():
    shortlist = [_scored("Missing Reason Role", score=5.0)]
    judgments = [{"index": 0, "tier": "strong fit"}]

    reordered = apply_relevance_judgments(shortlist, judgments)

    assert reordered[0].reasons == ["list match: +5.0"]  # unchanged, no fabricated reason


class _FakeToolUseBlock:
    def __init__(self, input_data: dict):
        self.type = "tool_use"
        self.input = input_data


class _FakeResponse:
    def __init__(self, content: list):
        self.content = content


def test_build_relevance_prompt_includes_title_company_and_description():
    shortlist = [_scored("Solutions Architect", score=10.0)]

    prompt = build_relevance_prompt(shortlist)

    assert "Solutions Architect" in prompt
    assert "Anthropic" in prompt
    assert "A description." in prompt
    assert "[0]" in prompt


def test_build_relevance_prompt_handles_posting_with_no_description():
    shortlist = [_scored("No Description Role", score=5.0, description=None)]

    prompt = build_relevance_prompt(shortlist)

    assert "No Description Role" in prompt  # does not crash on None description


def test_parse_relevance_judgments_extracts_tool_use_input():
    response = _FakeResponse(content=[
        _FakeToolUseBlock({"judgments": [{"index": 0, "tier": "strong fit", "reason": "Good."}]})
    ])

    judgments = parse_relevance_judgments(response)

    assert judgments == [{"index": 0, "tier": "strong fit", "reason": "Good."}]


def test_parse_relevance_judgments_raises_when_no_tool_use_block():
    response = _FakeResponse(content=[])

    with pytest.raises(ValueError):
        parse_relevance_judgments(response)


def test_call_relevance_api_uses_injected_api_call_and_parses_result():
    shortlist = [_scored("Solutions Architect", score=10.0)]
    captured = {}

    def fake_api_call(profile: str, prompt: str):
        captured["profile"] = profile
        captured["prompt"] = prompt
        return _FakeResponse(content=[
            _FakeToolUseBlock({"judgments": [{"index": 0, "tier": "strong fit", "reason": "Good."}]})
        ])

    judgments = call_relevance_api(shortlist, "Profile text.", api_call=fake_api_call)

    assert judgments == [{"index": 0, "tier": "strong fit", "reason": "Good."}]
    assert captured["profile"] == "Profile text."
    assert "Solutions Architect" in captured["prompt"]


def test_score_relevance_reorders_shortlist_on_success(tmp_path: Path):
    profile_path = tmp_path / "relevance_profile.md"
    profile_path.write_text("Test profile.")
    shortlist = [
        _scored("Software Engineer, Deployment", score=13.0),
        _scored("Applied AI Engineer, Commercial", score=7.0),
    ]

    def fake_api_call(profile: str, prompt: str):
        return _FakeResponse(content=[
            _FakeToolUseBlock({"judgments": [
                {"index": 0, "tier": "not a fit", "reason": "Internal infra engineering."},
                {"index": 1, "tier": "strong fit", "reason": "Customer-facing deployment role."},
            ]})
        ])

    result = score_relevance(shortlist, profile_path, api_call=fake_api_call)

    assert [scored.posting.title for scored in result] == [
        "Applied AI Engineer, Commercial",
        "Software Engineer, Deployment",
    ]


def test_score_relevance_falls_back_to_original_order_when_profile_file_missing(tmp_path: Path):
    """No ANTHROPIC_API_KEY, no network, nothing -- a missing profile file
    is the cheapest way to simulate 'this step can't run', and the pipeline
    must still produce its normal result rather than crash."""
    missing_profile_path = tmp_path / "does_not_exist.md"
    shortlist = [
        _scored("First", score=10.0),
        _scored("Second", score=5.0),
    ]

    result = score_relevance(shortlist, missing_profile_path)

    assert [scored.posting.title for scored in result] == ["First", "Second"]
    assert result[0].reasons == shortlist[0].reasons  # no relevance reason appended


def test_score_relevance_falls_back_to_original_order_when_api_call_raises(tmp_path: Path, caplog):
    profile_path = tmp_path / "relevance_profile.md"
    profile_path.write_text("Test profile.")
    shortlist = [_scored("First", score=10.0), _scored("Second", score=5.0)]

    def failing_api_call(profile: str, prompt: str):
        raise RuntimeError("simulated API failure (e.g. missing or invalid API key)")

    with caplog.at_level("WARNING"):
        result = score_relevance(shortlist, profile_path, api_call=failing_api_call)

    assert [scored.posting.title for scored in result] == ["First", "Second"]
    assert any("relevance" in record.message.lower() for record in caplog.records)


def test_score_relevance_falls_back_to_original_order_on_malformed_response(tmp_path: Path):
    """The response parses as a response object but has no tool_use block --
    e.g. the model declined to call the tool. Must not crash."""
    profile_path = tmp_path / "relevance_profile.md"
    profile_path.write_text("Test profile.")
    shortlist = [_scored("First", score=10.0), _scored("Second", score=5.0)]

    def malformed_api_call(profile: str, prompt: str):
        return _FakeResponse(content=[])

    result = score_relevance(shortlist, profile_path, api_call=malformed_api_call)

    assert [scored.posting.title for scored in result] == ["First", "Second"]
