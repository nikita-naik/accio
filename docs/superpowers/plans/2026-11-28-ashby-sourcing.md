# Ashby Sourcing Fetcher Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add Ashby as a third sourcing platform (alongside Greenhouse/Lever), following the exact same pattern, and populate `data/targets.yaml` with real confirmed companies so the Core Loop pipeline can be run against live data for the first time.

**Architecture:** A new `fetch_ashby_jobs` function mirrors `fetch_greenhouse_jobs`/`fetch_lever_jobs` exactly (same `fetch_json` injection seam, same `JobPosting` mapping pattern). `CompanyTarget` gains an `ashby_slug` field. `fetch_all_postings` in `pipeline.py` adds a third conditional branch.

**Tech Stack:** Same as Core Loop — Python 3.11+, `requests`, `pytest`.

## Global Constraints

- All real personal data (the actual `data/targets.yaml`) stays gitignored; only `data/.example/` ships in git.
- Ashby's public Job Board API confirmed live (verified against real companies before writing this plan): `GET https://api.ashbyhq.com/posting-api/job-board/{board_name}` returns `{"jobs": [...], "apiVersion": "1"}`. Each job has `title`, `department`, `location`, `publishedAt` (ISO 8601 with offset, e.g. `"2026-11-24T18:05:19.334+00:00"` — parses directly with `datetime.fromisoformat`, no `Z`-replacement hack needed unlike Greenhouse), and `jobUrl`. No structured compensation field (same as Greenhouse/Lever — compensation is embedded in free-text `descriptionPlain`, not extracted by this plan).
- No tailoring, iMessage, or submission — this plan only extends sourcing and populates real data for a dry-run.

---

### Task 1: Add `ashby_slug` to `CompanyTarget`

**Files:**
- Modify: `src/accio/config.py`
- Modify: `tests/test_config.py`
- Modify: `data/.example/targets.yaml`

**Interfaces:**
- Produces: `CompanyTarget(name, greenhouse_board_token=None, lever_slug=None, ashby_slug=None)`.

- [ ] **Step 1: Write the failing test**

Add to `tests/test_config.py`:

```python
def test_load_targets_parses_ashby_slug(tmp_path: Path):
    config_path = tmp_path / "targets.yaml"
    config_path.write_text(
        """
companies:
  - name: Harvey
    ashby_slug: harvey
locations: []
titles: []
departments: []
"""
    )

    targets = load_targets(config_path)

    assert targets.companies[0].ashby_slug == "harvey"
    assert targets.companies[0].greenhouse_board_token is None
    assert targets.companies[0].lever_slug is None
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_config.py::test_load_targets_parses_ashby_slug -v`
Expected: FAIL (`AttributeError` or similar — `ashby_slug` doesn't exist yet)

- [ ] **Step 3: Update `src/accio/config.py`**

In the `CompanyTarget` dataclass, add the field:

```python
@dataclass(frozen=True)
class CompanyTarget:
    name: str
    greenhouse_board_token: str | None = None
    lever_slug: str | None = None
    ashby_slug: str | None = None
```

In `load_targets`, update the `CompanyTarget(...)` construction to also read it:

```python
    companies = [
        CompanyTarget(
            name=entry["name"],
            greenhouse_board_token=entry.get("greenhouse_board_token"),
            lever_slug=entry.get("lever_slug"),
            ashby_slug=entry.get("ashby_slug"),
        )
        for entry in raw["companies"]
    ]
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_config.py -v`
Expected: PASS (all tests, including the new one)

- [ ] **Step 5: Update the example config**

Add an Ashby-sourced example company to `data/.example/targets.yaml`:

```yaml
companies:
  - name: Example AI Co
    greenhouse_board_token: examplecompany
  - name: Example Labs
    lever_slug: examplelabs
  - name: Example Legal AI
    ashby_slug: examplelegalai
locations:
  - London
  - New York City
  - Remote
titles:
  - Solutions Architect
  - Deployment Strategist
departments:
  - Solutions
  - GTM
minimum_compensation: 150000
```

- [ ] **Step 6: Commit**

```bash
git add src/accio/config.py tests/test_config.py data/.example/targets.yaml
git commit -m "Add ashby_slug to CompanyTarget config schema"
```

---

### Task 2: Ashby sourcing fetcher

**Files:**
- Create: `src/accio/sourcing/ashby.py`
- Create: `tests/test_sourcing_ashby.py`

**Interfaces:**
- Consumes: `JobPosting` from `accio.models`.
- Produces: `fetch_ashby_jobs(company: str, board_name: str, fetch_json:
  Callable[[str], dict] | None = None) -> list[JobPosting]`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_sourcing_ashby.py
from accio.models import JobPosting
from accio.sourcing.ashby import fetch_ashby_jobs


def test_fetch_ashby_jobs_maps_fields():
    fake_response = {
        "jobs": [
            {
                "title": "Enterprise Customer Success Manager",
                "department": "Customer Success",
                "location": "New York",
                "publishedAt": "2026-07-01T14:18:53.180+00:00",
                "jobUrl": "https://jobs.ashbyhq.com/harvey/0d750bf9-d3f2-4816-9e28-23d12a0ef2e2",
            }
        ],
        "apiVersion": "1",
    }

    postings = fetch_ashby_jobs(
        company="Harvey",
        board_name="harvey",
        fetch_json=lambda url: fake_response,
    )

    assert len(postings) == 1
    posting = postings[0]
    assert posting.source == "ashby"
    assert posting.company == "Harvey"
    assert posting.title == "Enterprise Customer Success Manager"
    assert posting.department == "Customer Success"
    assert posting.location == "New York"
    assert posting.url == "https://jobs.ashbyhq.com/harvey/0d750bf9-d3f2-4816-9e28-23d12a0ef2e2"
    assert posting.posted_date.isoformat() == "2026-07-01"


def test_fetch_ashby_jobs_handles_empty_board():
    postings = fetch_ashby_jobs(
        company="Empty Co", board_name="emptyco", fetch_json=lambda url: {"jobs": [], "apiVersion": "1"}
    )

    assert postings == []


def test_fetch_ashby_jobs_handles_missing_fields():
    fake_response = {"jobs": [{"title": "Role", "jobUrl": "https://x"}], "apiVersion": "1"}

    postings = fetch_ashby_jobs("Co", "co", fetch_json=lambda url: fake_response)

    assert postings[0].department == ""
    assert postings[0].location == ""
    assert postings[0].posted_date is None


def test_fetch_ashby_jobs_requests_correct_url():
    captured_urls = []

    def fake_fetch(url):
        captured_urls.append(url)
        return {"jobs": [], "apiVersion": "1"}

    fetch_ashby_jobs("Co", "co-board", fetch_json=fake_fetch)

    assert captured_urls == ["https://api.ashbyhq.com/posting-api/job-board/co-board"]
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_sourcing_ashby.py -v`
Expected: FAIL with `ModuleNotFoundError` (`accio.sourcing.ashby` doesn't exist yet)

- [ ] **Step 3: Implement `src/accio/sourcing/ashby.py`**

```python
from __future__ import annotations

from datetime import date, datetime
from typing import Callable

import requests

from accio.models import JobPosting

ASHBY_URL = "https://api.ashbyhq.com/posting-api/job-board/{board_name}"


def fetch_ashby_jobs(
    company: str,
    board_name: str,
    fetch_json: Callable[[str], dict] | None = None,
) -> list[JobPosting]:
    fetch_json = fetch_json or _default_fetch_json
    data = fetch_json(ASHBY_URL.format(board_name=board_name))

    postings = []
    for job in data.get("jobs", []):
        postings.append(
            JobPosting(
                source="ashby",
                company=company,
                title=job.get("title", ""),
                department=job.get("department", ""),
                location=job.get("location", ""),
                url=job.get("jobUrl", ""),
                posted_date=_parse_date(job.get("publishedAt")),
            )
        )
    return postings


def _default_fetch_json(url: str) -> dict:
    response = requests.get(url, timeout=10)
    response.raise_for_status()
    return response.json()


def _parse_date(value: str | None) -> date | None:
    if not value:
        return None
    return datetime.fromisoformat(value).date()
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_sourcing_ashby.py -v`
Expected: PASS (4 tests)

- [ ] **Step 5: Commit**

```bash
git add src/accio/sourcing/ashby.py tests/test_sourcing_ashby.py
git commit -m "Add Ashby sourcing fetcher"
```

---

### Task 3: Wire Ashby into the pipeline and populate real target data

**Files:**
- Modify: `src/accio/pipeline.py`
- Modify: `tests/test_pipeline.py`
- Create: `data/targets.yaml` (gitignored — real data, not committed)

**Interfaces:**
- Consumes: `fetch_ashby_jobs` (Task 2), `CompanyTarget.ashby_slug` (Task 1).

- [ ] **Step 1: Write the failing test**

Add to `tests/test_pipeline.py`:

```python
def test_fetch_all_postings_calls_ashby_for_ashby_companies(monkeypatch):
    from accio.config import CompanyTarget, TargetConfig

    calls = []

    def fake_ashby(company, board_name, fetch_json=None):
        calls.append(("ashby", company, board_name))
        return []

    monkeypatch.setattr(pipeline_module, "fetch_ashby_jobs", fake_ashby)

    targets = TargetConfig(
        companies=[CompanyTarget(name="Harvey", ashby_slug="harvey")],
        locations=[], titles=[], departments=[],
    )

    pipeline_module.fetch_all_postings(targets)

    assert ("ashby", "Harvey", "harvey") in calls
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_pipeline.py::test_fetch_all_postings_calls_ashby_for_ashby_companies -v`
Expected: FAIL (`AttributeError: module 'accio.pipeline' has no attribute 'fetch_ashby_jobs'` or similar)

- [ ] **Step 3: Update `src/accio/pipeline.py`**

Add the import:

```python
from accio.sourcing.ashby import fetch_ashby_jobs
```

Update `fetch_all_postings` to add a third branch:

```python
def fetch_all_postings(targets: TargetConfig) -> list[JobPosting]:
    postings: list[JobPosting] = []
    for company in targets.companies:
        if company.greenhouse_board_token:
            postings.extend(
                fetch_greenhouse_jobs(company.name, company.greenhouse_board_token)
            )
        if company.lever_slug:
            postings.extend(fetch_lever_jobs(company.name, company.lever_slug))
        if company.ashby_slug:
            postings.extend(fetch_ashby_jobs(company.name, company.ashby_slug))
    return postings
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_pipeline.py -v`
Expected: PASS (all tests, including the new one)

- [ ] **Step 5: Run the full test suite**

Run: `python -m pytest -v`
Expected: all tests across the whole project PASS

- [ ] **Step 6: Populate real target data (not a test step — real data, gitignored)**

Create `data/targets.yaml` (this file is gitignored by `data/*` — do not use `-f` to force-add it; it should never be tracked):

```yaml
companies:
  - name: Anthropic
    greenhouse_board_token: anthropic
  - name: Stripe
    greenhouse_board_token: stripe
  - name: Eucalyptus
    greenhouse_board_token: eucalyptus
  - name: Cleo
    greenhouse_board_token: cleo
  - name: Spotify
    lever_slug: spotify
  - name: Jack and Jill
    lever_slug: jackandjill
  - name: Palantir
    lever_slug: palantir
  - name: Harvey
    ashby_slug: harvey
  - name: Fyxer
    ashby_slug: fyxer
  - name: TapTap Send
    ashby_slug: taptapsend
locations:
  - London
  - New York City
  - Remote
titles:
  - Solutions Architect
  - Deployment Strategist
  - Analytics Lead
  - Data Scientist
departments:
  - Solutions
  - GTM
  - Go to Market
  - Customer Success
minimum_compensation: 150000
```

- [ ] **Step 7: Verify `data/targets.yaml` is correctly gitignored**

Run: `git status --short data/` and `git check-ignore -v data/targets.yaml`
Expected: `git status` shows nothing for this file; `git check-ignore` confirms it matches the `data/*` pattern.

- [ ] **Step 8: Commit the code changes (not the data file)**

```bash
git add src/accio/pipeline.py tests/test_pipeline.py
git commit -m "Wire Ashby fetcher into pipeline sourcing"
```

---

## After this plan

Run the pipeline for real against live data for the first time:

```bash
python -m accio.pipeline --targets data/targets.yaml --log data/applications_log.csv
```

(`data/applications_log.csv` must already exist — export your real tracking sheet to it first, per the README, if not already done.)

This is the first live test of the scoring engine against real, noisy postings rather than synthetic test examples. Review the output carefully — the ranking weights were hand-picked during planning and have never been validated against real data.
