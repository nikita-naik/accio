from accio.applications_log import LoggedApplication
from accio.dedup import filter_already_applied
from accio.models import JobPosting

def _posting(company: str, title: str) -> JobPosting:
    return JobPosting(
        source="greenhouse",
        company=company,
        title=title,
        department="Solutions",
        location="London",
        url="https://example.com",
        posted_date=None,
    )

def _logged(company: str, title: str) -> LoggedApplication:
    return LoggedApplication(
        title=title,
        company=company,
        status="Rejected",
        date_applied="24/03/2026",
        department="",
        compensation="",
        location="",
    )

def test_filters_out_postings_already_in_log():
    log = [_logged("Fyxer", "Lead Data Scientist")]
    postings = [
        _posting("Fyxer", "Lead Data Scientist"),
        _posting("Anthropic", "Solutions Architect"),
    ]

    remaining = filter_already_applied(postings, log)

    assert [p.company for p in remaining] == ["Anthropic"]

def test_matching_is_case_insensitive_and_whitespace_tolerant():
    log = [_logged("fyxer", "lead data scientist")]
    postings = [_posting("  Fyxer  ", "Lead Data Scientist")]

    assert filter_already_applied(postings, log) == []

def test_empty_log_keeps_all_postings():
    postings = [_posting("Anthropic", "Solutions Architect")]

    assert filter_already_applied(postings, []) == postings
