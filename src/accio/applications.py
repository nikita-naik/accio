from __future__ import annotations

import logging
import re

from accio.models import ApplicationQuestion, JobPosting
from accio.sourcing.ashby import fetch_ashby_application_questions
from accio.sourcing.greenhouse import fetch_greenhouse_application_questions
from accio.sourcing.lever import fetch_lever_application_questions

logger = logging.getLogger(__name__)

QUESTIONS_UNAVAILABLE_LABEL = "[QUESTIONS UNAVAILABLE]"

_GREENHOUSE_URL_PATTERN = re.compile(r"greenhouse\.io/([^/]+)/jobs/([^/?]+)")
_LEVER_URL_PATTERN = re.compile(r"lever\.co/([^/]+)/([^/?]+)")
_ASHBY_URL_PATTERN = re.compile(r"ashbyhq\.com/([^/]+)/([^/?]+)")


def fetch_application_questions(posting: JobPosting) -> list[ApplicationQuestion] | None:
    try:
        if posting.source == "greenhouse":
            match = _GREENHOUSE_URL_PATTERN.search(posting.url)
            if not match:
                return None
            board_token, job_id = match.groups()
            return fetch_greenhouse_application_questions(board_token, job_id)
        if posting.source == "lever":
            match = _LEVER_URL_PATTERN.search(posting.url)
            if not match:
                return None
            return fetch_lever_application_questions(posting.url)
        if posting.source == "ashby":
            match = _ASHBY_URL_PATTERN.search(posting.url)
            if not match:
                return None
            org_slug, job_posting_id = match.groups()
            return fetch_ashby_application_questions(org_slug, job_posting_id)
        logger.warning("Cannot fetch application questions: unrecognized source %r", posting.source)
        return None
    except Exception:
        logger.warning(
            "Failed to fetch application questions for %s at %s",
            posting.company, posting.url, exc_info=True,
        )
        return None
