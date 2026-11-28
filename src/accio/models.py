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


@dataclass(frozen=True)
class ApplicationQuestion:
    label: str
    description: str | None = None
