# Accio

An agentic job-search system: sources open roles, scores/ranks them against
your criteria and history, tailors application materials, and (eventually)
submits applications after your approval over iMessage.

Originally prototyped under the name "Erised."

## Status

**Core Loop is built and merged** — config, job sourcing (Greenhouse, Lever,
and Ashby), dedup against your application history, and scoring/ranking,
ending at a CLI that prints today's top candidate roles. 154 tests passing
across the whole project (Core Loop, relevance scoring, and tailoring).
See `docs/superpowers/specs/2026-11-27-core-loop-design.md` for the full
design, `docs/superpowers/plans/2026-11-27-core-loop-foundation-sourcing-scoring.md`
for the original foundation plan, and
`docs/superpowers/plans/2026-11-28-ashby-sourcing.md` for the Ashby
sourcing addition.

It does **not** yet implement submission — see "What's next" below.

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

**Tailoring is built.** For the day's top-ranked posting, the pipeline
generates a tailored resume, a cover letter consistent with it, and drafted
answers to that posting's real essay-style application questions (fetched
live from Greenhouse, Lever, or Ashby — only free-text fields; structured
fields like selects and uploads are skipped). Everything is drawn only from
your archives, `data/repository-resume.md` and
`data/repository-application-answers.md`; any question the archives can't
honestly answer comes back with a `[GAP: ...]` marker instead of invented
content. Requires `ANTHROPIC_API_KEY`. If the posting's questions can't be
fetched, the answers section shows `[QUESTIONS UNAVAILABLE]`; if only the
answers step fails, the resume and cover letter are still printed with an
`[ANSWERS GENERATION FAILED]` marker. Any other failure (including a
missing archive file) is reported as `Tailoring failed: ...` after the
ranked list. See `docs/superpowers/specs/2026-11-28-tailoring-design.md`
and `docs/superpowers/plans/2026-11-28-tailoring.md`.

**Messaging is built.** `python -m accio.messaging send` runs the pipeline,
tailors the day's top pick, and sends you a short iMessage (role, company,
link, why it was picked, any `[GAP: ...]` markers that need your attention,
and how to reply) followed by two attachments named `resume.pdf` and
`cover_letter.pdf`. `python -m accio.messaging check-replies` reads your
reply from the Messages database and acts on it: approve (recorded, with
the paths of the exact PDFs you approved, for the future submission step),
reject (the next-best role is tailored and sent), an edit request (the
material is regenerated and both PDFs are resent), or hold (a same-day
extra pick goes into your backlog). Nothing is submitted. See
`docs/superpowers/specs/2026-11-28-messaging-design.md` and
`docs/superpowers/specs/2026-11-28-pdf-attachments-design.md`.

## Project layout

- `src/accio/` — the package: `config.py`, `models.py`,
  `sourcing/` (`greenhouse.py`, `lever.py`, `ashby.py`), `applications_log.py`,
  `dedup.py`, `scoring.py`, `relevance.py`, `applications.py` (fetches a
  posting's real application questions), `tailoring.py` (resume, cover
  letter, and essay-answer generation), `pipeline.py` (CLI entry point),
  `pdf_render.py` (resume and cover-letter PDFs), `messaging.py` and
  `messaging_state.py` (the iMessage approval loop and its saved state).
- `tests/` — one test file per module, TDD throughout.
- `data/` — **gitignored.** All real personal data lives here and is never
  committed: your actual `targets.yaml` (21 real target companies as of this
  writing), your application history CSV, your resume/application-answer
  archives (`repository-resume.md`, `repository-application-answers.md` —
  the source material tailoring draws on, synthesized from your full resume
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
replace the placeholders with your real profile; and copy
`data/.example/repository-resume.md` and
`data/.example/repository-application-answers.md` to `data/` and replace
their placeholders with your real resume material and past application
answers. A fresh clone has no real archive files, so until you provide
them, tailoring fails cleanly (reported as `Tailoring failed: ...`) while
the ranked list still prints.

## Usage

    export ANTHROPIC_API_KEY=...
    python -m accio.pipeline --targets data/targets.yaml --log data/applications_log.csv --profile data/relevance_profile.md

Prints today's ranked candidate roles with score rationale (including each
shortlisted role's `relevance (<tier>): <reason>` line). `--profile`
defaults to `data/relevance_profile.md`; relevance scoring needs
`ANTHROPIC_API_KEY` set and the `anthropic` package installed (a declared
dependency), and is skipped with a logged warning otherwise. Add `--top N`
to control how many ranked candidates are printed (default 5).

After the ranked list, the top pick's tailored resume, cover letter, and
application-question answers are printed. `--resume-archive` (default
`data/repository-resume.md`) and `--answers-archive` (default
`data/repository-application-answers.md`) point at the archives tailoring
draws on. This command messages and submits nothing.

### The iMessage approval loop

    python -m accio.messaging send
    python -m accio.messaging check-replies

Needs, in `.env`: `ANTHROPIC_API_KEY` and `ACCIO_RECIPIENT_HANDLE` (the
phone number in `+15551234567` form, or the email address, that your
iMessages come from). Messages.app must be signed in on this Mac, and the
terminal that runs `check-replies` needs Full Disk Access to read replies.

Outgoing PDFs are written to `~/Pictures/accio-outbox/`, one folder per
pick. They must live under `~/Pictures`: Messages silently drops scripted
attachments sent from folders it cannot read, such as this repo's `data/`.
`--outbox <folder>` overrides the location; a folder outside `~/Pictures`
logs a warning. `--state` (default `data/messaging_state.json`) is where
the pending decision, backlog and approvals are kept.

## What's next

In rough priority order, based on where the design work stands:

1. Submission: browser automation, gated on your iMessage approval.
