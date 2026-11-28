# Tailoring Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** For each day's single top-ranked posting, fetch its real application questions from the ATS and generate a tailored resume, cover letter, and draft answers to its genuine free-text essay questions — drawing on `data/repository-resume.md` and `data/repository-application-answers.md`.

**Architecture:** Three new per-platform HTTP-based fetchers retrieve each ATS's real application-question schema (confirmed live: Greenhouse REST, Ashby GraphQL, Lever's embedded-JSON-in-HTML — no browser automation anywhere), filtered to free-text/essay fields only. A new `src/accio/tailoring.py` module runs three sequenced Claude calls (resume → cover letter → answers, each seeing the previous step's output) to generate the materials, following the same injectable-`api_call`/never-make-a-real-call-in-tests discipline as `relevance.py` — but, unlike `relevance.py`, a tailoring failure has nothing sensible to fall back to, so it must raise and be reported clearly, never silently swallowed.

**Tech Stack:** Python 3.11+, `requests` (existing), `anthropic` (existing). No new dependency.

**Spec:** `docs/superpowers/specs/2026-11-28-tailoring-design.md`

## Global Constraints

- Only the single top-ranked posting (`ranked[0]`) is ever tailored — never the whole shortlist.
- Only genuine free-text/essay application-form fields are in scope for drafted answers. Confirmed exact field-type checks per platform (live research): Greenhouse — `fields[0]["type"] == "textarea"`; Lever — embedded field `"type": "textarea"`; Ashby — `field["type"] == "LongText"`. All other field types (contact info, file uploads, selects, booleans) are out of scope.
- No browser automation, no new dependency. All three platforms' application-question data is reachable via plain HTTP (`requests`, already a dependency).
- Tests must never make a real network/API call — same injectable-call discipline already used throughout (`fetch_json`-style injection for HTTP, `api_call`-style injection for the Anthropic API). `tests/conftest.py`'s existing autouse structural backstop must be extended to also block tailoring's real API call functions, not just `relevance.py`'s.
- **A tailoring generation failure must never be silently swallowed into an incomplete-looking success.** Unlike `relevance.py`'s broad-except-and-fall-back-to-keyword-order pattern (which has a sensible fallback), there is no sensible fallback for a failed resume/cover-letter/answers generation — the generation functions must let exceptions propagate (no internal try/except), and the one place that catches them (the CLI) must report the failure clearly and distinctly from a successful result, not print something that looks like a complete-but-empty result.
- A real application-question fetch failure (network error, or the ATS changed its response shape) must be surfaced distinctly from "fetched successfully, found zero free-text fields" — the latter is a genuine, common, benign outcome (confirmed live: a real Spotify Lever posting had none). Convention (builder's call, consistent with the GAP-marker convention below): represent a fetch failure as a single marker entry in the final `question_answers` list, e.g. `("[QUESTIONS UNAVAILABLE]", "<reason>")`, rather than an empty list indistinguishable from the benign case.
- Every generation call must instruct the model never to state a GAP-tagged archive topic as settled fact. When an essay question can't be honestly answered from the archives, the drafted answer must carry a `[GAP: ...]` marker (reusing the archives' own existing bracket convention) rather than inventing content.
- Model: `claude-opus-5-5` for all three generation calls (writing quality matters more here than in relevance scoring's short tier judgment, and the GAP-flagging discipline benefits from the more capable model's instruction-following). `max_tokens=16000` for all three (same generous-headroom lesson as `relevance.py`, since adaptive thinking is on by default for this model and counts against `max_tokens`). No forced `tool_choice` on this model (confirmed: Opus 5.5 also rejects forced `tool_choice` with a 400) — any tool-use call must use `{"type": "auto"}` plus `strict: True` plus an explicit prompt instruction, exactly like `relevance.py`'s already-fixed pattern.

## Review Focus

- A posting whose application-question fetch fails (network error, ATS response-shape change) must produce a distinct `[QUESTIONS UNAVAILABLE]`-style marker, not an empty list that looks identical to "genuinely found zero essay questions." (Task 4)
- A generation call whose response ends early (`stop_reason` of `"max_tokens"` or `"refusal"`) must raise clearly rather than silently returning truncated or empty text. (Task 5, exercised again by Tasks 6 and 7)
- An essay question that can't be honestly answered from the archives (a GAP-tagged topic) must come back with a `[GAP: ...]` marker in its answer, never fabricated prose presented as fact. (Task 7)
- A tailoring failure at any step must not take down the whole CLI run or hide the ranked-list output that already succeeded — the CLI must still print the ranking, then report the tailoring failure distinctly and separately. (Task 9)
- A posting from a `source` value the question-dispatcher doesn't recognize (shouldn't happen given only three sources exist today, but the dispatch function must not raise a confusing low-level error) must fail in a way that's clearly attributable to an unknown source. (Task 4)

---

### Task 1: `ApplicationQuestion` model and Greenhouse application-question fetcher

**Files:**
- Modify: `src/accio/models.py`
- Modify: `src/accio/sourcing/greenhouse.py`
- Test: `tests/test_models.py`
- Test: `tests/test_sourcing_greenhouse.py`

**Interfaces:**
- Produces: `ApplicationQuestion` frozen dataclass (`label: str`, `description: str | None = None`).
- Produces: `fetch_greenhouse_application_questions(board_token: str, job_id: str, fetch_json: Callable[[str], dict] | None = None) -> list[ApplicationQuestion]`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_models.py — add after the existing JobPosting tests
def test_application_question_holds_label_and_optional_description():
    question = ApplicationQuestion(label="Why Anthropic?")
    assert question.label == "Why Anthropic?"
    assert question.description is None

    with_description = ApplicationQuestion(label="Tell us more", description="Optional context")
    assert with_description.description == "Optional context"
```

Add `from accio.models import ApplicationQuestion, JobPosting` to the existing import line.

```python
# tests/test_sourcing_greenhouse.py — add at the end
def test_fetch_greenhouse_application_questions_requests_correct_url():
    captured_urls = []

    def fake_fetch(url):
        captured_urls.append(url)
        return {"questions": []}

    fetch_greenhouse_application_questions("anthropic", "5456619008", fetch_json=fake_fetch)

    assert captured_urls == [
        "https://boards-api.greenhouse.io/v1/boards/anthropic/jobs/5456619008?questions=true"
    ]


def test_fetch_greenhouse_application_questions_filters_to_textarea_fields_only():
    fake_response = {
        "questions": [
            {"label": "First Name", "fields": [{"type": "input_text"}]},
            {"label": "Resume/CV", "fields": [{"type": "input_file"}]},
            {"label": "Why Anthropic?", "fields": [{"type": "textarea"}]},
            {
                "label": "Do you require visa sponsorship?",
                "fields": [{"type": "multi_value_single_select"}],
            },
            {"label": "Additional Information", "fields": [{"type": "textarea"}]},
        ]
    }

    questions = fetch_greenhouse_application_questions(
        "anthropic", "5456619008", fetch_json=lambda url: fake_response
    )

    assert [q.label for q in questions] == ["Why Anthropic?", "Additional Information"]


def test_fetch_greenhouse_application_questions_handles_missing_questions_key():
    questions = fetch_greenhouse_application_questions(
        "co", "1", fetch_json=lambda url: {}
    )

    assert questions == []
```

Add `from accio.sourcing.greenhouse import fetch_greenhouse_application_questions, fetch_greenhouse_jobs` to the existing import (combine with the existing `fetch_greenhouse_jobs` import).

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_models.py tests/test_sourcing_greenhouse.py -v`
Expected: FAIL — `ImportError`/`AttributeError` for `ApplicationQuestion` and `fetch_greenhouse_application_questions`, which don't exist yet.

- [ ] **Step 3: Implement**

In `src/accio/models.py`, add after `JobPosting`:

```python
@dataclass(frozen=True)
class ApplicationQuestion:
    label: str
    description: str | None = None
```

In `src/accio/sourcing/greenhouse.py`, add a new URL constant and function:

```python
GREENHOUSE_JOB_URL = (
    "https://boards-api.greenhouse.io/v1/boards/{board_token}/jobs/{job_id}?questions=true"
)


def fetch_greenhouse_application_questions(
    board_token: str,
    job_id: str,
    fetch_json: Callable[[str], dict] | None = None,
) -> list[ApplicationQuestion]:
    fetch_json = fetch_json or _default_fetch_json
    data = fetch_json(GREENHOUSE_JOB_URL.format(board_token=board_token, job_id=job_id))

    questions = []
    for question in data.get("questions", []):
        fields = question.get("fields") or []
        if fields and fields[0].get("type") == "textarea":
            questions.append(
                ApplicationQuestion(
                    label=question["label"],
                    description=question.get("description"),
                )
            )
    return questions
```

Add `from accio.models import ApplicationQuestion, JobPosting` (combine with the existing `JobPosting` import).

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_models.py tests/test_sourcing_greenhouse.py -v`
Expected: PASS (all tests, including pre-existing ones)

- [ ] **Step 5: Commit**

```bash
git add src/accio/models.py src/accio/sourcing/greenhouse.py tests/test_models.py tests/test_sourcing_greenhouse.py
git commit -m "Add ApplicationQuestion model and Greenhouse application-question fetcher"
```

---

### Task 2: Lever application-question fetcher (embedded JSON in HTML)

**Files:**
- Modify: `src/accio/sourcing/lever.py`
- Test: `tests/test_sourcing_lever.py`

**Interfaces:**
- Consumes: `ApplicationQuestion` (Task 1).
- Produces: `fetch_lever_application_questions(url: str, fetch_html: Callable[[str], str] | None = None) -> list[ApplicationQuestion]`.

Lever has no API for this. The real form schema is embedded as plain JSON inside the server-rendered HTML of the `/apply` page — confirmed live against a real Palantir posting:

```
{"createdAt":1462551479224,"text":"Additional Questions","instructions":"","type":"posting","fields":[{"type":"textarea","text":"What has been your favorite project or proudest accomplishment? Why?","description":"","required":false,"id":"9c81c9c9-636e-4d93-a96b-3cd16cfddc36"},{"type":"textarea","text":"Why do you want to work at Palantir?","description":"","required":false,"id":"06fe6159-d612-4ddb-9e60-d258984acb3b"}],"accountId":"...","id":"..."}
```

This JSON appears HTML-entity-encoded (`&quot;` for `"`) inside a `value="..."` HTML attribute. There can be more than one such embedded object on a page (Lever renders the form in multiple "cards"/sections) — extract and parse every match, not just the first, and collect `textarea`-typed fields from all of them.

- [ ] **Step 1: Write the failing tests**

```python
def test_fetch_lever_application_questions_appends_apply_to_hosted_url():
    captured_urls = []

    def fake_fetch_html(url):
        captured_urls.append(url)
        return ""

    fetch_lever_application_questions(
        "https://jobs.lever.co/palantir/6ed76ce8-4156-4b60-b120-403538bd66cd",
        fetch_html=fake_fetch_html,
    )

    assert captured_urls == [
        "https://jobs.lever.co/palantir/6ed76ce8-4156-4b60-b120-403538bd66cd/apply"
    ]


def test_fetch_lever_application_questions_does_not_double_append_apply():
    captured_urls = []

    def fake_fetch_html(url):
        captured_urls.append(url)
        return ""

    fetch_lever_application_questions(
        "https://jobs.lever.co/palantir/6ed76ce8-4156-4b60-b120-403538bd66cd/apply",
        fetch_html=fake_fetch_html,
    )

    assert captured_urls == [
        "https://jobs.lever.co/palantir/6ed76ce8-4156-4b60-b120-403538bd66cd/apply"
    ]


def test_fetch_lever_application_questions_extracts_textarea_fields_from_embedded_json():
    embedded_json = (
        '{&quot;text&quot;:&quot;Additional Questions&quot;,&quot;fields&quot;:['
        '{&quot;type&quot;:&quot;textarea&quot;,&quot;text&quot;:&quot;Why do you want to work at Palantir?&quot;,'
        '&quot;description&quot;:&quot;&quot;},'
        '{&quot;type&quot;:&quot;text&quot;,&quot;text&quot;:&quot;Current location&quot;}'
        ']}'
    )
    fake_html = f'<input type="hidden" value="{embedded_json}" name="cards[abc][baseTemplate]">'

    questions = fetch_lever_application_questions(
        "https://jobs.lever.co/palantir/1", fetch_html=lambda url: fake_html
    )

    assert [q.label for q in questions] == ["Why do you want to work at Palantir?"]


def test_fetch_lever_application_questions_collects_fields_from_multiple_embedded_cards():
    card_1 = '{&quot;fields&quot;:[{&quot;type&quot;:&quot;textarea&quot;,&quot;text&quot;:&quot;First question&quot;}]}'
    card_2 = '{&quot;fields&quot;:[{&quot;type&quot;:&quot;textarea&quot;,&quot;text&quot;:&quot;Second question&quot;}]}'
    fake_html = (
        f'<input type="hidden" value="{card_1}" name="cards[a][baseTemplate]">'
        f'<input type="hidden" value="{card_2}" name="cards[b][baseTemplate]">'
    )

    questions = fetch_lever_application_questions(
        "https://jobs.lever.co/co/1", fetch_html=lambda url: fake_html
    )

    assert [q.label for q in questions] == ["First question", "Second question"]


def test_fetch_lever_application_questions_handles_no_embedded_json():
    questions = fetch_lever_application_questions(
        "https://jobs.lever.co/co/1", fetch_html=lambda url: "<html>no form here</html>"
    )

    assert questions == []
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_sourcing_lever.py -v`
Expected: FAIL — `AttributeError`/`ImportError`, `fetch_lever_application_questions` doesn't exist yet.

- [ ] **Step 3: Implement `fetch_lever_application_questions` in `src/accio/sourcing/lever.py`**

```python
import html as html_lib
import json
import re
```

(add these three imports alongside the existing ones)

```python
_LEVER_CARD_JSON_PATTERN = re.compile(r'value="([^"]+)"[^>]*name="cards\[[^]]*\]\[baseTemplate\]"')


def fetch_lever_application_questions(
    url: str,
    fetch_html: Callable[[str], str] | None = None,
) -> list[ApplicationQuestion]:
    fetch_html = fetch_html or _default_fetch_html
    apply_url = url if url.endswith("/apply") else f"{url}/apply"
    content = fetch_html(apply_url)

    questions = []
    for match in _LEVER_CARD_JSON_PATTERN.finditer(content):
        try:
            card = json.loads(html_lib.unescape(match.group(1)))
        except json.JSONDecodeError:
            continue
        for field in card.get("fields", []):
            if field.get("type") == "textarea":
                questions.append(
                    ApplicationQuestion(
                        label=field["text"],
                        description=field.get("description") or None,
                    )
                )
    return questions


def _default_fetch_html(url: str) -> str:
    response = requests.get(url, timeout=10)
    response.raise_for_status()
    return response.text
```

Add `from accio.models import ApplicationQuestion, JobPosting` (combine with the existing `JobPosting` import).

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_sourcing_lever.py -v`
Expected: PASS (all tests, including pre-existing ones)

- [ ] **Step 5: Commit**

```bash
git add src/accio/sourcing/lever.py tests/test_sourcing_lever.py
git commit -m "Add Lever application-question fetcher (embedded JSON in HTML)"
```

---

### Task 3: Ashby application-question fetcher (GraphQL)

**Files:**
- Modify: `src/accio/sourcing/ashby.py`
- Test: `tests/test_sourcing_ashby.py`

**Interfaces:**
- Consumes: `ApplicationQuestion` (Task 1).
- Produces: `fetch_ashby_application_questions(org_slug: str, job_posting_id: str, post_json: Callable[[str, dict], dict] | None = None) -> list[ApplicationQuestion]`.

Confirmed live (against real Harvey and OpenAI postings): Ashby's apply page calls a GraphQL endpoint with a fixed query. The free-text essay field type is `"LongText"` (confirmed live against a real OpenAI posting's "Additional Information" field — `{"title": "Additional Information", "type": "LongText", "__autoSerializationID": "LongTextField"}`). Exact request body:

```python
ASHBY_GRAPHQL_URL = "https://jobs.ashbyhq.com/api/non-user-graphql?op=ApiJobPosting"

ASHBY_JOB_POSTING_QUERY = (
    "query ApiJobPosting($organizationHostedJobsPageName: String!, $jobPostingId: String!) {\n"
    "  jobPosting(\n"
    "    organizationHostedJobsPageName: $organizationHostedJobsPageName\n"
    "    jobPostingId: $jobPostingId\n"
    "  ) {\n"
    "    applicationForm {\n"
    "      sections {\n"
    "        fieldEntries {\n"
    "          field {\n"
    "            title\n"
    "            type\n"
    "          }\n"
    "        }\n"
    "      }\n"
    "    }\n"
    "  }\n"
    "}"
)
```

(This is a trimmed query asking only for the `title`/`type` fields this function needs — the real page's query asks for much more. A trimmed query is valid GraphQL and simpler to construct/test than reproducing the full page query verbatim.)

- [ ] **Step 1: Write the failing tests**

```python
def test_fetch_ashby_application_questions_posts_correct_operation():
    captured = []

    def fake_post_json(url, body):
        captured.append((url, body))
        return {"data": {"jobPosting": {"applicationForm": {"sections": []}}}}

    fetch_ashby_application_questions("harvey", "977e6184-2dc4-422b-8ab3-bc26bb73f778", post_json=fake_post_json)

    assert len(captured) == 1
    url, body = captured[0]
    assert url == "https://jobs.ashbyhq.com/api/non-user-graphql?op=ApiJobPosting"
    assert body["variables"] == {
        "organizationHostedJobsPageName": "harvey",
        "jobPostingId": "977e6184-2dc4-422b-8ab3-bc26bb73f778",
    }
    assert body["operationName"] == "ApiJobPosting"


def test_fetch_ashby_application_questions_filters_to_longtext_fields_only():
    fake_response = {
        "data": {
            "jobPosting": {
                "applicationForm": {
                    "sections": [
                        {
                            "fieldEntries": [
                                {"field": {"title": "Legal Name", "type": "String"}},
                                {"field": {"title": "Resume", "type": "File"}},
                                {"field": {"title": "Additional Information", "type": "LongText"}},
                            ]
                        },
                        {
                            "fieldEntries": [
                                {"field": {"title": "Why do you want to join?", "type": "LongText"}},
                            ]
                        },
                    ]
                }
            }
        }
    }

    questions = fetch_ashby_application_questions(
        "openai", "8fb1615c-34bf-47c4-a1d1-b7b2f836bbd3", post_json=lambda url, body: fake_response
    )

    assert [q.label for q in questions] == ["Additional Information", "Why do you want to join?"]


def test_fetch_ashby_application_questions_handles_missing_sections():
    questions = fetch_ashby_application_questions(
        "co", "1", post_json=lambda url, body: {"data": {"jobPosting": {"applicationForm": {}}}}
    )

    assert questions == []
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_sourcing_ashby.py -v`
Expected: FAIL — `fetch_ashby_application_questions` doesn't exist yet.

- [ ] **Step 3: Implement `fetch_ashby_application_questions` in `src/accio/sourcing/ashby.py`**

Add the `ASHBY_GRAPHQL_URL` and `ASHBY_JOB_POSTING_QUERY` constants shown above, then:

```python
def fetch_ashby_application_questions(
    org_slug: str,
    job_posting_id: str,
    post_json: Callable[[str, dict], dict] | None = None,
) -> list[ApplicationQuestion]:
    post_json = post_json or _default_post_json
    body = {
        "operationName": "ApiJobPosting",
        "variables": {
            "organizationHostedJobsPageName": org_slug,
            "jobPostingId": job_posting_id,
        },
        "query": ASHBY_JOB_POSTING_QUERY,
    }
    data = post_json(ASHBY_GRAPHQL_URL, body)

    sections = (
        data.get("data", {}).get("jobPosting", {}).get("applicationForm", {}).get("sections") or []
    )
    questions = []
    for section in sections:
        for entry in section.get("fieldEntries", []):
            field = entry.get("field", {})
            if field.get("type") == "LongText":
                questions.append(ApplicationQuestion(label=field["title"]))
    return questions


def _default_post_json(url: str, body: dict) -> dict:
    response = requests.post(url, json=body, timeout=10)
    response.raise_for_status()
    return response.json()
```

Add `from accio.models import ApplicationQuestion, JobPosting` (combine with the existing `JobPosting` import).

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_sourcing_ashby.py -v`
Expected: PASS (all tests, including pre-existing ones)

- [ ] **Step 5: Commit**

```bash
git add src/accio/sourcing/ashby.py tests/test_sourcing_ashby.py
git commit -m "Add Ashby application-question fetcher (GraphQL)"
```

---

### Task 4: Application-question dispatch with distinct failure surfacing

**Files:**
- Create: `src/accio/applications.py`
- Test: `tests/test_applications.py`

**Interfaces:**
- Consumes: `ApplicationQuestion`, `JobPosting` (`accio.models`); `fetch_greenhouse_application_questions`, `fetch_lever_application_questions`, `fetch_ashby_application_questions` (Tasks 1-3).
- Produces: `QUESTIONS_UNAVAILABLE_LABEL = "[QUESTIONS UNAVAILABLE]"`; `fetch_application_questions(posting: JobPosting) -> list[ApplicationQuestion] | None`. Returns `None` on any fetch/parse failure or an unrecognized `source`; returns `[]` (possibly empty) on a successful fetch that found no free-text fields. The `None`-vs-`[]` distinction is this function's entire purpose — Task 8's orchestrator converts a `None` result into the `QUESTIONS_UNAVAILABLE_LABEL` marker.

This function parses the identifiers each platform's fetcher needs directly out of `posting.url` — no need to cross-reference `TargetConfig`. Confirmed live URL shapes:
- Greenhouse: `https://job-boards.greenhouse.io/<board_token>/jobs/<job_id>` (also accept the older `boards.greenhouse.io` host — same path shape).
- Lever: `https://jobs.lever.co/<company_slug>/<job_id>` (`fetch_lever_application_questions` handles the `/apply` suffix itself).
- Ashby: `https://jobs.ashbyhq.com/<org_slug>/<job_posting_id>`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_applications.py
from datetime import date

from accio.applications import QUESTIONS_UNAVAILABLE_LABEL, fetch_application_questions
from accio.models import ApplicationQuestion, JobPosting


def _posting(source: str, url: str) -> JobPosting:
    return JobPosting(
        source=source, company="Co", title="Role", department="Dept",
        location="Remote", url=url, posted_date=date(2026, 11, 26),
    )


def test_fetch_application_questions_dispatches_to_greenhouse(monkeypatch):
    import accio.applications as applications_module

    captured = []

    def fake_fetch(board_token, job_id, fetch_json=None):
        captured.append((board_token, job_id))
        return [ApplicationQuestion(label="Why us?")]

    monkeypatch.setattr(applications_module, "fetch_greenhouse_application_questions", fake_fetch)

    posting = _posting("greenhouse", "https://job-boards.greenhouse.io/anthropic/jobs/5456619008")
    result = fetch_application_questions(posting)

    assert captured == [("anthropic", "5456619008")]
    assert result == [ApplicationQuestion(label="Why us?")]


def test_fetch_application_questions_dispatches_to_lever(monkeypatch):
    import accio.applications as applications_module

    captured = []

    def fake_fetch(url, fetch_html=None):
        captured.append(url)
        return [ApplicationQuestion(label="Why us?")]

    monkeypatch.setattr(applications_module, "fetch_lever_application_questions", fake_fetch)

    posting = _posting("lever", "https://jobs.lever.co/palantir/6ed76ce8-4156-4b60-b120-403538bd66cd")
    result = fetch_application_questions(posting)

    assert captured == ["https://jobs.lever.co/palantir/6ed76ce8-4156-4b60-b120-403538bd66cd"]
    assert result == [ApplicationQuestion(label="Why us?")]


def test_fetch_application_questions_dispatches_to_ashby(monkeypatch):
    import accio.applications as applications_module

    captured = []

    def fake_fetch(org_slug, job_posting_id, post_json=None):
        captured.append((org_slug, job_posting_id))
        return [ApplicationQuestion(label="Why us?")]

    monkeypatch.setattr(applications_module, "fetch_ashby_application_questions", fake_fetch)

    posting = _posting("ashby", "https://jobs.ashbyhq.com/harvey/977e6184-2dc4-422b-8ab3-bc26bb73f778")
    result = fetch_application_questions(posting)

    assert captured == [("harvey", "977e6184-2dc4-422b-8ab3-bc26bb73f778")]
    assert result == [ApplicationQuestion(label="Why us?")]


def test_fetch_application_questions_returns_none_on_fetch_failure(monkeypatch):
    import accio.applications as applications_module

    def fake_fetch(board_token, job_id, fetch_json=None):
        raise RuntimeError("network error")

    monkeypatch.setattr(applications_module, "fetch_greenhouse_application_questions", fake_fetch)

    posting = _posting("greenhouse", "https://job-boards.greenhouse.io/anthropic/jobs/5456619008")
    result = fetch_application_questions(posting)

    assert result is None


def test_fetch_application_questions_returns_empty_list_when_genuinely_no_questions(monkeypatch):
    import accio.applications as applications_module

    monkeypatch.setattr(
        applications_module, "fetch_lever_application_questions", lambda url, fetch_html=None: []
    )

    posting = _posting("lever", "https://jobs.lever.co/spotify/1")
    result = fetch_application_questions(posting)

    assert result == []


def test_fetch_application_questions_returns_none_for_unrecognized_source():
    posting = _posting("some_future_platform", "https://example.com/jobs/1")

    result = fetch_application_questions(posting)

    assert result is None
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_applications.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'accio.applications'`

- [ ] **Step 3: Implement `src/accio/applications.py`**

```python
from __future__ import annotations

import logging
import re

from accio.models import ApplicationQuestion, JobPosting
from accio.sourcing.ashby import fetch_ashby_application_questions
from accio.sourcing.greenhouse import fetch_greenhouse_application_questions
from accio.sourcing.lever import fetch_lever_application_questions

logger = logging.getLogger(__name__)

QUESTIONS_UNAVAILABLE_LABEL = "[QUESTIONS UNAVAILABLE]"

_GREENHOUSE_URL_PATTERN = re.compile(r"greenhouse\.io/([^/]+)/jobs/([^/?]+)")
_LEVER_URL_PATTERN = re.compile(r"lever\.co/([^/]+)/([^/?]+)")
_ASHBY_URL_PATTERN = re.compile(r"ashbyhq\.com/([^/]+)/([^/?]+)")


def fetch_application_questions(posting: JobPosting) -> list[ApplicationQuestion] | None:
    try:
        if posting.source == "greenhouse":
            match = _GREENHOUSE_URL_PATTERN.search(posting.url)
            if not match:
                return None
            board_token, job_id = match.groups()
            return fetch_greenhouse_application_questions(board_token, job_id)
        if posting.source == "lever":
            match = _LEVER_URL_PATTERN.search(posting.url)
            if not match:
                return None
            return fetch_lever_application_questions(posting.url)
        if posting.source == "ashby":
            match = _ASHBY_URL_PATTERN.search(posting.url)
            if not match:
                return None
            org_slug, job_posting_id = match.groups()
            return fetch_ashby_application_questions(org_slug, job_posting_id)
        logger.warning("Cannot fetch application questions: unrecognized source %r", posting.source)
        return None
    except Exception:
        logger.warning(
            "Failed to fetch application questions for %s at %s",
            posting.company, posting.url, exc_info=True,
        )
        return None
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_applications.py -v`
Expected: PASS (all tests)

- [ ] **Step 5: Commit**

```bash
git add src/accio/applications.py tests/test_applications.py
git commit -m "Add application-question dispatch with distinct fetch-failure signal"
```

---

### Task 5: Tailoring module skeleton and resume generation

**Files:**
- Create: `src/accio/tailoring.py`
- Test: `tests/test_tailoring.py`

**Interfaces:**
- Consumes: `JobPosting` (`accio.models`).
- Produces: `TAILORING_MODEL = "claude-opus-5-5"`; `TailoredMaterials` frozen dataclass (`resume_text: str`, `cover_letter_text: str`, `question_answers: list[tuple[str, str]]`); `build_resume_prompt(posting: JobPosting, resume_archive: str) -> str`; `generate_resume(posting: JobPosting, resume_archive: str, api_call: Callable[[str, str], object] | None = None) -> str`; `_default_text_api_call(system: str, prompt: str) -> object`; `_parse_text_response(response: object) -> str`.

This task establishes the shared plain-text generation plumbing (used again, unchanged, by Task 6's cover-letter generation) and the first of the three sequenced calls.

**Critical difference from `relevance.py`:** there is no `try/except`-and-fall-back here. `generate_resume` (and every function it calls) must let any exception propagate — a failed resume generation has nothing sensible to silently substitute, so the caller (eventually the CLI, Task 9) must see and report the real failure.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_tailoring.py
from datetime import date

import pytest

from accio.models import JobPosting
from accio.tailoring import (
    TailoredMaterials,
    build_resume_prompt,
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
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_tailoring.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'accio.tailoring'`

- [ ] **Step 3: Implement `src/accio/tailoring.py`**

```python
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from accio.models import JobPosting

TAILORING_MODEL = "claude-opus-5-5"

# Stop reasons meaning the model ended before producing usable output.
EARLY_STOP_REASONS = {"max_tokens", "refusal"}

ANTI_FABRICATION_INSTRUCTION = (
    "Never state a topic the archive tags as a GAP as settled fact. If a "
    "question can't be honestly answered from the archive, say so plainly "
    "in the answer using a \"[GAP: ...]\" marker instead of inventing content."
)


@dataclass(frozen=True)
class TailoredMaterials:
    resume_text: str
    cover_letter_text: str
    question_answers: list[tuple[str, str]]


def build_resume_prompt(posting: JobPosting, resume_archive: str) -> str:
    return (
        f"Write a tailored resume for this role:\n"
        f"{posting.title} at {posting.company} ({posting.department}, {posting.location})\n"
        f"Description: {posting.description or ''}\n\n"
        f"Draw only on real facts from this resume archive -- do not invent "
        f"achievements. {ANTI_FABRICATION_INSTRUCTION}\n\n"
        f"Resume archive:\n{resume_archive}"
    )


def generate_resume(
    posting: JobPosting,
    resume_archive: str,
    api_call: Callable[[str, str], object] | None = None,
) -> str:
    prompt = build_resume_prompt(posting, resume_archive)
    response = (api_call or _default_text_api_call)(
        "You write tailored, honest, non-fabricated job application materials.",
        prompt,
    )
    return _parse_text_response(response)


def _default_text_api_call(system: str, prompt: str) -> object:
    import anthropic

    client = anthropic.Anthropic()
    return client.messages.create(
        model=TAILORING_MODEL,
        # Adaptive thinking is on by default for this model and counts
        # against max_tokens, so leave generous headroom.
        max_tokens=16000,
        system=system,
        messages=[{"role": "user", "content": prompt}],
    )


def _parse_text_response(response: object) -> str:
    stop_reason = getattr(response, "stop_reason", None)
    if stop_reason in EARLY_STOP_REASONS:
        raise ValueError(
            f"Generation response ended early (stop_reason={stop_reason!r}); no usable text"
        )
    for block in response.content:
        if getattr(block, "type", None) == "text":
            return block.text
    raise ValueError(f"No text block found in generation response (stop_reason={stop_reason!r})")
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_tailoring.py -v`
Expected: PASS (all tests)

- [ ] **Step 5: Commit**

```bash
git add src/accio/tailoring.py tests/test_tailoring.py
git commit -m "Add tailoring module skeleton and resume generation"
```

---

### Task 6: Cover-letter generation

**Files:**
- Modify: `src/accio/tailoring.py`
- Modify: `tests/test_tailoring.py`

**Interfaces:**
- Consumes: `_default_text_api_call`, `_parse_text_response`, `ANTI_FABRICATION_INSTRUCTION` (Task 5) — reused unchanged.
- Produces: `build_cover_letter_prompt(posting: JobPosting, resume_archive: str, answers_archive: str, drafted_resume: str) -> str`; `generate_cover_letter(posting: JobPosting, resume_archive: str, answers_archive: str, drafted_resume: str, api_call: Callable[[str, str], object] | None = None) -> str`.

Cover-letter generation is shown the already-drafted resume, so the two documents don't contradict each other, and both archives (the answers archive has real "why this company" examples to draw on).

- [ ] **Step 1: Write the failing tests**

```python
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
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_tailoring.py -v`
Expected: FAIL — `ImportError`, `generate_cover_letter`/`build_cover_letter_prompt` don't exist yet.

- [ ] **Step 3: Implement in `src/accio/tailoring.py`**

```python
def build_cover_letter_prompt(
    posting: JobPosting,
    resume_archive: str,
    answers_archive: str,
    drafted_resume: str,
) -> str:
    return (
        f"Write a tailored cover letter for this role:\n"
        f"{posting.title} at {posting.company} ({posting.department}, {posting.location})\n"
        f"Description: {posting.description or ''}\n\n"
        f"Keep it consistent with this already-drafted resume (don't contradict it):\n"
        f"{drafted_resume}\n\n"
        f"Draw only on real facts from these archives -- do not invent achievements or "
        f"motivations. {ANTI_FABRICATION_INSTRUCTION}\n\n"
        f"Resume archive:\n{resume_archive}\n\n"
        f"Application-answers archive:\n{answers_archive}"
    )


def generate_cover_letter(
    posting: JobPosting,
    resume_archive: str,
    answers_archive: str,
    drafted_resume: str,
    api_call: Callable[[str, str], object] | None = None,
) -> str:
    prompt = build_cover_letter_prompt(posting, resume_archive, answers_archive, drafted_resume)
    response = (api_call or _default_text_api_call)(
        "You write tailored, honest, non-fabricated job application materials.",
        prompt,
    )
    return _parse_text_response(response)
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_tailoring.py -v`
Expected: PASS (all tests, including Task 5's)

- [ ] **Step 5: Commit**

```bash
git add src/accio/tailoring.py tests/test_tailoring.py
git commit -m "Add cover-letter generation"
```

---

### Task 7: Essay-answer generation with GAP-flagging

**Files:**
- Modify: `src/accio/tailoring.py`
- Modify: `tests/test_tailoring.py`

**Interfaces:**
- Consumes: `ApplicationQuestion` (`accio.models`); `EARLY_STOP_REASONS`, `ANTI_FABRICATION_INSTRUCTION` (Task 5).
- Produces: `ANSWERS_TOOL: dict` (Anthropic strict tool-use schema); `build_answers_prompt(posting: JobPosting, questions: list[ApplicationQuestion], resume_archive: str, answers_archive: str, drafted_resume: str, drafted_cover_letter: str) -> str`; `parse_answer_judgments(response: object) -> list[dict]`; `generate_answers(posting: JobPosting, questions: list[ApplicationQuestion], resume_archive: str, answers_archive: str, drafted_resume: str, drafted_cover_letter: str, api_call: Callable[[str, str], object] | None = None) -> list[tuple[str, str]]`; `_default_answers_api_call(system: str, prompt: str) -> object`.

Unlike resume/cover-letter generation, this step must reliably match each answer back to its question across potentially several questions — structured tool-use output (the same proven pattern as `relevance.py`'s `RELEVANCE_TOOL`) is used instead of parsing free text. Like `relevance.py`'s already-fixed pattern: `tool_choice={"type": "auto"}` (never forced — rejected with a 400 on this model family too), `"strict": True` on the tool, `"additionalProperties": False` on every object schema, and an explicit prompt instruction telling the model to call the tool.

```python
ANSWERS_TOOL = {
    "name": "application_answers",
    "strict": True,
    "description": "A drafted answer for each application question, in the same order given.",
    "input_schema": {
        "type": "object",
        "properties": {
            "answers": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "index": {
                            "type": "integer",
                            "description": "0-based index of the question, matching its position in the prompt",
                        },
                        "answer": {
                            "type": "string",
                            "description": "The drafted answer, or a '[GAP: ...]' marker if it can't be honestly answered.",
                        },
                    },
                    "required": ["index", "answer"],
                    "additionalProperties": False,
                },
            },
        },
        "required": ["answers"],
        "additionalProperties": False,
    },
}
```

- [ ] **Step 1: Write the failing tests**

```python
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
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_tailoring.py -v`
Expected: FAIL — `ImportError` for the new names.

- [ ] **Step 3: Implement in `src/accio/tailoring.py`**

Add the `ANSWERS_TOOL` constant shown above, then:

```python
def build_answers_prompt(
    posting: JobPosting,
    questions: list[ApplicationQuestion],
    resume_archive: str,
    answers_archive: str,
    drafted_resume: str,
    drafted_cover_letter: str,
) -> str:
    question_lines = "\n".join(f"[{i}] {q.label}" for i, q in enumerate(questions))
    return (
        f"Draft an answer for each of this role's real application questions:\n"
        f"{question_lines}\n\n"
        f"Role: {posting.title} at {posting.company} ({posting.department}, {posting.location})\n\n"
        f"Stay consistent with these already-drafted materials:\n"
        f"Resume:\n{drafted_resume}\n\n"
        f"Cover letter:\n{drafted_cover_letter}\n\n"
        f"Draw only on real facts from these archives -- do not invent achievements. "
        f"{ANTI_FABRICATION_INSTRUCTION}\n\n"
        f"Resume archive:\n{resume_archive}\n\n"
        f"Application-answers archive:\n{answers_archive}\n\n"
        f"Call the application_answers tool exactly once, with one answer for every "
        f"question above (by its index)."
    )


def parse_answer_judgments(response: object) -> list[dict]:
    stop_reason = getattr(response, "stop_reason", None)
    if stop_reason in EARLY_STOP_REASONS:
        raise ValueError(
            f"Answers API response ended early (stop_reason={stop_reason!r}); no usable tool call"
        )
    for block in response.content:
        if getattr(block, "type", None) == "tool_use":
            return block.input["answers"]
    raise ValueError(f"No tool_use block found in answers API response (stop_reason={stop_reason!r})")


def generate_answers(
    posting: JobPosting,
    questions: list[ApplicationQuestion],
    resume_archive: str,
    answers_archive: str,
    drafted_resume: str,
    drafted_cover_letter: str,
    api_call: Callable[[str, str], object] | None = None,
) -> list[tuple[str, str]]:
    if not questions:
        return []
    prompt = build_answers_prompt(
        posting, questions, resume_archive, answers_archive, drafted_resume, drafted_cover_letter
    )
    response = (api_call or _default_answers_api_call)(
        "You write tailored, honest, non-fabricated job application materials.",
        prompt,
    )
    answers = parse_answer_judgments(response)
    answer_by_index = {a["index"]: a["answer"] for a in answers}
    return [
        (question.label, answer_by_index.get(i, "[GAP: no answer returned]"))
        for i, question in enumerate(questions)
    ]


def _default_answers_api_call(system: str, prompt: str) -> object:
    import anthropic

    client = anthropic.Anthropic()
    return client.messages.create(
        model=TAILORING_MODEL,
        max_tokens=16000,
        system=system,
        messages=[{"role": "user", "content": prompt}],
        tools=[ANSWERS_TOOL],
        # Forced tool_choice ("tool"/"any") is rejected by this model with a
        # 400 -- use "auto" + a strict tool + an explicit prompt instruction.
        tool_choice={"type": "auto"},
    )
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_tailoring.py -v`
Expected: PASS (all tests, including Tasks 5-6's)

- [ ] **Step 5: Commit**

```bash
git add src/accio/tailoring.py tests/test_tailoring.py
git commit -m "Add essay-answer generation with GAP-flagging"
```

---

### Task 8: `tailor_top_pick` orchestrator

**Files:**
- Modify: `src/accio/tailoring.py`
- Modify: `tests/test_tailoring.py`

**Interfaces:**
- Consumes: `ScoredPosting` (`accio.scoring`); `fetch_application_questions`, `QUESTIONS_UNAVAILABLE_LABEL` (Task 4); `generate_resume`, `generate_cover_letter`, `generate_answers`, `TailoredMaterials` (Tasks 5-7).
- Produces: `tailor_top_pick(top_pick: ScoredPosting, resume_archive_path: Path, answers_archive_path: Path, resume_api_call: Callable[[str, str], object] | None = None, cover_letter_api_call: Callable[[str, str], object] | None = None, answers_api_call: Callable[[str, str], object] | None = None) -> TailoredMaterials`.

This is the one place that reads the archive files (so Tasks 5-7's generation functions stay pure/text-in-text-out) and the one place that converts a `None` application-questions result (Task 4's fetch-failure signal) into the `QUESTIONS_UNAVAILABLE_LABEL` marker. It does NOT catch generation failures — per the Global Constraints, those propagate to the caller (Task 9's CLI).

- [ ] **Step 1: Write the failing tests**

```python
from pathlib import Path

from accio.applications import QUESTIONS_UNAVAILABLE_LABEL
from accio.scoring import ScoredPosting
from accio.tailoring import tailor_top_pick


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
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_tailoring.py -v`
Expected: FAIL — `ImportError`, `tailor_top_pick` doesn't exist yet.

- [ ] **Step 3: Implement `tailor_top_pick` in `src/accio/tailoring.py`**

```python
from pathlib import Path

from accio.applications import QUESTIONS_UNAVAILABLE_LABEL, fetch_application_questions
from accio.scoring import ScoredPosting


def tailor_top_pick(
    top_pick: ScoredPosting,
    resume_archive_path: Path,
    answers_archive_path: Path,
    resume_api_call: Callable[[str, str], object] | None = None,
    cover_letter_api_call: Callable[[str, str], object] | None = None,
    answers_api_call: Callable[[str, str], object] | None = None,
) -> TailoredMaterials:
    posting = top_pick.posting
    resume_archive = resume_archive_path.read_text()
    answers_archive = answers_archive_path.read_text()

    resume_text = generate_resume(posting, resume_archive, api_call=resume_api_call)
    cover_letter_text = generate_cover_letter(
        posting, resume_archive, answers_archive, resume_text, api_call=cover_letter_api_call
    )

    questions = fetch_application_questions(posting)
    if questions is None:
        question_answers = [(
            QUESTIONS_UNAVAILABLE_LABEL,
            "Could not retrieve this posting's real application questions. "
            "Check the application page manually.",
        )]
    else:
        question_answers = generate_answers(
            posting, questions, resume_archive, answers_archive,
            resume_text, cover_letter_text, api_call=answers_api_call,
        )

    return TailoredMaterials(
        resume_text=resume_text,
        cover_letter_text=cover_letter_text,
        question_answers=question_answers,
    )
```

Move the `from pathlib import Path` and `from accio.applications import ...`/`from accio.scoring import ScoredPosting` imports to the top of the file alongside the existing imports (shown inline above only to mark what's new).

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_tailoring.py -v`
Expected: PASS (all tests, including Tasks 5-7's)

- [ ] **Step 5: Commit**

```bash
git add src/accio/tailoring.py tests/test_tailoring.py
git commit -m "Add tailor_top_pick orchestrator"
```

---

### Task 9: Pipeline/CLI wiring and test-safety backstop

**Files:**
- Modify: `src/accio/pipeline.py`
- Modify: `tests/test_pipeline.py`
- Modify: `tests/conftest.py`

**Interfaces:**
- Consumes: `tailor_top_pick`, `TailoredMaterials` (Task 8).
- Produces: `main()` (existing) calls `tailor_top_pick` on `ranked[0]` after `run_pipeline()` succeeds, printing the three artifacts; a tailoring failure is caught once, reported distinctly, and does not suppress the already-printed ranking.

**Critical safety property, same class of risk the relevance-scoring plan's final review caught:** `tests/conftest.py`'s autouse fixture currently only blocks `accio.relevance._default_api_call`. It must be extended to also block tailoring's two real-API-call functions (`accio.tailoring._default_text_api_call` and `accio.tailoring._default_answers_api_call`), or a test that exercises `main()`/`tailor_top_pick` without injecting a fake could make a real, billed call.

- [ ] **Step 1: Write the failing tests**

Update `tests/conftest.py`:

```python
import pytest

import accio.relevance
import accio.tailoring


def _blocked_api_call(*args, **kwargs) -> object:
    raise RuntimeError("real Anthropic API call attempted in tests")


@pytest.fixture(autouse=True)
def _block_real_anthropic_api_calls(monkeypatch):
    """Structural backstop: any test that reaches a real Anthropic API call
    (because it forgot to inject a fake api_call) fails loudly instead of
    making a network request."""
    monkeypatch.setattr(accio.relevance, "_default_api_call", _blocked_api_call)
    monkeypatch.setattr(accio.tailoring, "_default_text_api_call", _blocked_api_call)
    monkeypatch.setattr(accio.tailoring, "_default_answers_api_call", _blocked_api_call)
```

Add to `tests/test_pipeline.py`:

```python
def test_main_tails_top_pick_after_successful_run(tmp_path, monkeypatch, capsys):
    targets_path = tmp_path / "targets.yaml"
    targets_path.write_text(TARGETS_YAML)
    log_path = tmp_path / "applications_log.csv"
    log_path.write_text(LOG_CSV)
    profile_path = tmp_path / "relevance_profile.md"
    profile_path.write_text("Test profile.")
    resume_path = tmp_path / "resume.md"
    resume_path.write_text("RESUME ARCHIVE")
    answers_path = tmp_path / "answers.md"
    answers_path.write_text("ANSWERS ARCHIVE")

    def fake_greenhouse(company, board_token, fetch_json=None):
        return [JobPosting(
            source="greenhouse", company=company, title="Solutions Architect",
            department="Solutions", location="London",
            url="https://job-boards.greenhouse.io/co/1", posted_date=date(2026, 11, 26),
        )]

    def fake_lever(company, company_slug, fetch_json=None):
        return []

    import accio.tailoring as tailoring_module

    monkeypatch.setattr(pipeline_module, "fetch_greenhouse_jobs", fake_greenhouse)
    monkeypatch.setattr(pipeline_module, "fetch_lever_jobs", fake_lever)
    monkeypatch.setattr(
        tailoring_module, "fetch_application_questions", lambda posting: []
    )
    monkeypatch.setattr(
        tailoring_module, "generate_resume",
        lambda posting, archive, api_call=None: "DRAFTED RESUME TEXT",
    )
    monkeypatch.setattr(
        tailoring_module, "generate_cover_letter",
        lambda posting, r_archive, a_archive, resume, api_call=None: "DRAFTED LETTER TEXT",
    )
    monkeypatch.setattr(
        "sys.argv",
        [
            "accio", "--targets", str(targets_path), "--log", str(log_path),
            "--profile", str(profile_path), "--resume-archive", str(resume_path),
            "--answers-archive", str(answers_path),
        ],
    )

    pipeline_module.main()

    output = capsys.readouterr().out
    assert "DRAFTED RESUME TEXT" in output
    assert "DRAFTED LETTER TEXT" in output


def test_main_reports_tailoring_failure_without_losing_ranked_output(tmp_path, monkeypatch, capsys):
    targets_path = tmp_path / "targets.yaml"
    targets_path.write_text(TARGETS_YAML)
    log_path = tmp_path / "applications_log.csv"
    log_path.write_text(LOG_CSV)
    profile_path = tmp_path / "relevance_profile.md"
    profile_path.write_text("Test profile.")
    resume_path = tmp_path / "resume.md"
    resume_path.write_text("RESUME ARCHIVE")
    answers_path = tmp_path / "answers.md"
    answers_path.write_text("ANSWERS ARCHIVE")

    def fake_greenhouse(company, board_token, fetch_json=None):
        return [JobPosting(
            source="greenhouse", company=company, title="Solutions Architect",
            department="Solutions", location="London",
            url="https://job-boards.greenhouse.io/co/1", posted_date=date(2026, 11, 26),
        )]

    def fake_lever(company, company_slug, fetch_json=None):
        return []

    import accio.tailoring as tailoring_module

    monkeypatch.setattr(pipeline_module, "fetch_greenhouse_jobs", fake_greenhouse)
    monkeypatch.setattr(pipeline_module, "fetch_lever_jobs", fake_lever)

    def failing_generate_resume(posting, archive, api_call=None):
        raise RuntimeError("simulated generation failure")

    monkeypatch.setattr(tailoring_module, "generate_resume", failing_generate_resume)
    monkeypatch.setattr(
        "sys.argv",
        [
            "accio", "--targets", str(targets_path), "--log", str(log_path),
            "--profile", str(profile_path), "--resume-archive", str(resume_path),
            "--answers-archive", str(answers_path),
        ],
    )

    pipeline_module.main()

    captured = capsys.readouterr()
    assert "Solutions Architect" in captured.out  # ranked list still printed
    assert "Tailoring failed" in captured.out + captured.err
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_pipeline.py tests/conftest.py -v`
Expected: FAIL — `--resume-archive`/`--answers-archive` aren't recognized CLI args yet, and `tailor_top_pick` isn't called from `main()` yet.

- [ ] **Step 3: Implement in `src/accio/pipeline.py`**

```python
from accio.tailoring import tailor_top_pick
```

(add alongside the existing imports)

In `main()`, add two new arguments and the tailoring call after the existing ranked-list printing loop:

```python
    parser.add_argument("--resume-archive", type=Path, default=Path("data/repository-resume.md"))
    parser.add_argument("--answers-archive", type=Path, default=Path("data/repository-application-answers.md"))
```

(add alongside the existing `parser.add_argument` calls, before `args = parser.parse_args()`)

```python
    if ranked:
        try:
            materials = tailor_top_pick(ranked[0], args.resume_archive, args.answers_archive)
        except Exception as exc:
            print(f"Tailoring failed: {exc}", file=sys.stderr)
        else:
            print("\n--- Tailored Resume ---\n")
            print(materials.resume_text)
            print("\n--- Tailored Cover Letter ---\n")
            print(materials.cover_letter_text)
            print("\n--- Application Question Answers ---\n")
            for label, answer in materials.question_answers:
                print(f"{label}\n{answer}\n")
```

(add this block at the end of `main()`, after the existing `for scored in ranked[: args.top]:` printing loop)

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_pipeline.py tests/conftest.py -v`
Expected: PASS (all tests, including pre-existing ones)

- [ ] **Step 5: Run the full test suite**

Run: `python -m pytest -v`
Expected: all tests across the whole project PASS, with zero network activity.

- [ ] **Step 6: Commit**

```bash
git add src/accio/pipeline.py tests/test_pipeline.py tests/conftest.py
git commit -m "Wire tailoring into the CLI and extend the real-API-call test backstop"
```

---

## After this plan

Running the pipeline for real now also tailors the day's top pick (requires `ANTHROPIC_API_KEY`, already handled by `.env` loading):

```bash
python -m accio.pipeline --targets data/targets.yaml --log data/applications_log.csv --profile data/relevance_profile.md
```

Output now includes a tailored resume, cover letter, and any real essay-question answers (or a `[QUESTIONS UNAVAILABLE]` marker if that fetch failed) for `ranked[0]`. Compare the generated materials against the real posting and the source archives to confirm nothing was fabricated and no GAP-tagged topic was presented as fact.

Messaging (the iMessage approval loop, including the still-deferred backlog/multi-submission mechanism) and submission remain future work, per the design doc's Non-goals.
