# Tailoring — Design

**Date:** 2026-11-28
**Status:** Pending approval

## Intent and why

Core Loop sources, dedupes, scores, and (as of today) relevance-ranks job postings, ending at a CLI that prints a ranked list. Nothing gets tailored yet. This is the next step named in the original Core Loop vision: for the single day's top-ranked pick, generate a tailored resume, cover letter, and draft answers to that posting's real custom application questions — drawing on the maximalist `data/repository-resume.md` and `data/repository-application-answers.md` archives already built for exactly this purpose.

Only the single top-ranked posting gets tailored, never the whole shortlist — consistent with the "one application a day" model the whole project is built around. Sourcing and scoring already recompute fresh every day; tailoring only ever runs on whichever posting comes out on top that day.

## Goals

- Generate three things for the day's top pick: a tailored resume, a tailored cover letter, and draft answers to that specific posting's real free-text/essay application questions (not the whole application form).
- Pull real custom application questions directly from each ATS — not just the job posting's description, which is all Accio has ever fetched before.
- Never fabricate. The source archives maintain strict SOURCED/SYNTHESIZED/GAP tagging discipline; tailoring must preserve it — no invented achievements, and no silently-answered-as-fact response where the archive is tagged GAP.
- Keep working within the existing failure-isolation and dependency-injection discipline already established (never crash the whole run; tests never make real network/API calls).

## Non-goals

- **Not auto-filling factual/compliance form fields** (visa sponsorship, work authorization, pronouns, current location, resume file upload, etc.). These aren't "answers" to draft — they're data lookups, and a wrong guess (e.g. visa status) is a real, consequential mistake, not a quality nitpick. Out of scope for this plan; a future "applicant profile" data source would fill these directly, not an LLM.
- **Not tailoring for the whole shortlist.** Only the single top-ranked posting, matching the one-application-a-day model.
- **Not producing a polished, uploadable document** (PDF/DOCX). Output is plain text/markdown, suitable for the not-yet-built iMessage approval step to show you for review. Turning approved text into an actual uploadable file is the submission step's problem, later.
- **Not persisting tailored materials to disk.** Printed via the CLI for now (same as scored postings are today) — real persistence is a concern for the messaging plan, which hasn't been designed yet and will have its own opinions about storage.
- **Not messaging or submission.** This plan ends at generating materials; sending them to you and acting on your reply is the next plan.

## Anti-goals

- Materials that read as generic or template-filled would defeat the purpose — the whole premise of this feature is that a genuinely tailored application converts better than a generic one.
- A truncated or silently-incomplete resume/cover letter reaching you for approval without any indication something went wrong.
- Any generated content presenting a GAP-tagged topic (no failure story, no self-assessed weakness, no US work-authorization basis) as settled fact.

## Constraints

- All three ATS platforms' real application-question data is reachable via a plain HTTP call — confirmed live during this design's research, no browser automation needed anywhere:
  - **Greenhouse**: the existing per-job endpoint, called with `?questions=true`, returns the complete real application form as structured JSON (confirmed live against a real Anthropic posting — 20 real fields, including free-text `textarea` fields like "Why Anthropic?").
  - **Ashby**: a documented GraphQL operation (`ApiJobPosting` against `https://jobs.ashbyhq.com/api/non-user-graphql`) returns the complete form schema, with explicit field types, given just the org's hosted-jobs-page slug and the job posting ID — both parseable from the posting's own URL.
  - **Lever**: no API, but the real form schema is embedded as a plain JSON blob directly in the server-rendered HTML of the `/apply` page (confirmed live against two real postings, including one — Palantir — with real essay questions: "What has been your favorite project or proudest accomplishment? Why?" and "Why do you want to work at Palantir?"). A plain HTTP GET plus a regex extraction + `html.unescape` + `json.loads` is sufficient — no JS execution, no browser.
  - All identifiers needed to make these calls (board token / org slug / job ID) are parseable directly from each posting's existing `JobPosting.url` — no need to cross-reference `TargetConfig` again.
    - *Correction (final review, live smoke check):* not true for Greenhouse boards on a custom career-page domain (e.g. `stripe.com/jobs/search?gh_jid=...`). The ids are now captured at sourcing time on `JobPosting.ats_board_token`/`ats_job_id` and preferred; URL parsing remains only as a logged fallback.
- Of the three platforms' form fields, only genuine free-text/essay fields (Greenhouse's `textarea` type; Lever's open-ended prompts with no bounded set of selectable values; Ashby's equivalent long-text field type) are in scope for drafted answers. Structured fields (checkboxes, selects, file uploads) are filtered out, per the Non-goals above.
- Source material: `data/repository-resume.md` and `data/repository-application-answers.md` (~16K words combined) — small enough to pass to a single Claude call in full, with caching, since both are static and reused across every tailoring run. No retrieval/chunking needed.
  - *Note:* prompt caching of the archives was considered and consciously deferred — not implemented in this version; it can be added later without changing the design.
- Tests must never make a real network/API call — same injectable-call discipline already used throughout (`fetch_json` for HTTP, `api_call` for the Anthropic API).
- No new heavy dependency. All three platforms' question-fetching uses the existing `requests` dependency; no `playwright`/browser-automation package added to the project.

## Approaches considered

**Sourcing (application questions):** Settled by research, not a real tradeoff — plain HTTP calls per platform (above) are strictly simpler, more reliable, and more consistent with the existing codebase's style than browser automation would have been, and were confirmed to work live. No alternative considered seriously once this was confirmed.

**Generation — how the LLM call(s) are split (real tradeoff, user-decided):**

- **A — One combined call, one structured response** containing the resume, cover letter, and all essay answers together. Cheapest (one API call) and keeps a consistent narrative thread by construction. Rejected: this session already hit a real truncation bug from cramming too much expected output into one relevance-scoring call (the `max_tokens`/adaptive-thinking issue, fixed earlier today) — a truncated resume or cover letter reaching the user is real damage, not a graceful fallback.
- **B — Three separate, sequenced calls (chosen):** resume first; then cover letter, shown the drafted resume as context; then essay answers, shown both. Each response is small and focused, which sharply reduces truncation risk, and a bad piece can be regenerated without redoing the others. Costs 2-3x the API calls and requires real sequencing (each step depends on the previous one's output, so these can't run in parallel) — accepted, given the user picked this explicitly after the truncation-risk tradeoff was raised.

## Decided design

**Flow:** `run_pipeline()` (existing, unchanged) → take `ranked[0]` (today's single top pick) → fetch that posting's real application questions via the matching platform's new fetcher function → filter to free-text/essay fields only → run the three sequenced generation calls (resume → cover letter → essay answers) → return a result containing all three, printed by the CLI.

**New sourcing functions** (one per existing sourcing module, same file each platform's description-fetching already lives in):
- `fetch_greenhouse_application_questions(board_token: str, job_id: str) -> list[ApplicationQuestion]`
- `fetch_lever_application_questions(url: str) -> list[ApplicationQuestion]`
- `fetch_ashby_application_questions(org_slug: str, job_posting_id: str) -> list[ApplicationQuestion]`

Each returns only free-text/essay fields (builder's call on the exact per-platform type check — `textarea` for Greenhouse, Lever's typed `textarea` field, Ashby's long-text field type), as a shared `ApplicationQuestion` (label + optional description) type.

**New generation module** (natural fit: `src/accio/tailoring.py`, same shape as `src/accio/relevance.py` — injectable `api_call`, same never-crash discipline where it makes sense, though note: unlike relevance scoring, a tailoring failure has nothing sensible to "fall back" to — there's no tailored-materials equivalent of "just use the keyword order." Failure handling here means surfacing the failure clearly, not silently returning something incomplete).

**Anti-fabrication instruction:** every generation call's prompt must explicitly instruct the model never to state a GAP-tagged topic as settled fact, and to flag (not silently answer past) any question that would require inventing something the archives don't support.

**Output shape:** a plain dataclass (e.g. `TailoredMaterials`) holding `resume_text: str`, `cover_letter_text: str`, `question_answers: list[tuple[str, str]]` (question label, drafted answer) — printed by the CLI, not persisted.

**Flagged-answer convention (builder's call, settled during review):** when the anti-fabrication instruction causes a question to go unanswerable as fact, the flag is carried as marker text inside the answer string itself, reusing the source archives' own existing `[GAP: ...]`-bracket convention — not a separate status field on the tuple. This keeps the output shape simple and gives the not-yet-designed messaging step one consistent text convention to recognize, rather than inventing a second one.

**Application-question fetch failure (user-decided during review):** a real HTTP/parse failure fetching the top pick's application questions (network error, or an ATS changed its response/HTML shape) is distinct from successfully fetching and finding zero free-text/essay fields (a genuinely common, benign outcome — e.g. the real Spotify Lever posting checked during this design's research had no essay questions at all). On fetch/parse failure: the tailoring run does NOT abort — resume and cover-letter generation don't depend on this data and shouldn't be sacrificed over one ATS's hiccup — but the failure must surface distinctly in the output (a clear marker, not an empty `question_answers` list indistinguishable from the benign "found zero questions" case), satisfying the no-silently-incomplete-materials anti-goal without losing the rest of the day's output.

## What's left to the builder

- Exact per-platform free-text-field type check (the precise JSON key/value that distinguishes an essay field from a structured one on each platform).
- Exact prompt wording for each of the three generation calls, and the exact structured-output schema for each (tool-use, following the `RELEVANCE_TOOL` pattern, or plain text response — builder's call per call, given resume/cover-letter text doesn't need the same tier-style structured output relevance judgments did).
- Exact `ApplicationQuestion` field set beyond label/description, if any.
- Exact module/function layout within `tailoring.py` and the three sourcing modules.
- Exact model ID, `max_tokens`, and effort level per call (informed by today's lesson: generous `max_tokens`, and checking `stop_reason` before trusting a response).
- Exact CLI wiring: how `main()` invokes tailoring after `run_pipeline()`, and what gets printed.
- Test strategy for the three new HTTP-based question-fetchers (same `fetch_json`-style injection already used elsewhere) and the three generation calls (same `api_call`-style injection already used in `relevance.py`).
