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
