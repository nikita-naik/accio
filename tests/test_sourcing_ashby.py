# tests/test_sourcing_ashby.py
import pytest

from accio.models import JobPosting
from accio.sourcing.ashby import (
    ASHBY_JOB_POSTING_QUERY,
    fetch_ashby_application_questions,
    fetch_ashby_jobs,
)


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


def test_fetch_ashby_application_questions_handles_null_application_form():
    questions = fetch_ashby_application_questions(
        "co", "1", post_json=lambda url, body: {"data": {"jobPosting": {"applicationForm": None}}}
    )

    assert questions == []


def test_fetch_ashby_application_questions_handles_null_job_posting():
    questions = fetch_ashby_application_questions(
        "co", "1", post_json=lambda url, body: {"data": {"jobPosting": None}}
    )

    assert questions == []


def test_fetch_ashby_jobs_captures_ats_ids():
    fake_response = {
        "jobs": [
            {
                "id": "977e6184-2dc4-422b-8ab3-bc26bb73f778",
                "title": "Role",
                "jobUrl": "https://jobs.ashbyhq.com/harvey/977e6184-2dc4-422b-8ab3-bc26bb73f778",
            }
        ],
        "apiVersion": "1",
    }

    postings = fetch_ashby_jobs("Harvey", "harvey", fetch_json=lambda url: fake_response)

    assert postings[0].ats_board_token == "harvey"
    assert postings[0].ats_job_id == "977e6184-2dc4-422b-8ab3-bc26bb73f778"


def test_fetch_ashby_jobs_leaves_ats_job_id_none_when_id_absent():
    fake_response = {"jobs": [{"title": "Role", "jobUrl": "https://x"}], "apiVersion": "1"}

    postings = fetch_ashby_jobs("Co", "co", fetch_json=lambda url: fake_response)

    assert postings[0].ats_board_token == "co"
    assert postings[0].ats_job_id is None


def test_ashby_query_selects_field_json_scalar_via_inline_fragment():
    # `field` is a JSON scalar on the real API: selecting subfields on it
    # (`field { title type }`) is a GraphQL validation error. It must be
    # selected bare, through the FormFieldEntry inline fragment.
    assert "... on FormFieldEntry" in ASHBY_JOB_POSTING_QUERY
    assert "field {" not in ASHBY_JOB_POSTING_QUERY


def test_fetch_ashby_application_questions_reads_inline_fragment_field_json():
    # Shape returned by the real API for the inline-fragment query: `field`
    # is the full JSON object, and a non-FormFieldEntry entry comes back {}.
    fake_response = {
        "data": {
            "jobPosting": {
                "applicationForm": {
                    "sections": [
                        {
                            "fieldEntries": [
                                {
                                    "field": {
                                        "id": "abc",
                                        "path": "_systemfield_name",
                                        "title": "Name",
                                        "type": "String",
                                        "isNullable": False,
                                    }
                                },
                                {},
                                {
                                    "field": {
                                        "id": "def",
                                        "path": "custom_1",
                                        "title": "Additional Information",
                                        "type": "LongText",
                                        "isNullable": True,
                                    }
                                },
                            ]
                        }
                    ]
                }
            }
        }
    }

    questions = fetch_ashby_application_questions(
        "co", "1", post_json=lambda url, body: fake_response
    )

    assert [q.label for q in questions] == ["Additional Information"]


def test_fetch_ashby_application_questions_raises_on_graphql_errors_response():
    # Captured shape of the real API's reply to the old, invalid query:
    # HTTP 200, an "errors" key, no "data" key.
    errors_response = {
        "errors": [
            {
                "message": 'Field "field" must not have a selection since type "JSON!" has no subfields.',
                "locations": [{"line": 10, "column": 17}],
                "extensions": {"code": "GRAPHQL_VALIDATION_FAILED"},
            }
        ]
    }

    with pytest.raises(ValueError):
        fetch_ashby_application_questions(
            "co", "1", post_json=lambda url, body: errors_response
        )


def test_fetch_ashby_application_questions_raises_on_explicit_null_data():
    with pytest.raises(ValueError):
        fetch_ashby_application_questions(
            "co", "1", post_json=lambda url, body: {"data": None}
        )
