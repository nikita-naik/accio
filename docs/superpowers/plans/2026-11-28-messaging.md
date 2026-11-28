# Messaging Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Send the day's top-ranked, tailored posting to the user over iMessage, read and classify their reply (approve / reject / edit / backlog-reference / ambiguous), act on it (record approval, re-tailor and resend on reject, regenerate on edit, genuinely queue-and-resurface a backlog reference made while something else is pending), and implement the backlog so a second strong-fit role on the same day isn't silently lost to freshness decay.

**Architecture:** Two separate process invocations, not one long-running loop: a daily "send" step (`run_pipeline` → `tailor_top_pick`, both existing, now also sending and persisting state) and a frequently-polled "check replies" step (reads `~/Library/Messages/chat.db`, classifies via an LLM call, acts, resends as needed). State survives between the two as a small JSON file. Sending uses `osascript`/Messages.app; reading replies uses direct SQLite access to the Messages database, never AppleScript (confirmed less reliable for reading history). Edits reuse `tailoring.py`'s existing generation functions with the previous draft and feedback added to the prompt.

**Tech Stack:** Python 3.11+, stdlib `sqlite3`/`subprocess`/`json` (no new dependency), `anthropic` (existing).

**Spec:** `docs/superpowers/specs/2026-11-28-messaging-design.md`

## Global Constraints

- Only one active pending decision at a time. A backlog-item reply arriving while something else is pending is never acted on immediately — it is recognized as its own classification category, genuinely stored, and automatically becomes the next pending decision once the current one clears. A backlog-item reply arriving with nothing currently pending is actioned immediately instead (there is nothing to defer around).
- "Clears the quality bar" (triggers a backlog offer) means `relevance_tier == "strong fit"` specifically.
- The backlog is re-offered via a one-line footer appended to other outgoing messages, never as its own separate, decision-demanding message.
- Edit-triggered regeneration must reuse `tailoring.py`'s `ANTI_FABRICATION_INSTRUCTION` — a revised piece of material is held to the same non-fabrication standard as the original.
- A reply the classifier isn't confident about must come back `"ambiguous"`, never guessed as approve/reject.
- Tests must never make a real network/API call, a real `osascript` call, or a real read of `~/Library/Messages/chat.db` — every external-call boundary needs an injectable seam, consistent with every other boundary in this codebase.
- No submission of any kind. Approving only records a decision.
- **The exact AppleScript sending syntax and the exact `chat.db` schema (column names, the `date` column's time encoding) are the plan author's best-known-correct guesses, not confirmed against this specific machine's real Messages.app/chat.db.** Tasks 3 and 4 both carry an explicit first step instructing the implementer to verify against the real local environment (schema/behavior only — Task 4 must never read or log real message content beyond what's needed to prove the plumbing works) before trusting the rest of that task's code, and to adjust if reality differs.

## Review Focus

- A reply that doesn't clearly map to approve/reject/edit (e.g. "maybe", a non-answer, something unrelated) must come back `"ambiguous"` and trigger a clarifying follow-up, never a guessed action. (Task 5)
- An edit reply whose target material can't be confidently identified must not silently default to editing the wrong piece. (Task 5, exercised again by Task 9)
- A reject that exhausts the day's entire remaining pool must send a distinct "nothing cleared today" message and clear the pending state, not silently do nothing or crash. (Task 9)
- A `check-replies` run finding no new messages (the common case, most runs) must exit cleanly without sending anything or mutating state. (Task 9)
- A `send-replies` run finding a decision is already pending (yesterday's send never got a reply) must not source fresh postings or double-send — it should no-op or log, not silently overwrite an unresolved decision. (Task 8)
- A backlog-reference reply whose classified index doesn't resolve to a real backlog entry (stale index, backlog changed since the message arrived, or the classifier returned a malformed index) must not crash or silently act on the wrong entry — it must fall through to the same safe handling as an unrecognized reply. (Task 9)
- A backlog-reference reply arriving when nothing is pending and the backlog is empty must not be treated as actionable (there's nothing to reference) — and, more generally, an unrecognized/ambiguous reply arriving with nothing pending must stay quiet rather than sending a "please clarify" message about a decision that was never sent. (Task 9)

---

### Task 1: Structured relevance tier on `ScoredPosting`

**Files:**
- Modify: `src/accio/scoring.py`
- Modify: `src/accio/relevance.py`
- Modify: `tests/test_scoring.py`
- Modify: `tests/test_relevance.py`

**Interfaces:**
- Produces: `ScoredPosting` gains `relevance_tier: str | None = None` (after `reasons`, default so no existing construction call site breaks).
- Produces: `apply_relevance_judgments` sets `relevance_tier` on the returned `ScoredPosting` alongside the existing reasons-string append; a posting with no judgment (missing index, unrecognized tier) keeps `relevance_tier=None` (distinct from any real tier value — "no judgment reached" is not the same claim as "not a fit").

- [ ] **Step 1: Write the failing tests**

Add to `tests/test_scoring.py` (after the existing reasons-related tests):

```python
def test_scored_posting_relevance_tier_defaults_to_none():
    targets = _targets()
    posting = JobPosting(
        source="greenhouse", company="Anthropic", title="Solutions Architect",
        department="Solutions", location="London",
        url="https://example.com/1", posted_date=date(2026, 11, 26),
    )
    scored = score_posting(posting, targets, date(2026, 11, 27))

    assert scored.relevance_tier is None
```

Add to `tests/test_relevance.py` (after the existing `apply_relevance_judgments` tests):

```python
def test_apply_relevance_judgments_sets_structured_tier():
    shortlist = [_scored("Some Role", score=5.0)]
    judgments = [{"index": 0, "tier": "strong fit", "reason": "Matches well."}]

    reordered = apply_relevance_judgments(shortlist, judgments)

    assert reordered[0].relevance_tier == "strong fit"


def test_apply_relevance_judgments_leaves_tier_none_for_missing_judgment():
    shortlist = [
        _scored("Judged Role", score=5.0),
        _scored("Unjudged Role", score=9.0),
    ]
    judgments = [{"index": 0, "tier": "strong fit", "reason": "Matches well."}]

    reordered = apply_relevance_judgments(shortlist, judgments)

    unjudged = [s for s in reordered if s.posting.title == "Unjudged Role"][0]
    assert unjudged.relevance_tier is None
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_scoring.py tests/test_relevance.py -v`
Expected: FAIL — `AttributeError: 'ScoredPosting' object has no attribute 'relevance_tier'` (first test), and the two new `test_relevance.py` tests fail the same way.

- [ ] **Step 3: Implement**

In `src/accio/scoring.py`, modify `ScoredPosting`:

```python
@dataclass(frozen=True)
class ScoredPosting:
    posting: JobPosting
    score: float
    reasons: list[str]
    relevance_tier: str | None = None
```

In `src/accio/relevance.py`, modify `apply_relevance_judgments`'s judged branch to also set the new field:

```python
        reason = f"relevance ({judgment['tier']}): {judgment['reason']}"
        updated = ScoredPosting(
            posting=scored.posting,
            score=scored.score,
            reasons=[*scored.reasons, reason],
            relevance_tier=judgment["tier"],
        )
```

(The unjudged branch, which appends the original `scored` object unchanged, already has `relevance_tier=None` by construction — no change needed there.)

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_scoring.py tests/test_relevance.py -v`
Expected: PASS (all tests, including pre-existing ones)

- [ ] **Step 5: Commit**

```bash
git add src/accio/scoring.py src/accio/relevance.py tests/test_scoring.py tests/test_relevance.py
git commit -m "Add structured relevance_tier field to ScoredPosting"
```

---

### Task 2: Messaging state model and persistence

**Files:**
- Create: `src/accio/messaging_state.py`
- Test: `tests/test_messaging_state.py`

**Interfaces:**
- Consumes: `JobPosting` (`accio.models`); `ScoredPosting` (`accio.scoring`); `TailoredMaterials` (`accio.tailoring`).
- Produces: `PendingDecision` (frozen dataclass: `posting: JobPosting`, `materials: TailoredMaterials`, `remaining_pool: list[ScoredPosting]`, `kind: str` — `"top_pick"` or `"backlog_offer"` — `sent_at: str` ISO timestamp); `BacklogEntry` (frozen dataclass: `posting: JobPosting`, `materials: TailoredMaterials`, `added_at: str`); `QueuedBacklogRequest` (frozen dataclass: `posting_url: str`, `requested_at: str` — a user's explicit ask to revisit a named backlog item, made while something else was pending, referenced by the posting's own stable `url` rather than a list position so it still resolves correctly if the backlog's order or contents change before the request is popped); `MessagingState` (frozen dataclass: `pending: PendingDecision | None`, `backlog: list[BacklogEntry]`, `queued_offers: list[ScoredPosting]`, `last_checked_at: str | None`, `queued_backlog_requests: list[QueuedBacklogRequest] = field(default_factory=list)` — trailing default, same pattern as `ScoredPosting.relevance_tier`, so every existing call site that doesn't mention it keeps working unchanged); `load_state(path: Path) -> MessagingState`; `save_state(state: MessagingState, path: Path) -> None`.

`queued_backlog_requests` is distinct from `queued_offers`: `queued_offers` holds same-day strong-fit postings the send step found but hasn't offered yet (system-initiated); `queued_backlog_requests` holds the user's own explicit requests to revisit something already sitting in `backlog`, made while a different decision was pending (user-initiated). Task 9 gives user-initiated requests priority — they're popped and promoted to `pending` before any system-initiated `queued_offers` entry.

`JobPosting`/`ScoredPosting`/`TailoredMaterials` are frozen dataclasses with simple field types, but dates need explicit ISO conversion and `question_answers` is a `list[tuple[str, str]]` (tuples don't round-trip through JSON — they come back as lists and must be converted back).

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_messaging_state.py
from datetime import date

from accio.messaging_state import (
    BacklogEntry,
    MessagingState,
    PendingDecision,
    QueuedBacklogRequest,
    load_state,
    save_state,
)
from accio.models import JobPosting
from accio.scoring import ScoredPosting
from accio.tailoring import TailoredMaterials


def _posting(title: str = "Solutions Architect") -> JobPosting:
    return JobPosting(
        source="greenhouse", company="Anthropic", title=title,
        department="Solutions", location="London",
        url="https://example.com/1", posted_date=date(2026, 11, 26),
    )


def _materials() -> TailoredMaterials:
    return TailoredMaterials(
        resume_text="resume", cover_letter_text="letter",
        question_answers=[("Why us?", "Because...")],
    )


def test_load_state_returns_empty_state_when_file_missing(tmp_path):
    state = load_state(tmp_path / "does_not_exist.json")

    assert state == MessagingState(pending=None, backlog=[], queued_offers=[], last_checked_at=None)


def test_save_and_load_state_round_trips_pending_decision(tmp_path):
    scored = ScoredPosting(posting=_posting(), score=10.0, reasons=["list match: +5.0"], relevance_tier="strong fit")
    pending = PendingDecision(
        posting=_posting(), materials=_materials(),
        remaining_pool=[scored], kind="top_pick", sent_at="2026-11-29T09:00:00",
    )
    state = MessagingState(pending=pending, backlog=[], queued_offers=[], last_checked_at="2026-11-29T09:05:00")
    path = tmp_path / "state.json"

    save_state(state, path)
    loaded = load_state(path)

    assert loaded == state


def test_save_and_load_state_round_trips_backlog_and_queued_offers(tmp_path):
    scored = ScoredPosting(posting=_posting("Backup Role"), score=8.0, reasons=[], relevance_tier="strong fit")
    backlog_entry = BacklogEntry(posting=_posting("Backlog Role"), materials=_materials(), added_at="2026-11-28T09:00:00")
    state = MessagingState(pending=None, backlog=[backlog_entry], queued_offers=[scored], last_checked_at=None)
    path = tmp_path / "state.json"

    save_state(state, path)
    loaded = load_state(path)

    assert loaded == state


def test_messaging_state_queued_backlog_requests_defaults_to_empty_list():
    state = MessagingState(pending=None, backlog=[], queued_offers=[], last_checked_at=None)

    assert state.queued_backlog_requests == []


def test_save_and_load_state_round_trips_queued_backlog_requests(tmp_path):
    request = QueuedBacklogRequest(posting_url="https://example.com/backlogged", requested_at="2026-11-29T09:30:00")
    state = MessagingState(
        pending=None, backlog=[], queued_offers=[], last_checked_at=None,
        queued_backlog_requests=[request],
    )
    path = tmp_path / "state.json"

    save_state(state, path)
    loaded = load_state(path)

    assert loaded == state
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_messaging_state.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'accio.messaging_state'`

- [ ] **Step 3: Implement `src/accio/messaging_state.py`**

```python
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import date
from pathlib import Path

from accio.models import JobPosting
from accio.scoring import ScoredPosting
from accio.tailoring import TailoredMaterials


@dataclass(frozen=True)
class PendingDecision:
    posting: JobPosting
    materials: TailoredMaterials
    remaining_pool: list[ScoredPosting]
    kind: str
    sent_at: str


@dataclass(frozen=True)
class BacklogEntry:
    posting: JobPosting
    materials: TailoredMaterials
    added_at: str


@dataclass(frozen=True)
class QueuedBacklogRequest:
    posting_url: str
    requested_at: str


@dataclass(frozen=True)
class MessagingState:
    pending: PendingDecision | None
    backlog: list[BacklogEntry]
    queued_offers: list[ScoredPosting]
    last_checked_at: str | None
    queued_backlog_requests: list[QueuedBacklogRequest] = field(default_factory=list)


def _posting_to_dict(posting: JobPosting) -> dict:
    data = asdict(posting)
    data["posted_date"] = posting.posted_date.isoformat() if posting.posted_date else None
    return data


def _posting_from_dict(data: dict) -> JobPosting:
    data = dict(data)
    data["posted_date"] = date.fromisoformat(data["posted_date"]) if data["posted_date"] else None
    return JobPosting(**data)


def _scored_to_dict(scored: ScoredPosting) -> dict:
    return {
        "posting": _posting_to_dict(scored.posting),
        "score": scored.score,
        "reasons": scored.reasons,
        "relevance_tier": scored.relevance_tier,
    }


def _scored_from_dict(data: dict) -> ScoredPosting:
    return ScoredPosting(
        posting=_posting_from_dict(data["posting"]),
        score=data["score"],
        reasons=data["reasons"],
        relevance_tier=data.get("relevance_tier"),
    )


def _materials_to_dict(materials: TailoredMaterials) -> dict:
    return {
        "resume_text": materials.resume_text,
        "cover_letter_text": materials.cover_letter_text,
        "question_answers": [list(pair) for pair in materials.question_answers],
    }


def _materials_from_dict(data: dict) -> TailoredMaterials:
    return TailoredMaterials(
        resume_text=data["resume_text"],
        cover_letter_text=data["cover_letter_text"],
        question_answers=[tuple(pair) for pair in data["question_answers"]],
    )


def _pending_to_dict(pending: PendingDecision) -> dict:
    return {
        "posting": _posting_to_dict(pending.posting),
        "materials": _materials_to_dict(pending.materials),
        "remaining_pool": [_scored_to_dict(s) for s in pending.remaining_pool],
        "kind": pending.kind,
        "sent_at": pending.sent_at,
    }


def _pending_from_dict(data: dict) -> PendingDecision:
    return PendingDecision(
        posting=_posting_from_dict(data["posting"]),
        materials=_materials_from_dict(data["materials"]),
        remaining_pool=[_scored_from_dict(s) for s in data["remaining_pool"]],
        kind=data["kind"],
        sent_at=data["sent_at"],
    )


def _backlog_entry_to_dict(entry: BacklogEntry) -> dict:
    return {
        "posting": _posting_to_dict(entry.posting),
        "materials": _materials_to_dict(entry.materials),
        "added_at": entry.added_at,
    }


def _backlog_entry_from_dict(data: dict) -> BacklogEntry:
    return BacklogEntry(
        posting=_posting_from_dict(data["posting"]),
        materials=_materials_from_dict(data["materials"]),
        added_at=data["added_at"],
    )


def _queued_backlog_request_to_dict(request: QueuedBacklogRequest) -> dict:
    return {"posting_url": request.posting_url, "requested_at": request.requested_at}


def _queued_backlog_request_from_dict(data: dict) -> QueuedBacklogRequest:
    return QueuedBacklogRequest(posting_url=data["posting_url"], requested_at=data["requested_at"])


def _state_to_dict(state: MessagingState) -> dict:
    return {
        "pending": _pending_to_dict(state.pending) if state.pending else None,
        "backlog": [_backlog_entry_to_dict(e) for e in state.backlog],
        "queued_offers": [_scored_to_dict(s) for s in state.queued_offers],
        "last_checked_at": state.last_checked_at,
        "queued_backlog_requests": [_queued_backlog_request_to_dict(r) for r in state.queued_backlog_requests],
    }


def _state_from_dict(data: dict) -> MessagingState:
    return MessagingState(
        pending=_pending_from_dict(data["pending"]) if data["pending"] else None,
        backlog=[_backlog_entry_from_dict(e) for e in data["backlog"]],
        queued_offers=[_scored_from_dict(s) for s in data["queued_offers"]],
        last_checked_at=data["last_checked_at"],
        queued_backlog_requests=[
            _queued_backlog_request_from_dict(r) for r in data.get("queued_backlog_requests", [])
        ],
    )


def load_state(path: Path) -> MessagingState:
    if not path.exists():
        return MessagingState(pending=None, backlog=[], queued_offers=[], last_checked_at=None)
    return _state_from_dict(json.loads(path.read_text()))


def save_state(state: MessagingState, path: Path) -> None:
    path.write_text(json.dumps(_state_to_dict(state), indent=2))
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_messaging_state.py -v`
Expected: PASS (all tests)

- [ ] **Step 5: Commit**

```bash
git add src/accio/messaging_state.py tests/test_messaging_state.py
git commit -m "Add messaging state model and JSON persistence"
```

---

### Task 3: Send mechanism (osascript)

**Files:**
- Create: `src/accio/messaging.py`
- Test: `tests/test_messaging.py`

**Interfaces:**
- Produces: `send_imessage(text: str, recipient: str, send_call: Callable[[str, str], None] | None = None) -> None`; `_default_send_call(text: str, recipient: str) -> None`; `_applescript_string_literal(text: str) -> str`.

**Before writing the rest of this task, verify the AppleScript syntax below against this actual machine**, since it has not been live-tested as part of this plan (sending a real message is a side effect requiring the user's own explicit go-ahead, which this plan does not have during planning). Run, by hand, a trivial read-only check such as `osascript -e 'tell application "Messages" to get name'` to confirm Messages.app responds to automation at all (this alone sends nothing), and treat the `send` script below as the best-known-correct form (this exact idiom — `service type = iMessage`, `buddy ... of service id ...`, `send ... to theBuddy` — is the standard, widely-documented pattern for sending from Messages.app via AppleScript) rather than something re-derived from scratch. Do not send a real test message without the user's explicit go-ahead first.

AppleScript doesn't interpret a literal `\n` inside a string as a newline, so a multi-line message must be built by concatenating per-line string literals with AppleScript's `return` keyword:

```python
def _applescript_string_literal(text: str) -> str:
    escaped = text.replace("\\", "\\\\").replace('"', '\\"')
    lines = escaped.split("\n")
    return " & return & ".join(f'"{line}"' for line in lines)
```

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_messaging.py
from accio.messaging import _applescript_string_literal, send_imessage


def test_applescript_string_literal_escapes_quotes_and_backslashes():
    result = _applescript_string_literal('Say "hi" \\ bye')

    assert result == '"Say \\"hi\\" \\\\ bye"'


def test_applescript_string_literal_joins_multiline_text_with_return():
    result = _applescript_string_literal("line one\nline two")

    assert result == '"line one" & return & "line two"'


def test_send_imessage_calls_injected_send_call_with_text_and_recipient():
    captured = []

    def fake_send_call(text, recipient):
        captured.append((text, recipient))

    send_imessage("Hello", "user@example.com", send_call=fake_send_call)

    assert captured == [("Hello", "user@example.com")]
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_messaging.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'accio.messaging'`

- [ ] **Step 3: Implement in `src/accio/messaging.py`**

```python
from __future__ import annotations

import subprocess
from typing import Callable


def _applescript_string_literal(text: str) -> str:
    escaped = text.replace("\\", "\\\\").replace('"', '\\"')
    lines = escaped.split("\n")
    return " & return & ".join(f'"{line}"' for line in lines)


def send_imessage(
    text: str,
    recipient: str,
    send_call: Callable[[str, str], None] | None = None,
) -> None:
    (send_call or _default_send_call)(text, recipient)


def _default_send_call(text: str, recipient: str) -> None:
    script = (
        'tell application "Messages"\n'
        f'    set targetBuddy to "{recipient}"\n'
        "    set targetService to id of 1st service whose service type = iMessage\n"
        "    set theBuddy to buddy targetBuddy of service id targetService\n"
        f"    send {_applescript_string_literal(text)} to theBuddy\n"
        "end tell"
    )
    subprocess.run(["osascript", "-e", script], check=True, capture_output=True, text=True)
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_messaging.py -v`
Expected: PASS (all tests)

- [ ] **Step 5: Commit**

```bash
git add src/accio/messaging.py tests/test_messaging.py
git commit -m "Add iMessage sending via osascript"
```

---

### Task 4: Reading replies from chat.db

**Files:**
- Modify: `src/accio/messaging.py`
- Modify: `tests/test_messaging.py`

**Interfaces:**
- Produces: `fetch_new_messages(since: str, db_path: Path | None = None, query_call: Callable[[Path], list[tuple]] | None = None) -> list[dict]` (each returned dict: `{"text": str, "date": str}` ISO timestamp, oldest first); `_default_query_call(db_path: Path) -> list[tuple]`.

**Before writing the rest of this task, verify the schema below against the real local `~/Library/Messages/chat.db`** — this plan's author could not and must not read the user's actual private message content to confirm this, so treat the query and the date-encoding below as the best-known-correct starting point, not a confirmed fact. Run a **schema-only, read-only** check (never select or print real message content):

```bash
sqlite3 ~/Library/Messages/chat.db "PRAGMA table_info(message);" -readonly
```

Confirm the `message` table has `text`, `attributedBody`, `date`, `is_from_me` columns (names may differ slightly across macOS versions). The `date` column's encoding is a well-known gotcha: on macOS High Sierra (10.13) and later it's **nanoseconds** since 2001-01-01 (the "Mac absolute time" epoch), not seconds as on older systems — confirm which by converting one real row's `date` value both ways and checking which interpretation lands near the actual wall-clock time the message was sent (do this by comparing to the Messages.app UI's own display of a recent message's timestamp, not by printing the message's text content). Adjust the conversion constant in Step 3 if the real local database disagrees.

The plain-text `text` column covers ordinary replies. A message with no `text` (rich formatting, some iOS/macOS versions store body only in `attributedBody`, a binary NSKeyedArchiver-encoded blob) needs separate decoding — treat this as a known, accepted edge case: fall back to an empty string rather than attempting to decode `attributedBody`, since expected replies here are short plain text ("yes", "shorten the cover letter"), and note this limitation in a code comment rather than attempting a fragile binary-format decode.

- [ ] **Step 1: Write the failing tests**

```python
def test_fetch_new_messages_converts_rows_to_dicts(tmp_path):
    # Mac absolute time: nanoseconds since 2001-01-01T00:00:00. This value
    # corresponds to 2026-11-29T09:05:00 UTC -- computed as
    # (datetime(2026, 11, 29, 9, 5, 0) - datetime(2001, 1, 1)).total_seconds() * 1e9
    fake_rows = [("yes, looks good", 819233100000000000)]

    def fake_query_call(db_path):
        return fake_rows

    messages = fetch_new_messages(
        since="2026-11-29T00:00:00", query_call=fake_query_call, db_path=tmp_path / "chat.db"
    )

    assert messages == [{"text": "yes, looks good", "date": "2026-11-29T09:05:00"}]


def test_fetch_new_messages_handles_empty_text():
    def fake_query_call(db_path):
        return [(None, 819233100000000000)]

    messages = fetch_new_messages(
        since="2026-11-29T00:00:00", query_call=fake_query_call, db_path="unused"
    )

    assert messages == [{"text": "", "date": "2026-11-29T09:05:00"}]


def test_fetch_new_messages_returns_empty_list_when_no_rows():
    messages = fetch_new_messages(
        since="2026-11-29T00:00:00", query_call=lambda db_path: [], db_path="unused"
    )

    assert messages == []
```

(The exact `819233100000000000` constant and the ISO timestamp it should decode to must be internally consistent — compute it with the comment's formula and verify by hand before finalizing this test; do not guess a round number.)

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_messaging.py -v -k fetch_new_messages`
Expected: FAIL — `ImportError`, `fetch_new_messages` doesn't exist yet.

- [ ] **Step 3: Implement in `src/accio/messaging.py`**

```python
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

_MAC_EPOCH = datetime(2001, 1, 1)


def fetch_new_messages(
    since: str,
    db_path: Path | None = None,
    query_call: Callable[[Path], list[tuple]] | None = None,
) -> list[dict]:
    db_path = db_path or Path.home() / "Library" / "Messages" / "chat.db"
    rows = (query_call or _default_query_call)(db_path)
    since_dt = datetime.fromisoformat(since)

    messages = []
    for text, mac_time_ns in rows:
        message_dt = _MAC_EPOCH + timedelta(seconds=mac_time_ns / 1_000_000_000)
        if message_dt <= since_dt:
            continue
        messages.append({"text": text or "", "date": message_dt.isoformat()})
    return messages


def _default_query_call(db_path: Path) -> list[tuple]:
    connection = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        cursor = connection.execute(
            "SELECT text, date FROM message WHERE is_from_me = 0 ORDER BY date ASC"
        )
        return cursor.fetchall()
    finally:
        connection.close()
```

(The `since` filtering in the test fixtures above passes rows that are already all "new" relative to `since`, by design of the test data — the `since_dt` comparison in the implementation is what Task 9 relies on to avoid re-processing old messages across repeated `check-replies` runs.)

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_messaging.py -v`
Expected: PASS (all tests, including Task 3's)

- [ ] **Step 5: Commit**

```bash
git add src/accio/messaging.py tests/test_messaging.py
git commit -m "Add chat.db reading for new incoming messages"
```

---

### Task 5: Reply classification

**Files:**
- Modify: `src/accio/messaging.py`
- Modify: `tests/test_messaging.py`

**Interfaces:**
- Produces: `CLASSIFICATION_TOOL: dict` (Anthropic strict tool-use schema); `build_classification_prompt(message_text: str, context: str) -> str`; `parse_classification(response: object) -> dict`; `classify_reply(message_text: str, context: str, api_call: Callable[[str, str], object] | None = None) -> dict` (returns `{"category": "approve"|"reject"|"edit"|"backlog_reference"|"ambiguous", "edit_target": str, "feedback": str, "backlog_index": int}` — `edit_target`/`feedback` are empty strings when `category != "edit"`; `backlog_index` is `-1` when `category != "backlog_reference"`); `_default_classification_api_call(system: str, prompt: str) -> object`.

`classify_reply`'s own signature is unchanged — it still just takes a message and a context string. Whether the caller's `context` mentions the backlog (so the model has something to match a `backlog_reference` reply against) is Task 9's responsibility, not this task's; this task only needs the schema to be able to express that category and an index when the context does include one.

Same proven tool-use pattern as `relevance.py`'s `RELEVANCE_TOOL` and `tailoring.py`'s `ANSWERS_TOOL`: `tool_choice={"type": "auto"}` (never forced — rejected with a 400 on this model family), `"strict": True`, `"additionalProperties": False` on every object schema, an explicit prompt instruction to call the tool. `EARLY_STOP_REASONS` (already defined in this module's own file from Task 4... actually not yet — add it here, matching `relevance.py`/`tailoring.py`'s identical `{"max_tokens", "refusal"}` set).

```python
CLASSIFICATION_TOOL = {
    "name": "classify_reply",
    "strict": True,
    "description": "Classify a reply to a job-application decision message.",
    "input_schema": {
        "type": "object",
        "properties": {
            "category": {
                "type": "string",
                "enum": ["approve", "reject", "edit", "backlog_reference", "ambiguous"],
                "description": "Use 'backlog_reference' when the reply is clearly about something listed as being in the backlog, not about whatever is currently pending. Use 'ambiguous' whenever it isn't clearly one of the other four.",
            },
            "edit_target": {
                "type": "string",
                "enum": ["resume", "cover_letter", "answers", ""],
                "description": "Which material the feedback is about, only when category is 'edit'; empty string otherwise.",
            },
            "feedback": {
                "type": "string",
                "description": "The specific feedback to apply, only when category is 'edit'; empty string otherwise.",
            },
            "backlog_index": {
                "type": "integer",
                "description": "0-based index into the backlog list named in the prompt, only when category is 'backlog_reference'; -1 otherwise.",
            },
        },
        "required": ["category", "edit_target", "feedback", "backlog_index"],
        "additionalProperties": False,
    },
}
```

- [ ] **Step 1: Write the failing tests**

```python
class _FakeToolUseBlock:
    def __init__(self, input_data: dict):
        self.type = "tool_use"
        self.input = input_data


class _FakeToolResponse:
    def __init__(self, content: list, stop_reason: str = "tool_use"):
        self.content = content
        self.stop_reason = stop_reason


def test_build_classification_prompt_includes_message_and_context():
    prompt = build_classification_prompt("yes, looks good", "Pending: Solutions Architect at Anthropic")

    assert "yes, looks good" in prompt
    assert "Solutions Architect at Anthropic" in prompt


def test_parse_classification_extracts_tool_use_input():
    response = _FakeToolResponse(content=[
        _FakeToolUseBlock({"category": "approve", "edit_target": "", "feedback": "", "backlog_index": -1})
    ])

    result = parse_classification(response)

    assert result == {"category": "approve", "edit_target": "", "feedback": "", "backlog_index": -1}


def test_parse_classification_raises_on_early_stop_reason():
    response = _FakeToolResponse(content=[], stop_reason="max_tokens")

    with pytest.raises(ValueError):
        parse_classification(response)


def test_classify_reply_returns_edit_with_target_and_feedback():
    def fake_api_call(system, prompt):
        return _FakeToolResponse(content=[
            _FakeToolUseBlock({"category": "edit", "edit_target": "cover_letter", "feedback": "make it shorter", "backlog_index": -1})
        ])

    result = classify_reply("can you shorten the cover letter?", "Pending: Role at Co", api_call=fake_api_call)

    assert result == {"category": "edit", "edit_target": "cover_letter", "feedback": "make it shorter", "backlog_index": -1}


def test_classify_reply_returns_backlog_reference_with_index():
    def fake_api_call(system, prompt):
        return _FakeToolResponse(content=[
            _FakeToolUseBlock({"category": "backlog_reference", "edit_target": "", "feedback": "", "backlog_index": 1})
        ])

    result = classify_reply(
        "go ahead and submit the Palantir one from my backlog",
        "Pending: Role at Co\nBacklog: [0] Role A at Co A, [1] Palantir Solutions Architect at Palantir",
        api_call=fake_api_call,
    )

    assert result == {"category": "backlog_reference", "edit_target": "", "feedback": "", "backlog_index": 1}


def test_classify_reply_raises_on_api_call_failure():
    def failing_api_call(system, prompt):
        raise RuntimeError("simulated failure")

    with pytest.raises(RuntimeError):
        classify_reply("yes", "Pending: Role at Co", api_call=failing_api_call)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_messaging.py -v -k classif`
Expected: FAIL — `ImportError` for the new names.

- [ ] **Step 3: Implement in `src/accio/messaging.py`**

Add the `CLASSIFICATION_TOOL` constant shown above and `EARLY_STOP_REASONS = {"max_tokens", "refusal"}`, then:

```python
def build_classification_prompt(message_text: str, context: str) -> str:
    return (
        f"{context}\n\n"
        f"The user just replied: {message_text!r}\n\n"
        "Classify this reply. If a 'Backlog:' list is shown above and the reply is "
        "clearly about one of those entries rather than whatever is pending, use "
        "'backlog_reference' with that entry's index. Use 'ambiguous' whenever it "
        "isn't clearly an approval, a rejection, specific editing feedback, or a "
        "backlog reference -- never guess. Call the classify_reply tool exactly once."
    )


def parse_classification(response: object) -> dict:
    stop_reason = getattr(response, "stop_reason", None)
    if stop_reason in EARLY_STOP_REASONS:
        raise ValueError(
            f"Classification response ended early (stop_reason={stop_reason!r}); no usable tool call"
        )
    for block in response.content:
        if getattr(block, "type", None) == "tool_use":
            return block.input
    raise ValueError(f"No tool_use block found in classification response (stop_reason={stop_reason!r})")


def classify_reply(
    message_text: str,
    context: str,
    api_call: Callable[[str, str], object] | None = None,
) -> dict:
    prompt = build_classification_prompt(message_text, context)
    response = (api_call or _default_classification_api_call)(
        "You classify replies to job-application approval messages. Never guess when unsure.",
        prompt,
    )
    return parse_classification(response)


CLASSIFICATION_MODEL = "claude-sonnet-5-5"


def _default_classification_api_call(system: str, prompt: str) -> object:
    import anthropic

    client = anthropic.Anthropic()
    return client.messages.create(
        model=CLASSIFICATION_MODEL,
        max_tokens=16000,
        system=system,
        messages=[{"role": "user", "content": prompt}],
        tools=[CLASSIFICATION_TOOL],
        tool_choice={"type": "auto"},
    )
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_messaging.py -v`
Expected: PASS (all tests, including Tasks 3-4's)

- [ ] **Step 5: Commit**

```bash
git add src/accio/messaging.py tests/test_messaging.py
git commit -m "Add reply classification"
```

---

### Task 6: Edit-triggered regeneration

**Files:**
- Modify: `src/accio/tailoring.py`
- Modify: `tests/test_tailoring.py`

**Interfaces:**
- Consumes: `ANTI_FABRICATION_INSTRUCTION`, `_default_text_api_call`, `_default_answers_api_call`, `_parse_text_response`, `parse_answer_judgments`, `ANSWERS_TOOL`, `EARLY_STOP_REASONS` (all pre-existing in this file, reused unchanged).
- Produces: `revise_resume(posting: JobPosting, resume_archive: str, previous_resume: str, feedback: str, api_call: Callable[[str, str], object] | None = None) -> str`; `revise_cover_letter(posting: JobPosting, resume_archive: str, answers_archive: str, drafted_resume: str, previous_cover_letter: str, feedback: str, api_call: Callable[[str, str], object] | None = None) -> str`; `revise_answers(posting: JobPosting, questions: list[ApplicationQuestion], resume_archive: str, answers_archive: str, drafted_resume: str, drafted_cover_letter: str, previous_answers: list[tuple[str, str]], feedback: str, api_call: Callable[[str, str], object] | None = None) -> list[tuple[str, str]]`.

Each revision function fully regenerates its material (not a diff/patch), steering the regeneration with the previous draft plus the feedback text — consistent with how `generate_cover_letter` already fully regenerates rather than patching, and avoiding a new "diff application" concept. `revise_resume`/`revise_cover_letter` default to the SAME `_default_text_api_call` already defined (and already blocked in `tests/conftest.py`) — no new default function or conftest patch needed for these two. `revise_answers` defaults to the SAME `_default_answers_api_call`, likewise already blocked. Same no-internal-try/except discipline as every other function in this module — a revision failure must propagate uncaught to its caller.

- [ ] **Step 1: Write the failing tests**

```python
def test_revise_resume_includes_previous_draft_and_feedback_in_prompt():
    captured = {}

    def fake_api_call(system, prompt):
        captured["prompt"] = prompt
        return _FakeTextResponse("Revised resume text.")

    result = revise_resume(_posting(), "archive", "PREVIOUS RESUME TEXT", "make it shorter", api_call=fake_api_call)

    assert result == "Revised resume text."
    assert "PREVIOUS RESUME TEXT" in captured["prompt"]
    assert "make it shorter" in captured["prompt"]


def test_revise_resume_raises_on_early_stop_reason():
    def fake_api_call(system, prompt):
        return _FakeTextResponse("", stop_reason="max_tokens")

    with pytest.raises(ValueError):
        revise_resume(_posting(), "archive", "previous", "feedback", api_call=fake_api_call)


def test_revise_cover_letter_includes_previous_draft_and_feedback_in_prompt():
    captured = {}

    def fake_api_call(system, prompt):
        captured["prompt"] = prompt
        return _FakeTextResponse("Revised cover letter.")

    result = revise_cover_letter(
        _posting(), "resume archive", "answers archive", "drafted resume",
        "PREVIOUS COVER LETTER", "make it warmer", api_call=fake_api_call,
    )

    assert result == "Revised cover letter."
    assert "PREVIOUS COVER LETTER" in captured["prompt"]
    assert "make it warmer" in captured["prompt"]


def test_revise_answers_includes_previous_answers_and_feedback_in_prompt():
    questions = [ApplicationQuestion(label="Why us?")]
    captured = {}

    def fake_api_call(system, prompt):
        captured["prompt"] = prompt
        return _FakeToolResponse(content=[
            _FakeToolUseBlock({"answers": [{"index": 0, "answer": "Revised answer."}]})
        ])

    result = revise_answers(
        _posting(), questions, "resume archive", "answers archive",
        "drafted resume", "drafted cover letter", [("Why us?", "PREVIOUS ANSWER")],
        "be more specific", api_call=fake_api_call,
    )

    assert result == [("Why us?", "Revised answer.")]
    assert "PREVIOUS ANSWER" in captured["prompt"]
    assert "be more specific" in captured["prompt"]
```

(`_FakeTextResponse`, `_FakeToolResponse`, `_FakeToolUseBlock` already exist in `tests/test_tailoring.py` from Tasks 5-7 of the tailoring plan — reuse them, do not redefine.)

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_tailoring.py -v -k revise`
Expected: FAIL — `ImportError` for the new names.

- [ ] **Step 3: Implement in `src/accio/tailoring.py`**

```python
def revise_resume(
    posting: JobPosting,
    resume_archive: str,
    previous_resume: str,
    feedback: str,
    api_call: Callable[[str, str], object] | None = None,
) -> str:
    prompt = (
        f"Revise this resume for the same role ({posting.title} at {posting.company}) "
        f"based on this feedback: {feedback!r}\n\n"
        f"Previous draft:\n{previous_resume}\n\n"
        f"Draw only on real facts from this archive -- do not invent achievements. "
        f"{ANTI_FABRICATION_INSTRUCTION}\n\n"
        f"Resume archive:\n{resume_archive}"
    )
    response = (api_call or _default_text_api_call)(
        "You write tailored, honest, non-fabricated job application materials.",
        prompt,
    )
    return _parse_text_response(response)


def revise_cover_letter(
    posting: JobPosting,
    resume_archive: str,
    answers_archive: str,
    drafted_resume: str,
    previous_cover_letter: str,
    feedback: str,
    api_call: Callable[[str, str], object] | None = None,
) -> str:
    prompt = (
        f"Revise this cover letter for the same role ({posting.title} at {posting.company}) "
        f"based on this feedback: {feedback!r}\n\n"
        f"Previous draft:\n{previous_cover_letter}\n\n"
        f"Keep it consistent with this resume (don't contradict it):\n{drafted_resume}\n\n"
        f"Draw only on real facts from these archives -- do not invent achievements or "
        f"motivations. {ANTI_FABRICATION_INSTRUCTION}\n\n"
        f"Resume archive:\n{resume_archive}\n\n"
        f"Application-answers archive:\n{answers_archive}"
    )
    response = (api_call or _default_text_api_call)(
        "You write tailored, honest, non-fabricated job application materials.",
        prompt,
    )
    return _parse_text_response(response)


def revise_answers(
    posting: JobPosting,
    questions: list[ApplicationQuestion],
    resume_archive: str,
    answers_archive: str,
    drafted_resume: str,
    drafted_cover_letter: str,
    previous_answers: list[tuple[str, str]],
    feedback: str,
    api_call: Callable[[str, str], object] | None = None,
) -> list[tuple[str, str]]:
    if not questions:
        return []
    question_lines = "\n".join(f"[{i}] {q.label}" for i, q in enumerate(questions))
    previous_lines = "\n".join(f"- {label}: {answer}" for label, answer in previous_answers)
    prompt = (
        f"Revise the answers to this role's application questions based on this "
        f"feedback: {feedback!r}\n\n"
        f"Questions:\n{question_lines}\n\n"
        f"Previous answers:\n{previous_lines}\n\n"
        f"Role: {posting.title} at {posting.company} ({posting.department}, {posting.location})\n\n"
        f"Stay consistent with these drafted materials:\n"
        f"Resume:\n{drafted_resume}\n\nCover letter:\n{drafted_cover_letter}\n\n"
        f"Draw only on real facts from these archives -- do not invent achievements. "
        f"{ANTI_FABRICATION_INSTRUCTION}\n\n"
        f"Resume archive:\n{resume_archive}\n\n"
        f"Application-answers archive:\n{answers_archive}\n\n"
        f"Call the application_answers tool exactly once, with one answer for every "
        f"question above (by its index)."
    )
    response = (api_call or _default_answers_api_call)(
        "You write tailored, honest, non-fabricated job application materials.",
        prompt,
    )
    answers = parse_answer_judgments(response)
    answer_by_index = {a["index"]: a["answer"] for a in answers}
    return [
        (question.label, answer_by_index.get(i, "[GAP: no answer returned]"))
        for i, question in enumerate(questions)
    ]
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_tailoring.py -v`
Expected: PASS (all tests, including every pre-existing one)

- [ ] **Step 5: Commit**

```bash
git add src/accio/tailoring.py tests/test_tailoring.py
git commit -m "Add edit-triggered regeneration for resume, cover letter, and answers"
```

---

### Task 7: Message formatting

**Files:**
- Modify: `src/accio/messaging.py`
- Modify: `tests/test_messaging.py`

**Interfaces:**
- Consumes: `ScoredPosting` (`accio.scoring`); `TailoredMaterials` (`accio.tailoring`); `BacklogEntry` (`accio.messaging_state`).
- Produces: `format_decision_message(scored: ScoredPosting, materials: TailoredMaterials) -> str`; `format_backlog_footer(backlog: list[BacklogEntry]) -> str` (returns `""` when `backlog` is empty); `format_pool_exhausted_message() -> str`; `format_clarification_message() -> str`; `format_approval_confirmation(posting: JobPosting) -> str`; `format_backlog_offer_message(scored: ScoredPosting, materials: TailoredMaterials) -> str`; `format_backlog_offer_message_from_entry(entry: BacklogEntry) -> str`.

The last one is a small necessary addition driven by Task 9's real backlog-queueing mechanism: `format_backlog_offer_message` takes a `ScoredPosting` (score + reasons, available only for a same-day find), but resurfacing an existing `BacklogEntry` later — either because the user explicitly asked for it or because it's the next queued request once `pending` clears — has no score to show, only the posting and its already-tailored materials. Rather than force-fitting a fake `ScoredPosting`, this is a second, simpler formatting function for that case.

- [ ] **Step 1: Write the failing tests**

```python
from accio.messaging_state import BacklogEntry


def test_format_decision_message_includes_company_title_link_and_materials():
    scored = ScoredPosting(
        posting=_posting(), score=16.0,
        reasons=["relevance (strong fit): Great match."], relevance_tier="strong fit",
    )
    materials = _materials()

    message = format_decision_message(scored, materials)

    assert "Anthropic" in message
    assert "Solutions Architect" in message
    assert "https://example.com/1" in message
    assert "Great match." in message
    assert "resume" in message
    assert "letter" in message
    assert "Why us?" in message


def test_format_backlog_footer_returns_empty_string_for_empty_backlog():
    assert format_backlog_footer([]) == ""


def test_format_backlog_footer_names_each_entry():
    backlog = [
        BacklogEntry(posting=_posting("Role A"), materials=_materials(), added_at="2026-11-28T09:00:00"),
        BacklogEntry(posting=_posting("Role B"), materials=_materials(), added_at="2026-11-28T09:00:00"),
    ]

    footer = format_backlog_footer(backlog)

    assert "Role A" in footer
    assert "Role B" in footer


def test_format_pool_exhausted_message_is_a_nonempty_string():
    assert len(format_pool_exhausted_message()) > 0


def test_format_clarification_message_is_a_nonempty_string():
    assert len(format_clarification_message()) > 0


def test_format_approval_confirmation_names_the_posting():
    message = format_approval_confirmation(_posting())

    assert "Anthropic" in message
    assert "Solutions Architect" in message


def test_format_backlog_offer_message_names_the_posting_and_includes_materials():
    scored = ScoredPosting(posting=_posting("Backup Role"), score=14.0, reasons=[], relevance_tier="strong fit")
    materials = _materials()

    message = format_backlog_offer_message(scored, materials)

    assert "Backup Role" in message
    assert "resume" in message


def test_format_backlog_offer_message_from_entry_names_the_posting_and_includes_materials():
    entry = BacklogEntry(posting=_posting("Palantir Role"), materials=_materials(), added_at="2026-11-28T09:00:00")

    message = format_backlog_offer_message_from_entry(entry)

    assert "Palantir Role" in message
    assert "resume" in message
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_messaging.py -v -k format`
Expected: FAIL — `ImportError` for the new names.

- [ ] **Step 3: Implement in `src/accio/messaging.py`**

```python
def _format_materials(materials: TailoredMaterials) -> str:
    sections = [
        "--- Resume ---",
        materials.resume_text,
        "--- Cover Letter ---",
        materials.cover_letter_text,
    ]
    if materials.question_answers:
        sections.append("--- Application Question Answers ---")
        for label, answer in materials.question_answers:
            sections.append(f"{label}\n{answer}")
    return "\n\n".join(sections)


def format_decision_message(scored: ScoredPosting, materials: TailoredMaterials) -> str:
    posting = scored.posting
    why_picked = scored.reasons[-1] if scored.reasons else ""
    header = (
        f"{posting.title} at {posting.company} ({posting.location})\n"
        f"{posting.url}\n"
        f"Why this one: {why_picked}\n\n"
        f"Reply approve, reject, or tell me what to change."
    )
    return f"{header}\n\n{_format_materials(materials)}"


def format_backlog_footer(backlog: list) -> str:
    if not backlog:
        return ""
    names = ", ".join(f"{entry.posting.title} at {entry.posting.company}" for entry in backlog)
    return f"\n\nStill in your backlog: {names}"


def format_pool_exhausted_message() -> str:
    return "Nothing cleared today -- every candidate in today's pool was rejected."


def format_clarification_message() -> str:
    return "Not sure what you meant -- could you clarify? (approve / reject / tell me what to change)"


def format_approval_confirmation(posting: JobPosting) -> str:
    return f"Got it -- {posting.title} at {posting.company} is marked approved and ready."


def format_backlog_offer_message(scored: ScoredPosting, materials: TailoredMaterials) -> str:
    posting = scored.posting
    header = (
        f"Also cleared the bar today: {posting.title} at {posting.company} ({posting.location})\n"
        f"{posting.url}\n\n"
        f"Submit this one too today, or hold it in your backlog?"
    )
    return f"{header}\n\n{_format_materials(materials)}"


def format_backlog_offer_message_from_entry(entry: BacklogEntry) -> str:
    posting = entry.posting
    header = (
        f"Following up on your backlog: {posting.title} at {posting.company} ({posting.location})\n"
        f"{posting.url}\n\n"
        f"Submit this one, or hold it in your backlog a bit longer?"
    )
    return f"{header}\n\n{_format_materials(entry.materials)}"
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_messaging.py -v`
Expected: PASS (all tests, including Tasks 3-5's)

- [ ] **Step 5: Commit**

```bash
git add src/accio/messaging.py tests/test_messaging.py
git commit -m "Add message formatting for decisions, backlog, and confirmations"
```

---

### Task 8: Send-step orchestrator

**Files:**
- Modify: `src/accio/messaging.py`
- Modify: `tests/test_messaging.py`

**Interfaces:**
- Consumes: `run_pipeline` (`accio.pipeline`); `tailor_top_pick` (`accio.tailoring`); `load_state`, `save_state`, `MessagingState`, `PendingDecision` (`accio.messaging_state`); `send_imessage`, `format_decision_message`, `format_backlog_footer` (this module).
- Produces: `run_send_step(targets_path: Path, log_path: Path, profile_path: Path, resume_archive_path: Path, answers_archive_path: Path, state_path: Path, recipient: str, relevance_api_call=None, resume_api_call=None, cover_letter_api_call=None, answers_api_call=None, send_call=None, now: str | None = None) -> None`.

If a decision is already pending (a previous send never got a reply), this must no-op (log a warning) rather than sourcing fresh postings or sending a second message — the Review Focus item this task owns. Postings beyond the top pick with `relevance_tier == "strong fit"` go to `queued_offers`, not `remaining_pool` (those are for the reject cascade, which should skip strong-fit postings — they get the backlog-offer treatment instead, never silently used as a same-day reject fallback).

- [ ] **Step 1: Write the failing tests**

```python
import logging

from accio import messaging as messaging_module
from accio.messaging_state import BacklogEntry, MessagingState, PendingDecision, load_state


def test_run_send_step_sends_and_persists_pending_decision(tmp_path, monkeypatch):
    state_path = tmp_path / "state.json"

    def fake_run_pipeline(*args, **kwargs):
        return [
            ScoredPosting(posting=_posting("Top Pick"), score=16.0, reasons=["list match: +5.0"], relevance_tier="strong fit"),
            ScoredPosting(posting=_posting("Second"), score=10.0, reasons=[], relevance_tier="worth considering"),
        ]

    def fake_tailor_top_pick(*args, **kwargs):
        return _materials()

    captured_sends = []

    def fake_send_call(text, recipient):
        captured_sends.append((text, recipient))

    monkeypatch.setattr(messaging_module, "run_pipeline", fake_run_pipeline)
    monkeypatch.setattr(messaging_module, "tailor_top_pick", fake_tailor_top_pick)

    messaging_module.run_send_step(
        tmp_path / "targets.yaml", tmp_path / "log.csv", tmp_path / "profile.md",
        tmp_path / "resume.md", tmp_path / "answers.md", state_path, "user@example.com",
        send_call=fake_send_call, now="2026-11-29T09:00:00",
    )

    assert len(captured_sends) == 1
    assert "Top Pick" in captured_sends[0][0]
    assert captured_sends[0][1] == "user@example.com"

    state = load_state(state_path)
    assert state.pending.posting.title == "Top Pick"
    assert state.pending.kind == "top_pick"
    assert state.pending.sent_at == "2026-11-29T09:00:00"
    assert [s.posting.title for s in state.pending.remaining_pool] == ["Second"]
    assert state.queued_offers == []


def test_run_send_step_separates_strong_fit_postings_into_queued_offers(tmp_path, monkeypatch):
    state_path = tmp_path / "state.json"

    def fake_run_pipeline(*args, **kwargs):
        return [
            ScoredPosting(posting=_posting("Top Pick"), score=16.0, reasons=[], relevance_tier="strong fit"),
            ScoredPosting(posting=_posting("Another Strong Fit"), score=15.0, reasons=[], relevance_tier="strong fit"),
            ScoredPosting(posting=_posting("Worth Considering"), score=10.0, reasons=[], relevance_tier="worth considering"),
        ]

    monkeypatch.setattr(messaging_module, "run_pipeline", fake_run_pipeline)
    monkeypatch.setattr(messaging_module, "tailor_top_pick", lambda *a, **k: _materials())

    messaging_module.run_send_step(
        tmp_path / "targets.yaml", tmp_path / "log.csv", tmp_path / "profile.md",
        tmp_path / "resume.md", tmp_path / "answers.md", state_path, "user@example.com",
        send_call=lambda text, recipient: None, now="2026-11-29T09:00:00",
    )

    state = load_state(state_path)
    assert [s.posting.title for s in state.queued_offers] == ["Another Strong Fit"]
    assert [s.posting.title for s in state.pending.remaining_pool] == ["Worth Considering"]


def test_run_send_step_does_not_resend_when_a_decision_is_already_pending(tmp_path, monkeypatch, caplog):
    state_path = tmp_path / "state.json"
    existing_pending = PendingDecision(
        posting=_posting("Already Pending"), materials=_materials(),
        remaining_pool=[], kind="top_pick", sent_at="2026-11-28T09:00:00",
    )
    from accio.messaging_state import save_state
    save_state(MessagingState(pending=existing_pending, backlog=[], queued_offers=[], last_checked_at=None), state_path)

    called = {"run_pipeline": False}

    def fake_run_pipeline(*args, **kwargs):
        called["run_pipeline"] = True
        return []

    monkeypatch.setattr(messaging_module, "run_pipeline", fake_run_pipeline)

    with caplog.at_level(logging.WARNING):
        messaging_module.run_send_step(
            tmp_path / "targets.yaml", tmp_path / "log.csv", tmp_path / "profile.md",
            tmp_path / "resume.md", tmp_path / "answers.md", state_path, "user@example.com",
            send_call=lambda text, recipient: (_ for _ in ()).throw(AssertionError("should not send")),
        )

    assert called["run_pipeline"] is False
    assert any("pending" in record.message.lower() for record in caplog.records)

    state = load_state(state_path)
    assert state.pending.posting.title == "Already Pending"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_messaging.py -v -k run_send_step`
Expected: FAIL — `AttributeError`, `run_send_step` doesn't exist yet.

- [ ] **Step 3: Implement in `src/accio/messaging.py`**

```python
import logging
from datetime import datetime
from pathlib import Path

from accio.messaging_state import MessagingState, PendingDecision, load_state, save_state
from accio.pipeline import run_pipeline
from accio.scoring import ScoredPosting
from accio.tailoring import TailoredMaterials, tailor_top_pick

logger = logging.getLogger(__name__)


def run_send_step(
    targets_path: Path,
    log_path: Path,
    profile_path: Path,
    resume_archive_path: Path,
    answers_archive_path: Path,
    state_path: Path,
    recipient: str,
    relevance_api_call: Callable[[str, str], object] | None = None,
    resume_api_call: Callable[[str, str], object] | None = None,
    cover_letter_api_call: Callable[[str, str], object] | None = None,
    answers_api_call: Callable[[str, str], object] | None = None,
    send_call: Callable[[str, str], None] | None = None,
    now: str | None = None,
) -> None:
    now = now or datetime.now().isoformat()
    state = load_state(state_path)
    if state.pending is not None:
        logger.warning(
            "A decision is already pending (%s at %s, sent %s) -- skipping today's send.",
            state.pending.posting.title, state.pending.posting.company, state.pending.sent_at,
        )
        return

    ranked = run_pipeline(targets_path, log_path, profile_path, relevance_api_call=relevance_api_call)
    if not ranked:
        send_imessage("No eligible postings today.", recipient, send_call)
        return

    top_pick = ranked[0]
    materials = tailor_top_pick(
        top_pick, resume_archive_path, answers_archive_path,
        resume_api_call=resume_api_call, cover_letter_api_call=cover_letter_api_call,
        answers_api_call=answers_api_call,
    )

    rest = ranked[1:]
    queued_offers = [s for s in rest if s.relevance_tier == "strong fit"]
    remaining_pool = [s for s in rest if s.relevance_tier != "strong fit"]

    message = format_decision_message(top_pick, materials) + format_backlog_footer(state.backlog)
    send_imessage(message, recipient, send_call)

    new_state = MessagingState(
        pending=PendingDecision(
            posting=top_pick.posting, materials=materials,
            remaining_pool=remaining_pool, kind="top_pick", sent_at=now,
        ),
        backlog=state.backlog,
        queued_offers=queued_offers,
        last_checked_at=state.last_checked_at,
    )
    save_state(new_state, state_path)
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_messaging.py -v`
Expected: PASS (all tests, including Tasks 3-7's)

- [ ] **Step 5: Commit**

```bash
git add src/accio/messaging.py tests/test_messaging.py
git commit -m "Add send-step orchestrator"
```

---

### Task 9: Check-replies orchestrator

**Files:**
- Modify: `src/accio/messaging.py`
- Modify: `tests/test_messaging.py`

**Interfaces:**
- Consumes: everything from Tasks 2-8, plus `format_backlog_offer_message_from_entry` (a small necessary addition to Task 7 — see that task's note).
- Produces: `run_check_replies_step(state_path: Path, resume_archive_path: Path, answers_archive_path: Path, recipient: str, db_path: Path | None = None, query_call=None, classify_api_call=None, revise_resume_api_call=None, revise_cover_letter_api_call=None, revise_answers_api_call=None, send_call=None, now: str | None = None) -> None`; `_build_reply_context(pending: PendingDecision | None, backlog: list[BacklogEntry]) -> str`.

This task owns five Review Focus items (see the plan header): a run with no new messages must exit cleanly without sending or mutating state; a reject that exhausts `remaining_pool` must send the exhausted message and clear `pending`; an edit reply whose target can't be confidently identified must not silently edit the wrong material (handled by the classifier's own `ambiguous` category — if `edit_target` doesn't match a recognized value, this task's dispatch treats it as unrecognized and falls through to the ambiguous-clarification path rather than guessing a target); a `backlog_reference` reply whose index doesn't resolve to a real backlog entry must fall through the same way, never crash or act on the wrong entry; an unrecognized/ambiguous reply arriving with nothing pending must stay quiet rather than asking the user to clarify a decision that was never sent.

**Real backlog queueing (not the simplified fallback an earlier draft of this task used):** `classify_reply` is now given both the pending decision *and* the current backlog (via `_build_reply_context`), so a reply naming something in the backlog is recognized as its own `backlog_reference` category — never silently folded into `ambiguous`. If something else is pending when that happens, the request is genuinely stored (`MessagingState.queued_backlog_requests`, referencing the entry by its posting's `url` — the entry itself stays in `backlog` untouched until the request is actually resolved) and acknowledged, not questioned. Once the pending slot clears for any reason, queued backlog requests are checked and promoted *before* `queued_offers` — a request the user explicitly made takes priority over a same-day offer they never asked about. If a `backlog_reference` reply arrives with nothing currently pending, it's actioned immediately (promoted straight to `pending`) instead of being queued, since there's nothing to defer around.

- [ ] **Step 1: Write the failing tests**

```python
def test_run_check_replies_step_exits_cleanly_when_no_new_messages(tmp_path, monkeypatch):
    state_path = tmp_path / "state.json"
    pending = PendingDecision(posting=_posting(), materials=_materials(), remaining_pool=[], kind="top_pick", sent_at="2026-11-29T09:00:00")
    from accio.messaging_state import save_state
    save_state(MessagingState(pending=pending, backlog=[], queued_offers=[], last_checked_at=None), state_path)

    messaging_module.run_check_replies_step(
        state_path, tmp_path / "resume.md", tmp_path / "answers.md", "user@example.com",
        query_call=lambda db_path: [],
        send_call=lambda text, recipient: (_ for _ in ()).throw(AssertionError("should not send")),
    )

    state = load_state(state_path)
    assert state.pending.posting.title == _posting().title  # unchanged


def test_run_check_replies_step_exits_cleanly_when_nothing_pending(tmp_path):
    state_path = tmp_path / "state.json"  # file doesn't exist -> empty state, pending=None

    messaging_module.run_check_replies_step(
        state_path, tmp_path / "resume.md", tmp_path / "answers.md", "user@example.com",
        query_call=lambda db_path: [("yes", 819233100000000000)],
        send_call=lambda text, recipient: (_ for _ in ()).throw(AssertionError("should not send")),
    )

    assert load_state(state_path).pending is None


def test_run_check_replies_step_approves_and_promotes_queued_offer(tmp_path, monkeypatch):
    state_path = tmp_path / "state.json"
    pending = PendingDecision(posting=_posting("Top Pick"), materials=_materials(), remaining_pool=[], kind="top_pick", sent_at="2026-11-29T09:00:00")
    queued = ScoredPosting(posting=_posting("Queued Role"), score=15.0, reasons=[], relevance_tier="strong fit")
    from accio.messaging_state import save_state
    save_state(MessagingState(pending=pending, backlog=[], queued_offers=[queued], last_checked_at=None), state_path)

    sends = []
    monkeypatch.setattr(
        messaging_module, "classify_reply",
        lambda text, context, api_call=None: {"category": "approve", "edit_target": "", "feedback": "", "backlog_index": -1},
    )
    monkeypatch.setattr(messaging_module, "tailor_top_pick", lambda *a, **k: _materials())

    messaging_module.run_check_replies_step(
        state_path, tmp_path / "resume.md", tmp_path / "answers.md", "user@example.com",
        query_call=lambda db_path: [("yes", 819319500000000000)],
        send_call=lambda text, recipient: sends.append(text),
        now="2026-11-29T10:00:00",
    )

    assert any("Top Pick" in s for s in sends)  # approval confirmation
    assert any("Queued Role" in s for s in sends)  # backlog-offer message for the promoted queued offer
    state = load_state(state_path)
    assert state.pending.posting.title == "Queued Role"
    assert state.pending.kind == "backlog_offer"
    assert state.queued_offers == []


def test_run_check_replies_step_rejects_and_pulls_next_candidate(tmp_path, monkeypatch):
    state_path = tmp_path / "state.json"
    next_candidate = ScoredPosting(posting=_posting("Next Candidate"), score=10.0, reasons=[], relevance_tier="worth considering")
    pending = PendingDecision(posting=_posting("Top Pick"), materials=_materials(), remaining_pool=[next_candidate], kind="top_pick", sent_at="2026-11-29T09:00:00")
    from accio.messaging_state import save_state
    save_state(MessagingState(pending=pending, backlog=[], queued_offers=[], last_checked_at=None), state_path)

    sends = []
    monkeypatch.setattr(
        messaging_module, "classify_reply",
        lambda text, context, api_call=None: {"category": "reject", "edit_target": "", "feedback": "", "backlog_index": -1},
    )
    monkeypatch.setattr(messaging_module, "tailor_top_pick", lambda *a, **k: _materials())

    messaging_module.run_check_replies_step(
        state_path, tmp_path / "resume.md", tmp_path / "answers.md", "user@example.com",
        query_call=lambda db_path: [("no", 819319500000000000)],
        send_call=lambda text, recipient: sends.append(text),
        now="2026-11-29T10:00:00",
    )

    assert any("Next Candidate" in s for s in sends)
    state = load_state(state_path)
    assert state.pending.posting.title == "Next Candidate"
    assert state.pending.remaining_pool == []


def test_run_check_replies_step_rejects_last_candidate_and_clears_pending(tmp_path, monkeypatch):
    state_path = tmp_path / "state.json"
    pending = PendingDecision(posting=_posting("Top Pick"), materials=_materials(), remaining_pool=[], kind="top_pick", sent_at="2026-11-29T09:00:00")
    from accio.messaging_state import save_state
    save_state(MessagingState(pending=pending, backlog=[], queued_offers=[], last_checked_at=None), state_path)

    sends = []
    monkeypatch.setattr(
        messaging_module, "classify_reply",
        lambda text, context, api_call=None: {"category": "reject", "edit_target": "", "feedback": "", "backlog_index": -1},
    )

    messaging_module.run_check_replies_step(
        state_path, tmp_path / "resume.md", tmp_path / "answers.md", "user@example.com",
        query_call=lambda db_path: [("no", 819319500000000000)],
        send_call=lambda text, recipient: sends.append(text),
        now="2026-11-29T10:00:00",
    )

    assert any("Nothing cleared" in s for s in sends)
    assert load_state(state_path).pending is None


def test_run_check_replies_step_edits_cover_letter_and_keeps_pending(tmp_path, monkeypatch):
    state_path = tmp_path / "state.json"
    pending = PendingDecision(posting=_posting("Top Pick"), materials=_materials(), remaining_pool=[], kind="top_pick", sent_at="2026-11-29T09:00:00")
    from accio.messaging_state import save_state
    save_state(MessagingState(pending=pending, backlog=[], queued_offers=[], last_checked_at=None), state_path)

    sends = []
    monkeypatch.setattr(
        messaging_module, "classify_reply",
        lambda text, context, api_call=None: {"category": "edit", "edit_target": "cover_letter", "feedback": "shorter", "backlog_index": -1},
    )
    monkeypatch.setattr(messaging_module, "revise_cover_letter", lambda *a, **k: "REVISED LETTER")

    messaging_module.run_check_replies_step(
        state_path, tmp_path / "resume.md", tmp_path / "answers.md", "user@example.com",
        query_call=lambda db_path: [("shorter please", 819319500000000000)],
        send_call=lambda text, recipient: sends.append(text),
        now="2026-11-29T10:00:00",
    )

    assert any("REVISED LETTER" in s for s in sends)
    state = load_state(state_path)
    assert state.pending.materials.cover_letter_text == "REVISED LETTER"
    assert state.pending.posting.title == "Top Pick"  # still the same posting pending


def test_run_check_replies_step_sends_clarification_for_ambiguous_reply(tmp_path, monkeypatch):
    state_path = tmp_path / "state.json"
    pending = PendingDecision(posting=_posting("Top Pick"), materials=_materials(), remaining_pool=[], kind="top_pick", sent_at="2026-11-29T09:00:00")
    from accio.messaging_state import save_state
    save_state(MessagingState(pending=pending, backlog=[], queued_offers=[], last_checked_at=None), state_path)

    sends = []
    monkeypatch.setattr(
        messaging_module, "classify_reply",
        lambda text, context, api_call=None: {"category": "ambiguous", "edit_target": "", "feedback": "", "backlog_index": -1},
    )

    messaging_module.run_check_replies_step(
        state_path, tmp_path / "resume.md", tmp_path / "answers.md", "user@example.com",
        query_call=lambda db_path: [("maybe?", 819319500000000000)],
        send_call=lambda text, recipient: sends.append(text),
        now="2026-11-29T10:00:00",
    )

    assert any("clarify" in s.lower() for s in sends)
    state = load_state(state_path)
    assert state.pending.posting.title == "Top Pick"  # unchanged


def test_run_check_replies_step_treats_unrecognized_edit_target_as_ambiguous(tmp_path, monkeypatch):
    # The classifier says "edit" but didn't settle on a real target (e.g. it
    # returned "" or something outside resume/cover_letter/answers) -- this
    # must fall through to the same clarification path as a genuinely
    # ambiguous reply, never guess which material to change.
    state_path = tmp_path / "state.json"
    pending = PendingDecision(posting=_posting("Top Pick"), materials=_materials(), remaining_pool=[], kind="top_pick", sent_at="2026-11-29T09:00:00")
    from accio.messaging_state import save_state
    save_state(MessagingState(pending=pending, backlog=[], queued_offers=[], last_checked_at=None), state_path)

    sends = []
    monkeypatch.setattr(
        messaging_module, "classify_reply",
        lambda text, context, api_call=None: {"category": "edit", "edit_target": "", "feedback": "make it better", "backlog_index": -1},
    )

    messaging_module.run_check_replies_step(
        state_path, tmp_path / "resume.md", tmp_path / "answers.md", "user@example.com",
        query_call=lambda db_path: [("make it better", 819319500000000000)],
        send_call=lambda text, recipient: sends.append(text),
        now="2026-11-29T10:00:00",
    )

    assert any("clarify" in s.lower() for s in sends)
    state = load_state(state_path)
    assert state.pending.materials == _materials()  # unchanged -- nothing was revised


from accio.messaging_state import QueuedBacklogRequest


def test_run_check_replies_step_queues_backlog_reference_while_pending(tmp_path, monkeypatch):
    state_path = tmp_path / "state.json"
    pending = PendingDecision(posting=_posting("Databricks Role"), materials=_materials(), remaining_pool=[], kind="top_pick", sent_at="2026-11-29T09:00:00")
    backlog_entry = BacklogEntry(posting=_posting("Palantir Role"), materials=_materials(), added_at="2026-11-28T09:00:00")
    from accio.messaging_state import save_state
    save_state(MessagingState(pending=pending, backlog=[backlog_entry], queued_offers=[], last_checked_at=None), state_path)

    sends = []
    monkeypatch.setattr(
        messaging_module, "classify_reply",
        lambda text, context, api_call=None: {"category": "backlog_reference", "edit_target": "", "feedback": "", "backlog_index": 0},
    )

    messaging_module.run_check_replies_step(
        state_path, tmp_path / "resume.md", tmp_path / "answers.md", "user@example.com",
        query_call=lambda db_path: [("go ahead and submit the Palantir one", 819319500000000000)],
        send_call=lambda text, recipient: sends.append(text),
        now="2026-11-29T10:00:00",
    )

    assert any("Palantir Role" in s for s in sends)  # acknowledgment, not a question
    assert not any("clarify" in s.lower() for s in sends)
    state = load_state(state_path)
    assert state.pending.posting.title == "Databricks Role"  # unchanged, still pending
    assert len(state.backlog) == 1  # entry stays in backlog until the request is actually resolved
    assert [r.posting_url for r in state.queued_backlog_requests] == [backlog_entry.posting.url]


def test_run_check_replies_step_promotes_queued_backlog_request_once_pending_clears(tmp_path, monkeypatch):
    state_path = tmp_path / "state.json"
    pending = PendingDecision(posting=_posting("Databricks Role"), materials=_materials(), remaining_pool=[], kind="top_pick", sent_at="2026-11-29T09:00:00")
    backlog_entry = BacklogEntry(posting=_posting("Palantir Role"), materials=_materials(), added_at="2026-11-28T09:00:00")
    queued_request = QueuedBacklogRequest(posting_url=backlog_entry.posting.url, requested_at="2026-11-29T09:30:00")
    from accio.messaging_state import save_state
    save_state(
        MessagingState(pending=pending, backlog=[backlog_entry], queued_offers=[], last_checked_at=None, queued_backlog_requests=[queued_request]),
        state_path,
    )

    sends = []
    monkeypatch.setattr(
        messaging_module, "classify_reply",
        lambda text, context, api_call=None: {"category": "approve", "edit_target": "", "feedback": "", "backlog_index": -1},
    )
    monkeypatch.setattr(messaging_module, "tailor_top_pick", lambda *a, **k: _materials())

    messaging_module.run_check_replies_step(
        state_path, tmp_path / "resume.md", tmp_path / "answers.md", "user@example.com",
        query_call=lambda db_path: [("yes", 819319500000000000)],
        send_call=lambda text, recipient: sends.append(text),
        now="2026-11-29T10:00:00",
    )

    assert any("Databricks Role" in s for s in sends)  # approval confirmation
    assert any("Palantir Role" in s for s in sends)  # the queued request, promoted
    state = load_state(state_path)
    assert state.pending.posting.title == "Palantir Role"
    assert state.pending.kind == "backlog_offer"
    assert state.queued_backlog_requests == []
    assert state.backlog == []  # removed from backlog once promoted


def test_run_check_replies_step_prioritizes_queued_backlog_request_over_queued_offers(tmp_path, monkeypatch):
    state_path = tmp_path / "state.json"
    pending = PendingDecision(posting=_posting("Top Pick"), materials=_materials(), remaining_pool=[], kind="top_pick", sent_at="2026-11-29T09:00:00")
    backlog_entry = BacklogEntry(posting=_posting("Requested Role"), materials=_materials(), added_at="2026-11-28T09:00:00")
    queued_request = QueuedBacklogRequest(posting_url=backlog_entry.posting.url, requested_at="2026-11-29T09:30:00")
    same_day_offer = ScoredPosting(posting=_posting("Same-Day Offer"), score=15.0, reasons=[], relevance_tier="strong fit")
    from accio.messaging_state import save_state
    save_state(
        MessagingState(
            pending=pending, backlog=[backlog_entry], queued_offers=[same_day_offer],
            last_checked_at=None, queued_backlog_requests=[queued_request],
        ),
        state_path,
    )

    sends = []
    monkeypatch.setattr(
        messaging_module, "classify_reply",
        lambda text, context, api_call=None: {"category": "approve", "edit_target": "", "feedback": "", "backlog_index": -1},
    )
    monkeypatch.setattr(messaging_module, "tailor_top_pick", lambda *a, **k: _materials())

    messaging_module.run_check_replies_step(
        state_path, tmp_path / "resume.md", tmp_path / "answers.md", "user@example.com",
        query_call=lambda db_path: [("yes", 819319500000000000)],
        send_call=lambda text, recipient: sends.append(text),
        now="2026-11-29T10:00:00",
    )

    state = load_state(state_path)
    assert state.pending.posting.title == "Requested Role"  # the explicit request wins
    assert [o.posting.title for o in state.queued_offers] == ["Same-Day Offer"]  # untouched, still waiting its turn


def test_run_check_replies_step_actions_backlog_reference_immediately_when_nothing_pending(tmp_path, monkeypatch):
    state_path = tmp_path / "state.json"
    backlog_entry = BacklogEntry(posting=_posting("Palantir Role"), materials=_materials(), added_at="2026-11-28T09:00:00")
    from accio.messaging_state import save_state
    save_state(MessagingState(pending=None, backlog=[backlog_entry], queued_offers=[], last_checked_at="2026-11-28T09:00:00"), state_path)

    sends = []
    monkeypatch.setattr(
        messaging_module, "classify_reply",
        lambda text, context, api_call=None: {"category": "backlog_reference", "edit_target": "", "feedback": "", "backlog_index": 0},
    )

    messaging_module.run_check_replies_step(
        state_path, tmp_path / "resume.md", tmp_path / "answers.md", "user@example.com",
        query_call=lambda db_path: [("submit the Palantir one", 819319500000000000)],
        send_call=lambda text, recipient: sends.append(text),
        now="2026-11-29T10:00:00",
    )

    state = load_state(state_path)
    assert state.pending.posting.title == "Palantir Role"  # actioned immediately, not queued
    assert state.queued_backlog_requests == []
    assert state.backlog == []


def test_run_check_replies_step_treats_out_of_range_backlog_index_as_unrecognized(tmp_path, monkeypatch):
    state_path = tmp_path / "state.json"
    pending = PendingDecision(posting=_posting("Top Pick"), materials=_materials(), remaining_pool=[], kind="top_pick", sent_at="2026-11-29T09:00:00")
    backlog_entry = BacklogEntry(posting=_posting("Backlog Role"), materials=_materials(), added_at="2026-11-28T09:00:00")
    from accio.messaging_state import save_state
    save_state(MessagingState(pending=pending, backlog=[backlog_entry], queued_offers=[], last_checked_at=None), state_path)

    sends = []
    monkeypatch.setattr(
        messaging_module, "classify_reply",
        lambda text, context, api_call=None: {"category": "backlog_reference", "edit_target": "", "feedback": "", "backlog_index": 7},
    )

    messaging_module.run_check_replies_step(
        state_path, tmp_path / "resume.md", tmp_path / "answers.md", "user@example.com",
        query_call=lambda db_path: [("something unclear", 819319500000000000)],
        send_call=lambda text, recipient: sends.append(text),
        now="2026-11-29T10:00:00",
    )

    assert any("clarify" in s.lower() for s in sends)
    state = load_state(state_path)
    assert state.pending.posting.title == "Top Pick"  # unchanged
    assert state.queued_backlog_requests == []  # nothing queued from a bad index


def test_run_check_replies_step_stays_quiet_on_unrecognized_reply_when_nothing_pending(tmp_path, monkeypatch):
    state_path = tmp_path / "state.json"
    backlog_entry = BacklogEntry(posting=_posting("Backlog Role"), materials=_materials(), added_at="2026-11-28T09:00:00")
    from accio.messaging_state import save_state
    save_state(MessagingState(pending=None, backlog=[backlog_entry], queued_offers=[], last_checked_at="2026-11-28T09:00:00"), state_path)

    monkeypatch.setattr(
        messaging_module, "classify_reply",
        lambda text, context, api_call=None: {"category": "ambiguous", "edit_target": "", "feedback": "", "backlog_index": -1},
    )

    messaging_module.run_check_replies_step(
        state_path, tmp_path / "resume.md", tmp_path / "answers.md", "user@example.com",
        query_call=lambda db_path: [("something unrelated", 819319500000000000)],
        send_call=lambda text, recipient: (_ for _ in ()).throw(AssertionError("should not send anything")),
        now="2026-11-29T10:00:00",
    )

    state = load_state(state_path)
    assert state.pending is None
    assert state.backlog == [backlog_entry]  # unchanged
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_messaging.py -v -k run_check_replies_step`
Expected: FAIL — `AttributeError`, `run_check_replies_step` doesn't exist yet.

- [ ] **Step 3: Implement in `src/accio/messaging.py`**

A queued offer (from `queued_offers`) was only ever scored, never tailored (tailoring only ever runs on the day's single top pick in `run_send_step`) — promoting one to `pending` means tailoring it fresh first. A queued *backlog request* promotion, and an immediate backlog-reference action with nothing pending, both already have real materials sitting on the `BacklogEntry` itself (tailored back when the posting was first added to the backlog) — no fresh tailoring needed there.

`messaging.py` has `from __future__ import annotations` (Task 3), so `BacklogEntry` appearing only in type hints here (`list[BacklogEntry]`) needs no runtime import. `QueuedBacklogRequest` is different — it's actually constructed here (`QueuedBacklogRequest(posting_url=..., requested_at=...)`), so it must be added to this module's existing `from accio.messaging_state import ...` line (alongside `MessagingState, PendingDecision, load_state, save_state`).

```python
def _build_reply_context(pending: PendingDecision | None, backlog: list[BacklogEntry]) -> str:
    if pending is not None:
        lines = [f"Pending: {pending.posting.title} at {pending.posting.company}"]
    else:
        lines = ["Nothing is currently pending."]
    if backlog:
        entries = ", ".join(
            f"[{i}] {entry.posting.title} at {entry.posting.company}" for i, entry in enumerate(backlog)
        )
        lines.append(f"Backlog: {entries}")
    return "\n".join(lines)


def run_check_replies_step(
    state_path: Path,
    resume_archive_path: Path,
    answers_archive_path: Path,
    recipient: str,
    db_path: Path | None = None,
    query_call: Callable[[Path], list[tuple]] | None = None,
    classify_api_call: Callable[[str, str], object] | None = None,
    revise_resume_api_call: Callable[[str, str], object] | None = None,
    revise_cover_letter_api_call: Callable[[str, str], object] | None = None,
    revise_answers_api_call: Callable[[str, str], object] | None = None,
    promote_resume_api_call: Callable[[str, str], object] | None = None,
    promote_cover_letter_api_call: Callable[[str, str], object] | None = None,
    promote_answers_api_call: Callable[[str, str], object] | None = None,
    send_call: Callable[[str, str], None] | None = None,
    now: str | None = None,
) -> None:
    now = now or datetime.now().isoformat()
    state = load_state(state_path)
    if state.pending is None and not state.backlog:
        return

    since = state.last_checked_at or (state.pending.sent_at if state.pending else "1970-01-01T00:00:00")
    messages = fetch_new_messages(since, db_path=db_path, query_call=query_call)
    if not messages:
        return

    latest = messages[-1]
    context = _build_reply_context(state.pending, state.backlog)
    classification = classify_reply(latest["text"], context, api_call=classify_api_call)
    category = classification["category"]

    if category == "backlog_reference":
        index = classification["backlog_index"]
        if 0 <= index < len(state.backlog):
            entry = state.backlog[index]
            if state.pending is not None:
                send_imessage(
                    f"Got it -- I'll come back to {entry.posting.title} at {entry.posting.company} "
                    f"once we've sorted {state.pending.posting.title}.",
                    recipient, send_call,
                )
                new_request = QueuedBacklogRequest(posting_url=entry.posting.url, requested_at=now)
                save_state(
                    MessagingState(
                        pending=state.pending, backlog=state.backlog, queued_offers=state.queued_offers,
                        last_checked_at=now,
                        queued_backlog_requests=[*state.queued_backlog_requests, new_request],
                    ),
                    state_path,
                )
                return
            new_backlog = [e for e in state.backlog if e.posting.url != entry.posting.url]
            send_imessage(format_backlog_offer_message_from_entry(entry), recipient, send_call)
            save_state(
                MessagingState(
                    pending=PendingDecision(posting=entry.posting, materials=entry.materials, remaining_pool=[], kind="backlog_offer", sent_at=now),
                    backlog=new_backlog, queued_offers=state.queued_offers,
                    last_checked_at=now, queued_backlog_requests=state.queued_backlog_requests,
                ),
                state_path,
            )
            return
        # The index didn't resolve to a real entry -- treat as unrecognized.
        category = "ambiguous"

    if state.pending is None:
        # Nothing actionable, and nothing pending to clarify about -- stay quiet.
        save_state(
            MessagingState(
                pending=None, backlog=state.backlog, queued_offers=state.queued_offers,
                last_checked_at=now, queued_backlog_requests=state.queued_backlog_requests,
            ),
            state_path,
        )
        return

    pending = state.pending

    if category == "approve":
        send_imessage(format_approval_confirmation(pending.posting), recipient, send_call)
        state = MessagingState(pending=None, backlog=state.backlog, queued_offers=state.queued_offers, last_checked_at=now, queued_backlog_requests=state.queued_backlog_requests)

    elif category == "reject":
        if pending.remaining_pool:
            next_candidate, *rest_pool = pending.remaining_pool
            materials = tailor_top_pick(next_candidate, resume_archive_path, answers_archive_path)
            send_imessage(format_decision_message(next_candidate, materials) + format_backlog_footer(state.backlog), recipient, send_call)
            state = MessagingState(
                pending=PendingDecision(posting=next_candidate.posting, materials=materials, remaining_pool=rest_pool, kind="top_pick", sent_at=now),
                backlog=state.backlog, queued_offers=state.queued_offers, last_checked_at=now,
                queued_backlog_requests=state.queued_backlog_requests,
            )
        else:
            send_imessage(format_pool_exhausted_message(), recipient, send_call)
            state = MessagingState(pending=None, backlog=state.backlog, queued_offers=state.queued_offers, last_checked_at=now, queued_backlog_requests=state.queued_backlog_requests)

    elif category == "edit" and classification["edit_target"] in ("resume", "cover_letter", "answers"):
        posting = pending.posting
        resume_archive = resume_archive_path.read_text()
        answers_archive = answers_archive_path.read_text()
        materials = pending.materials
        feedback = classification["feedback"]
        if classification["edit_target"] == "resume":
            revised = revise_resume(posting, resume_archive, materials.resume_text, feedback, api_call=revise_resume_api_call)
            materials = TailoredMaterials(resume_text=revised, cover_letter_text=materials.cover_letter_text, question_answers=materials.question_answers)
        elif classification["edit_target"] == "cover_letter":
            revised = revise_cover_letter(posting, resume_archive, answers_archive, materials.resume_text, materials.cover_letter_text, feedback, api_call=revise_cover_letter_api_call)
            materials = TailoredMaterials(resume_text=materials.resume_text, cover_letter_text=revised, question_answers=materials.question_answers)
        else:
            from accio.applications import fetch_application_questions
            questions = fetch_application_questions(posting) or []
            revised = revise_answers(
                posting, questions, resume_archive, answers_archive,
                materials.resume_text, materials.cover_letter_text,
                materials.question_answers, feedback, api_call=revise_answers_api_call,
            )
            materials = TailoredMaterials(resume_text=materials.resume_text, cover_letter_text=materials.cover_letter_text, question_answers=revised)
        send_imessage(_format_materials(materials), recipient, send_call)
        state = MessagingState(
            pending=PendingDecision(posting=pending.posting, materials=materials, remaining_pool=pending.remaining_pool, kind=pending.kind, sent_at=pending.sent_at),
            backlog=state.backlog, queued_offers=state.queued_offers, last_checked_at=now,
            queued_backlog_requests=state.queued_backlog_requests,
        )

    else:
        send_imessage(format_clarification_message(), recipient, send_call)
        state = MessagingState(pending=state.pending, backlog=state.backlog, queued_offers=state.queued_offers, last_checked_at=now, queued_backlog_requests=state.queued_backlog_requests)

    # Queued backlog requests (explicit, user-initiated) take priority over
    # queued_offers (same-day strong-fit postings the user never asked about).
    if state.pending is None and state.queued_backlog_requests:
        next_request, *rest_requests = state.queued_backlog_requests
        entry = next((e for e in state.backlog if e.posting.url == next_request.posting_url), None)
        if entry is not None:
            new_backlog = [e for e in state.backlog if e.posting.url != next_request.posting_url]
            send_imessage(format_backlog_offer_message_from_entry(entry), recipient, send_call)
            state = MessagingState(
                pending=PendingDecision(posting=entry.posting, materials=entry.materials, remaining_pool=[], kind="backlog_offer", sent_at=now),
                backlog=new_backlog, queued_offers=state.queued_offers,
                last_checked_at=now, queued_backlog_requests=rest_requests,
            )
        else:
            # The entry vanished from the backlog since it was requested --
            # drop the stale request and fall through to queued_offers below.
            state = MessagingState(
                pending=state.pending, backlog=state.backlog, queued_offers=state.queued_offers,
                last_checked_at=now, queued_backlog_requests=rest_requests,
            )

    if state.pending is None and state.queued_offers:
        next_offer, *rest = state.queued_offers
        offer_materials = tailor_top_pick(
            next_offer, resume_archive_path, answers_archive_path,
            resume_api_call=promote_resume_api_call, cover_letter_api_call=promote_cover_letter_api_call,
            answers_api_call=promote_answers_api_call,
        )
        send_imessage(format_backlog_offer_message(next_offer, offer_materials), recipient, send_call)
        state = MessagingState(
            pending=PendingDecision(posting=next_offer.posting, materials=offer_materials, remaining_pool=[], kind="backlog_offer", sent_at=now),
            backlog=state.backlog, queued_offers=rest, last_checked_at=now,
            queued_backlog_requests=state.queued_backlog_requests,
        )

    save_state(state, state_path)
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_messaging.py -v`
Expected: PASS (all tests, including Tasks 3-8's)

- [ ] **Step 5: Commit**

```bash
git add src/accio/messaging.py tests/test_messaging.py
git commit -m "Add check-replies orchestrator"
```

---

### Task 10: CLI wiring and test-safety backstop

**Files:**
- Modify: `src/accio/messaging.py`
- Modify: `tests/test_messaging.py`
- Modify: `tests/conftest.py`

**Interfaces:**
- Produces: `main()` in `src/accio/messaging.py`, with a required positional `action` argument (`send` or `check-replies`), reading `ACCIO_RECIPIENT_HANDLE` from the environment (via the existing `_load_dotenv` mechanism already in `pipeline.py` — import and call it, do not duplicate it) and dispatching to `run_send_step`/`run_check_replies_step` with sensible default paths mirroring `pipeline.py`'s existing `--targets`/`--log`/`--profile`/`--resume-archive`/`--answers-archive` defaults, plus a new `--state` default of `data/messaging_state.json`.

**Critical safety property, same class as both prior plans' final reviews:** `tests/conftest.py`'s autouse fixture must now also block `accio.messaging._default_send_call`, `accio.messaging._default_query_call`, and `accio.messaging._default_classification_api_call` — none of Tasks 3-9's tests exercise the real defaults (all inject fakes), so without this extension there is no structural backstop, only per-test discipline.

- [ ] **Step 1: Write the failing tests**

Update `tests/conftest.py`:

```python
import pytest

import accio.messaging
import accio.relevance
import accio.tailoring


def _blocked_api_call(*args, **kwargs) -> object:
    raise RuntimeError("real Anthropic API call attempted in tests")


def _blocked_send_call(*args, **kwargs) -> None:
    raise RuntimeError("real osascript/Messages.app call attempted in tests")


def _blocked_query_call(*args, **kwargs) -> list:
    raise RuntimeError("real chat.db read attempted in tests")


@pytest.fixture(autouse=True)
def _block_real_anthropic_api_calls(monkeypatch):
    """Structural backstop: any test that reaches a real Anthropic API call,
    a real osascript send, or a real chat.db read (because it forgot to
    inject a fake) fails loudly instead of making a real call."""
    monkeypatch.setattr(accio.relevance, "_default_api_call", _blocked_api_call)
    monkeypatch.setattr(accio.tailoring, "_default_text_api_call", _blocked_api_call)
    monkeypatch.setattr(accio.tailoring, "_default_answers_api_call", _blocked_api_call)
    monkeypatch.setattr(accio.messaging, "_default_send_call", _blocked_send_call)
    monkeypatch.setattr(accio.messaging, "_default_query_call", _blocked_query_call)
    monkeypatch.setattr(accio.messaging, "_default_classification_api_call", _blocked_api_call)
```

Add to `tests/test_messaging.py`:

```python
def test_conftest_blocks_real_send_call():
    with pytest.raises(RuntimeError, match="real osascript"):
        messaging_module._default_send_call("text", "recipient")


def test_conftest_blocks_real_query_call(tmp_path):
    with pytest.raises(RuntimeError, match="real chat.db"):
        messaging_module._default_query_call(tmp_path / "chat.db")


def test_conftest_blocks_real_classification_api_call():
    with pytest.raises(RuntimeError, match="real Anthropic API call"):
        messaging_module._default_classification_api_call("sys", "prompt")
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_messaging.py tests/conftest.py -v`
Expected: FAIL — `main` doesn't exist yet; the three new blocking tests fail because `conftest.py` hasn't been extended yet (they'd actually attempt the real call rather than raising the expected `RuntimeError`).

- [ ] **Step 3: Implement `main()` in `src/accio/messaging.py`**

```python
import argparse
import os

from accio.pipeline import _load_dotenv


def main() -> None:
    _load_dotenv()
    parser = argparse.ArgumentParser(description="Send or check replies for Accio's iMessage approval loop")
    parser.add_argument("action", choices=["send", "check-replies"])
    parser.add_argument("--targets", type=Path, default=Path("data/targets.yaml"))
    parser.add_argument("--log", type=Path, default=Path("data/applications_log.csv"))
    parser.add_argument("--profile", type=Path, default=Path("data/relevance_profile.md"))
    parser.add_argument("--resume-archive", type=Path, default=Path("data/repository-resume.md"))
    parser.add_argument("--answers-archive", type=Path, default=Path("data/repository-application-answers.md"))
    parser.add_argument("--state", type=Path, default=Path("data/messaging_state.json"))
    args = parser.parse_args()

    recipient = os.environ.get("ACCIO_RECIPIENT_HANDLE")
    if not recipient:
        print("ACCIO_RECIPIENT_HANDLE is not set (add it to .env)", file=sys.stderr)
        raise SystemExit(1)

    if args.action == "send":
        run_send_step(
            args.targets, args.log, args.profile, args.resume_archive, args.answers_archive,
            args.state, recipient,
        )
    else:
        run_check_replies_step(args.state, args.resume_archive, args.answers_archive, recipient)


if __name__ == "__main__":
    main()
```

(Add `import sys` to this file's existing imports.)

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_messaging.py tests/conftest.py -v`
Expected: PASS (all tests)

- [ ] **Step 5: Run the full test suite**

Run: `python -m pytest -v`
Expected: all tests across the whole project PASS, with zero network/osascript/chat.db activity.

- [ ] **Step 6: Commit**

```bash
git add src/accio/messaging.py tests/test_messaging.py tests/conftest.py
git commit -m "Add messaging CLI and extend the real-call test backstop"
```

---

## After this plan

Running this for real needs `ACCIO_RECIPIENT_HANDLE` set in `.env` (the user's own iMessage handle — phone number or Apple ID email — that Accio sends to), the dedicated Accio Apple ID signed into Messages.app on the machine that runs this, and Full Disk Access granted to whatever process runs `check-replies` (System Settings → Privacy & Security → Full Disk Access).

```bash
python -m accio.messaging send
# ... wait for a reply ...
python -m accio.messaging check-replies
```

Before relying on this daily: do one supervised live run of `send` with the user's explicit go-ahead (it sends a real iMessage), confirm it arrives, reply to it, then run `check-replies` and confirm the classification and the resulting action are both correct — same "live smoke test after merge" pattern used for the relevance-scoring and tailoring plans. `launchd` job definitions (one daily for `send`, one frequent for `check-replies`) are not part of this plan's scope — set those up manually once the commands themselves are proven to work.

Submission (browser automation, gated on approval) remains future work, per the design doc's Non-goals.
