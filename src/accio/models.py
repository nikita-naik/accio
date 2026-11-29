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
    # When the same role is posted in several cities, the pipeline keeps one
    # posting and records the other cities here (see accio.shortlist).
    other_locations: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        # Saved state reloads this as a JSON list; keep it a tuple so the
        # posting stays hashable and equal to the one that was saved.
        object.__setattr__(self, "other_locations", tuple(self.other_locations))


@dataclass(frozen=True)
class ApplicationQuestion:
    label: str
    description: str | None = None
