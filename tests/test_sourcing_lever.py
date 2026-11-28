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

def test_fetch_lever_jobs_captures_description_and_additional_text():
    fake_response = [
        {
            "text": "Account Executive",
            "hostedUrl": "https://jobs.lever.co/spotify/1",
            "categories": {"department": "Sales", "location": "London"},
            "createdAt": 1795600000000,
            "descriptionPlain": "Full job description text.",
            "additionalPlain": "Compensation: $100k-$150k plus equity",
        }
    ]

    postings = fetch_lever_jobs(
        "Spotify", "spotify", fetch_json=lambda url: fake_response
    )

    assert postings[0].description == "Full job description text."
    assert postings[0].additional_text == "Compensation: $100k-$150k plus equity"

def test_fetch_lever_jobs_handles_missing_description_fields():
    fake_response = [
        {"text": "Role", "hostedUrl": "https://jobs.lever.co/co/2"}
    ]

    postings = fetch_lever_jobs("Co", "co", fetch_json=lambda url: fake_response)

    assert postings[0].description == ""
    assert postings[0].additional_text == ""
