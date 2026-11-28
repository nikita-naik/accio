from __future__ import annotations

from accio.scoring import ScoredPosting

MAX_DESCRIPTION_LENGTH = 2000

TIER_ORDER = {
    "strong fit": 0,
    "worth considering": 1,
    "not a fit": 2,
}


def truncate_description(text: str | None, max_length: int = MAX_DESCRIPTION_LENGTH) -> str:
    if not text:
        return ""
    return text[:max_length]


def apply_relevance_judgments(
    shortlist: list[ScoredPosting], judgments: list[dict]
) -> list[ScoredPosting]:
    judgment_by_index = {judgment["index"]: judgment for judgment in judgments}

    annotated: list[tuple[int, float, ScoredPosting]] = []
    for index, scored in enumerate(shortlist):
        judgment = judgment_by_index.get(index)
        if judgment is None or judgment.get("tier") not in TIER_ORDER or "reason" not in judgment:
            annotated.append((TIER_ORDER["not a fit"], -scored.score, scored))
            continue
        reason = f"relevance ({judgment['tier']}): {judgment['reason']}"
        updated = ScoredPosting(
            posting=scored.posting,
            score=scored.score,
            reasons=[*scored.reasons, reason],
        )
        annotated.append((TIER_ORDER[judgment["tier"]], -scored.score, updated))

    annotated.sort(key=lambda item: (item[0], item[1]))
    return [item[2] for item in annotated]
