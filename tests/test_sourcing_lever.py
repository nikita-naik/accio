# tests/test_sourcing_lever.py
import pytest

from accio.sourcing.lever import fetch_lever_application_questions, fetch_lever_jobs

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


# Smallest apply page the parser accepts: one embedded card, no textareas.
_MINIMAL_APPLY_PAGE = (
    '<input type="hidden" value="{&quot;fields&quot;:[]}" name="cards[a][baseTemplate]">'
)


def test_fetch_lever_application_questions_appends_apply_to_hosted_url():
    captured_urls = []

    def fake_fetch_html(url):
        captured_urls.append(url)
        return _MINIMAL_APPLY_PAGE

    fetch_lever_application_questions(
        "https://jobs.lever.co/palantir/6ed76ce8-4156-4b60-b120-403538bd66cd",
        fetch_html=fake_fetch_html,
    )

    assert captured_urls == [
        "https://jobs.lever.co/palantir/6ed76ce8-4156-4b60-b120-403538bd66cd/apply"
    ]


def test_fetch_lever_application_questions_does_not_double_append_apply():
    captured_urls = []

    def fake_fetch_html(url):
        captured_urls.append(url)
        return _MINIMAL_APPLY_PAGE

    fetch_lever_application_questions(
        "https://jobs.lever.co/palantir/6ed76ce8-4156-4b60-b120-403538bd66cd/apply",
        fetch_html=fake_fetch_html,
    )

    assert captured_urls == [
        "https://jobs.lever.co/palantir/6ed76ce8-4156-4b60-b120-403538bd66cd/apply"
    ]


def test_fetch_lever_application_questions_extracts_textarea_fields_from_embedded_json():
    embedded_json = (
        '{&quot;text&quot;:&quot;Additional Questions&quot;,&quot;fields&quot;:['
        '{&quot;type&quot;:&quot;textarea&quot;,&quot;text&quot;:&quot;Why do you want to work at Palantir?&quot;,'
        '&quot;description&quot;:&quot;&quot;},'
        '{&quot;type&quot;:&quot;text&quot;,&quot;text&quot;:&quot;Current location&quot;}'
        ']}'
    )
    fake_html = f'<input type="hidden" value="{embedded_json}" name="cards[abc][baseTemplate]">'

    questions = fetch_lever_application_questions(
        "https://jobs.lever.co/palantir/1", fetch_html=lambda url: fake_html
    )

    assert [q.label for q in questions] == ["Why do you want to work at Palantir?"]


def test_fetch_lever_application_questions_collects_fields_from_multiple_embedded_cards():
    card_1 = '{&quot;fields&quot;:[{&quot;type&quot;:&quot;textarea&quot;,&quot;text&quot;:&quot;First question&quot;}]}'
    card_2 = '{&quot;fields&quot;:[{&quot;type&quot;:&quot;textarea&quot;,&quot;text&quot;:&quot;Second question&quot;}]}'
    fake_html = (
        f'<input type="hidden" value="{card_1}" name="cards[a][baseTemplate]">'
        f'<input type="hidden" value="{card_2}" name="cards[b][baseTemplate]">'
    )

    questions = fetch_lever_application_questions(
        "https://jobs.lever.co/co/1", fetch_html=lambda url: fake_html
    )

    assert [q.label for q in questions] == ["First question", "Second question"]


def test_fetch_lever_application_questions_raises_on_no_embedded_cards():
    # Every real Lever apply page embeds at least one card; zero matches
    # means the page markup changed, not "no questions".
    with pytest.raises(ValueError):
        fetch_lever_application_questions(
            "https://jobs.lever.co/co/1", fetch_html=lambda url: "<html>no form here</html>"
        )


def test_fetch_lever_application_questions_returns_empty_when_cards_have_no_textareas():
    card = '{&quot;fields&quot;:[{&quot;type&quot;:&quot;text&quot;,&quot;text&quot;:&quot;Current location&quot;}]}'
    fake_html = f'<input type="hidden" value="{card}" name="cards[a][baseTemplate]">'

    questions = fetch_lever_application_questions(
        "https://jobs.lever.co/co/1", fetch_html=lambda url: fake_html
    )

    assert questions == []


def test_fetch_lever_jobs_captures_ats_ids():
    fake_response = [
        {
            "id": "6ed76ce8-4156-4b60-b120-403538bd66cd",
            "text": "Role",
            "hostedUrl": "https://jobs.lever.co/palantir/6ed76ce8-4156-4b60-b120-403538bd66cd",
        }
    ]

    postings = fetch_lever_jobs("Palantir", "palantir", fetch_json=lambda url: fake_response)

    assert postings[0].ats_board_token == "palantir"
    assert postings[0].ats_job_id == "6ed76ce8-4156-4b60-b120-403538bd66cd"


def test_fetch_lever_jobs_leaves_ats_job_id_none_when_id_absent():
    fake_response = [{"text": "Role", "hostedUrl": "https://jobs.lever.co/co/2"}]

    postings = fetch_lever_jobs("Co", "co", fetch_json=lambda url: fake_response)

    assert postings[0].ats_board_token == "co"
    assert postings[0].ats_job_id is None
