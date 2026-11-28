# Messaging — Design

**Date:** 2026-11-28
**Status:** Pending approval

## Intent and why

Tailoring produces a resume, cover letter, and essay-question answers for each day's top-ranked posting, but nothing shows them to the user or gets a decision on them. This is the step the whole project's safety model depends on: submission (browser automation filling in a real application form) is explicitly a *later* plan, and it's only safe to build because this one exists first — a human-in-the-loop approval gate was always the mitigation for the ToS/anti-bot risk of automated submission, named as far back as the original Core Loop brainstorming. Approving against a submission pipeline that doesn't exist yet wouldn't actually gate anything, so this plan has to land, and be proven correct, before submission is built.

This plan also finally implements the backlog/multi-submission mechanism named (but explicitly deferred) in both the Core Loop and relevance-scoring designs: when more than one role clears the bar on a given day, the user gets a real choice instead of only ever seeing the single top pick.

## Goals

- Package the day's top-ranked posting plus its tailored materials and send them via iMessage, from the dedicated Accio Apple ID, as a **separate step from reading replies** — a daily "send" run and a frequently-polled "check replies" run, not one long-blocking process.
- Classify a reply as approve / reject / edit / backlog-reference / ambiguous, and act accordingly:
  - **Approve:** record the decision (posting + exact materials marked approved-and-ready) for a future submission plan to consume. Nothing is submitted by this plan.
  - **Reject:** re-tailor and send the next-best candidate from that day's scored pool, repeating until something's approved or the pool is exhausted (then send a final "nothing cleared today" message).
  - **Edit:** regenerate the specific material the feedback is about, incorporating that feedback, and resend for another round — repeatable as many times as the user keeps editing.
  - **Backlog-reference:** a reply naming something sitting in the backlog, not the posting currently pending. If it arrives while another decision is already pending, it is genuinely queued — recognized, acknowledged, and remembered — and automatically becomes the next pending decision once the current one clears, with no need for the user to repeat themselves. If nothing is currently pending, it's actioned immediately instead of being queued for no reason.
  - **Ambiguous:** send a clarifying follow-up rather than guessing.
- Implement the backlog: when more than one role clears the quality bar the same day, offer the others (not just silently drop them to freshness decay) and let the user choose per-role whether to decide on it today or hold it. A held role sits in the backlog, immune to freshness decay, and gets a lightweight footer mention ("Still in your backlog: ...") appended to future outgoing messages until decided — not a separate, demanding message of its own.
- Preserve tailoring's anti-fabrication discipline through the edit loop: a regenerated piece of material is held to the same "never state a GAP-tagged topic as fact" standard as the original.

## Non-goals

- **Not submission.** Approving records a decision; it does not fill in or submit any real application form. That's deliberately a separate, later plan.
- **Not a web UI or any channel besides iMessage.** The dedicated Accio Apple ID in a single 1:1 conversation with the user is the only interface.
- **Not handling more than one active "pending decision" at a time.** The reject-cascade and edit loop both operate on a single posting under review; the backlog is a separate, non-blocking, footer-only channel that never competes with the active pending decision for attention.
- **Not re-validating that a backlogged posting is still open before re-offering it.** Out of scope for this version — a real gap (a backlogged role could have closed), accepted deliberately to keep the mechanism simple; worth revisiting later if it causes real friction.
- **Not an expiry/cleanup mechanism for a backlog that grows unboundedly.** Same reasoning — solving a problem that doesn't exist yet adds complexity for nothing.
- **Not group messaging or multiple recipients.**

## Anti-goals

- A reply silently misclassified as "approve" when the user meant something else would be a serious failure, given it's the input to a future submission step — the classifier must fail toward "ambiguous, ask for clarification" rather than guess on low confidence, consistent with the original design's own instinct.
- Losing track of which candidate a reply is actually about (e.g. acting on a reject when the user was replying to something else entirely) would misdirect the whole loop.
- An edit-loop regeneration that fabricates something the archives don't support would undermine the exact discipline tailoring was built to enforce — edit-triggered regeneration must reuse the same anti-fabrication instruction as the original generation.
- Silent notification fatigue: re-offering the backlog as a full, repeated, decision-demanding message every day would risk training the user to ignore Accio's messages entirely, defeating the whole approval-gate premise.

## Resolved during builder check

- **What "clears the quality bar" means (previously undefined anywhere in the code):** the relevance-scoring design already added a strong-fit/worth-considering/not-a-fit tier specifically for this future decision, but today it's only ever embedded as free text inside a `reasons` string, never a structured field. This plan adds a small, well-motivated extension to `accio.relevance`/`accio.scoring`: `ScoredPosting` (or its relevance-pass equivalent) carries the tier as a real structured field, and "clears the bar" (triggers a backlog offer) means tier == **strong fit** specifically — the strictest option, so the backlog only ever holds genuinely excellent matches, not a flood of borderline ones.
- **There is only ever one active pending decision, period.** A reply naming something in the backlog footer while a different posting is the active pending decision is not treated as generic ambiguity and does not get acted on immediately — it is recognized by the classifier as its own distinct case (**backlog-reference**, not approve/reject/edit/ambiguous), acknowledged back to the user ("got it, I'll come back to that once we've sorted X"), and genuinely stored. Once the current pending decision clears, the stored request is popped and becomes the next pending decision automatically, before anything else — the user never has to say it twice. The same-day multi-submission triage ask (offering an extra strong-fit role once the current pending decision clears) uses this exact same queued-request mechanism, not a separate one: it's simply the *next* pending decision in line, asked sequentially, never bundled into the same message as anything else. There is never a second concurrent decision track — exactly one of "the active pending decision" or "a queue of not-yet-actioned requests waiting for their turn" is ever being acted on at once — and the reply classifier never needs to parse more than one topic out of a single reply.

## Constraints

- **Sending:** AppleScript (`osascript`) driving Messages.app, from the dedicated Accio Apple ID already set up for this project (confirmed reachable from this machine during this design's research — Messages.app responds to AppleScript automation).
- **Reading replies:** polling `~/Library/Messages/chat.db` directly (read-only SQLite), not AppleScript — confirmed as the more reliable option; Messages' AppleScript support for reading existing conversation history is weak in recent macOS versions, while direct database polling is how most mature "watch for iMessage replies" tooling actually works. This needs Full Disk Access granted to whatever process runs the reply-checker, and the plain-text `text` column covers ordinary replies; richly-formatted messages store the body in an `attributedBody` binary blob requiring separate decoding — expected to be rare for this use case (short plain-text replies), but the exact fallback-parsing approach is left to the builder.
- **Reply classification (approve/reject/edit/ambiguous) and edit-feedback extraction:** an LLM call, following the same injectable-`api_call`/never-call-the-real-API-in-tests discipline already established in `relevance.py` and `tailoring.py`. No real alternative considered — free-form natural-language replies ("looks good", "no, too senior", "shorten the cover letter", a thumbs-up emoji) aren't reliably handled by keyword matching.
- **Edit-triggered regeneration** reuses `tailoring.py`'s existing generation functions (or close variants of them), with the user's feedback text and the previous draft added to the prompt, and the same `ANTI_FABRICATION_INSTRUCTION` carried through.
- **State that must persist between the "send" step and the "check replies" step** (they are separate process invocations, possibly far apart in time): the currently-pending posting and its sent materials, the rest of that day's scored pool (for the reject cascade), and the backlog (postings held across days). A new small, gitignored state file — exact schema left to the builder, same `data/`-gitignored discipline as every other real-data file in this project.
- **Scheduling:** two separate `launchd` jobs — the existing/future daily "send" job, and a new, much more frequent "check replies" job (exact interval left to the builder; something on the order of every few minutes is the obvious default).
- Tests must never make a real network/API call or a real `osascript`/Messages.app call — same injectable-call discipline as everywhere else in this codebase.

## Approaches considered

**Reading replies — the one real technical fork in this design:**

- **A — Poll `~/Library/Messages/chat.db` directly (chosen).** Reliable "what's new since last check" semantics, full message history and metadata, the pattern most mature tools actually use. Costs: undocumented/version-fragile schema, requires Full Disk Access permission, and modern macOS sometimes stores message text as a binary blob needing extra decoding.
- **B — Read via AppleScript**, the same mechanism as sending. Rejected: Messages' AppleScript support for reading *existing* conversation history is unreliable on recent macOS versions — it's built for sending, not querying — which would undermine the whole reply loop's reliability.

User picked A, explicitly, after both trade-offs were laid out.

**Everything else in this design was one sensible way, not a real choice between alternatives:** LLM-based reply classification (no credible keyword-based alternative given free-form replies), reusing `tailoring.py`'s generation pattern for edits (consistent with everything else in the codebase), and a lightweight footer-only backlog re-offer (the alternative — a full repeated message — was explicitly rejected during this design's own conversation for risking notification fatigue).

## Decided design

**Two separate operations, not one long-running process:**

1. **Send step** (daily, existing `run_pipeline` → `tailor_top_pick` flow, extended): after tailoring the day's top pick, package it (company, title, posting link, why it was picked, resume, cover letter, question answers) and send via `osascript`/Messages.app from the Accio identity. Persist the pending-decision state (this posting + materials + the rest of today's scored pool) and append any backlog footer if the backlog is non-empty. Exit.
2. **Check-replies step** (frequent, new `launchd` job): read any new incoming message since the last check (the most recent incoming message after the most recent outgoing Accio message is assumed to be the reply to the current pending decision — there is only ever one pending decision at a time, so no message-level threading is needed). Classify it:
   - **Approve** → record the decision, clear the pending state, confirm back to the user. Then check the queued-requests list (see Backlog below); if non-empty, pop the oldest and make it the next pending decision.
   - **Reject** → pull the next-best candidate from the persisted pool, re-tailor it, send it, update the pending state to this new candidate. If the pool is exhausted, send a final "nothing cleared today" message, clear the pending state, then check the queued-requests list the same way.
   - **Edit** → identify which material the feedback is about, regenerate just that piece (same anti-fabrication discipline), resend the full updated package, keep the same posting as pending.
   - **Backlog-reference** → if a decision is currently pending, store the request in the queued-requests list and send an acknowledgment (not a question) naming what will happen and when; the current pending decision is untouched. If nothing is currently pending, act on it immediately instead (it becomes the pending decision right away, following the same re-tailor-and-send treatment as any other pending decision) — there is nothing to queue around.
   - **Ambiguous** → send a clarifying follow-up; pending state unchanged.
   - Once the pending slot clears for any reason (approved, final reject, or exhausted) and another strong-fit role from that day hasn't been offered yet, that offer (submit now, or hold in backlog) is itself pushed through the same queued-requests mechanism as any other deferred request — asked sequentially, never bundled into the same message as anything else, and never while another decision is still pending.
3. **Backlog:** a persisted list of held postings (with their already-tailored materials) that survives across days. Every outgoing message (steps 1 and 2) appends a one-line footer naming any non-empty backlog, without demanding a decision. A reply naming a backlog item is recognized by the classifier as its own case even while something else is pending — it is never silently folded into "ambiguous." While something is pending, the request is queued (stored, acknowledged, and automatically popped as the next pending decision once the current one clears); with nothing pending, it's actioned immediately.

## What's left to the builder

- Exact state-file schema for the pending decision and the backlog.
- Exact `chat.db` query/polling mechanism, the `attributedBody` fallback-decoding approach for non-plain-text messages, and how "last checked" is tracked across runs.
- Exact LLM prompt/schema for reply classification (approve/reject/edit/ambiguous) and, for edit replies, which material the feedback targets and what the extracted feedback text is.
- Exact backlog-item reply recognition (distinguishing "this reply is about my current pending decision" from "this reply is about something named in my backlog footer").
- Exact `osascript` invocation for sending (AppleScript snippet, error handling if Messages.app isn't reachable or the identity isn't signed in).
- Exact `launchd` job definitions and polling interval for the check-replies job.
- Exact module/file layout (natural fit: a new `src/accio/messaging.py` for send/classify/state, reusing `tailoring.py`'s generation functions for edits rather than duplicating them).
- Test strategy for the `osascript`-sending and `chat.db`-reading boundaries (both need an injectable seam, consistent with every other external-call boundary in this codebase).
