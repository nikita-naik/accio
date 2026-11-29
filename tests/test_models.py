from datetime import date
from accio.models import ApplicationQuestion, JobPosting

def test_job_posting_holds_expected_fields():
    posting = JobPosting(
        source="greenhouse",
        company="Anthropic",
        title="Solutions Architect",
        department="Solutions",
        location="London",
        url="https://boards.greenhouse.io/anthropic/jobs/1",
        posted_date=date(2026, 11, 26),
    )

    assert posting.company == "Anthropic"
    assert posting.compensation_text is None


def test_job_posting_description_fields_default_to_none():
    posting = JobPosting(
        source="greenhouse",
        company="Anthropic",
        title="Solutions Architect",
        department="Solutions",
        location="London",
        url="https://boards.greenhouse.io/anthropic/jobs/1",
        posted_date=date(2026, 11, 26),
    )

    assert posting.description is None
    assert posting.additional_text is None


def test_job_posting_accepts_description_and_additional_text():
    posting = JobPosting(
        source="lever",
        company="Spotify",
        title="Account Executive",
        department="Sales",
        location="London",
        url="https://jobs.lever.co/spotify/1",
        posted_date=date(2026, 11, 26),
        description="Full job description text.",
        additional_text="Compensation: $100k-$150k",
    )

    assert posting.description == "Full job description text."
    assert posting.additional_text == "Compensation: $100k-$150k"


def test_application_question_holds_label_and_optional_description():
    question = ApplicationQuestion(label="Why Anthropic?")
    assert question.label == "Why Anthropic?"
    assert question.description is None

    with_description = ApplicationQuestion(label="Tell us more", description="Optional context")
    assert with_description.description == "Optional context"


def test_job_posting_ats_id_fields_default_to_none():
    posting = JobPosting(
        source="greenhouse",
        company="Stripe",
        title="Solutions Architect",
        department="Solutions",
        location="London",
        url="https://stripe.com/jobs/search?gh_jid=8172510",
        posted_date=date(2026, 11, 26),
    )

    assert posting.ats_board_token is None
    assert posting.ats_job_id is None


def test_job_posting_accepts_ats_id_fields():
    posting = JobPosting(
        source="greenhouse",
        company="Stripe",
        title="Solutions Architect",
        department="Solutions",
        location="London",
        url="https://stripe.com/jobs/search?gh_jid=8172510",
        posted_date=date(2026, 11, 26),
        ats_board_token="stripe",
        ats_job_id="8172510",
    )

    assert posting.ats_board_token == "stripe"
    assert posting.ats_job_id == "8172510"


def _plain_posting(**extra) -> JobPosting:
    return JobPosting(
        source="greenhouse", company="Anthropic", title="Solutions Architect",
        department="Solutions", location="London",
        url="https://boards.greenhouse.io/anthropic/jobs/1",
        posted_date=date(2026, 11, 26), **extra,
    )


def test_job_posting_other_locations_default_to_empty_tuple():
    assert _plain_posting().other_locations == ()


def test_job_posting_other_locations_are_stored_as_a_tuple():
    posting = _plain_posting(other_locations=["Paris, France", "Dublin"])

    assert posting.other_locations == ("Paris, France", "Dublin")
    hash(posting)  # still usable as a dict key / set member


def test_job_posting_other_locations_survive_state_round_trip():
    """messaging_state persists postings with asdict + JobPosting(**data):
    a merged role's other locations must come back intact and equal."""
    from accio.messaging_state import _posting_from_dict, _posting_to_dict
    import json

    posting = _plain_posting(other_locations=("Paris, France",))
    restored = _posting_from_dict(json.loads(json.dumps(_posting_to_dict(posting))))

    assert restored == posting
    assert _posting_from_dict(json.loads(json.dumps(_posting_to_dict(_plain_posting())))) == _plain_posting()
