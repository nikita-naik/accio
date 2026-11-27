from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

from accio.config import TargetConfig
from accio.models import JobPosting

SENIORITY_LADDER = [
    "associate", "analyst", "specialist",
    "senior", "lead",
    "staff", "principal", "director",
]

# Positive: domains the user is pivoting toward. Negative: domains they're
# moving away from (e.g. advertising, their current function). Tunable.
DOMAIN_PREFERENCE_KEYWORDS: dict[str, float] = {
    "deployment": 3.0,
    "solutions": 3.0,
    "applied ai": 3.0,
    "forward deployed": 3.0,
    "ai": 1.5,
    "advertising": -2.0,
    "ads": -2.0,
}

# One-time bootstrap from 37 historical applications: only deployment/
# solutions-type roles at AI-infra companies reached interview stage.
HISTORICAL_BOOTSTRAP_KEYWORDS: dict[str, float] = {
    "deployment": 4.0,
    "solutions architect": 4.0,
    "solutions": 2.0,
}


@dataclass(frozen=True)
class ScoredPosting:
    posting: JobPosting
    score: float
    reasons: list[str]


def score_posting(
    posting: JobPosting,
    targets: TargetConfig,
    today: date,
    current_seniority_keyword: str = "senior",
) -> ScoredPosting:
    text = f"{posting.title} {posting.department}"

    list_score = _list_match_score(posting, targets)
    seniority_delta = _seniority_level(posting.title) - _seniority_level(
        current_seniority_keyword
    )
    domain_score = _keyword_score(text, DOMAIN_PREFERENCE_KEYWORDS)
    bootstrap_score = _keyword_score(text, HISTORICAL_BOOTSTRAP_KEYWORDS)
    freshness_score = _freshness_score(posting.posted_date, today)
    compensation_score = _compensation_score(
        posting.compensation_text, targets.minimum_compensation
    )

    total = (
        list_score
        + seniority_delta
        + domain_score
        + bootstrap_score
        + freshness_score
        + compensation_score
    )

    reasons = [
        f"list match: {list_score:+.1f}",
        f"seniority step: {seniority_delta:+d}",
        f"domain preference: {domain_score:+.1f}",
        f"historical conversion signal: {bootstrap_score:+.1f}",
        f"freshness: {freshness_score:+.1f}",
        f"compensation: {compensation_score:+.1f}",
    ]
    return ScoredPosting(posting=posting, score=total, reasons=reasons)


def rank_postings(
    postings: list[JobPosting],
    targets: TargetConfig,
    today: date,
) -> list[ScoredPosting]:
    scored = [score_posting(posting, targets, today) for posting in postings]
    return sorted(scored, key=lambda item: item.score, reverse=True)


def _seniority_level(title: str) -> int:
    lowered = title.casefold()
    level = 0
    for index, keyword in enumerate(SENIORITY_LADDER):
        if keyword in lowered:
            level = index
    return level


def _list_match_score(posting: JobPosting, targets: TargetConfig) -> float:
    score = 0.0
    company_names = [company.name for company in targets.companies]
    if _matches_any(posting.company, company_names):
        score += 3.0
    if _matches_any(posting.location, targets.locations):
        score += 1.0
    if _matches_any(posting.title, targets.titles) or _matches_any(
        posting.department, targets.departments
    ):
        score += 2.0
    return score


def _matches_any(value: str, candidates: list[str]) -> bool:
    lowered = value.casefold()
    return any(candidate.casefold() in lowered for candidate in candidates)


def _keyword_score(text: str, weights: dict[str, float]) -> float:
    lowered = text.casefold()
    matching_weights = [
        weight for keyword, weight in weights.items()
        if re.search(rf'\b{re.escape(keyword)}\b', lowered)
    ]
    return max(matching_weights) if matching_weights else 0.0


def _freshness_score(posted_date: date | None, today: date) -> float:
    if posted_date is None:
        return 0.0
    days_old = (today - posted_date).days
    if days_old <= 2:
        return 2.0
    if days_old <= 7:
        return 1.0
    if days_old <= 21:
        return 0.0
    return -1.0


def _compensation_score(
    compensation_text: str | None, minimum_compensation: int | None
) -> float:
    if not compensation_text or minimum_compensation is None:
        return 0.0
    max_value = _parse_max_number(compensation_text)
    if max_value is None:
        return 0.0
    return 2.0 if max_value >= minimum_compensation else -1.0


def _parse_max_number(text: str) -> float | None:
    cleaned = text.replace(",", "")
    matches = re.findall(r"(\d+(?:\.\d+)?)\s*([kK])?", cleaned)
    values = [
        float(number) * 1000 if suffix else float(number)
        for number, suffix in matches
        if number
    ]
    return max(values) if values else None
