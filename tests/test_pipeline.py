from datetime import date
from pathlib import Path

import accio.pipeline as pipeline_module
from accio.models import JobPosting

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
    from accio.config import CompanyTarget, TargetConfig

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
