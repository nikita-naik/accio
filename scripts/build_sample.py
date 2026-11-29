"""Build the README's example from invented data: a sample resume PDF and image,
and the approval message that would accompany it.

Everything here is fictional. Run from the repository root:

    python scripts/build_sample.py
"""
from __future__ import annotations

import subprocess
from datetime import date
from pathlib import Path

from accio.messaging import format_decision_message
from accio.models import JobPosting
from accio.pdf_render import fit_resume
from accio.resume_model import ResumeDocument, ResumeEntry, SkillLine
from accio.scoring import ScoredPosting
from accio.tailoring import TailoredMaterials

OUT = Path(__file__).resolve().parent.parent / "docs" / "examples"

BASELINE = ResumeDocument(
    name="Jane Doe",
    link="https://www.example.com/in/janedoe",
    contact=["jane@example.com", "+44 20 7946 0000", "London"],
    tldr=(
        "Customer-facing data lead with 7 years at Northwind Analytics and Contoso, taking analytics products from first "
        "customer workshop to production use. Runs discovery with senior sponsors, scopes pilots with clear success "
        "criteria, and builds the first version hands-on in Python and SQL before handing over to engineering."
    ),
    skills=[
        SkillLine("Discovery & Scoping", "executive workshops, use-case prioritisation, pilot scoping with success criteria, business cases, stakeholder mapping, change management, executive writing and reviews"),
        SkillLine("Technical Build", "Python, SQL, cloud data pipelines, API integrations, [GAP: Kubernetes in production]"),
        SkillLine("Adoption", "training, enablement playbooks, reusable libraries and documentation, feeding customer insight into product roadmaps, onboarding guides for new customer teams, internal demos"),
    ],
    experience=[
        ResumeEntry(
            "Northwind Analytics", "Solutions Lead", ["Solutions Lead", "Analytics Lead"], ["London, Mar 2022 — Present"],
            [
                "Led discovery and scoping for 18 enterprise customers in retail and logistics, turning sponsor priorities into pilots with agreed success criteria and a named owner on each side",
                "Built the first version of a demand-forecasting tool in Python and SQL, then took it from one pilot to 40 accounts in six markets, cutting planning time from two days to an hour",
                "Wrote the delivery playbook and shared libraries now used by a team of nine, halving the time from signed pilot to first working demo and cutting escalations to engineering by a third",
                "Ran quarterly reviews with customer executives that renewed 11 of 12 contracts and grew average contract value by 22%, with two expansions into new business units",
            ],
        ),
        ResumeEntry(
            "Contoso", "Senior Analyst", ["Senior Analyst"], ["Manchester, Sep 2018 — Feb 2022"],
            [
                "Built pricing and profitability models for utilities clients that became standard offerings, and the analysis library that doubled the team's capacity and cut model turnaround from weeks to days",
                "Automated a monthly reporting process end to end, removing 30 hours of manual work a month and the errors that came with it in a regulated reporting cycle for the finance team",
            ],
        ),
    ],
    education=[ResumeEntry("University of Example", "BSc Economics", ["BSc Economics"], ["United Kingdom, Sep 2015 — Jun 2018"], [])],
    unplaced_gaps=["Fluent German"],
)

POSTING = JobPosting(
    source="greenhouse", company="Example AI", title="Deployment Strategist", department="Solutions",
    location="London", url="https://example.com/careers/deployment-strategist", posted_date=date(2026, 1, 12),
    other_locations=("Amsterdam", "Munich"),
)

LETTER = (
    "Most pilots I have seen fail did not fail on the technology.\n\n"
    "They failed because nobody agreed what success meant before the work began. [GAP: Kubernetes in production]"
)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    pdf = OUT / "sample-resume.pdf"
    report = fit_resume(BASELINE, pdf)
    print(f"resume: {report.pages} page(s) at {report.body_size}pt; {len(report.short_lines)} short line(s)")
    for short in report.short_lines:
        print(f"  short: {short.section} {short.entry_index}.{short.item_index} {short.fill:.0%} {short.last_line!r}")
    # sips ships with macOS; it renders the first page.
    subprocess.run(
        ["sips", "-s", "format", "png", str(pdf), "--out", str(OUT / "sample-resume.png"), "-Z", "1600"],
        check=True, capture_output=True,
    )
    # Keep the top of the page: the invented resume fills a little over half of it.
    subprocess.run(
        ["sips", "-c", "960", "1131", "--cropOffset", "0", "0", str(OUT / "sample-resume.png")],
        check=True, capture_output=True,
    )
    # sips leaves the page transparent, which turns black-on-dark on a dark
    # theme. Put it on white paper. (Pillow comes with fpdf2.)
    from PIL import Image

    page = Image.open(OUT / "sample-resume.png").convert("RGBA")
    paper = Image.new("RGB", page.size, "white")
    paper.paste(page, mask=page.getchannel("A"))
    paper.save(OUT / "sample-resume.png")
    materials = TailoredMaterials(
        resume=BASELINE, cover_letter_subject="Subject: Application", cover_letter_text=LETTER, question_answers=[],
        attention_summary=(
            "The role asks for Kubernetes in production and fluent German, and your archive supports neither. "
            "Decide how to handle both before approving."
        ),
    )
    scored = ScoredPosting(
        posting=POSTING, score=0.0, relevance_tier="strong fit",
        reasons=["relevance (strong fit): customer-embedded role owning discovery through production adoption"],
    )
    message = format_decision_message(scored, materials, BASELINE)
    (OUT / "sample-message.txt").write_text(message + "\n")
    print("\n" + message)


if __name__ == "__main__":
    main()
