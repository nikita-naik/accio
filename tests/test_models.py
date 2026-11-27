from datetime import date
from accio.models import JobPosting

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
