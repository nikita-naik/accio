from dataclasses import replace
from pathlib import Path

import pytest

from accio.resume_model import (
    ResumeDocument,
    ResumeEntry,
    SkillLine,
    changed_titles,
    load_baseline,
    resume_from_dict,
    resume_to_dict,
    resume_to_text,
)


def _doc() -> ResumeDocument:
    return ResumeDocument(
        name="Jane Doe",
        link="https://example.com/in/jane",
        contact=["jane@example.com", "+1 555 0100"],
        tldr="Strategist with 8 years of experience.",
        skills=[SkillLine("Engagement Ownership", "discovery workshops, scoping"), SkillLine("Build", "Python, SQL")],
        experience=[
            ResumeEntry("Acme", "Analytics Lead", ["Analytics Lead", "Solutions Lead"], ["New York, 2024 — Present"], ["Built a thing", "Ran a thing"]),
            ResumeEntry("Beta", "Analyst", ["Analyst"], ["London, 2020 — 2024"], ["Did a thing"]),
        ],
        education=[ResumeEntry("Example University", "BSc Economics", ["BSc Economics"], ["UK, 2015 — 2018"], [])],
    )


def test_resume_round_trips_through_dict():
    assert resume_from_dict(resume_to_dict(_doc())) == _doc()


def test_load_baseline_reads_the_example_file():
    doc = load_baseline(Path("data/.example/baseline-resume.json"))
    assert doc.name and doc.experience and doc.experience[0].title in doc.experience[0].title_options


def test_load_baseline_names_the_missing_file(tmp_path):
    with pytest.raises(FileNotFoundError, match="baseline-resume.json"):
        load_baseline(tmp_path / "baseline-resume.json")


def test_resume_to_text_contains_every_bullet_and_skill():
    text = resume_to_text(_doc())
    for entry in _doc().experience:
        for bullet in entry.bullets:
            assert bullet in text
    assert "Engagement Ownership: discovery workshops" in text


def test_resume_to_text_names_each_role_with_its_title_and_dates():
    text = resume_to_text(_doc())
    assert "Acme | Analytics Lead" in text and "New York, 2024 — Present" in text


def test_changed_titles_reports_known_and_new_titles():
    base = _doc()
    known = replace(base.experience[0], title=base.experience[0].title_options[1])
    new = replace(base.experience[1], title="Chief Wizard")
    doc = replace(base, experience=[known, new])
    assert changed_titles(base, doc) == [
        (known.heading, known.title, False), (new.heading, "Chief Wizard", True),
    ]


def test_changed_titles_is_empty_when_nothing_changed():
    assert changed_titles(_doc(), _doc()) == []
