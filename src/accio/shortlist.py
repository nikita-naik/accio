"""Turn the keyword-ranked pool into the shortlist whose descriptions get read.

Steps, in the order the pipeline applies them: drop postings in excluded
locations, merge the same role posted in several cities into one, then take
the top of the pool with a per-company cap.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import replace

from accio.locations import EXCLUDED, TIER_RANK, LocationRules, classify_location
from accio.scoring import ScoredPosting


def drop_excluded_locations(
    ranked: list[ScoredPosting], rules: LocationRules | None
) -> list[ScoredPosting]:
    return [
        scored for scored in ranked
        if classify_location(scored.posting.location, rules) != EXCLUDED
    ]


def _role_key(scored: ScoredPosting) -> tuple[str, str]:
    posting = scored.posting
    return (
        " ".join(posting.company.split()).casefold(),
        " ".join(posting.title.split()).casefold(),
    )


def merge_same_role(
    ranked: list[ScoredPosting], rules: LocationRules | None
) -> list[ScoredPosting]:
    """One entry per (company, title): the best-placed posting, by location
    priority and then score. The other postings' locations go into the kept
    posting's other_locations, best-placed first. Returned by score, highest
    first."""
    groups: dict[tuple[str, str], list[ScoredPosting]] = {}
    for scored in ranked:
        groups.setdefault(_role_key(scored), []).append(scored)

    merged: list[ScoredPosting] = []
    for group in groups.values():
        group = sorted(
            group,
            key=lambda s: (TIER_RANK[classify_location(s.posting.location, rules)], -s.score),
        )
        best, others = group[0], group[1:]
        other_locations: list[str] = []
        for scored in others:
            for location in (scored.posting.location, *scored.posting.other_locations):
                if location != best.posting.location and location not in other_locations:
                    other_locations.append(location)
        if other_locations:
            best = replace(
                best,
                posting=replace(
                    best.posting,
                    other_locations=(*best.posting.other_locations, *other_locations),
                ),
            )
        merged.append(best)

    return sorted(merged, key=lambda s: s.score, reverse=True)


def select_shortlist(
    ranked: list[ScoredPosting], size: int, per_company_cap: int
) -> tuple[list[ScoredPosting], list[ScoredPosting]]:
    """Take the highest-ranked postings, at most per_company_cap from any one
    company, up to size. Returns (shortlist, everything else in rank order)."""
    shortlist: list[ScoredPosting] = []
    rest: list[ScoredPosting] = []
    per_company: Counter[str] = Counter()
    for scored in ranked:
        company = " ".join(scored.posting.company.split()).casefold()
        if len(shortlist) < size and per_company[company] < per_company_cap:
            per_company[company] += 1
            shortlist.append(scored)
        else:
            rest.append(scored)
    return shortlist, rest
