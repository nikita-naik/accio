# Accio

An agentic job-search system: sources open roles, scores/ranks them against
your criteria and history, tailors application materials, and (eventually)
submits applications after your approval over iMessage.

Originally prototyped under the name "Erised."

## Status

**Core Loop is built and merged** — config, job sourcing (Greenhouse, Lever,
and Ashby), dedup against your application history, and scoring/ranking,
ending at a CLI that prints today's top candidate roles. 42 tests passing.
See `docs/superpowers/specs/2026-11-27-core-loop-design.md` for the full
design, `docs/superpowers/plans/2026-11-27-core-loop-foundation-sourcing-scoring.md`
for the original foundation plan, and
`docs/superpowers/plans/2026-11-28-ashby-sourcing.md` for the Ashby
sourcing addition.

It does **not** yet implement tailoring, iMessage, or submission — see
"What's next" below.

**Known issue, not yet fixed:** the seniority scorer treats "director" as
its highest rung, so any Director-titled posting at a target company
(accounting, payroll, compliance, editorial — any function) gets an
oversized seniority bonus regardless of relevance. Diagnosed against real
sourced data; tracked as a small follow-up fix, not yet applied.

**In design, not yet planned or built:** description-based relevance
scoring. A live run surfaced that title-only keyword matching can't tell a
genuinely matching customer-facing role (e.g. "Applied AI Engineer,
Commercial") from a superficially similar but irrelevant one (e.g. "Staff+
Software Engineer, Deployment") — both share the same keywords, but only
the actual job description reveals which is which. The design (an LLM
reads each shortlisted posting's real description and judges fit) is
written and approved: see
`docs/superpowers/specs/2026-11-28-description-relevance-scoring-design.md`.
Not yet turned into an implementation plan.

## Project layout

- `src/accio/` — the package: `config.py`, `models.py`,
  `sourcing/` (`greenhouse.py`, `lever.py`, `ashby.py`), `applications_log.py`,
  `dedup.py`, `scoring.py`, `pipeline.py` (CLI entry point).
- `tests/` — one test file per module, TDD throughout.
- `data/` — **gitignored.** All real personal data lives here and is never
  committed: your actual `targets.yaml` (21 real target companies as of this
  writing), your application history CSV, your resume/application-answer
  archives (`repository-resume.md`, `repository-application-answers.md` —
  built for the future tailoring plan, synthesized from your full resume
  corpus and real application answers), and any credentials. Only
  `data/.example/` ships in git, with placeholder content, so the repo is
  runnable by anyone without exposing real information.
- `docs/superpowers/specs/` — design specs.
- `docs/superpowers/plans/` — implementation plans.

## Setup

    pip install -e ".[dev]"
    python -m pytest

(`pytest` alone may not be on `PATH` in every environment — `python -m
pytest` always works.)

To run against real data: copy `data/.example/targets.yaml` to
`data/targets.yaml` and fill in real companies (with their Greenhouse board
token, Lever slug, or Ashby slug) and preferences; export your tracking
spreadsheet to `data/applications_log.csv`.

## Usage

    python -m accio.pipeline --targets data/targets.yaml --log data/applications_log.csv

Prints today's ranked candidate roles with score rationale. Add `--top N`
to control how many ranked candidates are printed (default 5). Nothing is
tailored, messaged, or submitted yet.

## What's next

In rough priority order, based on where the design work stands:

1. Fix the "director" seniority-ladder bug (small, already diagnosed).
2. Turn the description-based relevance scoring design into an
   implementation plan and build it.
3. Tailoring: generate resume/cover-letter/application-question answers per
   role, drawing on `data/repository-resume.md` and
   `data/repository-application-answers.md`.
4. Messaging: the iMessage approval loop, including the still-deferred
   backlog/multi-submission-flagging mechanism named in the relevance
   scoring design.
5. Submission: browser automation, gated on your iMessage approval.
