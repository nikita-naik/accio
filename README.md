# Accio

An agentic job-search system: sources open roles, scores/ranks them against
your criteria and history, tailors application materials, and (eventually)
submits applications after your approval over iMessage.

Originally prototyped under the name "Erised."

## Status

**Core Loop is built and merged** — config, job sourcing (Greenhouse, Lever,
and Ashby), dedup against your application history, and scoring/ranking,
ending at a CLI that prints today's top candidate roles. 83 tests passing.
See `docs/superpowers/specs/2026-11-27-core-loop-design.md` for the full
design, `docs/superpowers/plans/2026-11-27-core-loop-foundation-sourcing-scoring.md`
for the original foundation plan, and
`docs/superpowers/plans/2026-11-28-ashby-sourcing.md` for the Ashby
sourcing addition.

It does **not** yet implement tailoring, iMessage, or submission — see
"What's next" below.

**Description-based relevance scoring is built.** Title-only keyword
matching can't tell a genuinely matching customer-facing role (e.g.
"Applied AI Engineer, Commercial") from a superficially similar but
irrelevant one (e.g. "Staff+ Software Engineer, Deployment"), so after
keyword ranking, an LLM (Claude, via the `anthropic` package) reads each of
the top 20 shortlisted postings' actual descriptions against your
relevance profile, tiers each one **strong fit / worth considering / not a
fit** with a one-line reason, and reorders the shortlist by tier (ties
broken by keyword score). Requires the `ANTHROPIC_API_KEY` environment
variable; if it's missing, the profile file is missing, or the API call
fails, the pipeline logs a warning and falls back to the keyword-ranked
order. See
`docs/superpowers/specs/2026-11-28-description-relevance-scoring-design.md`
and `docs/superpowers/plans/2026-11-28-description-relevance-scoring.md`.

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
spreadsheet to `data/applications_log.csv`; copy
`data/.example/relevance_profile.md` to `data/relevance_profile.md` and
replace the placeholders with your real profile.

## Usage

    export ANTHROPIC_API_KEY=...
    python -m accio.pipeline --targets data/targets.yaml --log data/applications_log.csv --profile data/relevance_profile.md

Prints today's ranked candidate roles with score rationale (including each
shortlisted role's `relevance (<tier>): <reason>` line). `--profile`
defaults to `data/relevance_profile.md`; relevance scoring needs
`ANTHROPIC_API_KEY` set and the `anthropic` package installed (a declared
dependency), and is skipped with a logged warning otherwise. Add `--top N`
to control how many ranked candidates are printed (default 5). Nothing is
tailored, messaged, or submitted yet.

## What's next

In rough priority order, based on where the design work stands:

1. Tailoring: generate resume/cover-letter/application-question answers per
   role, drawing on `data/repository-resume.md` and
   `data/repository-application-answers.md`.
2. Messaging: the iMessage approval loop, including the still-deferred
   backlog/multi-submission-flagging mechanism named in the relevance
   scoring design.
3. Submission: browser automation, gated on your iMessage approval.
