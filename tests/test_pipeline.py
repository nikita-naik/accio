from dataclasses import replace
import os
import sys
from datetime import date
from pathlib import Path

import pytest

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
            # Second surviving (non-deduped) posting, deliberately lower
            # scoring than the winner above: it's missing the "Solutions
            # Architect" title/bootstrap phrase match and carries an
            # explicit junior seniority keyword, so it should rank second,
            # not tie with or beat the winner. This proves rank_postings is
            # actually sorting by score, not just passing through a single
            # surviving candidate.
            JobPosting(
                source="greenhouse", company=company,
                title="Associate Solutions Analyst",
                department="Solutions", location="London",
                url="https://x/associate", posted_date=date(2026, 11, 26),
            ),
        ]

    def fake_lever(company, company_slug, fetch_json=None):
        return []

    monkeypatch.setattr(pipeline_module, "fetch_greenhouse_jobs", fake_greenhouse)
    monkeypatch.setattr(pipeline_module, "fetch_lever_jobs", fake_lever)

    ranked = pipeline_module.run_pipeline(
        targets_path=targets_path,
        log_path=log_path,
        profile_path=tmp_path / "no_profile_here.md",
        today=date(2026, 11, 27),
    )

    titles = [scored.posting.title for scored in ranked]
    assert "Old Role" not in titles
    assert titles == ["New Solutions Architect", "Associate Solutions Analyst"]
    assert ranked[0].score > ranked[1].score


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


LOCATION_RULES_YAML = """
location_rules:
  preferred: [London]
  low_priority: [San Francisco]
  exclude_country: United States
"""


def _posting(company: str, title: str, location: str, posted=date(2026, 11, 26)) -> JobPosting:
    return JobPosting(
        source="greenhouse", company=company, title=title, department="Solutions",
        location=location, url=f"https://x/{company}/{title}/{location}",
        posted_date=posted, description=f"{title} description.",
    )


def _write_inputs(tmp_path: Path, targets_yaml: str) -> tuple[Path, Path, Path]:
    targets_path = tmp_path / "targets.yaml"
    targets_path.write_text(targets_yaml)
    log_path = tmp_path / "applications_log.csv"
    log_path.write_text(LOG_CSV)
    profile_path = tmp_path / "relevance_profile.md"
    profile_path.write_text("Test profile.")
    return targets_path, log_path, profile_path


def _failing_relevance(profile: str, prompt: str):
    raise RuntimeError("relevance off for this test")


def test_run_pipeline_applies_location_rules_and_merges_same_role(tmp_path: Path, monkeypatch):
    targets_path, log_path, profile_path = _write_inputs(tmp_path, TARGETS_YAML + LOCATION_RULES_YAML)

    def fake_greenhouse(company, board_token, fetch_json=None):
        return [
            _posting(company, "Solutions Architect", "Paris, France"),
            _posting(company, "Solutions Architect", "London"),
            _posting(company, "Solutions Architect", "Austin, TX"),
            _posting(company, "Deployment Strategist", "Austin, TX"),
            _posting(company, "Forward Deployed Engineer", "San Francisco, CA"),
            _posting(company, "Applied AI Engineer", "Dublin"),
        ]

    monkeypatch.setattr(pipeline_module, "fetch_greenhouse_jobs", fake_greenhouse)
    monkeypatch.setattr(pipeline_module, "fetch_lever_jobs", lambda *a, **k: [])

    ranked = pipeline_module.run_pipeline(
        targets_path=targets_path, log_path=log_path, profile_path=profile_path,
        today=date(2026, 11, 27), relevance_api_call=_failing_relevance,
    )

    assert [(s.posting.title, s.posting.location) for s in ranked] == [
        ("Solutions Architect", "London"),
        ("Applied AI Engineer", "Dublin"),
        ("Forward Deployed Engineer", "San Francisco, CA"),
    ]
    # Excluded locations are dropped before merging, so Austin is not listed.
    assert ranked[0].posting.other_locations == ("Paris, France",)


def test_run_pipeline_without_location_rules_keeps_us_postings(tmp_path: Path, monkeypatch):
    targets_path, log_path, profile_path = _write_inputs(tmp_path, TARGETS_YAML)

    def fake_greenhouse(company, board_token, fetch_json=None):
        return [_posting(company, "Deployment Strategist", "Austin, TX")]

    monkeypatch.setattr(pipeline_module, "fetch_greenhouse_jobs", fake_greenhouse)
    monkeypatch.setattr(pipeline_module, "fetch_lever_jobs", lambda *a, **k: [])

    ranked = pipeline_module.run_pipeline(
        targets_path=targets_path, log_path=log_path, profile_path=profile_path,
        today=date(2026, 11, 27), relevance_api_call=_failing_relevance,
    )

    assert [s.posting.location for s in ranked] == ["Austin, TX"]
    assert not any(r.startswith("location priority") for r in ranked[0].reasons)


def test_run_pipeline_reads_eighty_in_four_batches_capped_per_company(tmp_path: Path, monkeypatch):
    import re

    companies = [f"Co{n}" for n in range(9)]
    targets_yaml = (
        "companies:\n"
        + "".join(f"  - name: {c}\n    greenhouse_board_token: {c.lower()}\n" for c in companies)
        + "locations: [London]\ntitles: [Solutions Architect]\ndepartments: [Solutions]\n"
    )
    targets_path, log_path, profile_path = _write_inputs(tmp_path, targets_yaml)

    def fake_greenhouse(company, board_token, fetch_json=None):
        # Co0 has the highest-scoring roles; without a cap it would fill the list.
        posted = date(2026, 11, 26) if company == "Co0" else date(2026, 11, 1)
        return [_posting(company, f"{company} Role {i:02d}", "Dublin", posted) for i in range(15)]

    monkeypatch.setattr(pipeline_module, "fetch_greenhouse_jobs", fake_greenhouse)

    calls: list[list[tuple[str, str]]] = []

    def fake_relevance(profile: str, prompt: str):
        seen = re.findall(r"^\[(\d+)\] (.+?) at (\S+) \(", prompt, flags=re.M)
        calls.append([(title, company) for _i, title, company in seen])
        strong_index = 0 if len(calls) == 4 else None

        class _Block:
            type = "tool_use"
            input = {
                "judgments": [
                    {
                        "index": int(i),
                        "tier": "strong fit" if int(i) == strong_index else "not a fit",
                        "reason": "Fake.",
                    }
                    for i, _title, _company in seen
                ]
            }

        class _Response:
            content = [_Block()]

        return _Response()

    ranked = pipeline_module.run_pipeline(
        targets_path=targets_path, log_path=log_path, profile_path=profile_path,
        today=date(2026, 11, 27), relevance_api_call=fake_relevance,
    )

    assert [len(batch) for batch in calls] == [20, 20, 20, 20]
    read = [company for batch in calls for _title, company in batch]
    assert max(read.count(c) for c in companies) == 10
    # The one strong fit came from the last batch and still leads overall.
    assert ranked[0].relevance_tier == "strong fit"
    assert ranked[0].posting.title == calls[3][0][0]
    # Nothing is lost: the unread roles follow the judged eighty.
    assert len(ranked) == 135
    assert all(s.relevance_tier is None for s in ranked[80:])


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


def test_fetch_all_postings_skips_failing_company_and_keeps_the_rest(
    monkeypatch, caplog
):
    """One company's fetch raising (bad board token, HTTP error, malformed
    payload) must not abort the whole run -- per the design spec, sourcing
    failures should skip that source, log it, and continue."""
    from accio.config import CompanyTarget, TargetConfig

    def failing_greenhouse(company, board_token, fetch_json=None):
        raise RuntimeError("simulated Greenhouse failure")

    def working_lever(company, company_slug, fetch_json=None):
        return [
            JobPosting(
                source="lever", company=company, title="Solutions Architect",
                department="Solutions", location="London",
                url="https://x/working", posted_date=date(2026, 11, 26),
            )
        ]

    monkeypatch.setattr(pipeline_module, "fetch_greenhouse_jobs", failing_greenhouse)
    monkeypatch.setattr(pipeline_module, "fetch_lever_jobs", working_lever)

    targets = TargetConfig(
        companies=[
            CompanyTarget(name="BadCo", greenhouse_board_token="bad-token"),
            CompanyTarget(name="GoodCo", lever_slug="good-slug"),
        ],
        locations=[], titles=[], departments=[],
    )

    with caplog.at_level("WARNING"):
        postings = pipeline_module.fetch_all_postings(targets)

    assert [p.company for p in postings] == ["GoodCo"]
    assert any(
        "BadCo" in record.message or "bad-token" in record.message
        for record in caplog.records
    )


def test_main_exits_cleanly_with_actionable_message_when_targets_missing(
    tmp_path, monkeypatch, capsys
):
    """A fresh clone only ships data/.example/targets.yaml -- the real
    data/targets.yaml doesn't exist until the user copies it. main() must
    not surface a bare traceback for that first-run state; it should print
    one clear actionable line to stderr and exit(1)."""
    missing_targets = tmp_path / "targets.yaml"
    log_path = tmp_path / "applications_log.csv"
    log_path.write_text(
        "Title,Company,Application Status,Date Applied,Department,"
        "Proposed Compensation,Location\n"
    )

    monkeypatch.setattr(
        sys,
        "argv",
        ["accio", "--targets", str(missing_targets), "--log", str(log_path)],
    )

    with pytest.raises(SystemExit) as exc_info:
        pipeline_module.main()

    assert exc_info.value.code == 1
    captured = capsys.readouterr()
    assert captured.err.strip() != ""
    assert "targets.yaml" in captured.err
    assert "example" in captured.err.lower()


def test_main_exits_cleanly_when_applications_log_missing_required_column(
    tmp_path, monkeypatch, capsys
):
    """read_application_log (Fix 7) raises a plain ValueError when the CSV
    is missing a required column -- e.g. someone's spreadsheet export drops
    "Location". ValueError is not a ConfigError/OSError, so main()'s except
    tuple must also catch ValueError or this crashes with a bare traceback
    instead of the actionable stderr message + exit(1) Fix 4 promised for
    exactly this kind of user-facing config/data problem."""
    targets_path = tmp_path / "targets.yaml"
    targets_path.write_text(TARGETS_YAML)

    log_path = tmp_path / "applications_log.csv"
    log_path.write_text(
        # Missing the "Location" column entirely.
        "Title,Company,Application Status,Date Applied,Department,"
        "Proposed Compensation\n"
        "Example Role,Example Co,Rejected,01/01/2026,Engineering,£100k\n"
    )

    # Avoid real network calls -- the point of this test is the
    # applications_log ValueError, not sourcing.
    monkeypatch.setattr(
        pipeline_module, "fetch_greenhouse_jobs", lambda *a, **k: []
    )
    monkeypatch.setattr(pipeline_module, "fetch_lever_jobs", lambda *a, **k: [])

    monkeypatch.setattr(
        sys,
        "argv",
        ["accio", "--targets", str(targets_path), "--log", str(log_path)],
    )

    with pytest.raises(SystemExit) as exc_info:
        pipeline_module.main()

    assert exc_info.value.code == 1
    captured = capsys.readouterr()
    assert captured.err.strip() != ""
    assert "missing expected columns" in captured.err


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


def test_load_dotenv_sets_env_vars_from_file_without_overriding_existing(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text("ANTHROPIC_API_KEY=from-file\nOTHER_VAR=value\n")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("OTHER_VAR", raising=False)

    pipeline_module._load_dotenv(env_file)

    assert os.environ["ANTHROPIC_API_KEY"] == "from-file"
    assert os.environ["OTHER_VAR"] == "value"


def test_load_dotenv_does_not_override_already_set_env_var(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text("ANTHROPIC_API_KEY=from-file\n")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "already-set")

    pipeline_module._load_dotenv(env_file)

    assert os.environ["ANTHROPIC_API_KEY"] == "already-set"


def test_load_dotenv_handles_missing_file_without_crashing(tmp_path):
    missing = tmp_path / "does_not_exist.env"

    pipeline_module._load_dotenv(missing)  # must not raise


def test_load_dotenv_skips_blank_lines_and_comments(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text("# a comment\n\nKEY=value\n")
    monkeypatch.delenv("KEY", raising=False)

    pipeline_module._load_dotenv(env_file)

    assert os.environ["KEY"] == "value"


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
    from accio.resume_model import load_baseline

    drafted = load_baseline(Path("data/.example/baseline-resume.json"))
    drafted = replace(drafted, tldr="DRAFTED RESUME TEXT")
    monkeypatch.setattr(tailoring_module, "generate_resume", lambda posting, baseline, archive, api_call=None: drafted)
    monkeypatch.setattr(tailoring_module, "fit_resume_to_page", lambda doc, posting, archive, api_call=None: (doc, []))
    monkeypatch.setattr(
        tailoring_module, "generate_cover_letter",
        lambda posting, r_archive, a_archive, resume, voice, api_call=None: "DRAFTED LETTER TEXT",
    )
    monkeypatch.setattr(
        tailoring_module, "fit_cover_letter_to_page",
        lambda body, subject, name, posting, voice, api_call=None: (body, []),
    )
    monkeypatch.setattr(
        "sys.argv",
        [
            "accio", "--targets", str(targets_path), "--log", str(log_path),
            "--profile", str(profile_path), "--resume-archive", str(resume_path),
            "--answers-archive", str(answers_path),
            "--baseline", "data/.example/baseline-resume.json", "--voice-samples", str(tmp_path / "voice"),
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
