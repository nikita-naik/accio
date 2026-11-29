from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

from accio.config import TargetConfig
from accio.locations import classify_location, location_adjustment
from accio.models import JobPosting

SENIORITY_LADDER = [
    "associate", "analyst", "specialist",
    "senior", "lead",
    "staff", "principal",
]
# "director" is deliberately not on this ladder. It's a management-track
# title, not a step above "principal" -- a Director role in a function
# totally unrelated to this user's background (accounting, payroll,
# compliance) would otherwise get the ladder's maximum seniority bonus
# purely from the word "Director", regardless of relevance. Falling
# through to the "no ladder keyword found" neutral-delta path (see
# score_posting) is the correct treatment.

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

# The two tables above reward overlapping words ("deployment", "solutions"),
# so they are combined into one: each phrase keeps its larger weight, and a
# posting earns only the single largest positive phrase (penalties add up).
ROLE_KEYWORDS: dict[str, float] = {
    phrase: max(
        DOMAIN_PREFERENCE_KEYWORDS.get(phrase, float("-inf")),
        HISTORICAL_BOOTSTRAP_KEYWORDS.get(phrase, float("-inf")),
    )
    for phrase in {**DOMAIN_PREFERENCE_KEYWORDS, **HISTORICAL_BOOTSTRAP_KEYWORDS}
}

# One shared credit for "is this the kind of role I'm after": a configured
# title, or failing that a configured department. A title match is worth
# more than any single keyword (max 4.0), so a real title match always
# beats a bare keyword match.
TITLE_MATCH_CREDIT = 5.0
DEPARTMENT_MATCH_CREDIT = 1.0


def _contains_word(text: str, phrase: str) -> bool:
    # Casefold both sides: callers pass already-lowercase keywords (domain/
    # seniority dict keys) but also arbitrary-case config values (company
    # names, locations, titles), so the phrase must be folded too or a
    # mixed-case phrase like "Anthropic" would never match folded text.
    return re.search(rf"\b{re.escape(phrase.casefold())}\b", text.casefold()) is not None


@dataclass(frozen=True)
class ScoredPosting:
    posting: JobPosting
    score: float
    reasons: list[str]
    relevance_tier: str | None = None


def score_posting(
    posting: JobPosting,
    targets: TargetConfig,
    today: date,
    current_seniority_keyword: str = "senior",
) -> ScoredPosting:
    list_score = _list_match_score(posting, targets)
    role_match_score, role_match_kind, unmatched_title = _role_match(posting, targets)
    location_tier = classify_location(posting.location, targets.location_rules)
    location_score = location_adjustment(location_tier, targets.location_rules)
    title_level = _seniority_level(posting.title)
    if title_level is None:
        # No ladder keyword in the title at all (e.g. a plain "Solutions
        # Architect") is an unknown step, not evidence of a junior step --
        # treat it as neutral rather than penalizing it against the baseline.
        seniority_delta = 0
    else:
        baseline_level = _seniority_level(current_seniority_keyword) or 0
        seniority_delta = title_level - baseline_level
    keyword_score = _role_keyword_score(unmatched_title, posting.department)
    freshness_score = _freshness_score(posting.posted_date, today)
    compensation_score = _compensation_score(
        posting.compensation_text, targets.minimum_compensation
    )

    total = (
        list_score
        + role_match_score
        + location_score
        + seniority_delta
        + keyword_score
        + freshness_score
        + compensation_score
    )

    reasons = [
        f"list match: {list_score:+.1f}",
        f"role match: {role_match_score:+.1f} ({role_match_kind})",
        *(
            [f"location priority ({location_tier}): {location_score:+.1f}"]
            if targets.location_rules is not None
            else []
        ),
        f"seniority step: {seniority_delta:+d}",
        f"role keywords: {keyword_score:+.1f}",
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


def _seniority_level(title: str) -> int | None:
    level = None
    for index, keyword in enumerate(SENIORITY_LADDER):
        if _contains_word(title, keyword):
            level = index
    return level


def _list_match_score(posting: JobPosting, targets: TargetConfig) -> float:
    score = 0.0
    company_names = [company.name for company in targets.companies]
    # Every sourced posting's company comes directly from this same target
    # company list (Greenhouse/Lever fetches are keyed off it), so this check
    # always matches today -- it's a constant, not yet a real discriminator.
    # It becomes meaningful once non-target-company sourcing (similarity
    # expansion / market scan, a later plan) introduces postings whose
    # company isn't guaranteed to be in this list.
    if _matches_any(posting.company, company_names):
        score += 3.0
    if _matches_any(posting.location, targets.locations):
        score += 1.0
    return score


def _role_match(posting: JobPosting, targets: TargetConfig) -> tuple[float, str, str]:
    """(credit, what matched, the title with any matched configured titles
    removed). Keywords are then looked for only in what is left of the
    title, so a word already credited by the title match is not credited
    again."""
    remainder = posting.title
    matched = False
    for title in sorted(targets.titles, key=len, reverse=True):
        pattern = re.compile(rf"\b{re.escape(title.casefold())}\b", re.IGNORECASE)
        if pattern.search(remainder):
            matched = True
            remainder = pattern.sub(" ", remainder)
    if matched:
        return TITLE_MATCH_CREDIT, "title", remainder
    if _matches_any(posting.department, targets.departments):
        return DEPARTMENT_MATCH_CREDIT, "department", remainder
    return 0.0, "none", remainder


def _role_keyword_score(unmatched_title: str, department: str) -> float:
    # Rewards come from the title only: a department is already credited by
    # the department match. Penalties still look at both, so an
    # "Advertising" department drags any title down.
    rewards = [
        weight for keyword, weight in ROLE_KEYWORDS.items()
        if weight > 0 and _contains_word(unmatched_title, keyword)
    ]
    penalties = [
        weight for keyword, weight in ROLE_KEYWORDS.items()
        if weight < 0 and _contains_word(f"{unmatched_title} {department}", keyword)
    ]
    return (max(rewards) if rewards else 0.0) + sum(penalties)


def _matches_any(value: str, candidates: list[str]) -> bool:
    return any(_contains_word(value, candidate) for candidate in candidates)


def _freshness_score(posted_date: date | None, today: date) -> float:
    # Applying early matters: roles a few days old get far more recruiter
    # attention. The widest swing (+3 to -1.5) stays below the default +5
    # location bonus, so freshness reorders roles within a location tier
    # without overturning the location order. Undated postings are neutral.
    if posted_date is None:
        return 0.0
    days_old = (today - posted_date).days
    if days_old <= 3:
        return 3.0
    if days_old <= 7:
        return 1.5
    if days_old <= 14:
        return 0.0
    return -1.5


# Wired but dormant: no Greenhouse/Lever fetcher currently populates
# JobPosting.compensation_text, so this always returns 0.0 on real data until
# a future sourcing plan adds real compensation-data extraction.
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
