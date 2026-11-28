# Description-Based Relevance Scoring Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Have an LLM read each shortlisted job posting's real description and judge fit, so roles that share surface keywords but differ in substance (e.g. a customer-facing "Applied AI Engineer" vs. an internal "Staff+ Software Engineer, Deployment") are correctly told apart — something title/department keyword matching cannot do.

**Architecture:** Three sourcing fetchers start capturing each posting's description text (already present in the same API responses they already fetch, no new network round-trip). A new `accio.relevance` module takes the existing keyword scorer's top-20 shortlist, sends all 20 postings' descriptions to Claude Sonnet in one batched call, and gets back a tier (`strong fit` / `worth considering` / `not a fit`) + reason per posting. `pipeline.py` uses that to reorder the top 20 only; the untouched keyword-ranked tail (rank 21+) is appended below unchanged. Any failure in the relevance step (missing API key, network error, bad response) falls back to the original keyword order — the pipeline must never crash because of this step.

**Tech Stack:** Python 3.11+, `requests`, `PyYAML`, `pytest` (existing), plus the `anthropic` package (new — the pipeline's first live Anthropic API call).

**Spec:** `docs/superpowers/specs/2026-11-28-description-relevance-scoring-design.md`

## Global Constraints

- All real personal data (the real `data/targets.yaml`, `data/applications_log.csv`, `data/relevance_profile.md`) stays gitignored; only `data/.example/` ships in git. (Spec: Constraints; already enforced by `.gitignore`, no change needed here.)
- No tailoring, iMessage, or submission in this plan.
- The relevance pass must never make more than one Anthropic API call per `run_pipeline` invocation, regardless of how many postings were sourced that day. (Spec: Goals, Anti-goals.)
- The relevance pass's result only ever reorders the top 20 postings from the keyword scorer; it must never change the relative order of postings ranked 21st or lower, and a demoted top-20 posting must never be placed below rank 21. (Spec: Decided design — merge rule.)
- `ANTHROPIC_API_KEY` is read from the environment by the `anthropic` SDK's own default behavior — no custom credentials file, and the key must never be logged or included in any error message. (Spec: Constraints.)
- HTML-to-plain-text stripping uses stdlib/regex only — no new HTML-parsing dependency beyond `anthropic`. (Spec: Decided design, builder's call.)
- No caching of relevance results across runs. (Spec: Decided design, builder's call.)

## Review Focus

- A posting whose description fetch failed or is simply absent (description is `None` or empty) must not crash prompt-building or the relevance call — it should flow through like any other posting, just with an empty description noted. (Task 5)
- The relevance API response referencing an index with no matching posting (or omitting an index entirely) must not crash — that posting keeps its place in the fallback-safe tier rather than erroring. (Task 5)
- A malformed or unexpected-shape API response (no tool-use block, or a judgment missing a required field) must not crash the pipeline — falls back to the original keyword order. (Task 6)
- Any failure at all in the relevance step (bad/missing API key, network error, malformed response) must leave `run_pipeline`'s overall result identical in shape to what it would have been without this feature — same postings, same count, just unreordered. (Task 6)
- A shortlist smaller than the configured shortlist size (e.g. only 3 postings survived sourcing/dedup that day) must still be scored correctly — nothing in the flow should assume there are always exactly `SHORTLIST_SIZE` candidates. (Task 7)

---

### Task 1: Add description fields to `JobPosting`

**Files:**
- Modify: `src/accio/models.py`
- Test: `tests/test_models.py`

**Interfaces:**
- Produces: `JobPosting` gains two new optional fields, `description: str | None = None` and `additional_text: str | None = None`, after the existing `compensation_text` field.

- [ ] **Step 1: Write the failing test**

```python
def test_job_posting_description_fields_default_to_none():
    posting = JobPosting(
        source="greenhouse",
        company="Anthropic",
        title="Solutions Architect",
        department="Solutions",
        location="London",
        url="https://boards.greenhouse.io/anthropic/jobs/1",
        posted_date=date(2026, 11, 26),
    )

    assert posting.description is None
    assert posting.additional_text is None


def test_job_posting_accepts_description_and_additional_text():
    posting = JobPosting(
        source="lever",
        company="Spotify",
        title="Account Executive",
        department="Sales",
        location="London",
        url="https://jobs.lever.co/spotify/1",
        posted_date=date(2026, 11, 26),
        description="Full job description text.",
        additional_text="Compensation: $100k-$150k",
    )

    assert posting.description == "Full job description text."
    assert posting.additional_text == "Compensation: $100k-$150k"
```

Add both to `tests/test_models.py`, alongside the existing `test_job_posting_holds_expected_fields` test.

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_models.py -v`
Expected: FAIL with `TypeError: JobPosting.__init__() got an unexpected keyword argument 'description'` (first failing test) or `AttributeError` (second).

- [ ] **Step 3: Add the fields to `src/accio/models.py`**

```python
@dataclass(frozen=True)
class JobPosting:
    source: str
    company: str
    title: str
    department: str
    location: str
    url: str
    posted_date: date | None
    compensation_text: str | None = None
    description: str | None = None
    additional_text: str | None = None
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_models.py -v`
Expected: PASS (all tests in the file)

- [ ] **Step 5: Commit**

```bash
git add src/accio/models.py tests/test_models.py
git commit -m "Add description and additional_text fields to JobPosting"
```

---

### Task 2: Capture description text in the Greenhouse fetcher

**Files:**
- Modify: `src/accio/sourcing/greenhouse.py`
- Test: `tests/test_sourcing_greenhouse.py`

**Interfaces:**
- Consumes: `JobPosting` (Task 1) — now has `description`.
- Produces: `fetch_greenhouse_jobs` populates `description` from the HTML `content` field, stripped to plain text. Signature unchanged.

Greenhouse's job-board API only returns a posting's `content` HTML field when the URL includes `?content=true` (this project previously dropped that query param since nothing consumed the field — it now needs re-adding).

- [ ] **Step 1: Write the failing tests**

First, update the existing `test_fetch_greenhouse_jobs_requests_correct_url` test — it currently asserts the URL *without* `content=true`, with a comment explaining why; both the assertion and the comment are now wrong and must change:

```python
# Replace this existing test's body:
def test_fetch_greenhouse_jobs_requests_correct_url():
    captured_urls = []

    def fake_fetch(url):
        captured_urls.append(url)
        return {"jobs": []}

    fetch_greenhouse_jobs("Co", "co-token", fetch_json=fake_fetch)

    # No `content=true` -- nothing consumes the full job-description HTML
    # that param fetches, so it's dead weight on every request.
    assert captured_urls == [
        "https://boards-api.greenhouse.io/v1/boards/co-token/jobs"
    ]
```

```python
# With this (same test name, new assertion and comment):
def test_fetch_greenhouse_jobs_requests_correct_url():
    captured_urls = []

    def fake_fetch(url):
        captured_urls.append(url)
        return {"jobs": []}

    fetch_greenhouse_jobs("Co", "co-token", fetch_json=fake_fetch)

    # `content=true` is required to get the job description's HTML --
    # consumed by fetch_greenhouse_jobs to populate JobPosting.description.
    assert captured_urls == [
        "https://boards-api.greenhouse.io/v1/boards/co-token/jobs?content=true"
    ]
```

Then add these two new tests:

```python
def test_fetch_greenhouse_jobs_strips_html_content_to_plain_text():
    fake_response = {
        "jobs": [
            {
                "title": "Solutions Architect",
                "absolute_url": "https://boards.greenhouse.io/anthropic/jobs/1",
                "location": {"name": "London"},
                "departments": [{"name": "Solutions"}],
                "updated_at": "2026-11-26T10:00:00Z",
                "content": "<div><p>About the role</p><p>You will <b>advise</b> customers.</p></div>",
            }
        ]
    }

    postings = fetch_greenhouse_jobs(
        "Anthropic", "anthropic", fetch_json=lambda url: fake_response
    )

    assert postings[0].description == "About the role You will advise customers."


def test_fetch_greenhouse_jobs_handles_missing_content_field():
    fake_response = {
        "jobs": [
            {
                "title": "Role", "absolute_url": "https://x",
                "location": {"name": "Remote"}, "departments": [],
                "updated_at": None,
            }
        ]
    }

    postings = fetch_greenhouse_jobs("Co", "token", fetch_json=lambda url: fake_response)

    assert postings[0].description == ""
```

All three tests above go in `tests/test_sourcing_greenhouse.py`: the updated `test_fetch_greenhouse_jobs_requests_correct_url` replaces its existing body in place, and the two new tests (`test_fetch_greenhouse_jobs_strips_html_content_to_plain_text`, `test_fetch_greenhouse_jobs_handles_missing_content_field`) are added alongside the other tests in the file.

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_sourcing_greenhouse.py -v`
Expected: FAIL — the URL test fails (no `?content=true` in the current URL), the strip test fails (`AttributeError`/`None` where plain text expected since `description` isn't populated yet), the missing-content test fails similarly.

- [ ] **Step 3: Implement in `src/accio/sourcing/greenhouse.py`**

Change the URL constant and add an HTML-stripping helper, then populate `description`:

```python
GREENHOUSE_URL = "https://boards-api.greenhouse.io/v1/boards/{board_token}/jobs?content=true"
```

```python
import re  # add to existing imports
```

```python
def _strip_html(html: str | None) -> str:
    if not html:
        return ""
    text = re.sub(r"<[^>]+>", " ", html)
    return re.sub(r"\s+", " ", text).strip()
```

In the `JobPosting(...)` construction inside `fetch_greenhouse_jobs`, add:

```python
                description=_strip_html(job.get("content")),
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_sourcing_greenhouse.py -v`
Expected: PASS (all tests, including the pre-existing ones)

- [ ] **Step 5: Commit**

```bash
git add src/accio/sourcing/greenhouse.py tests/test_sourcing_greenhouse.py
git commit -m "Capture description text in Greenhouse fetcher"
```

---

### Task 3: Capture description and additional text in the Lever fetcher

**Files:**
- Modify: `src/accio/sourcing/lever.py`
- Test: `tests/test_sourcing_lever.py`

**Interfaces:**
- Consumes: `JobPosting` (Task 1).
- Produces: `fetch_lever_jobs` populates `description` from `descriptionPlain` and `additional_text` from `additionalPlain`. Signature unchanged. No URL change — Lever's list endpoint already returns both fields without extra query parameters.

- [ ] **Step 1: Write the failing test**

```python
def test_fetch_lever_jobs_captures_description_and_additional_text():
    fake_response = [
        {
            "text": "Account Executive",
            "hostedUrl": "https://jobs.lever.co/spotify/1",
            "categories": {"department": "Sales", "location": "London"},
            "createdAt": 1795600000000,
            "descriptionPlain": "Full job description text.",
            "additionalPlain": "Compensation: $100k-$150k plus equity",
        }
    ]

    postings = fetch_lever_jobs(
        "Spotify", "spotify", fetch_json=lambda url: fake_response
    )

    assert postings[0].description == "Full job description text."
    assert postings[0].additional_text == "Compensation: $100k-$150k plus equity"


def test_fetch_lever_jobs_handles_missing_description_fields():
    fake_response = [
        {"text": "Role", "hostedUrl": "https://jobs.lever.co/co/2"}
    ]

    postings = fetch_lever_jobs("Co", "co", fetch_json=lambda url: fake_response)

    assert postings[0].description == ""
    assert postings[0].additional_text == ""
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_sourcing_lever.py -v`
Expected: FAIL (`description`/`additional_text` are `None`, not the expected strings/empty strings, since the fetcher doesn't populate them yet)

- [ ] **Step 3: Implement in `src/accio/sourcing/lever.py`**

In the `JobPosting(...)` construction inside `fetch_lever_jobs`, add:

```python
                description=job.get("descriptionPlain") or "",
                additional_text=job.get("additionalPlain") or "",
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_sourcing_lever.py -v`
Expected: PASS (all tests, including pre-existing ones)

- [ ] **Step 5: Commit**

```bash
git add src/accio/sourcing/lever.py tests/test_sourcing_lever.py
git commit -m "Capture description and additional text in Lever fetcher"
```

---

### Task 4: Capture description text in the Ashby fetcher

**Files:**
- Modify: `src/accio/sourcing/ashby.py`
- Test: `tests/test_sourcing_ashby.py`

**Interfaces:**
- Consumes: `JobPosting` (Task 1).
- Produces: `fetch_ashby_jobs` populates `description` from `descriptionPlain`. Signature unchanged. No URL change — Ashby's list endpoint already returns this field by default.

- [ ] **Step 1: Write the failing test**

```python
def test_fetch_ashby_jobs_captures_description():
    fake_response = {
        "jobs": [
            {
                "title": "Enterprise Customer Success Manager",
                "department": "Customer Success",
                "location": "New York",
                "publishedAt": "2026-07-01T14:18:53.180+00:00",
                "jobUrl": "https://jobs.ashbyhq.com/harvey/1",
                "descriptionPlain": "Full job description text.",
            }
        ],
        "apiVersion": "1",
    }

    postings = fetch_ashby_jobs(
        "Harvey", "harvey", fetch_json=lambda url: fake_response
    )

    assert postings[0].description == "Full job description text."


def test_fetch_ashby_jobs_handles_missing_description():
    fake_response = {"jobs": [{"title": "Role", "jobUrl": "https://x"}], "apiVersion": "1"}

    postings = fetch_ashby_jobs("Co", "co", fetch_json=lambda url: fake_response)

    assert postings[0].description == ""
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_sourcing_ashby.py -v`
Expected: FAIL (`description` is `None`, not the expected string/empty string)

- [ ] **Step 3: Implement in `src/accio/sourcing/ashby.py`**

In the `JobPosting(...)` construction inside `fetch_ashby_jobs`, add:

```python
                description=job.get("descriptionPlain") or "",
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_sourcing_ashby.py -v`
Expected: PASS (all tests, including pre-existing ones)

- [ ] **Step 5: Commit**

```bash
git add src/accio/sourcing/ashby.py tests/test_sourcing_ashby.py
git commit -m "Capture description text in Ashby fetcher"
```

---

### Task 5: Relevance list functions — truncation and judgment application

**Files:**
- Create: `src/accio/relevance.py`
- Test: `tests/test_relevance.py`

**Interfaces:**
- Consumes: `ScoredPosting` from `accio.scoring` (fields: `posting: JobPosting`, `score: float`, `reasons: list[str]`).
- Produces:
  - `TIER_ORDER: dict[str, int]` = `{"strong fit": 0, "worth considering": 1, "not a fit": 2}`
  - `MAX_DESCRIPTION_LENGTH: int` = `2000`
  - `truncate_description(text: str | None, max_length: int = MAX_DESCRIPTION_LENGTH) -> str`
  - `apply_relevance_judgments(shortlist: list[ScoredPosting], judgments: list[dict]) -> list[ScoredPosting]` — each judgment dict has keys `"index"` (int), `"tier"` (one of the `TIER_ORDER` keys), `"reason"` (str).

This task covers only the pure, deterministic list-manipulation logic — no API shape, no network, no file I/O. Task 6 builds on top of it.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_relevance.py
from datetime import date

from accio.models import JobPosting
from accio.relevance import (
    MAX_DESCRIPTION_LENGTH,
    TIER_ORDER,
    apply_relevance_judgments,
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
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_relevance.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'accio.relevance'`

- [ ] **Step 3: Implement `src/accio/relevance.py`**

```python
from __future__ import annotations

from accio.scoring import ScoredPosting

MAX_DESCRIPTION_LENGTH = 2000

TIER_ORDER = {
    "strong fit": 0,
    "worth considering": 1,
    "not a fit": 2,
}


def truncate_description(text: str | None, max_length: int = MAX_DESCRIPTION_LENGTH) -> str:
    if not text:
        return ""
    return text[:max_length]


def apply_relevance_judgments(
    shortlist: list[ScoredPosting], judgments: list[dict]
) -> list[ScoredPosting]:
    judgment_by_index = {judgment["index"]: judgment for judgment in judgments}

    annotated: list[tuple[int, float, ScoredPosting]] = []
    for index, scored in enumerate(shortlist):
        judgment = judgment_by_index.get(index)
        if judgment is None:
            annotated.append((TIER_ORDER["not a fit"], -scored.score, scored))
            continue
        reason = f"relevance ({judgment['tier']}): {judgment['reason']}"
        updated = ScoredPosting(
            posting=scored.posting,
            score=scored.score,
            reasons=[*scored.reasons, reason],
        )
        annotated.append((TIER_ORDER[judgment["tier"]], -scored.score, updated))

    annotated.sort(key=lambda item: (item[0], item[1]))
    return [item[2] for item in annotated]
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_relevance.py -v`
Expected: PASS (all tests)

- [ ] **Step 5: Commit**

```bash
git add src/accio/relevance.py tests/test_relevance.py
git commit -m "Add relevance list functions: truncation and judgment application"
```

---

### Task 6: Relevance API call and orchestration

**Files:**
- Modify: `src/accio/relevance.py`
- Modify: `tests/test_relevance.py`

**Interfaces:**
- Consumes: `truncate_description`, `apply_relevance_judgments`, `TIER_ORDER` (Task 5); `ScoredPosting` (`accio.scoring`).
- Produces:
  - `RELEVANCE_MODEL: str` = `"claude-sonnet-5-5"`
  - `RELEVANCE_TOOL: dict` — the Anthropic tool-use schema (exact shape below)
  - `build_relevance_prompt(shortlist: list[ScoredPosting]) -> str`
  - `parse_relevance_judgments(response: object) -> list[dict]`
  - `call_relevance_api(shortlist: list[ScoredPosting], profile: str, api_call: Callable[[str, str], object] | None = None) -> list[dict]`
  - `score_relevance(shortlist: list[ScoredPosting], profile_path: Path, api_call: Callable[[str, str], object] | None = None) -> list[ScoredPosting]` — the top-level function Task 7 calls. On any exception (missing/invalid API key, network failure, malformed response, missing profile file), logs a warning and returns `shortlist` unchanged, in its original order.

**Exact Anthropic tool-use schema** (this is the structured-output contract the model must follow — pin it exactly, do not leave it to runtime invention):

```python
RELEVANCE_TOOL = {
    "name": "relevance_judgments",
    "description": (
        "Relevance judgment for each shortlisted job posting, in the same "
        "order they were given in the prompt."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "judgments": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "index": {
                            "type": "integer",
                            "description": "0-based index of the posting, matching its position in the prompt",
                        },
                        "tier": {
                            "type": "string",
                            "enum": ["strong fit", "worth considering", "not a fit"],
                        },
                        "reason": {
                            "type": "string",
                            "description": "One short sentence explaining the judgment, grounded in the posting's actual description.",
                        },
                    },
                    "required": ["index", "tier", "reason"],
                },
            },
        },
        "required": ["judgments"],
    },
}
```

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_relevance.py`:

```python
from pathlib import Path

from accio.relevance import (
    build_relevance_prompt,
    call_relevance_api,
    parse_relevance_judgments,
    score_relevance,
)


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
```

Add `import pytest` to the top of `tests/test_relevance.py` if not already present from Task 5 (Task 5's tests didn't need it).

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_relevance.py -v`
Expected: FAIL — `ImportError`/`AttributeError` for the not-yet-defined names (`build_relevance_prompt`, `call_relevance_api`, `parse_relevance_judgments`, `score_relevance`).

- [ ] **Step 3: Implement in `src/accio/relevance.py`**

Add imports, constants, and functions:

```python
import logging
from pathlib import Path
from typing import Callable

logger = logging.getLogger(__name__)

RELEVANCE_MODEL = "claude-sonnet-5-5"

RELEVANCE_TOOL = {
    "name": "relevance_judgments",
    "description": (
        "Relevance judgment for each shortlisted job posting, in the same "
        "order they were given in the prompt."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "judgments": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "index": {
                            "type": "integer",
                            "description": "0-based index of the posting, matching its position in the prompt",
                        },
                        "tier": {
                            "type": "string",
                            "enum": ["strong fit", "worth considering", "not a fit"],
                        },
                        "reason": {
                            "type": "string",
                            "description": "One short sentence explaining the judgment, grounded in the posting's actual description.",
                        },
                    },
                    "required": ["index", "tier", "reason"],
                },
            },
        },
        "required": ["judgments"],
    },
}


def build_relevance_prompt(shortlist: list[ScoredPosting]) -> str:
    sections = ["Judge the relevance of each of these job postings:\n"]
    for index, scored in enumerate(shortlist):
        posting = scored.posting
        sections.append(
            f"[{index}] {posting.title} at {posting.company} "
            f"({posting.department}, {posting.location})\n"
            f"Description: {truncate_description(posting.description)}\n"
        )
    return "\n".join(sections)


def parse_relevance_judgments(response: object) -> list[dict]:
    for block in response.content:
        if getattr(block, "type", None) == "tool_use":
            return block.input["judgments"]
    raise ValueError("No tool_use block found in relevance API response")


def call_relevance_api(
    shortlist: list[ScoredPosting],
    profile: str,
    api_call: Callable[[str, str], object] | None = None,
) -> list[dict]:
    api_call = api_call or _default_api_call
    prompt = build_relevance_prompt(shortlist)
    response = api_call(profile, prompt)
    return parse_relevance_judgments(response)


def _default_api_call(profile: str, prompt: str) -> object:
    import anthropic

    client = anthropic.Anthropic()
    return client.messages.create(
        model=RELEVANCE_MODEL,
        max_tokens=4096,
        system=profile,
        messages=[{"role": "user", "content": prompt}],
        tools=[RELEVANCE_TOOL],
        tool_choice={"type": "tool", "name": "relevance_judgments"},
    )


def score_relevance(
    shortlist: list[ScoredPosting],
    profile_path: Path,
    api_call: Callable[[str, str], object] | None = None,
) -> list[ScoredPosting]:
    try:
        profile = profile_path.read_text()
        judgments = call_relevance_api(shortlist, profile, api_call)
        return apply_relevance_judgments(shortlist, judgments)
    except Exception:
        logger.warning(
            "Relevance scoring failed, falling back to keyword-ranked order",
            exc_info=True,
        )
        return shortlist
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_relevance.py -v`
Expected: PASS (all tests in the file)

- [ ] **Step 5: Commit**

```bash
git add src/accio/relevance.py tests/test_relevance.py
git commit -m "Add relevance API call and orchestration with graceful fallback"
```

---

### Task 7: Wire relevance scoring into the pipeline

**Files:**
- Modify: `src/accio/pipeline.py`
- Modify: `tests/test_pipeline.py`
- Modify: `pyproject.toml`

**Interfaces:**
- Consumes: `score_relevance` (`accio.relevance`, Task 6).
- Produces: `run_pipeline` gains three new parameters (`profile_path`, `relevance_api_call`, `shortlist_size`), all with defaults, so every existing call site that doesn't pass them keeps working: `run_pipeline(targets_path: Path, log_path: Path, profile_path: Path = Path("data/relevance_profile.md"), today: date | None = None, relevance_api_call: Callable[[str, str], object] | None = None, shortlist_size: int = 20) -> list[ScoredPosting]`.

**Important — existing test safety:** `data/relevance_profile.md` is a real file that already exists in this project's working directory (not tracked in git, but present on disk). Without care, existing pipeline tests that call `run_pipeline` without overriding `profile_path` would pick up that real default path, succeed in reading it, and then attempt a **real, live Anthropic API call** during `python -m pytest`. Every existing test that reaches a successful `rank_postings` call must be updated to pass an explicit `profile_path` pointing at a nonexistent file under `tmp_path` (so `score_relevance` safely falls back via its own missing-file exception handling, with zero network activity) unless the test is specifically about relevance integration, in which case it must inject `relevance_api_call` explicitly too.

- [ ] **Step 1: Write the failing tests**

Update `tests/test_pipeline.py`. First, update the existing `test_run_pipeline_dedupes_and_ranks` call to pass a safe, nonexistent profile path (its assertions do not need to change — with no profile file, `score_relevance` falls back to the original keyword order, which is exactly what the test already asserts):

```python
    ranked = pipeline_module.run_pipeline(
        targets_path=targets_path,
        log_path=log_path,
        profile_path=tmp_path / "no_profile_here.md",
        today=date(2026, 11, 27),
    )
```

Then add two new tests:

```python
def test_run_pipeline_applies_relevance_reordering_to_shortlist(tmp_path: Path, monkeypatch):
    targets_path = tmp_path / "targets.yaml"
    targets_path.write_text(TARGETS_YAML)
    log_path = tmp_path / "applications_log.csv"
    log_path.write_text(LOG_CSV)
    profile_path = tmp_path / "relevance_profile.md"
    profile_path.write_text("Test profile.")

    def fake_greenhouse(company, board_token, fetch_json=None):
        return [
            JobPosting(
                source="greenhouse", company=company,
                title="Higher Keyword Score Role",
                department="Solutions", location="London",
                url="https://x/a", posted_date=date(2026, 11, 26),
                description="Internal infrastructure engineering.",
            ),
            JobPosting(
                source="greenhouse", company=company,
                title="Lower Keyword Score Role",
                department="Solutions", location="London",
                url="https://x/b", posted_date=date(2026, 1, 1),
                description="Customer-facing deployment role.",
            ),
        ]

    def fake_lever(company, company_slug, fetch_json=None):
        return []

    def fake_relevance_api_call(profile: str, prompt: str):
        class _Block:
            type = "tool_use"
            input = {
                "judgments": [
                    {"index": 0, "tier": "not a fit", "reason": "Internal engineering, not customer-facing."},
                    {"index": 1, "tier": "strong fit", "reason": "Customer-facing deployment role."},
                ]
            }

        class _Response:
            content = [_Block()]

        return _Response()

    monkeypatch.setattr(pipeline_module, "fetch_greenhouse_jobs", fake_greenhouse)
    monkeypatch.setattr(pipeline_module, "fetch_lever_jobs", fake_lever)

    ranked = pipeline_module.run_pipeline(
        targets_path=targets_path,
        log_path=log_path,
        profile_path=profile_path,
        today=date(2026, 11, 27),
        relevance_api_call=fake_relevance_api_call,
    )

    assert [scored.posting.title for scored in ranked] == [
        "Lower Keyword Score Role",
        "Higher Keyword Score Role",
    ]
```

This proves the relevance tier (strong fit beats not a fit) overrides the keyword score ordering (the "Higher Keyword Score Role" wins on freshness/keyword score alone but loses the final order because the relevance pass judged it `not a fit`).

```python
def test_run_pipeline_only_relevance_scores_the_shortlist_not_the_tail(tmp_path: Path, monkeypatch):
    """With shortlist_size=1 and two surviving postings, only the single
    shortlisted posting should ever reach the injected relevance_api_call --
    the second posting (the tail) must come back in its original
    keyword-ranked position, appended below, untouched by relevance scoring."""
    targets_path = tmp_path / "targets.yaml"
    targets_path.write_text(TARGETS_YAML)
    log_path = tmp_path / "applications_log.csv"
    log_path.write_text(LOG_CSV)
    profile_path = tmp_path / "relevance_profile.md"
    profile_path.write_text("Test profile.")

    def fake_greenhouse(company, board_token, fetch_json=None):
        return [
            JobPosting(
                source="greenhouse", company=company, title="Top Keyword Role",
                department="Solutions", location="London",
                url="https://x/a", posted_date=date(2026, 11, 26),
            ),
            JobPosting(
                source="greenhouse", company=company, title="Second Keyword Role",
                department="Solutions", location="London",
                url="https://x/b", posted_date=date(2026, 1, 1),
            ),
        ]

    def fake_lever(company, company_slug, fetch_json=None):
        return []

    received_shortlist_size = {}

    def fake_relevance_api_call(profile: str, prompt: str):
        received_shortlist_size["count"] = prompt.count("Description:")

        class _Block:
            type = "tool_use"
            input = {"judgments": [{"index": 0, "tier": "strong fit", "reason": "Good."}]}

        class _Response:
            content = [_Block()]

        return _Response()

    monkeypatch.setattr(pipeline_module, "fetch_greenhouse_jobs", fake_greenhouse)
    monkeypatch.setattr(pipeline_module, "fetch_lever_jobs", fake_lever)

    ranked = pipeline_module.run_pipeline(
        targets_path=targets_path,
        log_path=log_path,
        profile_path=profile_path,
        today=date(2026, 11, 27),
        relevance_api_call=fake_relevance_api_call,
        shortlist_size=1,
    )

    assert received_shortlist_size["count"] == 1
    assert [scored.posting.title for scored in ranked] == [
        "Top Keyword Role",
        "Second Keyword Role",
    ]
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_pipeline.py -v`
Expected: FAIL — `TypeError: run_pipeline() got an unexpected keyword argument 'profile_path'` (and similarly for `relevance_api_call`, `shortlist_size`) on the updated and new tests.

- [ ] **Step 3: Implement in `src/accio/pipeline.py`**

Add the import and update `run_pipeline`:

```python
from accio.relevance import score_relevance
```

```python
def run_pipeline(
    targets_path: Path,
    log_path: Path,
    profile_path: Path = Path("data/relevance_profile.md"),
    today: date | None = None,
    relevance_api_call=None,
    shortlist_size: int = 20,
) -> list[ScoredPosting]:
    today = today or date.today()
    targets = load_targets(targets_path)
    postings = fetch_all_postings(targets)
    log = read_application_log(log_path)
    fresh_postings = filter_already_applied(postings, log)
    ranked = rank_postings(fresh_postings, targets, today)

    shortlist = ranked[:shortlist_size]
    tail = ranked[shortlist_size:]
    rescored_shortlist = score_relevance(shortlist, profile_path, api_call=relevance_api_call)
    return rescored_shortlist + tail
```

Add a `--profile` argument to `main()`'s parser, mirroring `--targets`/`--log`, and pass it through:

```python
    parser.add_argument("--profile", type=Path, default=Path("data/relevance_profile.md"))
```

```python
        ranked = run_pipeline(args.targets, args.log, args.profile)
```

(The call to `run_pipeline` inside `main()` currently reads `run_pipeline(args.targets, args.log)` — change it to the three-positional-argument form above; `today`, `relevance_api_call`, and `shortlist_size` keep their defaults.)

- [ ] **Step 4: Add the `anthropic` dependency to `pyproject.toml`**

```toml
dependencies = [
    "requests>=2.31",
    "PyYAML>=6.0",
    "anthropic>=0.40",
]
```

Run `pip install -e ".[dev]"` to install it.

- [ ] **Step 5: Run tests to verify they pass**

Run: `python -m pytest tests/test_pipeline.py -v`
Expected: PASS (all tests, including the updated and new ones)

- [ ] **Step 6: Run the full test suite**

Run: `python -m pytest -v`
Expected: all tests across the whole project PASS, with zero network activity (every test either supplies `relevance_api_call` or a nonexistent `profile_path`)

- [ ] **Step 7: Commit**

```bash
git add src/accio/pipeline.py tests/test_pipeline.py pyproject.toml
git commit -m "Wire relevance scoring into the pipeline"
```

---

## After this plan

Running the pipeline for real now makes one live Anthropic API call per invocation (requires `ANTHROPIC_API_KEY` to be set in the environment):

```bash
export ANTHROPIC_API_KEY=sk-...
python -m accio.pipeline --targets data/targets.yaml --log data/applications_log.csv --profile data/relevance_profile.md
```

The printed output's `reasons` lines now include a `relevance (<tier>): <reason>` line for any of the top 20 that the relevance pass successfully judged. Compare today's output against a prior run (e.g. the "Staff+ Software Engineer, Deployment" vs. "Applied AI Engineer, Commercial" case from this design's own motivating example) to confirm the ordering actually changed as expected.

Tailoring, messaging (including the still-deferred backlog/multi-submission mechanism), and submission remain future work, per the design doc's Non-goals.
