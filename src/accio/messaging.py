from __future__ import annotations

import logging
import sqlite3
import subprocess
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable

from accio.messaging_state import BacklogEntry, MessagingState, PendingDecision, load_state, save_state
from accio.models import JobPosting
from accio.pipeline import run_pipeline
from accio.scoring import ScoredPosting
from accio.tailoring import TailoredMaterials, tailor_top_pick

logger = logging.getLogger(__name__)

# Mac absolute time epoch: chat.db's `date` column (macOS 10.13+) stores
# nanoseconds since this instant.
_MAC_EPOCH = datetime(2001, 1, 1)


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
    # NOTE: only the plain-text `text` column is read here. Some messages
    # (rich formatting, certain iOS/macOS versions) store their body only in
    # the binary NSKeyedArchiver-encoded `attributedBody` column instead.
    # Decoding that blob is fragile and out of scope; such rows fall back to
    # an empty string via the `text or ""` handling in fetch_new_messages.
    connection = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        cursor = connection.execute(
            "SELECT text, date FROM message WHERE is_from_me = 0 ORDER BY date ASC"
        )
        return cursor.fetchall()
    finally:
        connection.close()


# Stop reasons meaning the model ended before producing a usable tool call.
EARLY_STOP_REASONS = {"max_tokens", "refusal"}

CLASSIFICATION_MODEL = "claude-sonnet-5-5"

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
    raise ValueError(
        f"No tool_use block found in classification response (stop_reason={stop_reason!r})"
    )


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
    raw = parse_classification(response)
    category = raw["category"]
    return {
        "category": category,
        "edit_target": raw["edit_target"] if category == "edit" else "",
        "feedback": raw["feedback"] if category == "edit" else "",
        "backlog_index": raw["backlog_index"] if category == "backlog_reference" else -1,
    }


def _default_classification_api_call(system: str, prompt: str) -> object:
    import anthropic

    client = anthropic.Anthropic()
    return client.messages.create(
        model=CLASSIFICATION_MODEL,
        # Adaptive thinking is on by default for this model and counts
        # against max_tokens, so leave generous headroom for the tool call.
        max_tokens=16000,
        system=system,
        messages=[{"role": "user", "content": prompt}],
        tools=[CLASSIFICATION_TOOL],
        # Forced tool_choice is rejected by this model with a 400, so use
        # "auto" + a strict tool + an explicit prompt instruction.
        tool_choice={"type": "auto"},
    )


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


def format_backlog_footer(backlog: list[BacklogEntry]) -> str:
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
