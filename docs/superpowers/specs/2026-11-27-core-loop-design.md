# Accio — Core Loop Design

**Date:** 2026-11-27
**Status:** Approved for planning

## Background

Accio is an agentic system to help the user land a role at a better company than
their current one. The full vision is a
"job-search operating system" with four sub-projects, built in order:

1. **Core Loop (this spec)** — source & score roles, tailor materials, get
   approval via iMessage, submit.
2. **Tracking** — richer application status tracking beyond append-only logging.
3. **Learning loop** — use tracked outcomes to improve scoring/tailoring over time.
4. **Candidate research** — study people who've successfully landed similar
   roles, to inform scoring and tailoring.

This spec covers **Core Loop only**. Phases 2-4 are explicitly out of scope here.

### Inputs already available

- **Professional timeline** (Google Sheet) — the user's full career history,
  used as source material for tailoring.
- **Application history** (Google Sheet) — past applications with
  title/company/status/comp/location/department. Only a small number of
  applications ever reached interview stage, and those were consistently
  deployment/solutions-shaped AI-infra roles. Used as one-time bootstrap
  signal for scoring (not an ongoing learning mechanism — that's phase 3).
- **Resume corpus** (a local directory outside this repo) — a master resume,
  ~30 role-tailored past resumes, one cover letter example, and a
  founder-thesis document. Used as tailoring source material and style
  exemplars.

## Scope decisions made during design

- **Target lists** (companies/locations/titles-departments) are a **weighted
  signal**, not a strict allow-list — a strong match elsewhere can still
  surface.
- **Discovery beyond the lists** happens via **similarity expansion** (companies
  like those on the list) and **market scan** (broad keyword search by
  title/department). Candidate-research-driven discovery is deferred to phase 4.
- **List maintenance** is both: a directly-editable config file, and
  agent-suggested additions/removals routed through the same iMessage approval
  pattern used for applications.
- **Ranking factors** beyond list match: comp, title/seniority step-up, posting
  freshness, a domain-preference bias (AI-deployment/solutions over
  ads/generalist), and the historical bootstrap weight described above.
  Company stability/caliber was explicitly **not** selected as a ranking factor.
- **No-match handling**: the quality bar lowers rather than skipping a day —
  at least one application goes out daily.
- **Multiple eligible roles on one day**: scoring still ranks the full
  day's eligible pool, but only the top pick is tailored and submitted — one
  application a day is a ceiling, not just a floor. Sourcing/scoring always
  recomputes fresh each day (no stale cached scores carried forward). If more
  than one role clears the quality bar meaningfully (not just the single top
  pick), Accio flags this to the user via iMessage and asks them to choose,
  per surfaced role: submit it today, or store it in a backlog. Backlogged
  roles persist across days independently of the daily freshness-decay
  scoring, so a strong match doesn't silently fall through the cracks just
  for not being picked the day it was found. This is implemented in the
  messaging/submission plan (not Core Loop's foundation plan, which ends at
  printing a ranked list — no iMessage interaction yet).
- **Job sources**: ATS job boards (Greenhouse/Lever/Ashby public job data) and
  target companies' own career pages. LinkedIn Jobs and third-party aggregator
  APIs were explicitly excluded (LinkedIn scraping carries high ToS/account-risk;
  aggregator APIs were deprioritized in favor of these two).
- **Submission method**: browser automation that fills and submits the form
  itself, but only ever after per-application iMessage approval — never
  unattended. Chosen over "agent fills, you click" and email-only approaches.
- **Tracking storage**: the existing Google Sheet application-history log, not
  a new local store. Accio appends new rows; it never edits or deletes
  existing ones.
- **Repo/data separation**: the user intends to eventually open-source the
  Accio codebase on GitHub and reference it in job applications. To keep
  personal data out of git history from the start (rather than scrubbing it
  later), the project splits into a tracked **code** tree (sourcing/scoring/
  tailoring logic, config schema, docs) and a gitignored **`data/`** directory
  holding anything personal: the actual `targets.yaml` contents, local copies
  of the resume corpus, cached sourcing results, and any credentials (Google
  Sheets API, ATS logins). `data/` is never committed; a `data/.example/`
  subtree with placeholder/dummy content ships in git instead, so the public
  repo is runnable by anyone without exposing the user's real information.
  Separately, how the project is *framed* in applications (e.g. emphasizing
  the agentic architecture and human-approval gate, rather than "bypasses
  application screening") is a positioning decision for the user to make
  later — not a technical requirement of this spec.
- **Accio has its own iMessage persona**: a second, dedicated Apple ID (email
  only, no phone number needed) configured as an alternate "send from" address
  in Messages.app on this Mac, saved as a contact named "Accio" (with a photo)
  on the user's phone. Messages arrive as their own contact/thread, not a
  self-text.

## Architecture & Daily Flow

Accio runs **locally on this Mac**, not in the cloud — both the iMessage step
and browser-based submission require a machine the user is logged into. A
`launchd` job (macOS's native scheduler) triggers one run per day. Each run:

1. **Source** — pull open roles from ATS boards (Greenhouse/Lever/Ashby) and
   target companies' career pages, across three pools: the explicit target
   list, similarity-expanded companies, and a broad market scan by
   title/department keyword. Also scrape each candidate role's **application
   form** itself to capture any custom screening questions it requires (e.g.
   "why this company," expected salary, work authorization, short-answer
   prompts) — not just the job posting.
2. **Dedup** — filter out roles already applied to or rejected from, by
   cross-referencing company+title against the Google Sheet tracking log.
3. **Score & rank** — combine target-list match (weighted), comp,
   title/seniority step-up, posting freshness, domain-preference bias, and the
   historical bootstrap weight into a single rank. If nothing clears a quality
   bar, the bar lowers — the daily application still goes out.
4. **Tailor** — generate a resume, cover letter, and draft answers to any
   custom application questions for the day's pick, using the master resume,
   timeline sheet, founder thesis doc, and the most-similar past tailored
   resume as a style exemplar.
5. **Package & send** — company, title, posting link, why it was picked, and
   all generated materials (resume, cover letter, question answers), sent via
   iMessage from the dedicated Accio identity.
6. **Wait for reply** — approve, reject, or request changes. On reject,
   Accio re-tailors and re-packages the next-best scored candidate from that
   day's pool and sends it for approval; this repeats until something is
   approved or the day's pool is exhausted, at which point Accio notifies the
   user that nothing went out that day. Ambiguous replies get a clarifying
   follow-up rather than a guess.
7. **Submit on approval** — browser automation (Playwright) fills the form
   (including custom question answers), attaches resume/cover letter, and
   submits.
8. **Log** — append one row to the Google Sheet tracking log
   ("Application submitted" status, with date/title/company/comp/location/
   department populated).

## Components

- **`config/targets.yaml`** — companies/locations/titles-departments list.
  Directly editable; agent-suggested changes go through iMessage approval
  before the file is modified.
- **`sourcing/`** — fetchers for ATS boards (Greenhouse/Lever/Ashby expose
  public per-company job JSON) and career-page scrapers for target companies;
  similarity-expansion logic; market-scan keyword search; application-form
  scraper for custom questions.
- **`dedup/`** — filters sourced roles against the Google Sheet tracking log.
- **`scoring/`** — combines all ranking factors (see above) into a single
  score per role, including the one-time historical bootstrap weighting.
- **`tailoring/`** — generates resume, cover letter, and custom-question
  answers from the resume corpus, timeline sheet, and founder thesis doc.
- **`messaging/`** — AppleScript-driven Messages.app integration: sends from
  the dedicated Accio Apple ID, parses approve/reject/edit replies.
- **`submission/`** — Playwright-based browser automation per ATS type: fills
  all form fields (including custom questions), attaches materials, submits
  after approval.
- **`scheduler`** — a `launchd` job running the full pipeline once daily.
- **`sheet-sync/`** — append-only writer to the existing Google Sheet tracking
  log.

## Error Handling

- **Sourcing failures** (site structure changes, rate limiting) — skip that
  source for the run, log it, continue the rest of the pipeline.
- **Browser automation failure mid-submission** (form changed, CAPTCHA, login
  wall) — abort immediately; never guess-submit or blindly retry (duplicate
  submission risk). Notify via iMessage with what happened and a link to
  finish manually if desired.
- **Ambiguous iMessage reply** — send a clarifying follow-up rather than
  guessing approve/reject.
- **Duplicate prevention** — company+title cross-checked against the full
  Google Sheet log (historical + new rows) before a candidate is ever
  presented.
- **Sheet write safety** — append-only; existing rows are never edited or
  deleted by Accio.

## Testing

- **Dry-run mode** — the full pipeline runs end-to-end except the final submit
  click; the user sees exactly what would have been sent via iMessage and can
  inspect the filled-out form without anything actually being submitted.
- Several dry-run days should be run manually before enabling the daily
  `launchd` schedule, to validate sourcing/scoring/tailoring quality against
  real postings first.
- Sheet-write logic is tested against a duplicated scratch sheet before ever
  pointing at the real tracking sheet.

## Explicitly out of scope (future phases)

- Automated status tracking beyond append-only logging of submissions (phase 2).
- Any ongoing learning mechanism that updates scoring/tailoring from new
  outcomes as they come in (phase 3).
- Candidate-research-driven discovery or tailoring input (phase 4).
