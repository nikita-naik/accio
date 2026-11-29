from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class SkillLine:
    label: str
    text: str


@dataclass(frozen=True)
class ResumeEntry:
    """One role or one school. `heading` is the employer or school."""

    heading: str
    title: str
    title_options: list[str]
    date_lines: list[str]
    bullets: list[str]


@dataclass(frozen=True)
class ResumeDocument:
    name: str
    link: str
    contact: list[str]
    tldr: str
    skills: list[SkillLine]
    experience: list[ResumeEntry]
    education: list[ResumeEntry]
    # What the role requires that has no place on the page (location, work
    # authorisation, a language): counted and summarised, never printed.
    unplaced_gaps: list[str] = field(default_factory=list)


def _entry_to_dict(entry: ResumeEntry) -> dict:
    return {
        "heading": entry.heading,
        "title": entry.title,
        "title_options": list(entry.title_options),
        "date_lines": list(entry.date_lines),
        "bullets": list(entry.bullets),
    }


def _entry_from_dict(data: dict) -> ResumeEntry:
    return ResumeEntry(
        heading=data["heading"],
        title=data["title"],
        title_options=list(data.get("title_options") or [data["title"]]),
        date_lines=list(data["date_lines"]),
        bullets=list(data.get("bullets", [])),
    )


def resume_to_dict(doc: ResumeDocument) -> dict:
    return {
        "name": doc.name,
        "link": doc.link,
        "contact": list(doc.contact),
        "tldr": doc.tldr,
        "skills": [{"label": skill.label, "text": skill.text} for skill in doc.skills],
        "experience": [_entry_to_dict(entry) for entry in doc.experience],
        "education": [_entry_to_dict(entry) for entry in doc.education],
        "unplaced_gaps": list(doc.unplaced_gaps),
    }


def resume_from_dict(data: dict) -> ResumeDocument:
    return ResumeDocument(
        name=data["name"],
        link=data.get("link", ""),
        contact=list(data["contact"]),
        tldr=data["tldr"],
        skills=[SkillLine(label=skill["label"], text=skill["text"]) for skill in data["skills"]],
        experience=[_entry_from_dict(entry) for entry in data["experience"]],
        education=[_entry_from_dict(entry) for entry in data["education"]],
        unplaced_gaps=list(data.get("unplaced_gaps", [])),
    )


def load_baseline(path: Path) -> ResumeDocument:
    if not path.exists():
        raise FileNotFoundError(
            f"{path} not found -- copy data/.example/baseline-resume.json there and fill in your resume"
        )
    return resume_from_dict(json.loads(path.read_text()))


def entry_heading_line(entry: ResumeEntry) -> str:
    return f"{entry.heading} | {entry.title}" if entry.title else entry.heading


def resume_to_text(doc: ResumeDocument) -> str:
    lines = [doc.name, " | ".join(doc.contact), "", f"TL;DR: {doc.tldr}", "", "Key Skills"]
    lines += [f"- {skill.label}: {skill.text}" for skill in doc.skills]
    for section, entries in (("Work Experience", doc.experience), ("Education", doc.education)):
        lines += ["", section]
        for entry in entries:
            lines.append(f"{entry_heading_line(entry)} ({'; '.join(entry.date_lines)})")
            lines += [f"- {bullet}" for bullet in entry.bullets]
    return "\n".join(lines)


def changed_titles(baseline: ResumeDocument, doc: ResumeDocument) -> list[tuple[str, str, bool]]:
    """(heading, title, is_new) for each role whose title differs from the baseline's."""
    changed = []
    for base_entry, entry in zip(baseline.experience, doc.experience):
        if entry.title != base_entry.title:
            changed.append((entry.heading, entry.title, entry.title not in base_entry.title_options))
    return changed
