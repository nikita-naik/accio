# tests/test_sourcing_lever.py
from accio.sourcing.lever import fetch_lever_jobs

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
