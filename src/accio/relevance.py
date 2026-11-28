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
                },
            },
        },
        "required": ["judgments"],
    },
}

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


def build_relevance_prompt(shortlist: list[ScoredPosting]) -> str:
    sections = ["Judge the relevance of each of these job postings:\n"]
    for index, scored in enumerate(shortlist):
        posting = scored.posting
        sections.append(
            f"[{index}] {posting.title} at {posting.company} "
            f"({posting.department}, {posting.location})\n"
            f"Description: {truncate_description(posting.description)}\n"
        )
    return "\n".join(sections)


def parse_relevance_judgments(response: object) -> list[dict]:
    for block in response.content:
        if getattr(block, "type", None) == "tool_use":
            return block.input["judgments"]
    raise ValueError("No tool_use block found in relevance API response")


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
        max_tokens=4096,
        system=profile,
        messages=[{"role": "user", "content": prompt}],
        tools=[RELEVANCE_TOOL],
        tool_choice={"type": "tool", "name": "relevance_judgments"},
    )


def score_relevance(
    shortlist: list[ScoredPosting],
    profile_path: Path,
    api_call: Callable[[str, str], object] | None = None,
) -> list[ScoredPosting]:
    try:
        profile = profile_path.read_text()
        judgments = call_relevance_api(shortlist, profile, api_call)
        return apply_relevance_judgments(shortlist, judgments)
    except Exception:
        logger.warning(
            "Relevance scoring failed, falling back to keyword-ranked order",
            exc_info=True,
        )
        return shortlist
