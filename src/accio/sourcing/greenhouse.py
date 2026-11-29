from __future__ import annotations

import html as html_lib
import re
from datetime import date, datetime
from typing import Callable

import requests

from accio.models import ApplicationQuestion, JobPosting

GREENHOUSE_URL = "https://boards-api.greenhouse.io/v1/boards/{board_token}/jobs?content=true"
GREENHOUSE_JOB_URL = (
    "https://boards-api.greenhouse.io/v1/boards/{board_token}/jobs/{job_id}?questions=true"
)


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
                # first_published is when the role went up; updated_at moves
                # on every edit. Fall back to it only when the first is absent.
                posted_date=_parse_date(job.get("first_published") or job.get("updated_at")),
                description=_strip_html(job.get("content")),
                ats_board_token=board_token,
                ats_job_id=str(job["id"]) if job.get("id") is not None else None,
            )
        )
    return postings


def fetch_greenhouse_application_questions(
    board_token: str,
    job_id: str,
    fetch_json: Callable[[str], dict] | None = None,
) -> list[ApplicationQuestion]:
    fetch_json = fetch_json or _default_fetch_json
    data = fetch_json(GREENHOUSE_JOB_URL.format(board_token=board_token, job_id=job_id))

    # A real ?questions=true response always has this key (even if the list
    # is empty), so its absence means the response shape is unexpected --
    # not a genuine "zero questions".
    if "questions" not in data:
        raise ValueError(
            f"Greenhouse job response for {board_token}/{job_id} has no 'questions' key"
        )

    questions = []
    for question in data["questions"] or []:
        fields = question.get("fields") or []
        if fields and fields[0].get("type") == "textarea":
            questions.append(
                ApplicationQuestion(
                    label=question["label"],
                    description=question.get("description"),
                )
            )
    return questions


def _strip_html(html: str | None) -> str:
    if not html:
        return ""
    text = re.sub(r"<[^>]+>", " ", html)
    text = html_lib.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def _default_fetch_json(url: str) -> dict:
    response = requests.get(url, timeout=10)
    response.raise_for_status()
    return response.json()


def _parse_date(value: str | None) -> date | None:
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00")).date()
