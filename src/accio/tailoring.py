from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Callable

from accio.applications import QUESTIONS_UNAVAILABLE_LABEL, fetch_application_questions
from accio.models import ApplicationQuestion, JobPosting
from accio.pdf_render import (
    LayoutReport,
    find_gaps,
    find_placeholders,
    fit_cover_letter,
    fit_resume,
    resume_line_capacity,
    unrenderable_characters,
)
from accio.resume_model import (
    ResumeDocument,
    ResumeEntry,
    SkillLine,
    load_baseline,
    resume_to_dict,
    resume_to_text,
)
from accio.scoring import ScoredPosting

logger = logging.getLogger(__name__)

TAILORING_MODEL = "claude-opus-5-5"
SUMMARY_MODEL = "claude-sonnet-5-5"

ANSWERS_GENERATION_FAILED_LABEL = "[ANSWERS GENERATION FAILED]"

# Stop reasons meaning the model ended before producing usable output.
EARLY_STOP_REASONS = {"max_tokens", "refusal"}

_SYSTEM = "You write tailored, honest, non-fabricated job application materials."
MAX_FIT_ROUNDS = 3

RESUME_TOOL = {
    "name": "write_resume",
    "strict": True,
    "description": "The edited resume: the parts that may change, in the same order as the current resume.",
    "input_schema": {
        "type": "object",
        "properties": {
            "tldr": {"type": "string", "description": "The TL;DR paragraph, without the 'TL;DR:' label."},
            "skills": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "label": {"type": "string", "description": "Short bold label, e.g. 'Technical Build'."},
                        "text": {"type": "string", "description": "Comma-separated skills for that label."},
                    },
                    "required": ["label", "text"],
                    "additionalProperties": False,
                },
            },
            "experience": {
                "type": "array",
                "description": "One item per role, same number and order as the current resume.",
                "items": {
                    "type": "object",
                    "properties": {
                        "heading": {"type": "string", "description": "The employer, copied exactly from the current resume."},
                        "dates": {"type": "string", "description": "The role's first date line, copied exactly from the current resume."},
                        "title": {"type": "string", "description": "The job title to show for this role."},
                        "bullets": {"type": "array", "items": {"type": "string"}},
                    },
                    "required": ["heading", "dates", "title", "bullets"],
                    "additionalProperties": False,
                },
            },
            "education": {
                "type": "array",
                "description": "One item per school, same number and order as the current resume.",
                "items": {
                    "type": "object",
                    "properties": {"bullets": {"type": "array", "items": {"type": "string"}}},
                    "required": ["bullets"],
                    "additionalProperties": False,
                },
            },
            "gaps": {
                "type": "array",
                "description": (
                    "Requirements of the role that the archive does not support and that have no place "
                    "on the page: for example being based in the job's location, relocation, work "
                    "authorisation, or a required language. A few words each. Empty if none."
                ),
                "items": {"type": "string"},
            },
        },
        "required": ["tldr", "skills", "experience", "education", "gaps"],
        "additionalProperties": False,
    },
}

MAX_TITLE_LENGTH = 80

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
    resume: ResumeDocument
    cover_letter_subject: str
    cover_letter_text: str
    question_answers: list[tuple[str, str]]
    attention_summary: str = ""
    layout_notes: list[str] = field(default_factory=list)

    @property
    def resume_text(self) -> str:
        return resume_to_text(self.resume)


# ------------------------------------------------------------------- resume

def _role_line(posting: JobPosting) -> str:
    return f"{posting.title} at {posting.company} ({posting.department}, {posting.location})"


def _resume_json(doc: ResumeDocument) -> str:
    return json.dumps(resume_to_dict(doc), indent=1, ensure_ascii=False)


_RESUME_RULES = (
    "Rules for the resume:\n"
    "- Edit the current resume for this role; do not write a new one. You may rewrite the TL;DR, "
    "reorder and rewrite the skills lines, and reorder, rewrite or drop bullets. Put what matters "
    "most for this role first.\n"
    "- Return every role and every school, in the same order. Dates, employers and schools are fixed "
    "and are not yours to change.\n"
    "- For each role's title, choose the best fit from that role's title_options. Never write a title "
    "that is not in the list: anything else is replaced with the current one.\n"
    "- The resume must fit one A4 page, so keep the total length close to the current resume's.\n"
    "- Write bullets and skills lines so their last line is mostly full: a line that wraps to leave "
    "only a few words is wasted space. Extend it with relevant, supported detail or tighten it.\n"
    "- Where the role needs something the archive does not support, put a short \"[GAP: ...]\" marker "
    "(a few words) where that item would go, instead of claiming it.\n"
    "- Copy each role's heading and first date line back unchanged, so the edit can be matched to "
    "the right role.\n"
    "- In `gaps`, list what the role requires that has no place on the page and that the archive "
    "does not support. Always check the job's location: if nothing shows the applicant is based "
    "there or entitled to work there, list relocation and work authorisation.\n"
)


def build_resume_prompt(posting: JobPosting, baseline: ResumeDocument, resume_archive: str) -> str:
    return (
        f"Tailor this resume for the role: {_role_line(posting)}\n"
        f"Description: {posting.description or ''}\n\n"
        f"Current resume (JSON):\n{_resume_json(baseline)}\n\n"
        f"{_RESUME_RULES}\n"
        f"Draw only on real facts from the current resume and this archive -- do not invent "
        f"achievements. {ANTI_FABRICATION_INSTRUCTION}\n\n"
        f"Resume archive:\n{resume_archive}\n\n"
        f"Call the write_resume tool exactly once with the edited resume."
    )


def parse_resume_edit(response: object) -> dict:
    stop_reason = getattr(response, "stop_reason", None)
    if stop_reason in EARLY_STOP_REASONS:
        raise ValueError(f"Resume response ended early (stop_reason={stop_reason!r}); no usable tool call")
    for block in response.content:
        if getattr(block, "type", None) == "tool_use":
            return block.input
    raise ValueError(f"No tool_use block found in resume response (stop_reason={stop_reason!r})")


def _clean(text: str) -> str:
    return " ".join(text.split())


def _identity(heading: str, dates: str) -> tuple[str, str]:
    """A role's employer and first date line, normalised for comparison."""
    normalise = lambda value: re.sub(r"[\u2010-\u2015-]+", "-", _clean(value)).lower()
    return normalise(heading), normalise(dates)


def _listed_title(raw_title: str, base: ResumeEntry) -> str:
    """The owner's own wording of the chosen title.

    A title is a claim about the owner, so the model may only choose among
    the ones they listed for the role; anything else falls back to theirs.
    """
    wanted = _clean(raw_title).casefold()
    for option in [base.title, *base.title_options]:
        if option.casefold() == wanted:
            return option
    return base.title


def apply_resume_edit(baseline: ResumeDocument, tool_input: dict) -> ResumeDocument:
    """The baseline with the model's edits applied.

    Identity, employers, schools, dates and the allowed titles always come
    from the baseline; the model only supplies wording, order and a title.
    Raises ValueError for an edit that would damage the resume.
    """
    for section in ("experience", "education"):
        expected, got = len(getattr(baseline, section)), len(tool_input[section])
        if expected != got:
            raise ValueError(f"The edit has {got} {section} entries; the resume has {expected}")

    skills = [
        SkillLine(label=_clean(skill["label"]), text=_clean(skill["text"]))
        for skill in tool_input["skills"] if _clean(skill["label"]) and _clean(skill["text"])
    ]
    if not skills:
        raise ValueError("The edit has no skills lines")

    identities = [_identity(base.heading, base.date_lines[0] if base.date_lines else "") for base in baseline.experience]
    experience = []
    for index, (base, edit) in enumerate(zip(baseline.experience, tool_input["experience"])):
        echoed = _identity(edit.get("heading", ""), edit.get("dates", ""))
        # Edits are matched to roles by position, so an edit that names a
        # different role would put real achievements under the wrong employer.
        if echoed != identities[index] and echoed in identities:
            raise ValueError("The edit returned the roles in a different order from the resume")
        raw_title = edit["title"]
        if len(raw_title.strip()) > MAX_TITLE_LENGTH or "\n" in raw_title.strip():
            raise ValueError(f"The edit has an implausible title for {base.heading}: {raw_title[:100]!r}")
        bullets = [_clean(bullet) for bullet in edit["bullets"] if _clean(bullet)]
        if base.bullets and not bullets:
            raise ValueError(f"The edit left {base.heading} with no bullets")
        experience.append(ResumeEntry(
            heading=base.heading, title=_listed_title(raw_title, base),
            title_options=base.title_options, date_lines=base.date_lines, bullets=bullets,
        ))
    education = [
        ResumeEntry(
            heading=base.heading, title=base.title, title_options=base.title_options,
            date_lines=base.date_lines, bullets=[_clean(bullet) for bullet in edit["bullets"] if _clean(bullet)],
        )
        for base, edit in zip(baseline.education, tool_input["education"])
    ]
    return ResumeDocument(
        name=baseline.name, link=baseline.link, contact=baseline.contact,
        tldr=_clean(tool_input["tldr"]), skills=skills, experience=experience, education=education,
        unplaced_gaps=[_clean(gap) for gap in tool_input.get("gaps", []) if _clean(gap)],
    )


def generate_resume(
    posting: JobPosting,
    baseline: ResumeDocument,
    resume_archive: str,
    api_call: Callable[[str, str], object] | None = None,
) -> ResumeDocument:
    prompt = build_resume_prompt(posting, baseline, resume_archive)
    response = (api_call or _default_resume_api_call)(_SYSTEM, prompt)
    return apply_resume_edit(baseline, parse_resume_edit(response))


def _default_resume_api_call(system: str, prompt: str) -> object:
    import anthropic

    client = anthropic.Anthropic()
    return client.messages.create(
        model=TAILORING_MODEL,
        max_tokens=16000,
        system=system,
        messages=[{"role": "user", "content": prompt}],
        tools=[RESUME_TOOL],
        # Forced tool_choice ("tool"/"any") is rejected by this model with a
        # 400 -- use "auto" + a strict tool + an explicit prompt instruction.
        tool_choice={"type": "auto"},
    )


def _item_text(doc: ResumeDocument, section: str, entry_index: int, item_index: int) -> tuple[str, str]:
    if section == "tldr":
        return "the TL;DR", doc.tldr
    if section == "skills":
        skill = doc.skills[item_index]
        return f"the skills line '{skill.label}'", skill.text
    entry = getattr(doc, section)[entry_index]
    return f"{section} entry {entry_index + 1} ({entry.heading}), bullet {item_index + 1}", entry.bullets[item_index]


def _needs_owner(text: str) -> bool:
    """An item with a gap or placeholder will be rewritten by the owner anyway."""
    return bool(find_gaps(text) or find_placeholders(text))


def _fixable_short_lines(doc: ResumeDocument, report: LayoutReport) -> list:
    return [
        short for short in report.short_lines
        if not _needs_owner(_item_text(doc, short.section, short.entry_index, short.item_index)[1])
    ]


def _layout_problems(doc: ResumeDocument, report: LayoutReport) -> list[str]:
    problems = []
    if report.pages > 1:
        problems.append(
            f"The resume runs to {report.pages} pages at the smallest allowed text size: it is about "
            f"{report.overflow_lines} lines too long. It must fit one page: drop the least relevant bullets "
            f"or tighten wording until about that many lines are gone."
        )
    for short in _fixable_short_lines(doc, report):
        where, text = _item_text(doc, short.section, short.entry_index, short.item_index)
        capacity = resume_line_capacity(short.section, report.body_size)
        add = max(5, round((0.85 - short.fill) * capacity))
        cut = len(short.last_line) + 2
        problems.append(
            f"{where}: its last line holds only {short.last_line!r} ({round(short.fill * 100)}% of the line). "
            f"A line here holds about {capacity} characters. Add about {add} characters of relevant, "
            f"supported detail, or cut at least {cut} characters so it ends a line earlier. "
            f"Current text: {text!r}"
        )
    return problems


def _layout_notes(report: LayoutReport) -> list[str]:
    notes = []
    if report.pages > 1:
        notes.append(f"resume still runs to {report.pages} pages")
    count = len(report.short_lines)
    if count:
        notes.append("1 line still ends short" if count == 1 else f"{count} lines still end short")
    return notes


def _gap_count(doc: ResumeDocument) -> int:
    return len(find_gaps(resume_to_text(doc))) + len(doc.unplaced_gaps)


def _with_items_from(best: ResumeDocument, candidate: ResumeDocument, short_lines: list) -> ResumeDocument:
    """`best` with only the flagged items replaced by the candidate's versions."""
    tldr, skills = best.tldr, list(best.skills)
    sections = {"experience": [list(entry.bullets) for entry in best.experience],
                "education": [list(entry.bullets) for entry in best.education]}
    for short in short_lines:
        if short.section == "tldr":
            tldr = candidate.tldr or tldr
        elif short.section == "skills":
            if short.item_index < len(candidate.skills):
                skills[short.item_index] = SkillLine(skills[short.item_index].label, candidate.skills[short.item_index].text)
        else:
            new_bullets = getattr(candidate, short.section)[short.entry_index].bullets
            if short.item_index < len(new_bullets):
                sections[short.section][short.entry_index][short.item_index] = new_bullets[short.item_index]
    return replace(
        best, tldr=tldr, skills=skills,
        experience=[replace(entry, bullets=bullets) for entry, bullets in zip(best.experience, sections["experience"])],
        education=[replace(entry, bullets=bullets) for entry, bullets in zip(best.education, sections["education"])],
    )


def _layout_rank(report: LayoutReport) -> tuple[int, int, int]:
    return report.pages, report.overflow_lines, len(report.short_lines)


def fit_resume_to_page(
    doc: ResumeDocument,
    posting: JobPosting,
    resume_archive: str,
    api_call: Callable[[str, str], object] | None = None,
    layout: Callable[[ResumeDocument], LayoutReport] | None = None,
    max_rounds: int = MAX_FIT_ROUNDS,
) -> tuple[ResumeDocument, list[str]]:
    """Revise until the resume is one page with no short last lines.

    Returns the best version seen (fewest pages, then least overflow, then
    fewest short lines) and notes on anything still off. A round can never
    remove a gap, and a failed round never costs the resume already in hand.
    """
    layout = layout or fit_resume
    best, best_report = doc, layout(doc)
    for _round in range(max_rounds):
        problems = _layout_problems(best, best_report)
        if not problems:
            break
        prompt = (
            f"This resume for {_role_line(posting)} has been laid out on the page, and the layout "
            f"needs fixing.\n\n"
            f"Current resume (JSON):\n{_resume_json(best)}\n\n"
            f"Problems:\n" + "\n".join(f"- {problem}" for problem in problems) + "\n\n"
            f"Fix each problem and change nothing else. Keep every \"[GAP: ...]\" marker.\n\n"
            f"{_RESUME_RULES}\n"
            f"Draw only on real facts from the current resume and this archive -- do not invent "
            f"achievements. {ANTI_FABRICATION_INSTRUCTION}\n\n"
            f"Resume archive:\n{resume_archive}\n\n"
            f"Call the write_resume tool exactly once with the full edited resume."
        )
        try:
            response = (api_call or _default_resume_api_call)(_SYSTEM, prompt)
        except Exception:
            logger.warning("A layout-fix call failed; keeping the resume as it stands.", exc_info=True)
            break
        try:
            candidate = apply_resume_edit(best, parse_resume_edit(response))
        except (ValueError, KeyError):
            logger.warning("A layout-fix round returned an unusable resume; keeping the previous version.")
            continue
        candidate = replace(candidate, unplaced_gaps=best.unplaced_gaps)
        if best_report.pages == 1:
            # Only short lines were wrong, so only those items may change.
            candidate = _with_items_from(best, candidate, _fixable_short_lines(best, best_report))
        if _gap_count(candidate) < _gap_count(best):
            logger.warning("A layout-fix round removed a gap marker; keeping the previous version.")
            continue
        report = layout(candidate)
        if _layout_rank(report) < _layout_rank(best_report):
            best, best_report = candidate, report
    return best, _layout_notes(best_report)


def revise_resume(
    posting: JobPosting,
    baseline: ResumeDocument,
    resume_archive: str,
    previous: ResumeDocument,
    feedback: str,
    api_call: Callable[[str, str], object] | None = None,
) -> ResumeDocument:
    prompt = (
        f"Revise this resume for the same role ({_role_line(posting)}) based on this feedback "
        f"from its owner: {feedback!r}\n\n"
        f"Current resume (JSON):\n{_resume_json(previous)}\n\n"
        f"{_RESUME_RULES}\n"
        f"Draw only on real facts from the current resume and this archive -- do not invent "
        f"achievements. {ANTI_FABRICATION_INSTRUCTION}\n\n"
        f"Resume archive:\n{resume_archive}\n\n"
        f"Call the write_resume tool exactly once with the full revised resume."
    )
    response = (api_call or _default_resume_api_call)(_SYSTEM, prompt)
    return apply_resume_edit(baseline, parse_resume_edit(response))


# ------------------------------------------------------------- cover letter

def load_voice_samples(directory: Path) -> list[str]:
    """The owner's own writing, used as examples of their voice."""
    if not directory.is_dir():
        return []
    files = sorted(path for path in directory.iterdir() if path.suffix.lower() in (".md", ".txt"))
    return [path.read_text().strip() for path in files if path.read_text().strip()]


def cover_letter_subject(posting: JobPosting) -> str:
    return f"Subject: Application for the {posting.title} role at {posting.company}"


def _voice_block(voice_samples: list[str]) -> str:
    rules = (
        "Voice: first person, British spelling, short paragraphs that each make one point, concrete "
        "numbers taken from the resume, and no stock phrases. Open with a belief or observation of "
        "the writer's own that leads to this role, not with 'I am applying for'.\n"
    )
    if not voice_samples:
        return rules
    samples = "\n\n---\n\n".join(voice_samples)
    return (
        f"These are examples of how the applicant writes. Write in this voice.\n\n{samples}\n\n---\n\n"
        f"{rules}"
        f"Do not reuse sentences from the examples, and open differently from every one of them.\n"
    )


def _gap_rules(resume: ResumeDocument) -> str:
    """How the letter must treat what the archives don't support."""
    known = find_gaps(resume_to_text(resume)) + list(resume.unplaced_gaps)
    listed = ("Known gaps for this role: " + "; ".join(known) + ".\n") if known else ""
    return (
        f"{listed}"
        "Gaps are shown with markers, not in prose: where the letter would need to address a known gap, "
        "or any other requirement the archives do not support, write a \"[GAP: ...]\" marker at that "
        "point. Do not explain, concede or apologise for a gap in sentences; the applicant resolves "
        "each marker before the letter is sent.\n\n"
    )


def build_cover_letter_prompt(
    posting: JobPosting,
    resume_archive: str,
    answers_archive: str,
    resume: ResumeDocument,
    voice_samples: list[str],
) -> str:
    return (
        f"Write the body of a cover letter for this role: {_role_line(posting)}\n"
        f"Description: {posting.description or ''}\n\n"
        f"{_voice_block(voice_samples)}\n"
        f"Length: 300 to 350 words, so that it fits one page. Write only the body paragraphs, "
        f"separated by blank lines: no subject line, no greeting and no sign-off.\n\n"
        f"Keep it consistent with this resume (don't contradict it):\n{resume_to_text(resume)}\n\n"
        f"{_gap_rules(resume)}"
        f"Draw only on real facts from these archives -- do not invent achievements or "
        f"motivations. {ANTI_FABRICATION_INSTRUCTION}\n\n"
        f"Resume archive:\n{resume_archive}\n\n"
        f"Application-answers archive:\n{answers_archive}"
    )


_GREETING_LINE = re.compile(r"^(dear\b.*|to whom it may concern.*|subject\s*:.*)$", re.IGNORECASE)
_SIGN_OFF_LINE = re.compile(r"^(best( regards)?|kind regards|warm regards|regards|sincerely|yours (sincerely|faithfully|truly)|thank you),?$", re.IGNORECASE)


def clean_letter_body(text: str, name: str) -> str:
    """The body paragraphs only: the layout adds the subject, greeting and sign-off."""
    lines = text.strip().splitlines()
    while lines and (not lines[0].strip() or _GREETING_LINE.match(lines[0].strip())):
        lines.pop(0)
    while lines and (not lines[-1].strip() or lines[-1].strip() == name.strip() or _SIGN_OFF_LINE.match(lines[-1].strip())):
        lines.pop()
    return "\n".join(lines).strip()


def generate_cover_letter(
    posting: JobPosting,
    resume_archive: str,
    answers_archive: str,
    resume: ResumeDocument,
    voice_samples: list[str],
    api_call: Callable[[str, str], object] | None = None,
) -> str:
    prompt = build_cover_letter_prompt(posting, resume_archive, answers_archive, resume, voice_samples)
    response = (api_call or _default_text_api_call)(_SYSTEM, prompt)
    return clean_letter_body(_parse_text_response(response), resume.name)


def fit_cover_letter_to_page(
    body: str,
    subject: str,
    name: str,
    posting: JobPosting,
    voice_samples: list[str],
    api_call: Callable[[str, str], object] | None = None,
    layout: Callable[..., LayoutReport] | None = None,
    max_rounds: int = MAX_FIT_ROUNDS,
) -> tuple[str, list[str]]:
    layout = layout or fit_cover_letter
    report = layout(subject, body, name)
    for _round in range(max_rounds):
        if report.pages <= 1:
            break
        prompt = (
            f"This cover letter for {_role_line(posting)} runs to {report.pages} pages and must fit "
            f"one page. Shorten it: keep the strongest points and the writer's voice, cut the rest.\n\n"
            f"{_voice_block(voice_samples)}\n"
            f"Write only the body paragraphs, separated by blank lines: no subject line, no greeting "
            f"and no sign-off. Add no new claims, and keep every \"[GAP: ...]\" marker. "
            f"{ANTI_FABRICATION_INSTRUCTION}\n\n"
            f"Current letter:\n{body}"
        )
        try:
            response = (api_call or _default_text_api_call)(_SYSTEM, prompt)
            shorter = clean_letter_body(_parse_text_response(response), name)
        except Exception:
            logger.warning("A cover-letter shortening call failed; keeping the letter as it stands.", exc_info=True)
            break
        if len(find_gaps(shorter)) < len(find_gaps(body)):
            logger.warning("A shortening round removed a gap marker; keeping the previous letter.")
            continue
        body = shorter
        report = layout(subject, body, name)
    notes = [f"cover letter still runs to {report.pages} pages"] if report.pages > 1 else []
    return body, notes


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


def revise_cover_letter(
    posting: JobPosting,
    resume_archive: str,
    answers_archive: str,
    resume: ResumeDocument,
    previous_cover_letter: str,
    feedback: str,
    voice_samples: list[str],
    api_call: Callable[[str, str], object] | None = None,
) -> str:
    prompt = (
        f"Revise the body of this cover letter for the same role ({_role_line(posting)}) based on "
        f"this feedback from its owner: {feedback!r}\n\n"
        f"Previous draft:\n{previous_cover_letter}\n\n"
        f"{_voice_block(voice_samples)}\n"
        f"Length: 300 to 350 words. Write only the body paragraphs, separated by blank lines: no "
        f"subject line, no greeting and no sign-off.\n\n"
        f"Keep it consistent with this resume (don't contradict it):\n{resume_to_text(resume)}\n\n"
        f"{_gap_rules(resume)}"
        f"Draw only on real facts from these archives -- do not invent achievements or "
        f"motivations. {ANTI_FABRICATION_INSTRUCTION}\n\n"
        f"Resume archive:\n{resume_archive}\n\n"
        f"Application-answers archive:\n{answers_archive}"
    )
    response = (api_call or _default_text_api_call)(_SYSTEM, prompt)
    return clean_letter_body(_parse_text_response(response), resume.name)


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


# -------------------------------------------------------- attention summary

def attention_facts(materials: TailoredMaterials) -> dict:
    """Everything in the materials that the owner needs to look at before approving."""
    answers_text = "\n".join(answer for _label, answer in materials.question_answers)
    sides = {
        "resume": materials.resume_text,
        "cover letter": materials.cover_letter_text,
        "answers": answers_text,
    }
    placeholders: list[str] = []
    unprintable: list[str] = []
    for name, text in sides.items():
        for placeholder in find_placeholders(text):
            if placeholder not in placeholders:
                placeholders.append(placeholder)
        if name != "answers":  # only the resume and cover letter become PDFs
            for character in unrenderable_characters(text):
                if character not in unprintable:
                    unprintable.append(character)
    gaps = {name: find_gaps(text) for name, text in sides.items()}
    gaps["requirements"] = list(materials.resume.unplaced_gaps)
    return {
        "gaps": gaps,
        "placeholders": placeholders,
        "unprintable": unprintable,
        "layout_notes": list(materials.layout_notes),
    }


def gap_total(facts: dict) -> int:
    return sum(len(gaps) for gaps in facts["gaps"].values())


def _plural(count: int, noun: str) -> str:
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


def fallback_attention_summary(facts: dict) -> str:
    """Counts only: used when the written summary is unavailable."""
    gap_parts = []
    for name, gaps in facts["gaps"].items():
        if gaps:
            gap_parts.append(f"{_plural(len(gaps), 'gap') if not gap_parts else len(gaps)} in the {name}")
    parts = []
    if gap_parts:
        parts.append(gap_parts[0] if len(gap_parts) == 1 else ", ".join(gap_parts[:-1]) + " and " + gap_parts[-1])
    if facts["placeholders"]:
        parts.append(_plural(len(facts["placeholders"]), "unfilled placeholder"))
    if facts["unprintable"]:
        parts.append(_plural(len(facts["unprintable"]), "character") + " the PDF can't print")
    parts.extend(facts["layout_notes"])
    return "; ".join(parts) + "." if parts else ""


def summarize_attention(facts: dict, api_call: Callable[[str, str], object] | None = None) -> str:
    """One or two sentences on what needs the owner's attention; "" when nothing does."""
    if not fallback_attention_summary(facts):
        return ""
    lines = []
    for name, gaps in facts["gaps"].items():
        lines.extend(f"- gap in the {name}: {gap}" for gap in gaps)
    lines.extend(f"- unfilled placeholder: {placeholder}" for placeholder in facts["placeholders"])
    if facts["unprintable"]:
        lines.append(f"- characters the PDF cannot print (shown as ?): {' '.join(facts['unprintable'])}")
    lines.extend(f"- layout: {note}" for note in facts["layout_notes"])
    prompt = (
        "These items in a drafted job application need its owner's attention before they approve it:\n"
        + "\n".join(lines)
        + "\n\nSummarise them for the owner in one or two plain sentences, in a text message. Group "
        "related items, name the themes specifically, and do not list every item. Do not give a "
        "count; it is shown separately. Reply with the summary only."
    )
    response = (api_call or _default_summary_api_call)(
        "You summarise review notes briefly and plainly.", prompt,
    )
    return " ".join(_parse_text_response(response).split())


def _default_summary_api_call(system: str, prompt: str) -> object:
    import anthropic

    client = anthropic.Anthropic()
    return client.messages.create(
        model=SUMMARY_MODEL,
        max_tokens=16000,
        system=system,
        messages=[{"role": "user", "content": prompt}],
    )


def with_attention_summary(
    materials: TailoredMaterials, api_call: Callable[[str, str], object] | None = None,
) -> TailoredMaterials:
    """The materials with a freshly written summary; "" if it can't be written."""
    try:
        summary = summarize_attention(attention_facts(materials), api_call=api_call)
    except Exception:
        logger.warning("Could not write the attention summary; the message will use counts.", exc_info=True)
        summary = ""
    return TailoredMaterials(
        resume=materials.resume, cover_letter_subject=materials.cover_letter_subject,
        cover_letter_text=materials.cover_letter_text, question_answers=materials.question_answers,
        attention_summary=summary, layout_notes=materials.layout_notes,
    )


# ------------------------------------------------- facts the owner confirmed

_FACTS_HEADING = (
    "\n\n## Confirmed by the applicant\n"
    "These statements were made directly by the applicant. They are settled facts and "
    "take precedence over any GAP tag elsewhere in this archive.\n"
)


def read_resume_archive(resume_archive_path: Path, facts_path: Path | None = None) -> str:
    """The resume archive, followed by anything the owner has since confirmed."""
    archive = resume_archive_path.read_text()
    if facts_path is None or not facts_path.exists():
        return archive
    facts = facts_path.read_text().strip()
    return archive + _FACTS_HEADING + facts if facts else archive


def _fact_text(line: str) -> str:
    return re.sub(r"^-\s*(\(\d{4}-\d{2}-\d{2}\)\s*)?", "", line.strip())


def append_confirmed_facts(facts_path: Path, facts: list[str], today: str) -> list[str]:
    """Save facts the owner stated, so every later application can use them.

    Returns the ones that were new.
    """
    existing = facts_path.read_text() if facts_path.exists() else ""
    known = {_fact_text(line).casefold() for line in existing.splitlines() if line.strip()}
    added = []
    for fact in facts:
        fact = " ".join(fact.split())
        if fact and fact.casefold() not in known:
            known.add(fact.casefold())
            added.append(fact)
    if added:
        facts_path.parent.mkdir(parents=True, exist_ok=True)
        prefix = existing if existing.endswith("\n") or not existing else existing + "\n"
        facts_path.write_text(prefix + "".join(f"- ({today[:10]}) {fact}\n" for fact in added))
    return added


# ------------------------------------------------------------ orchestration

def tailor_top_pick(
    top_pick: ScoredPosting,
    resume_archive_path: Path,
    answers_archive_path: Path,
    baseline_path: Path,
    voice_samples_dir: Path,
    resume_api_call: Callable[[str, str], object] | None = None,
    cover_letter_api_call: Callable[[str, str], object] | None = None,
    answers_api_call: Callable[[str, str], object] | None = None,
    summary_api_call: Callable[[str, str], object] | None = None,
    facts_path: Path | None = None,
) -> TailoredMaterials:
    posting = top_pick.posting
    baseline = load_baseline(baseline_path)
    resume_archive = read_resume_archive(resume_archive_path, facts_path)
    answers_archive = answers_archive_path.read_text()
    voice_samples = load_voice_samples(voice_samples_dir)

    resume = generate_resume(posting, baseline, resume_archive, api_call=resume_api_call)
    resume, resume_notes = fit_resume_to_page(resume, posting, resume_archive, api_call=resume_api_call)

    subject = cover_letter_subject(posting)
    cover_letter_text = generate_cover_letter(
        posting, resume_archive, answers_archive, resume, voice_samples, api_call=cover_letter_api_call
    )
    cover_letter_text, letter_notes = fit_cover_letter_to_page(
        cover_letter_text, subject, resume.name, posting, voice_samples, api_call=cover_letter_api_call
    )
    resume_text = resume_to_text(resume)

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

    materials = TailoredMaterials(
        resume=resume,
        cover_letter_subject=subject,
        cover_letter_text=cover_letter_text,
        question_answers=question_answers,
        layout_notes=resume_notes + letter_notes,
    )
    return with_attention_summary(materials, api_call=summary_api_call)
