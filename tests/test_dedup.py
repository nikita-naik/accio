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
        date_applied="01/01/2026",
        department="",
        compensation="",
        location="",
    )

def test_filters_out_postings_already_in_log():
    log = [_logged("Example Co", "Example Role")]
    postings = [
        _posting("Example Co", "Example Role"),
        _posting("Anthropic", "Solutions Architect"),
    ]

    remaining = filter_already_applied(postings, log)

    assert [p.company for p in remaining] == ["Anthropic"]

def test_matching_is_case_insensitive_and_whitespace_tolerant():
    log = [_logged("example co", "example role")]
    postings = [_posting("  Example Co  ", "Example Role")]

    assert filter_already_applied(postings, log) == []

def test_empty_log_keeps_all_postings():
    postings = [_posting("Anthropic", "Solutions Architect")]

    assert filter_already_applied(postings, []) == postings
