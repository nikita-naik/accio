# Description-Based Relevance Scoring — Design

**Date:** 2026-11-28
**Status:** Pending approval

## Intent and why

Core Loop's scoring engine ranks postings using only `title` and `department` text. A live run against real data surfaced two distinct problems:

1. **A fixable keyword bug:** the seniority ladder treats "director" as its highest rung, so any Director-titled posting at a target company (accounting, payroll, SOX compliance, editorial) scores a large seniority bonus regardless of function. Pure arithmetic, no description needed to see it's wrong. (Tracked as a follow-up fix, not part of this design — see "Non-goals.")
2. **An unfixable-by-keywords problem:** two real Anthropic postings, "Applied AI Engineer, Commercial" and "Staff+ Software Engineer, Deployment," both contain the same surface keywords ("deployment," "engineer," "AI") that the scorer treats as strong positive signal — yet reading their actual descriptions shows one is a customer-facing deployment/solutions role (an excellent match) and the other is internal infrastructure engineering (a bad match, confirmed by the user: *"I am technical consultant // gtm // customer success // solutions person. Not a software engineer"*). No amount of additional keyword tuning resolves this — the differentiating signal only exists in the description body, in the holistic sense of what the role actually does, not in any single word.

This design addresses problem 2: have an LLM read each shortlisted posting's actual description and judge fit, rather than continuing to infer fit from title keywords alone.

## Goals

- Correctly distinguish genuinely-matching customer-facing technical roles (Solutions Architect, Deployment Strategist, Applied AI Architect, Forward Deployed Engineer in its consulting sense) from superficially-similar internal engineering or functionally-irrelevant roles, using real description content.
- Keep cost and latency bounded — this must not call an LLM once per sourced posting (there can be 150+ postings across all target companies on a given day).
- Degrade gracefully: if the relevance pass fails for any reason (missing API key, network error, malformed response), the pipeline still produces a ranked result using the existing keyword-based order, rather than crashing the whole run.

## Non-goals

- **Not fixing the seniority-ladder "director" bug.** Real, already fully diagnosed (pure arithmetic — a Director-titled accounting role scores a false +4 seniority bonus), and fixable independently of this design. Tracked separately; should be fixed in its own small change before or alongside this one, but is not part of this design.
- **Not re-ranking every sourced posting.** Only the existing cheap scorer's top shortlist gets the expensive treatment.
- **Not replacing the keyword scorer.** It still does the real work of narrowing hundreds of postings down to a shortlist; the LLM pass only re-orders what's already been filtered down.
- **Not building compensation extraction**, even though Lever's `additionalPlain` field (captured as part of this change, see below) often contains plain-text compensation ranges. Capturing the field is in scope since it's free once we're already pulling description content from Lever; parsing it into `compensation_text` / feeding the dormant compensation scoring factor is explicitly out of scope — a future enhancement.
- **Not building the backlog, multi-submission flagging, or any cross-day persistence.** A known, already-identified gap: a posting that scores well but isn't picked one day isn't remembered — it's simply re-sourced and re-judged fresh the next day if still open, and its keyword freshness-score component decays with age in the meantime, so a good match can drift out of the shortlist over time purely from being older, never because its fit changed. The original Core Loop spec already named the intended fix (flag multiple eligible roles to the user via iMessage, let them choose to submit one or several, store others in a backlog immune to freshness decay) and deferred it to the messaging/submission plan. This design doesn't build that mechanism — it only produces the per-candidate tier output (above) that the future plan will need in order to know how many candidates were genuinely strong on a given day, rather than having to re-derive that from an opaque score later.

## Anti-goals

- A relevance pass that silently produces no result (or a crash) if `ANTHROPIC_API_KEY` isn't set would be worse than not having this feature — any failure path must fall back to the existing deterministic ranking, not abort the run.
- Must not make the shortlist's cost scale with the number of postings sourced that day (i.e. never one API call per posting) — cost must stay bounded regardless of how many companies/postings are in play.

## Constraints

- All three sourcing platforms already in use (Greenhouse, Lever, Ashby) return usable plain-text description content in the *same* list-fetch call already being made — confirmed live during this design's research. No additional per-posting network round-trip is needed to get description text:
  - **Greenhouse**: `?content=true` query param returns HTML in a `content` field (previously removed from the fetcher's URL since nothing consumed it — now something will; needs re-adding, plus HTML-to-plain-text stripping).
  - **Lever**: the existing list endpoint already returns `descriptionPlain` (plain text, no stripping needed) and `additionalPlain` (often contains compensation ranges in plain text, e.g. *"$87,069-$124,385 plus equity"* — captured as a bonus, not parsed, per Non-goals).
  - **Ashby**: the existing list endpoint already returns `descriptionPlain` (confirmed directly against Harvey's real board during the Ashby plan's design).
- This is the pipeline's first-ever live Anthropic API call. Must read the API key from the `ANTHROPIC_API_KEY` environment variable (the `anthropic` Python SDK's own default — no custom credentials file needed) and must never hardcode or log it.
- Tech stack: add the `anthropic` Python package as a dependency. Python 3.11+, same as the rest of the project.
- Tests must never make real API calls — the relevance-scoring function needs the same dependency-injection seam already used throughout sourcing (`fetch_json` pattern) so tests can inject a fake response.

## Approaches considered

**A — Extend keyword scoring to also scan description text.** Cheap, deterministic, consistent with the existing code's style. Rejected: doesn't actually solve the demonstrated failure. The differentiator between the two real Anthropic postings isn't a missing keyword ("Infrastructure organization, own pipelines, ship code" vs. "trusted technical advisor, partnering with customer engineering teams") — it's holistic meaning. This approach would be adding keywords to chase an effectively unbounded set of similar cases.

**B — An LLM reads each shortlisted posting's description and judges fit (chosen).** Correctly handles the demonstrated case, since it reads for meaning rather than matching tokens. Costs a real API call, so it's bounded to a shortlist (see below) rather than applied to every sourced posting.

User picked B, explicitly after seeing both the mechanism of the keyword failure and a worked example proving keyword tuning wouldn't close the gap.

## Decided design

**Flow:** `fetch_all_postings` → `filter_already_applied` → `rank_postings` (existing, unchanged, keyword-based) → take the **top 20** scored postings → **relevance pass** (new) → final ranked list, printed by the CLI same as today but using the relevance pass's order and reasons for the top 20, falling back to the keyword order unchanged if the relevance pass fails.

**Relevance pass mechanics** (all user-confirmed during brainstorming):
- **One batched API call, not one per candidate.** All ~20 shortlisted postings' title, company, department, location, and description are shown to the model together in a single prompt; the model returns a relevance judgment for each. Chosen over one-call-per-candidate for two reasons: consistent calibration (the model compares options side by side rather than scoring each in an isolated context with no reference point) and bounded cost (1 call/day regardless of shortlist composition, not N calls).
- **Shortlist size: top 20** from the existing keyword scorer. A tunable constant, not user-facing config for this first version.
- **Model: Claude Sonnet**, not Haiku. The demonstrated failure case requires real reading comprehension of nuanced language ("Infrastructure organization" vs. "trusted technical advisor") — exactly the kind of judgment a cheaper/smaller model is more likely to get wrong, which would defeat the purpose of this change.
- **The profile fed to the model** is a condensed, purpose-built summary (`data/relevance_profile.md`, already drafted as part of this design — gitignored, real personal content, not the 60K+/28K+ character resume/answers archives). Covers: who this is, what makes a role a good vs. bad fit with concrete signal language, and the historical evidence (only deployment/solutions-shaped roles have ever reached interview stage across 37 real applications).
- **Output per candidate:** a relevance **tier** — `strong fit` / `worth considering` / `not a fit` — plus a short reason, rather than a bare numeric score. (Added after the initial design: the user pointed out that knowing *how many* candidates are genuinely strong on a given day is itself useful information, for a future decision about whether to flag multiple applications for submission in one day rather than always exactly one. A tier answers that directly; an opaque continuous score would force a future consumer to invent and justify its own threshold. This plan does not act on the tier beyond using it to order the shortlist — see "Non-goals" — but it's the natural, reusable unit of output for whatever later plan does.) The tier (with ties broken by a secondary numeric score within the same tier) becomes the new order *within* the top 20 (override, not gate) — a posting judged `not a fit` can drop to the bottom of that block of 20, but does not cross below rank 21+.
- **Merge rule (user-decided, corrects an earlier draft of this doc that overstated the behavior without confirming it):** the final list is the LLM-reordered top 20, followed by the untouched keyword-ranked tail (rank 21+), concatenated. No cross-scale score unification between the keyword score (additive, unbounded-ish float) and the LLM relevance score (e.g. 0–10) is needed or attempted — the two scoring systems never need to be compared against each other, only each used to order within its own segment. This is sufficient because only the single top-ranked posting is ever actually used (the day's pick, or the next-best candidate on reject); ordering below the top 20 was never load-bearing.
- **Description truncation:** descriptions vary in length (seen up to several thousand characters in real postings); truncate each to a bounded length (builder's call, e.g. ~2000 characters) before inclusion in the prompt, to keep the single batched call's token cost predictable regardless of how verbose a given company's postings are.
- **HTML-to-plain-text stripping (builder's call, settled during review):** stdlib-only, no new parsing dependency beyond `anthropic`. A simple regex-based tag strip (consistent with this project's zero-unnecessary-dependency style so far — no HTML parsing library has been needed anywhere else in the codebase) is sufficient for Greenhouse's `content` field.
- **Same-day re-runs / caching (builder's call, settled during review):** out of scope. No caching layer. This is intended to run once daily via `launchd`; a fresh Sonnet call on a manual re-run during testing/iteration is cheap (one batched call) and an acceptable cost, not a problem worth solving with a cache.

**Failure handling:** if `ANTHROPIC_API_KEY` is missing, the API call errors, or the response doesn't parse as expected, log a warning and return the shortlist in its original keyword-ranked order, unchanged — consistent with the per-source failure-isolation pattern already used in `fetch_all_postings`. The pipeline must never crash because the relevance pass failed.

## What's left to the builder

- Exact prompt wording and exact structured-output schema (e.g. tool-use / JSON schema for the per-candidate relevance score + reason) — the plan should specify this concretely, not leave it vague, but the user has not dictated exact wording.
- Exact description-truncation length (e.g. ~2000 characters — exact number is the builder's call).
- Exact module/function names and file layout (natural fit: a new `src/accio/relevance.py`, consumed by `pipeline.py` after `rank_postings`).
- Whether the relevance call uses the raw `anthropic` SDK directly or a thin wrapper — raw SDK is simplest and most consistent with this project's "no unnecessary abstraction" style.
- Exact test strategy for the relevance module (inject a fake API-call function the same way `fetch_json` is injected elsewhere, so no test ever makes a real network call).
- Exact Sonnet model id string, retry behavior on transient errors, whether to fail-fast on a missing API key vs. catch generically — all reasonable to decide at implementation time within the failure-handling principle already stated (never crash the run).
