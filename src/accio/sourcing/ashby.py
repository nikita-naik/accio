from __future__ import annotations

from datetime import date, datetime
from typing import Callable

import requests

from accio.models import JobPosting

ASHBY_URL = "https://api.ashbyhq.com/posting-api/job-board/{board_name}"


def fetch_ashby_jobs(
    company: str,
    board_name: str,
    fetch_json: Callable[[str], dict] | None = None,
) -> list[JobPosting]:
    fetch_json = fetch_json or _default_fetch_json
    data = fetch_json(ASHBY_URL.format(board_name=board_name))

    postings = []
    for job in data.get("jobs", []):
        postings.append(
            JobPosting(
                source="ashby",
                company=company,
                title=job.get("title") or "",
                department=job.get("department") or "",
                location=job.get("location") or "",
                url=job.get("jobUrl") or "",
                posted_date=_parse_date(job.get("publishedAt")),
                description=job.get("descriptionPlain") or "",
            )
        )
    return postings


def _default_fetch_json(url: str) -> dict:
    response = requests.get(url, timeout=10)
    response.raise_for_status()
    return response.json()


def _parse_date(value: str | None) -> date | None:
    if not value:
        return None
    return datetime.fromisoformat(value).date()
