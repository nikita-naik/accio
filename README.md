# Accio

An agentic job-search system: sources open roles, scores/ranks them against
your criteria and history, tailors application materials, and (eventually)
submits applications after your approval over iMessage.

Originally prototyped under the name "Erised."

## Status

**Core Loop is built and merged** — config, job sourcing (Greenhouse, Lever,
and Ashby), dedup against your application history, and scoring/ranking,
ending at a CLI that prints today's top candidate roles. Run
`python -m pytest` for the current test count.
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
the top 80 shortlisted roles' actual descriptions against your
relevance profile, in four calls of 20, tiers each one **strong fit / worth
considering / not a fit** with a one-line reason, and reorders the
shortlist by tier across all calls (ties broken by keyword score; roles
left unjudged come last). Requires the `ANTHROPIC_API_KEY` environment
variable; if it's missing, the profile file is missing, or an API call
fails, the pipeline logs a warning and that batch falls back to the
keyword-ranked order while the other batches keep their judgments. See
`docs/superpowers/specs/2026-11-28-description-relevance-scoring-design.md`
and `docs/superpowers/plans/2026-11-28-description-relevance-scoring.md`.

**Location priority and the shortlist.** An optional `location_rules`
section in `targets.yaml` sets where you want to work: postings in a
`preferred` place get a bonus (`preferred_bonus`, default +5), postings in a
`low_priority` place a penalty (`low_priority_penalty`, default 5,
subtracted), and postings elsewhere in the `exclude_country` (only
`United States` is supported) are dropped. Everything else is unchanged.
A multi-location posting counts as preferred if any of its places is;
otherwise as low priority if it names a low-priority place (a
"Remote - New York" role is not a place in New York); otherwise it is
excluded only if every place it lists is in the excluded country (vague
entries like "Remote" don't save it). How to recognise a US location
(states, abbreviations, common cities, "Remote - <state>") is built into
`locations.py`; your terms live in the targets file. The bonus and penalty
are sized to matter, since keyword scores near the cut sit within a point
or two of each other. Without `location_rules`, location scoring is as
before (only the flat +1 for a `locations` match).

Before relevance scoring, the same role posted in several cities (same
company and title, ignoring case and extra spaces) is merged into one: the
best-placed posting is kept and the others' locations are recorded in its
`other_locations`. The 80 roles that get read include at most 10 from any
one company.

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

**One-page resume and cover letter.** The resume is not written from
scratch: tailoring starts from your own current resume, kept as structured
data in `data/baseline-resume.json`, and edits it for the role (rewording,
reordering, dropping bullets, and picking a job title from the variants you
list). It is laid out in a fixed format on exactly one A4 page: centred
name and contact line, a TL;DR, Key Skills, Work Experience with dates on
the right, Education. After laying it out, the code reports any bullet whose
last line is mostly empty, or any overflow past one page, and sends those
back to the model to fix, up to three rounds; text never goes below 10pt.
The cover letter is one page in the same font, written in your voice using
whatever samples of your own writing you put in `data/voice-samples/`.
Gaps appear in red in both PDFs. The font is Manrope (SIL Open Font
License, bundled in `src/accio/fonts/` with its licence; the slanted
variant used for dates is generated by `scripts/build_fonts.py`). See
`docs/superpowers/specs/2026-11-28-one-page-resume-and-letter-design.md`.

**Messaging is built.** `python -m accio.messaging send` runs the pipeline,
tailors the day's top pick (the highest-ranked role judged "strong fit" or
"worth considering"; if there is none, it sends one short text saying
nothing cleared the bar, or that the relevance step did not run, and
tailors nothing), and sends you a short iMessage (role, company, link,
other cities a merged role is also posted in, why it was picked, a one- or two-sentence summary of the gaps that
need your attention, any job titles that differ from your own resume, and
how to reply) followed by two attachments named `resume.pdf` and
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
  `dedup.py`, `locations.py` (location priority rules), `scoring.py`,
  `shortlist.py` (merging same-role postings, the per-company cap),
  `relevance.py`, `applications.py` (fetches a
  posting's real application questions), `tailoring.py` (resume, cover
  letter, and essay-answer generation), `pipeline.py` (CLI entry point),
  `resume_model.py` (the structured resume), `pdf_render.py` (the page
  layout for both PDFs), `messaging.py` and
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
answers; copy `data/.example/baseline-resume.json` to
`data/baseline-resume.json` and replace it with your current resume
(including, per role, the job titles you are happy to use); and put one or
more samples of your own writing in `data/voice-samples/`. A fresh clone has no real archive files, so until you provide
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
`--baseline` and `--voice-samples` point at the two files above.
`--outbox <folder>` overrides the PDF location; a folder outside `~/Pictures`
logs a warning. `--state` (default `data/messaging_state.json`) is where
the pending decision, backlog and approvals are kept.

## What's next

In rough priority order, based on where the design work stands:

1. Submission: browser automation, gated on your iMessage approval.
