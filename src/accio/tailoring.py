from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from accio.applications import QUESTIONS_UNAVAILABLE_LABEL, fetch_application_questions
from accio.models import ApplicationQuestion, JobPosting
from accio.scoring import ScoredPosting

logger = logging.getLogger(__name__)

TAILORING_MODEL = "claude-opus-5-5"

ANSWERS_GENERATION_FAILED_LABEL = "[ANSWERS GENERATION FAILED]"

# Stop reasons meaning the model ended before producing usable output.
EARLY_STOP_REASONS = {"max_tokens", "refusal"}

ANSWERS_TOOL = {
    "name": "application_answers",
    "strict": True,
    "description": "A drafted answer for each application question, in the same order given.",
    "input_schema": {
        "type": "object",
        "properties": {
            "answers": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "index": {
                            "type": "integer",
                            "description": "0-based index of the question, matching its position in the prompt",
                        },
                        "answer": {
                            "type": "string",
                            "description": "The drafted answer, or a '[GAP: ...]' marker if it can't be honestly answered.",
                        },
                    },
                    "required": ["index", "answer"],
                    "additionalProperties": False,
                },
            },
        },
        "required": ["answers"],
        "additionalProperties": False,
    },
}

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


def build_answers_prompt(
    posting: JobPosting,
    questions: list[ApplicationQuestion],
    resume_archive: str,
    answers_archive: str,
    drafted_resume: str,
    drafted_cover_letter: str,
) -> str:
    question_lines = "\n".join(f"[{i}] {q.label}" for i, q in enumerate(questions))
    return (
        f"Draft an answer for each of this role's real application questions:\n"
        f"{question_lines}\n\n"
        f"Role: {posting.title} at {posting.company} ({posting.department}, {posting.location})\n\n"
        f"Stay consistent with these already-drafted materials:\n"
        f"Resume:\n{drafted_resume}\n\n"
        f"Cover letter:\n{drafted_cover_letter}\n\n"
        f"Draw only on real facts from these archives -- do not invent achievements. "
        f"{ANTI_FABRICATION_INSTRUCTION}\n\n"
        f"Resume archive:\n{resume_archive}\n\n"
        f"Application-answers archive:\n{answers_archive}\n\n"
        f"Call the application_answers tool exactly once, with one answer for every "
        f"question above (by its index)."
    )


def parse_answer_judgments(response: object) -> list[dict]:
    stop_reason = getattr(response, "stop_reason", None)
    if stop_reason in EARLY_STOP_REASONS:
        raise ValueError(
            f"Answers API response ended early (stop_reason={stop_reason!r}); no usable tool call"
        )
    for block in response.content:
        if getattr(block, "type", None) == "tool_use":
            return block.input["answers"]
    raise ValueError(f"No tool_use block found in answers API response (stop_reason={stop_reason!r})")


def generate_answers(
    posting: JobPosting,
    questions: list[ApplicationQuestion],
    resume_archive: str,
    answers_archive: str,
    drafted_resume: str,
    drafted_cover_letter: str,
    api_call: Callable[[str, str], object] | None = None,
) -> list[tuple[str, str]]:
    if not questions:
        return []
    prompt = build_answers_prompt(
        posting, questions, resume_archive, answers_archive, drafted_resume, drafted_cover_letter
    )
    response = (api_call or _default_answers_api_call)(
        "You write tailored, honest, non-fabricated job application materials.",
        prompt,
    )
    answers = parse_answer_judgments(response)
    answer_by_index = {a["index"]: a["answer"] for a in answers}
    return [
        (question.label, answer_by_index.get(i, "[GAP: no answer returned]"))
        for i, question in enumerate(questions)
    ]


def _default_answers_api_call(system: str, prompt: str) -> object:
    import anthropic

    client = anthropic.Anthropic()
    return client.messages.create(
        model=TAILORING_MODEL,
        max_tokens=16000,
        system=system,
        messages=[{"role": "user", "content": prompt}],
        tools=[ANSWERS_TOOL],
        # Forced tool_choice ("tool"/"any") is rejected by this model with a
        # 400 -- use "auto" + a strict tool + an explicit prompt instruction.
        tool_choice={"type": "auto"},
    )


def revise_resume(
    posting: JobPosting,
    resume_archive: str,
    previous_resume: str,
    feedback: str,
    api_call: Callable[[str, str], object] | None = None,
) -> str:
    prompt = (
        f"Revise this resume for the same role ({posting.title} at {posting.company}) "
        f"based on this feedback: {feedback!r}\n\n"
        f"Previous draft:\n{previous_resume}\n\n"
        f"Draw only on real facts from this archive -- do not invent achievements. "
        f"{ANTI_FABRICATION_INSTRUCTION}\n\n"
        f"Resume archive:\n{resume_archive}"
    )
    response = (api_call or _default_text_api_call)(
        "You write tailored, honest, non-fabricated job application materials.",
        prompt,
    )
    return _parse_text_response(response)


def revise_cover_letter(
    posting: JobPosting,
    resume_archive: str,
    answers_archive: str,
    drafted_resume: str,
    previous_cover_letter: str,
    feedback: str,
    api_call: Callable[[str, str], object] | None = None,
) -> str:
    prompt = (
        f"Revise this cover letter for the same role ({posting.title} at {posting.company}) "
        f"based on this feedback: {feedback!r}\n\n"
        f"Previous draft:\n{previous_cover_letter}\n\n"
        f"Keep it consistent with this resume (don't contradict it):\n{drafted_resume}\n\n"
        f"Draw only on real facts from these archives -- do not invent achievements or "
        f"motivations. {ANTI_FABRICATION_INSTRUCTION}\n\n"
        f"Resume archive:\n{resume_archive}\n\n"
        f"Application-answers archive:\n{answers_archive}"
    )
    response = (api_call or _default_text_api_call)(
        "You write tailored, honest, non-fabricated job application materials.",
        prompt,
    )
    return _parse_text_response(response)


def revise_answers(
    posting: JobPosting,
    questions: list[ApplicationQuestion],
    resume_archive: str,
    answers_archive: str,
    drafted_resume: str,
    drafted_cover_letter: str,
    previous_answers: list[tuple[str, str]],
    feedback: str,
    api_call: Callable[[str, str], object] | None = None,
) -> list[tuple[str, str]]:
    if not questions:
        return []
    question_lines = "\n".join(f"[{i}] {q.label}" for i, q in enumerate(questions))
    previous_lines = "\n".join(f"- {label}: {answer}" for label, answer in previous_answers)
    prompt = (
        f"Revise the answers to this role's application questions based on this "
        f"feedback: {feedback!r}\n\n"
        f"Questions:\n{question_lines}\n\n"
        f"Previous answers:\n{previous_lines}\n\n"
        f"Role: {posting.title} at {posting.company} ({posting.department}, {posting.location})\n\n"
        f"Stay consistent with these drafted materials:\n"
        f"Resume:\n{drafted_resume}\n\nCover letter:\n{drafted_cover_letter}\n\n"
        f"Draw only on real facts from these archives -- do not invent achievements. "
        f"{ANTI_FABRICATION_INSTRUCTION}\n\n"
        f"Resume archive:\n{resume_archive}\n\n"
        f"Application-answers archive:\n{answers_archive}\n\n"
        f"Call the application_answers tool exactly once, with one answer for every "
        f"question above (by its index)."
    )
    response = (api_call or _default_answers_api_call)(
        "You write tailored, honest, non-fabricated job application materials.",
        prompt,
    )
    answers = parse_answer_judgments(response)
    answer_by_index = {a["index"]: a["answer"] for a in answers}
    return [
        (question.label, answer_by_index.get(i, "[GAP: no answer returned]"))
        for i, question in enumerate(questions)
    ]


def tailor_top_pick(
    top_pick: ScoredPosting,
    resume_archive_path: Path,
    answers_archive_path: Path,
    resume_api_call: Callable[[str, str], object] | None = None,
    cover_letter_api_call: Callable[[str, str], object] | None = None,
    answers_api_call: Callable[[str, str], object] | None = None,
) -> TailoredMaterials:
    posting = top_pick.posting
    resume_archive = resume_archive_path.read_text()
    answers_archive = answers_archive_path.read_text()

    resume_text = generate_resume(posting, resume_archive, api_call=resume_api_call)
    cover_letter_text = generate_cover_letter(
        posting, resume_archive, answers_archive, resume_text, api_call=cover_letter_api_call
    )

    questions = fetch_application_questions(posting)
    if questions is None:
        question_answers = [(
            QUESTIONS_UNAVAILABLE_LABEL,
            "Could not retrieve this posting's real application questions. "
            "Check the application page manually.",
        )]
    else:
        # Deliberately narrow exception to the module's no-safe-fallback
        # design: an answers-step failure shouldn't discard the resume and
        # cover letter already generated above. Resume/cover-letter failures
        # still propagate uncaught.
        try:
            question_answers = generate_answers(
                posting, questions, resume_archive, answers_archive,
                resume_text, cover_letter_text, api_call=answers_api_call,
            )
        except Exception as exc:
            logger.warning(
                "Answers generation failed for %s; keeping resume and cover letter",
                posting.company, exc_info=True,
            )
            question_answers = [(ANSWERS_GENERATION_FAILED_LABEL, str(exc))]

    return TailoredMaterials(
        resume_text=resume_text,
        cover_letter_text=cover_letter_text,
        question_answers=question_answers,
    )
