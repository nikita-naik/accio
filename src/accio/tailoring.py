from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from accio.models import JobPosting

TAILORING_MODEL = "claude-opus-5-5"

# Stop reasons meaning the model ended before producing usable output.
EARLY_STOP_REASONS = {"max_tokens", "refusal"}

ANTI_FABRICATION_INSTRUCTION = (
    "Never state a topic the archive tags as a GAP as settled fact. If a "
    "question can't be honestly answered from the archive, say so plainly "
    "in the answer using a \"[GAP: ...]\" marker instead of inventing content."
)


@dataclass(frozen=True)
class TailoredMaterials:
    resume_text: str
    cover_letter_text: str
    question_answers: list[tuple[str, str]]


def build_resume_prompt(posting: JobPosting, resume_archive: str) -> str:
    return (
        f"Write a tailored resume for this role:\n"
        f"{posting.title} at {posting.company} ({posting.department}, {posting.location})\n"
        f"Description: {posting.description or ''}\n\n"
        f"Draw only on real facts from this resume archive -- do not invent "
        f"achievements. {ANTI_FABRICATION_INSTRUCTION}\n\n"
        f"Resume archive:\n{resume_archive}"
    )


def generate_resume(
    posting: JobPosting,
    resume_archive: str,
    api_call: Callable[[str, str], object] | None = None,
) -> str:
    prompt = build_resume_prompt(posting, resume_archive)
    response = (api_call or _default_text_api_call)(
        "You write tailored, honest, non-fabricated job application materials.",
        prompt,
    )
    return _parse_text_response(response)


def build_cover_letter_prompt(
    posting: JobPosting,
    resume_archive: str,
    answers_archive: str,
    drafted_resume: str,
) -> str:
    return (
        f"Write a tailored cover letter for this role:\n"
        f"{posting.title} at {posting.company} ({posting.department}, {posting.location})\n"
        f"Description: {posting.description or ''}\n\n"
        f"Keep it consistent with this already-drafted resume (don't contradict it):\n"
        f"{drafted_resume}\n\n"
        f"Draw only on real facts from these archives -- do not invent achievements or "
        f"motivations. {ANTI_FABRICATION_INSTRUCTION}\n\n"
        f"Resume archive:\n{resume_archive}\n\n"
        f"Application-answers archive:\n{answers_archive}"
    )


def generate_cover_letter(
    posting: JobPosting,
    resume_archive: str,
    answers_archive: str,
    drafted_resume: str,
    api_call: Callable[[str, str], object] | None = None,
) -> str:
    prompt = build_cover_letter_prompt(posting, resume_archive, answers_archive, drafted_resume)
    response = (api_call or _default_text_api_call)(
        "You write tailored, honest, non-fabricated job application materials.",
        prompt,
    )
    return _parse_text_response(response)


def _default_text_api_call(system: str, prompt: str) -> object:
    import anthropic

    client = anthropic.Anthropic()
    return client.messages.create(
        model=TAILORING_MODEL,
        # Adaptive thinking is on by default for this model and counts
        # against max_tokens, so leave generous headroom.
        max_tokens=16000,
        system=system,
        messages=[{"role": "user", "content": prompt}],
    )


def _parse_text_response(response: object) -> str:
    stop_reason = getattr(response, "stop_reason", None)
    if stop_reason in EARLY_STOP_REASONS:
        raise ValueError(
            f"Generation response ended early (stop_reason={stop_reason!r}); no usable text"
        )
    for block in response.content:
        if getattr(block, "type", None) == "text":
            return block.text
    raise ValueError(f"No text block found in generation response (stop_reason={stop_reason!r})")
