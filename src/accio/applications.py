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


_URL_PATTERNS = {
    "greenhouse": _GREENHOUSE_URL_PATTERN,
    "lever": _LEVER_URL_PATTERN,
    "ashby": _ASHBY_URL_PATTERN,
}


def _ats_ids(posting: JobPosting) -> tuple[str, str] | None:
    """The (board token/org slug, job id) pair for the question fetch.

    Prefers the ids captured at sourcing time; falls back to parsing them
    out of the posting URL (e.g. for postings sourced before those fields
    existed). Returns None if neither works.
    """
    if posting.ats_board_token is not None and posting.ats_job_id is not None:
        return posting.ats_board_token, posting.ats_job_id
    match = _URL_PATTERNS[posting.source].search(posting.url)
    if not match:
        logger.warning(
            "Cannot fetch application questions for %s: no ATS ids captured and "
            "could not parse them from %s URL %r",
            posting.company, posting.source, posting.url,
        )
        return None
    return match.group(1), match.group(2)


def fetch_application_questions(posting: JobPosting) -> list[ApplicationQuestion] | None:
    try:
        if posting.source not in _URL_PATTERNS:
            logger.warning(
                "Cannot fetch application questions: unrecognized source %r", posting.source
            )
            return None
        ids = _ats_ids(posting)
        if ids is None:
            return None
        board_token, job_id = ids
        if posting.source == "greenhouse":
            return fetch_greenhouse_application_questions(board_token, job_id)
        if posting.source == "lever":
            # Lever's question fetch scrapes the hosted apply page, so it
            # takes the posting's own hostedUrl (which may be on an EU host)
            # rather than the ids; the ids only gate that the posting is
            # identifiable.
            return fetch_lever_application_questions(posting.url)
        return fetch_ashby_application_questions(board_token, job_id)
    except Exception:
        logger.warning(
            "Failed to fetch application questions for %s at %s",
            posting.company, posting.url, exc_info=True,
        )
        return None
