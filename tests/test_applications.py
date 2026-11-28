import logging
from datetime import date

import pytest

from accio.applications import QUESTIONS_UNAVAILABLE_LABEL, fetch_application_questions
from accio.models import ApplicationQuestion, JobPosting


def _posting(
    source: str,
    url: str,
    ats_board_token: str | None = None,
    ats_job_id: str | None = None,
) -> JobPosting:
    return JobPosting(
        source=source, company="Co", title="Role", department="Dept",
        location="Remote", url=url, posted_date=date(2026, 11, 26),
        ats_board_token=ats_board_token, ats_job_id=ats_job_id,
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


def test_fetch_application_questions_returns_none_for_unparseable_greenhouse_url():
    posting = _posting("greenhouse", "https://job-boards.greenhouse.io/anthropic")

    result = fetch_application_questions(posting)

    assert result is None


def test_fetch_application_questions_dispatches_to_older_greenhouse_host(monkeypatch):
    import accio.applications as applications_module

    captured = []

    def fake_fetch(board_token, job_id, fetch_json=None):
        captured.append((board_token, job_id))
        return []

    monkeypatch.setattr(applications_module, "fetch_greenhouse_application_questions", fake_fetch)

    posting = _posting("greenhouse", "https://boards.greenhouse.io/anthropic/jobs/5456619008")
    result = fetch_application_questions(posting)

    assert captured == [("anthropic", "5456619008")]
    assert result == []


@pytest.mark.parametrize("url", [
    "https://stripe.com/jobs/search?gh_jid=8172510",
    "https://databricks.com/company/careers/open-positions/job?gh_jid=8172510",
])
def test_fetch_application_questions_uses_captured_ids_for_custom_domain_greenhouse_url(
    monkeypatch, url
):
    import accio.applications as applications_module

    captured = []

    def fake_fetch(board_token, job_id, fetch_json=None):
        captured.append((board_token, job_id))
        return [ApplicationQuestion(label="Why us?")]

    monkeypatch.setattr(applications_module, "fetch_greenhouse_application_questions", fake_fetch)

    posting = _posting("greenhouse", url, ats_board_token="stripe", ats_job_id="8172510")
    result = fetch_application_questions(posting)

    assert captured == [("stripe", "8172510")]
    assert result == [ApplicationQuestion(label="Why us?")]


def test_fetch_application_questions_prefers_captured_ids_over_url(monkeypatch):
    import accio.applications as applications_module

    captured = []

    def fake_fetch(org_slug, job_posting_id, post_json=None):
        captured.append((org_slug, job_posting_id))
        return []

    monkeypatch.setattr(applications_module, "fetch_ashby_application_questions", fake_fetch)

    posting = _posting(
        "ashby", "https://jobs.ashbyhq.com/url-slug/url-id",
        ats_board_token="captured-slug", ats_job_id="captured-id",
    )
    fetch_application_questions(posting)

    assert captured == [("captured-slug", "captured-id")]


def test_fetch_application_questions_lever_with_captured_ids_uses_hosted_url(monkeypatch):
    import accio.applications as applications_module

    captured = []

    def fake_fetch(url, fetch_html=None):
        captured.append(url)
        return []

    monkeypatch.setattr(applications_module, "fetch_lever_application_questions", fake_fetch)

    posting = _posting(
        "lever", "https://jobs.eu.lever.co/mistral/abc",
        ats_board_token="mistral", ats_job_id="abc",
    )
    fetch_application_questions(posting)

    assert captured == ["https://jobs.eu.lever.co/mistral/abc"]


def test_fetch_application_questions_falls_back_to_url_when_only_one_id_captured(monkeypatch):
    import accio.applications as applications_module

    captured = []

    def fake_fetch(board_token, job_id, fetch_json=None):
        captured.append((board_token, job_id))
        return []

    monkeypatch.setattr(applications_module, "fetch_greenhouse_application_questions", fake_fetch)

    posting = _posting(
        "greenhouse", "https://job-boards.greenhouse.io/anthropic/jobs/5456619008",
        ats_board_token="anthropic", ats_job_id=None,
    )
    fetch_application_questions(posting)

    assert captured == [("anthropic", "5456619008")]


def test_fetch_application_questions_logs_when_url_fallback_fails(caplog):
    posting = _posting("greenhouse", "https://stripe.com/jobs/search?gh_jid=8172510")

    with caplog.at_level(logging.WARNING, logger="accio.applications"):
        result = fetch_application_questions(posting)

    assert result is None
    assert "stripe.com/jobs/search" in caplog.text


def test_questions_unavailable_label_value():
    assert QUESTIONS_UNAVAILABLE_LABEL == "[QUESTIONS UNAVAILABLE]"
