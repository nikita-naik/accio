from __future__ import annotations

from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class JobPosting:
    source: str
    company: str
    title: str
    department: str
    location: str
    url: str
    posted_date: date | None
    compensation_text: str | None = None
    description: str | None = None
    additional_text: str | None = None
    # ATS identifiers for the follow-up application-question fetch, captured
    # at sourcing time (the posting URL doesn't reliably contain them, e.g.
    # Greenhouse boards on a custom career-page domain).
    ats_board_token: str | None = None
    ats_job_id: str | None = None


@dataclass(frozen=True)
class ApplicationQuestion:
    label: str
    description: str | None = None
