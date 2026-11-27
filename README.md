# Accio

An agentic job-search system: sources open roles, scores/ranks them against
your criteria and history, tailors application materials, and (eventually)
submits applications after your approval over iMessage.

Originally prototyped under the name "Erised."

## Status

This repo currently implements **Core Loop, Plan 1 of N** — see
`docs/superpowers/specs/2026-11-27-core-loop-design.md` for the full design
and `docs/superpowers/plans/2026-11-27-core-loop-foundation-sourcing-scoring.md`
for what this plan builds specifically.

Plan 1 covers: config, job sourcing (Greenhouse/Lever), dedup against your
application history, and scoring/ranking — ending at a CLI that prints
today's top candidate roles. It does **not** yet implement tailoring,
iMessage, or submission; those are later plans.

## Project layout

- `src/accio/` — the package: `config.py`, `models.py`, `sourcing/`,
  `applications_log.py`, `dedup.py`, `scoring.py`, `pipeline.py` (CLI entry
  point).
- `tests/` — one test file per module, TDD throughout.
- `data/` — **gitignored.** All real personal data (your actual
  `targets.yaml`, your application history CSV, any credentials) lives here
  and is never committed. Only `data/.example/` ships in git, with
  placeholder content, so the repo is runnable by anyone without exposing
  real information.
- `docs/superpowers/specs/` — design specs.
- `docs/superpowers/plans/` — implementation plans.

## Setup

    pip install -e ".[dev]"
    python -m pytest

(`pytest` alone may not be on `PATH` in every environment — `python -m
pytest` always works.)

To run against real data: copy `data/.example/targets.yaml` to
`data/targets.yaml` and fill in real companies (with their Greenhouse board
token or Lever slug) and preferences; export your tracking spreadsheet to
`data/applications_log.csv`.

## Usage

    python -m accio.pipeline --targets data/targets.yaml --log data/applications_log.csv

Prints today's ranked candidate roles with score rationale. Add `--top N`
to control how many ranked candidates are printed (default 5). Nothing is
tailored, messaged, or submitted yet — that's upcoming work.
