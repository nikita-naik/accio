from __future__ import annotations

import html as html_lib
import json
import re
from datetime import date, datetime, timezone
from typing import Callable

import requests

from accio.models import ApplicationQuestion, JobPosting

LEVER_URL = "https://api.lever.co/v0/postings/{company_slug}?mode=json"
_LEVER_CARD_JSON_PATTERN = re.compile(r'value="([^"]+)"[^>]*name="cards\[[^]]*\]\[baseTemplate\]"')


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
                ats_board_token=company_slug,
                ats_job_id=job.get("id"),
            )
        )
    return postings


def fetch_lever_application_questions(
    url: str,
    fetch_html: Callable[[str], str] | None = None,
) -> list[ApplicationQuestion]:
    fetch_html = fetch_html or _default_fetch_html
    apply_url = url if url.endswith("/apply") else f"{url}/apply"
    content = fetch_html(apply_url)

    card_matches = list(_LEVER_CARD_JSON_PATTERN.finditer(content))
    # Every real Lever apply page embeds at least one card, so zero matches
    # means the page markup changed -- not a genuine "zero questions".
    if not card_matches:
        raise ValueError(f"No embedded application-form cards found on Lever page {apply_url}")

    questions = []
    for match in card_matches:
        try:
            card = json.loads(html_lib.unescape(match.group(1)))
        except json.JSONDecodeError:
            continue
        for field in card.get("fields", []):
            if field.get("type") == "textarea":
                questions.append(
                    ApplicationQuestion(
                        label=field["text"],
                        description=field.get("description") or None,
                    )
                )
    return questions


def _default_fetch_json(url: str) -> list[dict]:
    response = requests.get(url, timeout=10)
    response.raise_for_status()
    return response.json()


def _default_fetch_html(url: str) -> str:
    response = requests.get(url, timeout=10)
    response.raise_for_status()
    return response.text


def _parse_epoch_ms(value: int | None) -> date | None:
    if value is None:
        return None
    return datetime.fromtimestamp(value / 1000, tz=timezone.utc).date()
