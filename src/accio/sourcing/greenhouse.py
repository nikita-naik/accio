from __future__ import annotations

from datetime import date, datetime
from typing import Callable

import requests

from accio.models import JobPosting

GREENHOUSE_URL = "https://boards-api.greenhouse.io/v1/boards/{board_token}/jobs?content=true"


def fetch_greenhouse_jobs(
    company: str,
    board_token: str,
    fetch_json: Callable[[str], dict] | None = None,
) -> list[JobPosting]:
    fetch_json = fetch_json or _default_fetch_json
    data = fetch_json(GREENHOUSE_URL.format(board_token=board_token))

    postings = []
    for job in data.get("jobs", []):
        departments = job.get("departments") or []
        department = departments[0]["name"] if departments else ""
        postings.append(
            JobPosting(
                source="greenhouse",
                company=company,
                title=job["title"],
                department=department,
                location=(job.get("location") or {}).get("name", ""),
                url=job["absolute_url"],
                posted_date=_parse_date(job.get("updated_at")),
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
    return datetime.fromisoformat(value.replace("Z", "+00:00")).date()
