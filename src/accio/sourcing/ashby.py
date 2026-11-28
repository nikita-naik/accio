from __future__ import annotations

from datetime import date, datetime
from typing import Callable

import requests

from accio.models import ApplicationQuestion, JobPosting

ASHBY_URL = "https://api.ashbyhq.com/posting-api/job-board/{board_name}"
ASHBY_GRAPHQL_URL = "https://jobs.ashbyhq.com/api/non-user-graphql?op=ApiJobPosting"

ASHBY_JOB_POSTING_QUERY = (
    "query ApiJobPosting($organizationHostedJobsPageName: String!, $jobPostingId: String!) {\n"
    "  jobPosting(\n"
    "    organizationHostedJobsPageName: $organizationHostedJobsPageName\n"
    "    jobPostingId: $jobPostingId\n"
    "  ) {\n"
    "    applicationForm {\n"
    "      sections {\n"
    "        fieldEntries {\n"
    "          ... on FormFieldEntry {\n"
    "            field\n"
    "          }\n"
    "        }\n"
    "      }\n"
    "    }\n"
    "  }\n"
    "}"
)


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
                ats_board_token=board_name,
                ats_job_id=job.get("id"),
            )
        )
    return postings


def fetch_ashby_application_questions(
    org_slug: str,
    job_posting_id: str,
    post_json: Callable[[str, dict], dict] | None = None,
) -> list[ApplicationQuestion]:
    post_json = post_json or _default_post_json
    body = {
        "operationName": "ApiJobPosting",
        "variables": {
            "organizationHostedJobsPageName": org_slug,
            "jobPostingId": job_posting_id,
        },
        "query": ASHBY_JOB_POSTING_QUERY,
    }
    data = post_json(ASHBY_GRAPHQL_URL, body)

    # A GraphQL validation/execution error comes back as HTTP 200 with an
    # "errors" key and no usable "data" -- that's a failure, not "zero
    # questions", so raise instead of falling through to the null-tolerant
    # chain below (which would silently produce []).
    if "errors" in data or data.get("data") is None:
        raise ValueError(
            f"Ashby GraphQL response has errors or no data: {data.get('errors')!r}"
        )

    job_posting = (data.get("data") or {}).get("jobPosting") or {}
    sections = ((job_posting.get("applicationForm") or {}).get("sections")) or []
    questions = []
    for section in sections:
        for entry in section.get("fieldEntries") or []:
            # Entries that aren't a FormFieldEntry match no inline fragment
            # and come back as {} -- skip them like any non-LongText field.
            field = entry.get("field") or {}
            if field.get("type") == "LongText":
                questions.append(ApplicationQuestion(label=field["title"]))
    return questions


def _default_fetch_json(url: str) -> dict:
    response = requests.get(url, timeout=10)
    response.raise_for_status()
    return response.json()


def _default_post_json(url: str, body: dict) -> dict:
    response = requests.post(url, json=body, timeout=10)
    response.raise_for_status()
    return response.json()


def _parse_date(value: str | None) -> date | None:
    if not value:
        return None
    return datetime.fromisoformat(value).date()
