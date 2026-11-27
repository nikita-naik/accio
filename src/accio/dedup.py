from __future__ import annotations

from accio.applications_log import LoggedApplication
from accio.models import JobPosting


def filter_already_applied(
    postings: list[JobPosting],
    log: list[LoggedApplication],
) -> list[JobPosting]:
    applied_keys = {
        (_normalize(entry.company), _normalize(entry.title)) for entry in log
    }
    return [
        posting
        for posting in postings
        if (_normalize(posting.company), _normalize(posting.title))
        not in applied_keys
    ]


def _normalize(value: str) -> str:
    return value.strip().casefold()
