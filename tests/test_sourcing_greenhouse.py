import pytest

from accio.sourcing.greenhouse import fetch_greenhouse_application_questions, fetch_greenhouse_jobs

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

def test_fetch_greenhouse_jobs_dates_a_posting_by_first_published_not_last_edit():
    """updated_at moves whenever a posting is edited, so a year-old role can
    look new; first_published is when it went up."""
    fake_response = {
        "jobs": [
            {
                "title": "Solutions Architect",
                "absolute_url": "https://boards.greenhouse.io/anthropic/jobs/1",
                "location": {"name": "London"},
                "first_published": "2025-11-12T14:45:44-05:00",
                "updated_at": "2026-11-26T10:00:00Z",
            }
        ]
    }

    postings = fetch_greenhouse_jobs("Anthropic", "anthropic", fetch_json=lambda url: fake_response)

    assert postings[0].posted_date.isoformat() == "2025-11-12"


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

def test_fetch_greenhouse_jobs_decodes_html_entities_in_content():
    fake_response = {
        "jobs": [
            {
                "title": "Role", "absolute_url": "https://x",
                "location": {"name": "Remote"}, "departments": [],
                "updated_at": None,
                "content": "<p>You&#39;ll advise customers &amp; partners.&nbsp;Ok</p>",
            }
        ]
    }

    postings = fetch_greenhouse_jobs("Co", "token", fetch_json=lambda url: fake_response)

    assert postings[0].description == "You'll advise customers & partners. Ok"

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


def test_fetch_greenhouse_application_questions_raises_on_missing_questions_key():
    # A real ?questions=true response always carries the key (even if
    # empty); its absence means the response shape is unexpected.
    with pytest.raises(ValueError):
        fetch_greenhouse_application_questions("co", "1", fetch_json=lambda url: {})


def test_fetch_greenhouse_application_questions_returns_empty_for_empty_questions_array():
    questions = fetch_greenhouse_application_questions(
        "co", "1", fetch_json=lambda url: {"questions": []}
    )

    assert questions == []


def test_fetch_greenhouse_jobs_captures_ats_ids_for_custom_domain_url():
    fake_response = {
        "jobs": [
            {
                "id": 8172510,
                "title": "Solutions Architect",
                "absolute_url": "https://stripe.com/jobs/search?gh_jid=8172510",
                "location": {"name": "London"},
                "departments": [],
                "updated_at": None,
            }
        ]
    }

    postings = fetch_greenhouse_jobs("Stripe", "stripe", fetch_json=lambda url: fake_response)

    assert postings[0].ats_board_token == "stripe"
    assert postings[0].ats_job_id == "8172510"


def test_fetch_greenhouse_jobs_leaves_ats_job_id_none_when_id_absent():
    fake_response = {
        "jobs": [
            {
                "title": "Role", "absolute_url": "https://x",
                "location": {"name": "Remote"}, "departments": [],
                "updated_at": None,
            }
        ]
    }

    postings = fetch_greenhouse_jobs("Co", "co", fetch_json=lambda url: fake_response)

    assert postings[0].ats_board_token == "co"
    assert postings[0].ats_job_id is None
