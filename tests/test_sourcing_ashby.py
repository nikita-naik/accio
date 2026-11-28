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


def test_fetch_ashby_jobs_handles_explicit_null_fields():
    fake_response = {
        "jobs": [
            {
                "title": "Role",
                "department": None,
                "location": None,
                "jobUrl": "https://x",
                "publishedAt": None,
            }
        ],
        "apiVersion": "1",
    }

    postings = fetch_ashby_jobs("Co", "co", fetch_json=lambda url: fake_response)

    assert postings[0].department == ""
    assert postings[0].location == ""
    assert postings[0].posted_date is None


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
