from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Callable

import requests

from accio.models import JobPosting

LEVER_URL = "https://api.lever.co/v0/postings/{company_slug}?mode=json"


def fetch_lever_jobs(
    company: str,
    company_slug: str,
    fetch_json: Callable[[str], list[dict]] | None = None,
) -> list[JobPosting]:
    fetch_json = fetch_json or _default_fetch_json
    data = fetch_json(LEVER_URL.format(company_slug=company_slug))

    postings = []
    for job in data:
        categories = job.get("categories") or {}
        postings.append(
            JobPosting(
                source="lever",
                company=company,
                title=job.get("text", ""),
                department=categories.get("department", ""),
                location=categories.get("location", ""),
                url=job.get("hostedUrl", ""),
                posted_date=_parse_epoch_ms(job.get("createdAt")),
                description=job.get("descriptionPlain") or "",
                additional_text=job.get("additionalPlain") or "",
            )
        )
    return postings


def _default_fetch_json(url: str) -> list[dict]:
    response = requests.get(url, timeout=10)
    response.raise_for_status()
    return response.json()


def _parse_epoch_ms(value: int | None) -> date | None:
    if value is None:
        return None
    return datetime.fromtimestamp(value / 1000, tz=timezone.utc).date()
