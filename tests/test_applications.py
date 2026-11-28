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


def test_questions_unavailable_label_value():
    assert QUESTIONS_UNAVAILABLE_LABEL == "[QUESTIONS UNAVAILABLE]"
