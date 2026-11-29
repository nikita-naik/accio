from __future__ import annotations

import logging
from pathlib import Path
from typing import Callable

from accio.scoring import ScoredPosting

logger = logging.getLogger(__name__)

MAX_DESCRIPTION_LENGTH = 2000

RELEVANCE_MODEL = "claude-sonnet-5-5"

RELEVANCE_TOOL = {
    "name": "relevance_judgments",
    "strict": True,
    "description": (
        "Relevance judgment for each shortlisted job posting, in the same "
        "order they were given in the prompt."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "judgments": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "index": {
                            "type": "integer",
                            "description": "0-based index of the posting, matching its position in the prompt",
                        },
                        "tier": {
                            "type": "string",
                            "enum": ["strong fit", "worth considering", "not a fit"],
                        },
                        "reason": {
                            "type": "string",
                            "description": "One short sentence explaining the judgment, grounded in the posting's actual description.",
                        },
                    },
                    "required": ["index", "tier", "reason"],
                    "additionalProperties": False,
                },
            },
        },
        "required": ["judgments"],
        "additionalProperties": False,
    },
}

# Stop reasons meaning the model ended before producing a usable tool call.
EARLY_STOP_REASONS = {"max_tokens", "refusal"}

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
            # Rebuild rather than reuse `scored`: an input carrying a stale
            # relevance_tier must come out as None ("no judgment reached").
            unjudged = ScoredPosting(
                posting=scored.posting,
                score=scored.score,
                reasons=scored.reasons,
                relevance_tier=None,
            )
            annotated.append((TIER_ORDER["not a fit"], -scored.score, unjudged))
            continue
        reason = f"relevance ({judgment['tier']}): {judgment['reason']}"
        updated = ScoredPosting(
            posting=scored.posting,
            score=scored.score,
            reasons=[*scored.reasons, reason],
            relevance_tier=judgment["tier"],
        )
        annotated.append((TIER_ORDER[judgment["tier"]], -scored.score, updated))

    annotated.sort(key=lambda item: (item[0], item[1]))
    return [item[2] for item in annotated]


def build_relevance_prompt(shortlist: list[ScoredPosting]) -> str:
    sections = ["Judge the relevance of each of these job postings:\n"]
    for index, scored in enumerate(shortlist):
        posting = scored.posting
        sections.append(
            f"[{index}] {posting.title} at {posting.company} "
            f"({posting.department}, {posting.location})\n"
            f"Description: {truncate_description(posting.description)}\n"
        )
    # tool_choice can't force the tool on this model, so ask for it explicitly.
    sections.append(
        "Call the relevance_judgments tool exactly once, with one judgment "
        "for every posting above (by its index)."
    )
    return "\n".join(sections)


def parse_relevance_judgments(response: object) -> list[dict]:
    stop_reason = getattr(response, "stop_reason", None)
    if stop_reason in EARLY_STOP_REASONS:
        raise ValueError(
            f"Relevance API response ended early (stop_reason={stop_reason!r}); "
            "no usable tool call"
        )
    for block in response.content:
        if getattr(block, "type", None) == "tool_use":
            return block.input["judgments"]
    raise ValueError(
        f"No tool_use block found in relevance API response (stop_reason={stop_reason!r})"
    )


def call_relevance_api(
    shortlist: list[ScoredPosting],
    profile: str,
    api_call: Callable[[str, str], object] | None = None,
) -> list[dict]:
    api_call = api_call or _default_api_call
    prompt = build_relevance_prompt(shortlist)
    response = api_call(profile, prompt)
    return parse_relevance_judgments(response)


def _default_api_call(profile: str, prompt: str) -> object:
    import anthropic

    client = anthropic.Anthropic()
    return client.messages.create(
        model=RELEVANCE_MODEL,
        # Adaptive thinking is on by default for this model and counts
        # against max_tokens, so leave generous headroom for the tool call.
        max_tokens=16000,
        system=profile,
        messages=[{"role": "user", "content": prompt}],
        tools=[RELEVANCE_TOOL],
        # Forced tool_choice ("tool"/"any") is rejected by this model with a
        # 400, so use "auto" + a strict tool + an explicit prompt instruction.
        tool_choice={"type": "auto"},
    )


def score_relevance(
    shortlist: list[ScoredPosting],
    profile_path: Path,
    api_call: Callable[[str, str], object] | None = None,
) -> list[ScoredPosting]:
    if not shortlist:
        return shortlist
    try:
        profile = profile_path.read_text()
        judgments = call_relevance_api(shortlist, profile, api_call)
        return apply_relevance_judgments(shortlist, judgments)
    except Exception as exc:
        logger.warning(
            "Relevance scoring failed (%s), falling back to keyword-ranked order",
            exc,
            exc_info=True,
        )
        return shortlist


# Unjudged postings (their batch failed, or the model skipped them) sort
# after every judged tier.
_UNJUDGED_RANK = len(TIER_ORDER)


def score_relevance_in_batches(
    shortlist: list[ScoredPosting],
    profile_path: Path,
    api_call: Callable[[str, str], object] | None = None,
    batch_size: int = 20,
) -> list[ScoredPosting]:
    """Judge the shortlist in batches of batch_size (the prompt and tool are
    sized for about 20), then order everything by tier and then score across
    batches. A failed batch falls back to unjudged without losing the
    judgments of the others."""
    judged: list[ScoredPosting] = []
    for start in range(0, len(shortlist), batch_size):
        judged.extend(
            score_relevance(shortlist[start:start + batch_size], profile_path, api_call=api_call)
        )
    return sorted(
        judged,
        key=lambda s: (TIER_ORDER.get(s.relevance_tier, _UNJUDGED_RANK), -s.score),
    )
