# Erised Core Loop — Foundation, Sourcing & Scoring Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a CLI pipeline that sources open roles from Greenhouse/Lever for
target companies, filters out roles already applied to, scores/ranks the
remainder, and prints today's top candidates with score rationale.

**Architecture:** A small Python package (`erised`) with pure, independently
testable modules wired together by a `pipeline.py` orchestrator exposed as a
CLI. External I/O (HTTP fetches) is injected via optional callables so core
logic is unit-testable without network access.

**Tech Stack:** Python 3.11+, `requests`, `PyYAML`, `pytest`. `src/` layout,
installed editable (`pip install -e ".[dev]"`).

## Global Constraints

- All real personal data (actual `targets.yaml`, actual applications log,
  any credentials) lives under `data/` and is gitignored; only
  `data/.example/` ships in git with placeholder content. (Spec: Repo/data
  separation.)
- Target company/location/title/department lists are a **weighted signal**,
  never a strict filter — non-matching postings can still surface and be
  scored. (Spec: scope decisions.)
- Job sources for this plan are **Greenhouse and Lever only** (public JSON
  APIs, no auth, low ToS risk). Career-page scraping, similarity-expansion,
  and market-scan discovery are deferred to a later sourcing-expansion plan.
  LinkedIn is permanently excluded. (Spec: Job sources.)
- Dedup/history in this plan uses a **local CSV export** of the tracking
  sheet, not a live connection. Live Google Sheets read/write is built in the
  plan that also handles submission logging, not duplicated here. (Scoping
  decision made at plan-writing time — flagged to user.)
- This plan does not implement tailoring, iMessage, or submission. It ends at
  "print today's ranked candidates to the terminal."

---

### Task 1: Project scaffolding

**Files:**
- Create: `pyproject.toml`
- Create: `src/erised/__init__.py`
- Create: `README.md`
- Create: `tests/__init__.py`
- Test: `tests/test_package_imports.py`

**Interfaces:**
- Produces: an installable `erised` package importable as `import erised`.

- [ ] **Step 1: Create `pyproject.toml`**

```toml
[project]
name = "erised"
version = "0.1.0"
requires-python = ">=3.11"
dependencies = [
    "requests>=2.31",
    "PyYAML>=6.0",
]

[project.optional-dependencies]
dev = ["pytest>=8.0"]

[build-system]
requires = ["setuptools>=68"]
build-backend = "setuptools.build_meta"

[tool.setuptools.packages.find]
where = ["src"]

[tool.pytest.ini_options]
testpaths = ["tests"]
```

- [ ] **Step 2: Create empty package/test `__init__.py` files**

```bash
mkdir -p src/erised tests
touch src/erised/__init__.py tests/__init__.py
```

- [ ] **Step 3: Write the failing smoke test**

```python
# tests/test_package_imports.py
import erised

def test_package_is_importable():
    assert erised is not None
```

- [ ] **Step 4: Install the package editable and run the test**

Run:
```bash
pip install -e ".[dev]"
pytest tests/test_package_imports.py -v
```
Expected: PASS (install step itself proves the package is structured
correctly; this is the one task where "write failing test first" is
superseded by "installing is the thing being verified").

- [ ] **Step 5: Create a minimal `README.md`**

```markdown
# Erised

An agentic job-search pipeline. See `docs/superpowers/specs/` for design
and `docs/superpowers/plans/` for implementation plans.

## Setup

    pip install -e ".[dev]"
    pytest

## Usage

    python -m erised.pipeline --targets data/targets.yaml --log data/applications_log.csv
```

- [ ] **Step 6: Commit**

```bash
git add pyproject.toml README.md src/erised/__init__.py tests/__init__.py tests/test_package_imports.py
git commit -m "Scaffold erised Python package"
```

---

### Task 2: Config schema and loader

**Files:**
- Create: `src/erised/config.py`
- Create: `data/.example/targets.yaml`
- Test: `tests/test_config.py`

**Interfaces:**
- Produces: `CompanyTarget(name, greenhouse_board_token, lever_slug)`,
  `TargetConfig(companies, locations, titles, departments,
  minimum_compensation)`, `load_targets(path: Path) -> TargetConfig`,
  `ConfigError`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_config.py
from pathlib import Path
import pytest
from erised.config import load_targets, ConfigError

VALID_YAML = """
companies:
  - name: Anthropic
    greenhouse_board_token: anthropic
  - name: Mistral AI
    lever_slug: mistralai
locations:
  - London
  - New York City
titles:
  - Solutions Architect
departments:
  - Solutions
minimum_compensation: 150000
"""

def test_load_targets_parses_valid_file(tmp_path: Path):
    config_path = tmp_path / "targets.yaml"
    config_path.write_text(VALID_YAML)

    targets = load_targets(config_path)

    assert targets.companies[0].name == "Anthropic"
    assert targets.companies[0].greenhouse_board_token == "anthropic"
    assert targets.companies[0].lever_slug is None
    assert targets.companies[1].lever_slug == "mistralai"
    assert "London" in targets.locations
    assert targets.minimum_compensation == 150000

def test_load_targets_missing_required_key_raises(tmp_path: Path):
    config_path = tmp_path / "targets.yaml"
    config_path.write_text("companies: []\n")

    with pytest.raises(ConfigError):
        load_targets(config_path)

def test_load_targets_minimum_compensation_optional(tmp_path: Path):
    config_path = tmp_path / "targets.yaml"
    config_path.write_text(
        "companies: []\nlocations: []\ntitles: []\ndepartments: []\n"
    )

    targets = load_targets(config_path)

    assert targets.minimum_compensation is None
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_config.py -v`
Expected: FAIL with `ModuleNotFoundError` or `ImportError` (`erised.config`
doesn't exist yet).

- [ ] **Step 3: Implement `src/erised/config.py`**

```python
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class CompanyTarget:
    name: str
    greenhouse_board_token: str | None = None
    lever_slug: str | None = None


@dataclass(frozen=True)
class TargetConfig:
    companies: list[CompanyTarget]
    locations: list[str]
    titles: list[str]
    departments: list[str]
    minimum_compensation: int | None = None


def load_targets(path: Path) -> TargetConfig:
    raw = yaml.safe_load(path.read_text())
    if not isinstance(raw, dict):
        raise ConfigError(f"{path} must contain a YAML mapping")

    required = ("companies", "locations", "titles", "departments")
    missing = [key for key in required if key not in raw]
    if missing:
        raise ConfigError(f"{path} missing required keys: {missing}")

    companies = [
        CompanyTarget(
            name=entry["name"],
            greenhouse_board_token=entry.get("greenhouse_board_token"),
            lever_slug=entry.get("lever_slug"),
        )
        for entry in raw["companies"]
    ]

    return TargetConfig(
        companies=companies,
        locations=list(raw["locations"]),
        titles=list(raw["titles"]),
        departments=list(raw["departments"]),
        minimum_compensation=raw.get("minimum_compensation"),
    )
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_config.py -v`
Expected: PASS (3 tests)

- [ ] **Step 5: Create the example config**

```yaml
# data/.example/targets.yaml
# Copy to data/targets.yaml and fill in your real targets.
# Find greenhouse_board_token by visiting https://boards.greenhouse.io/<token>
# Find lever_slug by visiting https://jobs.lever.co/<slug>
companies:
  - name: Example AI Co
    greenhouse_board_token: examplecompany
  - name: Example Labs
    lever_slug: examplelabs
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
git add src/erised/config.py tests/test_config.py data/.example/targets.yaml
git commit -m "Add target config schema and loader"
```

---

### Task 3: Job posting data model

**Files:**
- Create: `src/erised/models.py`
- Test: `tests/test_models.py`

**Interfaces:**
- Produces: `JobPosting(source, company, title, department, location, url,
  posted_date, compensation_text=None)` — frozen dataclass.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_models.py
from datetime import date
from erised.models import JobPosting

def test_job_posting_holds_expected_fields():
    posting = JobPosting(
        source="greenhouse",
        company="Anthropic",
        title="Solutions Architect",
        department="Solutions",
        location="London",
        url="https://boards.greenhouse.io/anthropic/jobs/1",
        posted_date=date(2026, 11, 26),
    )

    assert posting.company == "Anthropic"
    assert posting.compensation_text is None
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_models.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement `src/erised/models.py`**

```python
from __future__ import annotations

from dataclasses import dataclass
from datetime import date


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
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_models.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/erised/models.py tests/test_models.py
git commit -m "Add JobPosting data model"
```

---

### Task 4: Greenhouse sourcing fetcher

**Files:**
- Create: `src/erised/sourcing/__init__.py`
- Create: `src/erised/sourcing/greenhouse.py`
- Test: `tests/test_sourcing_greenhouse.py`

**Interfaces:**
- Consumes: `JobPosting` from Task 3.
- Produces: `fetch_greenhouse_jobs(company: str, board_token: str,
  fetch_json: Callable[[str], dict] | None = None) -> list[JobPosting]`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_sourcing_greenhouse.py
from erised.sourcing.greenhouse import fetch_greenhouse_jobs

def test_fetch_greenhouse_jobs_maps_fields():
    fake_response = {
        "jobs": [
            {
                "title": "Solutions Architect",
                "absolute_url": "https://boards.greenhouse.io/anthropic/jobs/1",
                "location": {"name": "London"},
                "departments": [{"name": "Solutions"}],
                "updated_at": "2026-11-26T10:00:00Z",
            }
        ]
    }

    postings = fetch_greenhouse_jobs(
        company="Anthropic",
        board_token="anthropic",
        fetch_json=lambda url: fake_response,
    )

    assert len(postings) == 1
    posting = postings[0]
    assert posting.source == "greenhouse"
    assert posting.company == "Anthropic"
    assert posting.title == "Solutions Architect"
    assert posting.department == "Solutions"
    assert posting.location == "London"
    assert posting.posted_date.isoformat() == "2026-11-26"

def test_fetch_greenhouse_jobs_handles_missing_department_and_date():
    fake_response = {
        "jobs": [
            {
                "title": "Role With Gaps",
                "absolute_url": "https://boards.greenhouse.io/co/jobs/2",
                "location": {"name": "Remote"},
                "departments": [],
                "updated_at": None,
            }
        ]
    }

    postings = fetch_greenhouse_jobs("Co", "co", fetch_json=lambda url: fake_response)

    assert postings[0].department == ""
    assert postings[0].posted_date is None

def test_fetch_greenhouse_jobs_requests_correct_url(monkeypatch):
    captured_urls = []

    def fake_fetch(url):
        captured_urls.append(url)
        return {"jobs": []}

    fetch_greenhouse_jobs("Co", "co-token", fetch_json=fake_fetch)

    assert captured_urls == [
        "https://boards-api.greenhouse.io/v1/boards/co-token/jobs?content=true"
    ]
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_sourcing_greenhouse.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement `src/erised/sourcing/__init__.py` (empty) and `src/erised/sourcing/greenhouse.py`**

```python
# src/erised/sourcing/greenhouse.py
from __future__ import annotations

from datetime import date, datetime
from typing import Callable

import requests

from erised.models import JobPosting

GREENHOUSE_URL = "https://boards-api.greenhouse.io/v1/boards/{board_token}/jobs?content=true"


def fetch_greenhouse_jobs(
    company: str,
    board_token: str,
    fetch_json: Callable[[str], dict] | None = None,
) -> list[JobPosting]:
    fetch_json = fetch_json or _default_fetch_json
    data = fetch_json(GREENHOUSE_URL.format(board_token=board_token))

    postings = []
    for job in data.get("jobs", []):
        departments = job.get("departments") or []
        department = departments[0]["name"] if departments else ""
        postings.append(
            JobPosting(
                source="greenhouse",
                company=company,
                title=job["title"],
                department=department,
                location=(job.get("location") or {}).get("name", ""),
                url=job["absolute_url"],
                posted_date=_parse_date(job.get("updated_at")),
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
    return datetime.fromisoformat(value.replace("Z", "+00:00")).date()
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_sourcing_greenhouse.py -v`
Expected: PASS (3 tests)

- [ ] **Step 5: Commit**

```bash
git add src/erised/sourcing/__init__.py src/erised/sourcing/greenhouse.py tests/test_sourcing_greenhouse.py
git commit -m "Add Greenhouse sourcing fetcher"
```

---

### Task 5: Lever sourcing fetcher

**Files:**
- Create: `src/erised/sourcing/lever.py`
- Test: `tests/test_sourcing_lever.py`

**Interfaces:**
- Consumes: `JobPosting` from Task 3.
- Produces: `fetch_lever_jobs(company: str, company_slug: str, fetch_json:
  Callable[[str], list[dict]] | None = None) -> list[JobPosting]`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_sourcing_lever.py
from erised.sourcing.lever import fetch_lever_jobs

def test_fetch_lever_jobs_maps_fields():
    fake_response = [
        {
            "text": "Enterprise Solutions Architect",
            "hostedUrl": "https://jobs.lever.co/mistralai/1",
            "categories": {"department": "Solutions", "location": "Paris"},
            "createdAt": 1795600000000,
        }
    ]

    postings = fetch_lever_jobs(
        company="Mistral AI",
        company_slug="mistralai",
        fetch_json=lambda url: fake_response,
    )

    assert len(postings) == 1
    posting = postings[0]
    assert posting.source == "lever"
    assert posting.company == "Mistral AI"
    assert posting.title == "Enterprise Solutions Architect"
    assert posting.department == "Solutions"
    assert posting.location == "Paris"

def test_fetch_lever_jobs_handles_missing_categories_and_date():
    fake_response = [
        {"text": "Role", "hostedUrl": "https://jobs.lever.co/co/2"}
    ]

    postings = fetch_lever_jobs("Co", "co", fetch_json=lambda url: fake_response)

    assert postings[0].department == ""
    assert postings[0].location == ""
    assert postings[0].posted_date is None

def test_fetch_lever_jobs_requests_correct_url():
    captured_urls = []

    def fake_fetch(url):
        captured_urls.append(url)
        return []

    fetch_lever_jobs("Co", "co-slug", fetch_json=fake_fetch)

    assert captured_urls == ["https://api.lever.co/v0/postings/co-slug?mode=json"]
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_sourcing_lever.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement `src/erised/sourcing/lever.py`**

```python
from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Callable

import requests

from erised.models import JobPosting

LEVER_URL = "https://api.lever.co/v0/postings/{company_slug}?mode=json"


def fetch_lever_jobs(
    company: str,
    company_slug: str,
    fetch_json: Callable[[str], list[dict]] | None = None,
) -> list[JobPosting]:
    fetch_json = fetch_json or _default_fetch_json
    data = fetch_json(LEVER_URL.format(company_slug=company_slug))

    postings = []
    for job in data:
        categories = job.get("categories") or {}
        postings.append(
            JobPosting(
                source="lever",
                company=company,
                title=job.get("text", ""),
                department=categories.get("department", ""),
                location=categories.get("location", ""),
                url=job.get("hostedUrl", ""),
                posted_date=_parse_epoch_ms(job.get("createdAt")),
            )
        )
    return postings


def _default_fetch_json(url: str) -> list[dict]:
    response = requests.get(url, timeout=10)
    response.raise_for_status()
    return response.json()


def _parse_epoch_ms(value: int | None) -> date | None:
    if value is None:
        return None
    return datetime.fromtimestamp(value / 1000, tz=timezone.utc).date()
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_sourcing_lever.py -v`
Expected: PASS (3 tests)

- [ ] **Step 5: Commit**

```bash
git add src/erised/sourcing/lever.py tests/test_sourcing_lever.py
git commit -m "Add Lever sourcing fetcher"
```

---

### Task 6: Applications log reader (CSV)

**Files:**
- Create: `src/erised/applications_log.py`
- Create: `data/.example/applications_log.csv`
- Test: `tests/test_applications_log.py`

**Interfaces:**
- Produces: `LoggedApplication(title, company, status, date_applied,
  department, compensation, location)`, `read_application_log(path: Path) ->
  list[LoggedApplication]`.

**Setup note (manual, one-time):** export the real tracking Google Sheet to
CSV (File → Download → Comma Separated Values) and save it as
`data/applications_log.csv` (not committed — covered by `.gitignore`). This
plan reads that local file; live sheet sync is built in the submission/
logging plan.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_applications_log.py
from pathlib import Path
from erised.applications_log import read_application_log

CSV_CONTENT = (
    "Title,Company,Application Status,Date Applied,Department,"
    "Proposed Compensation,Location\n"
    "Example Role,Example Co,Rejected,01/01/2026,Engineering,"
    "£100k,London\n"
)

def test_read_application_log_parses_rows(tmp_path: Path):
    log_path = tmp_path / "applications_log.csv"
    log_path.write_text(CSV_CONTENT, encoding="utf-8")

    entries = read_application_log(log_path)

    assert len(entries) == 1
    entry = entries[0]
    assert entry.title == "Example Role"
    assert entry.company == "Example Co"
    assert entry.status == "Rejected"
    assert entry.department == "Engineering"

def test_read_application_log_empty_file_returns_empty_list(tmp_path: Path):
    log_path = tmp_path / "applications_log.csv"
    log_path.write_text(
        "Title,Company,Application Status,Date Applied,Department,"
        "Proposed Compensation,Location\n",
        encoding="utf-8",
    )

    assert read_application_log(log_path) == []
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_applications_log.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement `src/erised/applications_log.py`**

```python
from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class LoggedApplication:
    title: str
    company: str
    status: str
    date_applied: str
    department: str
    compensation: str
    location: str


def read_application_log(path: Path) -> list[LoggedApplication]:
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        return [
            LoggedApplication(
                title=row.get("Title", ""),
                company=row.get("Company", ""),
                status=row.get("Application Status", ""),
                date_applied=row.get("Date Applied", ""),
                department=row.get("Department", ""),
                compensation=row.get("Proposed Compensation", ""),
                location=row.get("Location", ""),
            )
            for row in reader
        ]
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_applications_log.py -v`
Expected: PASS (2 tests)

- [ ] **Step 5: Create the example log**

```csv
# data/.example/applications_log.csv
Title,Company,Application Status,Date Applied,Department,Proposed Compensation,Location
Example Role,Example Co,Rejected,01/01/2026,Engineering,£100k,London
```

- [ ] **Step 6: Commit**

```bash
git add src/erised/applications_log.py tests/test_applications_log.py data/.example/applications_log.csv
git commit -m "Add applications log CSV reader"
```

---

### Task 7: Dedup filter

**Files:**
- Create: `src/erised/dedup.py`
- Test: `tests/test_dedup.py`

**Interfaces:**
- Consumes: `JobPosting` (Task 3), `LoggedApplication` (Task 6).
- Produces: `filter_already_applied(postings: list[JobPosting], log:
  list[LoggedApplication]) -> list[JobPosting]`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_dedup.py
from erised.applications_log import LoggedApplication
from erised.dedup import filter_already_applied
from erised.models import JobPosting

def _posting(company: str, title: str) -> JobPosting:
    return JobPosting(
        source="greenhouse",
        company=company,
        title=title,
        department="Solutions",
        location="London",
        url="https://example.com",
        posted_date=None,
    )

def _logged(company: str, title: str) -> LoggedApplication:
    return LoggedApplication(
        title=title,
        company=company,
        status="Rejected",
        date_applied="24/03/2026",
        department="",
        compensation="",
        location="",
    )

def test_filters_out_postings_already_in_log():
    log = [_logged("Fyxer", "Lead Data Scientist")]
    postings = [
        _posting("Fyxer", "Lead Data Scientist"),
        _posting("Anthropic", "Solutions Architect"),
    ]

    remaining = filter_already_applied(postings, log)

    assert [p.company for p in remaining] == ["Anthropic"]

def test_matching_is_case_insensitive_and_whitespace_tolerant():
    log = [_logged("fyxer", "lead data scientist")]
    postings = [_posting("  Fyxer  ", "Lead Data Scientist")]

    assert filter_already_applied(postings, log) == []

def test_empty_log_keeps_all_postings():
    postings = [_posting("Anthropic", "Solutions Architect")]

    assert filter_already_applied(postings, []) == postings
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_dedup.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement `src/erised/dedup.py`**

```python
from __future__ import annotations

from erised.applications_log import LoggedApplication
from erised.models import JobPosting


def filter_already_applied(
    postings: list[JobPosting],
    log: list[LoggedApplication],
) -> list[JobPosting]:
    applied_keys = {
        (_normalize(entry.company), _normalize(entry.title)) for entry in log
    }
    return [
        posting
        for posting in postings
        if (_normalize(posting.company), _normalize(posting.title))
        not in applied_keys
    ]


def _normalize(value: str) -> str:
    return value.strip().casefold()
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_dedup.py -v`
Expected: PASS (3 tests)

- [ ] **Step 5: Commit**

```bash
git add src/erised/dedup.py tests/test_dedup.py
git commit -m "Add dedup filter against applications log"
```

---

### Task 8: Scoring engine

**Files:**
- Create: `src/erised/scoring.py`
- Test: `tests/test_scoring.py`

**Interfaces:**
- Consumes: `JobPosting` (Task 3), `TargetConfig` (Task 2).
- Produces: `ScoredPosting(posting, score, reasons)`, `score_posting(posting:
  JobPosting, targets: TargetConfig, today: date, current_seniority_keyword:
  str = "senior") -> ScoredPosting`, `rank_postings(postings:
  list[JobPosting], targets: TargetConfig, today: date) ->
  list[ScoredPosting]`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_scoring.py
from datetime import date

from erised.config import CompanyTarget, TargetConfig
from erised.models import JobPosting
from erised.scoring import rank_postings, score_posting


def _targets() -> TargetConfig:
    return TargetConfig(
        companies=[CompanyTarget(name="Anthropic")],
        locations=["London"],
        titles=["Solutions Architect"],
        departments=["Solutions"],
        minimum_compensation=150000,
    )


def test_list_matched_deployment_role_outranks_unmatched_ads_role():
    targets = _targets()
    today = date(2026, 11, 27)
    matched = JobPosting(
        source="greenhouse",
        company="Anthropic",
        title="Senior Solutions Architect, Deployment",
        department="Solutions",
        location="London",
        url="https://example.com/1",
        posted_date=date(2026, 11, 26),
    )
    unmatched = JobPosting(
        source="greenhouse",
        company="Acme Ads Co",
        title="Advertising Analyst",
        department="Advertising",
        location="Remote",
        url="https://example.com/2",
        posted_date=date(2026, 11, 26),
    )

    ranked = rank_postings([unmatched, matched], targets, today)

    assert ranked[0].posting is matched
    assert ranked[0].score > ranked[1].score


def test_fresh_posting_outscores_stale_otherwise_identical_posting():
    targets = _targets()
    today = date(2026, 11, 27)
    fresh = JobPosting(
        source="lever", company="Anthropic", title="Solutions Architect",
        department="Solutions", location="London",
        url="https://example.com/fresh", posted_date=date(2026, 11, 26),
    )
    stale = JobPosting(
        source="lever", company="Anthropic", title="Solutions Architect",
        department="Solutions", location="London",
        url="https://example.com/stale", posted_date=date(2026, 10, 1),
    )

    fresh_score = score_posting(fresh, targets, today).score
    stale_score = score_posting(stale, targets, today).score

    assert fresh_score > stale_score


def test_compensation_above_minimum_scores_higher_than_below():
    targets = _targets()
    today = date(2026, 11, 27)
    high_paying = JobPosting(
        source="greenhouse", company="Anthropic", title="Solutions Architect",
        department="Solutions", location="London",
        url="https://example.com/high", posted_date=date(2026, 11, 26),
        compensation_text="£180k-£210k",
    )
    low_paying = JobPosting(
        source="greenhouse", company="Anthropic", title="Solutions Architect",
        department="Solutions", location="London",
        url="https://example.com/low", posted_date=date(2026, 11, 26),
        compensation_text="£80k-£100k",
    )

    high_score = score_posting(high_paying, targets, today).score
    low_score = score_posting(low_paying, targets, today).score

    assert high_score > low_score


def test_reasons_are_human_readable_strings():
    targets = _targets()
    posting = JobPosting(
        source="greenhouse", company="Anthropic", title="Solutions Architect",
        department="Solutions", location="London",
        url="https://example.com/1", posted_date=date(2026, 11, 26),
    )

    scored = score_posting(posting, targets, date(2026, 11, 27))

    assert len(scored.reasons) == 5
    assert all(isinstance(reason, str) for reason in scored.reasons)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_scoring.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement `src/erised/scoring.py`**

```python
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

from erised.config import TargetConfig
from erised.models import JobPosting

SENIORITY_LADDER = [
    "associate", "analyst", "specialist",
    "senior", "lead",
    "staff", "principal", "director",
]

# Positive: domains the user is pivoting toward. Negative: domains they're
# moving away from (e.g. advertising, their current function). Tunable.
DOMAIN_PREFERENCE_KEYWORDS: dict[str, float] = {
    "deployment": 3.0,
    "solutions": 3.0,
    "applied ai": 3.0,
    "forward deployed": 3.0,
    "ai": 1.5,
    "advertising": -2.0,
    "ads": -2.0,
}

# One-time bootstrap from 37 historical applications: only deployment/
# solutions-type roles at AI-infra companies reached interview stage.
HISTORICAL_BOOTSTRAP_KEYWORDS: dict[str, float] = {
    "deployment": 4.0,
    "solutions architect": 4.0,
    "solutions": 2.0,
}


@dataclass(frozen=True)
class ScoredPosting:
    posting: JobPosting
    score: float
    reasons: list[str]


def score_posting(
    posting: JobPosting,
    targets: TargetConfig,
    today: date,
    current_seniority_keyword: str = "senior",
) -> ScoredPosting:
    text = f"{posting.title} {posting.department}"

    list_score = _list_match_score(posting, targets)
    seniority_delta = _seniority_level(posting.title) - _seniority_level(
        current_seniority_keyword
    )
    domain_score = _keyword_score(text, DOMAIN_PREFERENCE_KEYWORDS)
    bootstrap_score = _keyword_score(text, HISTORICAL_BOOTSTRAP_KEYWORDS)
    freshness_score = _freshness_score(posting.posted_date, today)
    compensation_score = _compensation_score(
        posting.compensation_text, targets.minimum_compensation
    )

    total = (
        list_score
        + seniority_delta
        + domain_score
        + bootstrap_score
        + freshness_score
        + compensation_score
    )

    reasons = [
        f"list match: {list_score:+.1f}",
        f"seniority step: {seniority_delta:+d}",
        f"domain preference: {domain_score:+.1f}",
        f"historical conversion signal: {bootstrap_score:+.1f}",
        f"freshness: {freshness_score:+.1f}",
    ]
    return ScoredPosting(posting=posting, score=total, reasons=reasons)


def rank_postings(
    postings: list[JobPosting],
    targets: TargetConfig,
    today: date,
) -> list[ScoredPosting]:
    scored = [score_posting(posting, targets, today) for posting in postings]
    return sorted(scored, key=lambda item: item.score, reverse=True)


def _seniority_level(title: str) -> int:
    lowered = title.casefold()
    level = 0
    for index, keyword in enumerate(SENIORITY_LADDER):
        if keyword in lowered:
            level = index
    return level


def _list_match_score(posting: JobPosting, targets: TargetConfig) -> float:
    score = 0.0
    company_names = [company.name for company in targets.companies]
    if _matches_any(posting.company, company_names):
        score += 3.0
    if _matches_any(posting.location, targets.locations):
        score += 1.0
    if _matches_any(posting.title, targets.titles) or _matches_any(
        posting.department, targets.departments
    ):
        score += 2.0
    return score


def _matches_any(value: str, candidates: list[str]) -> bool:
    lowered = value.casefold()
    return any(candidate.casefold() in lowered for candidate in candidates)


def _keyword_score(text: str, weights: dict[str, float]) -> float:
    lowered = text.casefold()
    return sum(weight for keyword, weight in weights.items() if keyword in lowered)


def _freshness_score(posted_date: date | None, today: date) -> float:
    if posted_date is None:
        return 0.0
    days_old = (today - posted_date).days
    if days_old <= 2:
        return 2.0
    if days_old <= 7:
        return 1.0
    if days_old <= 21:
        return 0.0
    return -1.0


def _compensation_score(
    compensation_text: str | None, minimum_compensation: int | None
) -> float:
    if not compensation_text or minimum_compensation is None:
        return 0.0
    max_value = _parse_max_number(compensation_text)
    if max_value is None:
        return 0.0
    return 2.0 if max_value >= minimum_compensation else -1.0


def _parse_max_number(text: str) -> float | None:
    cleaned = text.replace(",", "")
    matches = re.findall(r"(\d+(?:\.\d+)?)\s*([kK])?", cleaned)
    values = [
        float(number) * 1000 if suffix else float(number)
        for number, suffix in matches
        if number
    ]
    return max(values) if values else None
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_scoring.py -v`
Expected: PASS (4 tests)

- [ ] **Step 5: Commit**

```bash
git add src/erised/scoring.py tests/test_scoring.py
git commit -m "Add scoring/ranking engine"
```

---

### Task 9: Pipeline CLI wiring

**Files:**
- Create: `src/erised/pipeline.py`
- Test: `tests/test_pipeline.py`
- Modify: `README.md:usage section` (already correct from Task 1 — verify it
  matches the final CLI flags)

**Interfaces:**
- Consumes: `load_targets` (Task 2), `fetch_greenhouse_jobs` (Task 4),
  `fetch_lever_jobs` (Task 5), `read_application_log` (Task 6),
  `filter_already_applied` (Task 7), `rank_postings` (Task 8).
- Produces: `fetch_all_postings(targets: TargetConfig) ->
  list[JobPosting]`, `run_pipeline(targets_path: Path, log_path: Path, today:
  date | None = None) -> list[ScoredPosting]`, `main()` CLI entry point.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_pipeline.py
from datetime import date
from pathlib import Path

import erised.pipeline as pipeline_module
from erised.models import JobPosting

TARGETS_YAML = """
companies:
  - name: Anthropic
    greenhouse_board_token: anthropic
  - name: Mistral AI
    lever_slug: mistralai
locations: [London]
titles: [Solutions Architect]
departments: [Solutions]
minimum_compensation: 150000
"""

LOG_CSV = (
    "Title,Company,Application Status,Date Applied,Department,"
    "Proposed Compensation,Location\n"
    "Old Role,Anthropic,Rejected,01/01/2026,Solutions,,London\n"
)


def test_run_pipeline_dedupes_and_ranks(tmp_path: Path, monkeypatch):
    targets_path = tmp_path / "targets.yaml"
    targets_path.write_text(TARGETS_YAML)
    log_path = tmp_path / "applications_log.csv"
    log_path.write_text(LOG_CSV)

    def fake_greenhouse(company, board_token, fetch_json=None):
        return [
            JobPosting(
                source="greenhouse", company=company, title="Old Role",
                department="Solutions", location="London",
                url="https://x/old", posted_date=date(2026, 1, 1),
            ),
            JobPosting(
                source="greenhouse", company=company,
                title="New Solutions Architect",
                department="Solutions", location="London",
                url="https://x/new", posted_date=date(2026, 11, 26),
            ),
        ]

    def fake_lever(company, company_slug, fetch_json=None):
        return []

    monkeypatch.setattr(pipeline_module, "fetch_greenhouse_jobs", fake_greenhouse)
    monkeypatch.setattr(pipeline_module, "fetch_lever_jobs", fake_lever)

    ranked = pipeline_module.run_pipeline(
        targets_path=targets_path,
        log_path=log_path,
        today=date(2026, 11, 27),
    )

    titles = [scored.posting.title for scored in ranked]
    assert "Old Role" not in titles
    assert titles[0] == "New Solutions Architect"


def test_fetch_all_postings_calls_correct_source_per_company(monkeypatch):
    from erised.config import CompanyTarget, TargetConfig

    calls = []

    def fake_greenhouse(company, board_token, fetch_json=None):
        calls.append(("greenhouse", company, board_token))
        return []

    def fake_lever(company, company_slug, fetch_json=None):
        calls.append(("lever", company, company_slug))
        return []

    monkeypatch.setattr(pipeline_module, "fetch_greenhouse_jobs", fake_greenhouse)
    monkeypatch.setattr(pipeline_module, "fetch_lever_jobs", fake_lever)

    targets = TargetConfig(
        companies=[
            CompanyTarget(name="A", greenhouse_board_token="a-token"),
            CompanyTarget(name="B", lever_slug="b-slug"),
        ],
        locations=[], titles=[], departments=[],
    )

    pipeline_module.fetch_all_postings(targets)

    assert ("greenhouse", "A", "a-token") in calls
    assert ("lever", "B", "b-slug") in calls
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_pipeline.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement `src/erised/pipeline.py`**

```python
from __future__ import annotations

import argparse
from datetime import date
from pathlib import Path

from erised.applications_log import read_application_log
from erised.config import TargetConfig, load_targets
from erised.dedup import filter_already_applied
from erised.models import JobPosting
from erised.scoring import ScoredPosting, rank_postings
from erised.sourcing.greenhouse import fetch_greenhouse_jobs
from erised.sourcing.lever import fetch_lever_jobs


def fetch_all_postings(targets: TargetConfig) -> list[JobPosting]:
    postings: list[JobPosting] = []
    for company in targets.companies:
        if company.greenhouse_board_token:
            postings.extend(
                fetch_greenhouse_jobs(company.name, company.greenhouse_board_token)
            )
        if company.lever_slug:
            postings.extend(fetch_lever_jobs(company.name, company.lever_slug))
    return postings


def run_pipeline(
    targets_path: Path,
    log_path: Path,
    today: date | None = None,
) -> list[ScoredPosting]:
    today = today or date.today()
    targets = load_targets(targets_path)
    postings = fetch_all_postings(targets)
    log = read_application_log(log_path)
    fresh_postings = filter_already_applied(postings, log)
    return rank_postings(fresh_postings, targets, today)


def main() -> None:
    parser = argparse.ArgumentParser(description="Rank today's candidate roles")
    parser.add_argument("--targets", type=Path, default=Path("data/targets.yaml"))
    parser.add_argument(
        "--log", type=Path, default=Path("data/applications_log.csv")
    )
    parser.add_argument("--top", type=int, default=5)
    args = parser.parse_args()

    ranked = run_pipeline(args.targets, args.log)
    for scored in ranked[: args.top]:
        print(
            f"{scored.score:+.1f}  {scored.posting.company} — "
            f"{scored.posting.title}  ({scored.posting.location})"
        )
        for reason in scored.reasons:
            print(f"    {reason}")


if __name__ == "__main__":
    main()
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_pipeline.py -v`
Expected: PASS (2 tests)

- [ ] **Step 5: Run the full test suite**

Run: `pytest -v`
Expected: all tests across every task PASS

- [ ] **Step 6: Commit**

```bash
git add src/erised/pipeline.py tests/test_pipeline.py
git commit -m "Wire sourcing, dedup, and scoring into pipeline CLI"
```

---

## After this plan

To actually run this against real data: copy `data/.example/targets.yaml` to
`data/targets.yaml` and fill in real companies/board-tokens/slugs; export the
real tracking sheet to `data/applications_log.csv`. Then:

```bash
python -m erised.pipeline --targets data/targets.yaml --log data/applications_log.csv
```

This prints ranked candidates but does nothing else yet — no tailoring, no
iMessage, no submission. Those are separate plans, built next.
