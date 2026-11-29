from __future__ import annotations

import argparse
import logging
import os
import sqlite3
import subprocess
import sys
import time
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from accio.messaging_state import (
    ApprovedDecision,
    BacklogEntry,
    PendingDecision,
    QueuedBacklogRequest,
    load_state,
    save_state,
)
from accio.models import JobPosting
from accio.pdf_render import MaterialFiles, outbox_folder, render_material_files
from accio.pipeline import _load_dotenv, run_pipeline
from accio.scoring import ScoredPosting
from accio.resume_model import ResumeDocument, changed_titles, load_baseline
from accio.tailoring import (
    TailoredMaterials,
    attention_facts,
    fallback_attention_summary,
    fit_cover_letter_to_page,
    fit_resume_to_page,
    gap_total,
    load_voice_samples,
    revise_answers,
    revise_cover_letter,
    revise_resume,
    append_confirmed_facts,
    read_resume_archive,
    tailor_top_pick,
    with_attention_summary,
)

logger = logging.getLogger(__name__)

# Mac absolute time epoch: chat.db's `date` column (macOS 10.13+) stores
# nanoseconds since this instant, 2001-01-01 00:00:00 UTC.
_MAC_EPOCH = datetime(2001, 1, 1, tzinfo=timezone.utc)


def _parse_utc(timestamp: str) -> datetime:
    """Parse an ISO timestamp as an aware UTC datetime.

    Every timestamp this module persists or compares (`since`,
    `last_checked_at`, `sent_at`, chat.db message dates) lives in the UTC
    frame. A naive value (e.g. from a pre-fix state file) is taken as UTC.
    """
    parsed = datetime.fromisoformat(timestamp)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _utc_iso(timestamp: str | None) -> str:
    """Normalize an injected `now` (or the real clock, when None) to aware UTC ISO."""
    if timestamp is None:
        return datetime.now(timezone.utc).isoformat()
    return _parse_utc(timestamp).isoformat()


def _latest_timestamp(*timestamps: str | None) -> str | None:
    present = [_parse_utc(t) for t in timestamps if t is not None]
    return max(present).isoformat() if present else None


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


# Messages silently drops scripted attachments from folders it can't read
# (verified live: the repo's data/ folder fails, ~/Pictures delivers).
DEFAULT_OUTBOX_DIR = Path.home() / "Pictures" / "accio-outbox"


def send_attachment(
    path: str,
    recipient: str,
    send_file_call: Callable[[str, str], None] | None = None,
) -> None:
    (send_file_call or _default_send_file_call)(path, recipient)


def _default_send_file_call(path: str, recipient: str) -> None:
    if not Path(path).is_file():
        raise FileNotFoundError(path)
    script = (
        f"set theFile to POSIX file {_applescript_string_literal(path)}\n"
        'tell application "Messages"\n'
        "    set targetService to id of 1st account whose service type = iMessage\n"
        f"    set theBuddy to participant {_applescript_string_literal(recipient)} of account id targetService\n"
        "    send theFile to theBuddy\n"
        "end tell"
    )
    subprocess.run(["osascript", "-e", script], check=True, capture_output=True, text=True)


_ATTACHMENT_STATUS_SQL = """
SELECT attachment.transfer_name, attachment.transfer_state, message.is_sent, message.error
FROM attachment
JOIN message_attachment_join ON message_attachment_join.attachment_id = attachment.ROWID
JOIN message ON message.ROWID = message_attachment_join.message_id
WHERE message.is_from_me = 1
  AND message.date > ?
  AND attachment.transfer_name IN ({placeholders})
ORDER BY message.date ASC
"""


def _default_attachment_status_call(db_path: Path, filenames: list[str], sent_after_ns: int) -> list[tuple]:
    sql = _ATTACHMENT_STATUS_SQL.format(placeholders=", ".join("?" for _ in filenames))
    connection = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        return connection.execute(sql, (sent_after_ns, *filenames)).fetchall()
    finally:
        connection.close()


def _attachment_row_delivered(row: tuple) -> bool:
    # UNCALIBRATED best guess (transfer finished, message sent, no error):
    # tune against real chat.db rows once Full Disk Access is available.
    _name, transfer_state, is_sent, error = row
    return transfer_state == 5 and is_sent == 1 and error == 0


def confirm_attachments_delivered(
    filenames: list[str],
    sent_after: str,
    db_path: Path | None = None,
    status_call: Callable[[Path, list[str], int], list[tuple]] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    attempts: int = 10,
    interval: float = 3.0,
) -> bool | None:
    """True if every file shows as delivered, False if not after polling,
    None if the Messages database can't be read (delivery unconfirmed)."""
    db_path = db_path or Path.home() / "Library" / "Messages" / "chat.db"
    sent_after_ns = int((_parse_utc(sent_after) - _MAC_EPOCH).total_seconds() * 1_000_000_000)
    for attempt in range(attempts):
        if attempt:
            sleep(interval)
        try:
            rows = (status_call or _default_attachment_status_call)(db_path, filenames, sent_after_ns)
        except sqlite3.Error as error:
            logger.warning("Attachment delivery is unconfirmed: can't read the Messages database (%s).", error)
            return None
        delivered = {row[0] for row in rows if _attachment_row_delivered(row)}
        if delivered.issuperset(filenames):
            return True
    return False


def fetch_new_messages(
    since: str,
    recipient: str,
    db_path: Path | None = None,
    query_call: Callable[[Path, str], list[tuple]] | None = None,
) -> list[dict]:
    """Incoming 1:1 messages from `recipient` strictly newer than `since`.

    Rows are (text, attributedBody, date). Dates are returned as aware UTC
    ISO strings. Rows with no readable text are skipped (and counted in a
    warning) rather than passed on as an empty reply.
    """
    db_path = db_path or Path.home() / "Library" / "Messages" / "chat.db"
    rows = (query_call or _default_query_call)(db_path, recipient)
    since_dt = _parse_utc(since)

    messages = []
    skipped = 0
    for text, attributed_body, mac_time_ns in rows:
        message_dt = _MAC_EPOCH + timedelta(seconds=mac_time_ns / 1_000_000_000)
        if message_dt <= since_dt:
            continue
        body = text or _decode_attributed_body(attributed_body)
        if not body:
            skipped += 1
            continue
        messages.append({"text": body, "date": message_dt.isoformat()})
    if skipped:
        logger.warning(
            "Skipped %d new incoming message(s) with no readable text "
            "(empty `text` and no decodable `attributedBody`).", skipped,
        )
    return messages


def _decode_attributed_body(blob: bytes | None) -> str | None:
    """Best-effort extraction of the plain string from chat.db's `attributedBody`.

    On modern macOS a reply's `text` column is often NULL and the body lives
    only in this typedstream-archived NSAttributedString. Its string payload
    follows the `NSString` class marker, then a `+` type byte and a length
    (one byte, or 0x81 + 2-byte / 0x82 + 4-byte little-endian), then UTF-8.
    Returns None on anything that doesn't match that shape -- never a guess.
    """
    if not blob:
        return None
    data = bytes(blob)
    marker = data.find(b"NSString")
    if marker == -1:
        return None
    start = marker + len(b"NSString")
    plus = data.find(b"+", start, start + 8)
    if plus == -1:
        return None
    pos = plus + 1
    if pos >= len(data):
        return None
    length = data[pos]
    pos += 1
    if length in (0x81, 0x82):
        width = 2 if length == 0x81 else 4
        if pos + width > len(data):
            return None
        length = int.from_bytes(data[pos:pos + width], "little")
        pos += width
    if pos + length > len(data):
        return None
    try:
        decoded = data[pos:pos + length].decode("utf-8")
    except UnicodeDecodeError:
        return None
    return decoded or None


# Only inbound messages from the recipient's handle, in a 1:1 conversation
# (chat.style 45; 43 is a group chat) -- never a wrong number, spam, or a
# group thread the recipient happens to be in.
_INCOMING_MESSAGES_SQL = """
SELECT message.text, message.attributedBody, message.date
FROM message
JOIN handle ON handle.ROWID = message.handle_id
JOIN chat_message_join ON chat_message_join.message_id = message.ROWID
JOIN chat ON chat.ROWID = chat_message_join.chat_id
WHERE message.is_from_me = 0
  AND chat.style = 45
  AND LOWER(handle.id) = LOWER(?)
ORDER BY message.date ASC
"""


def _default_query_call(db_path: Path, recipient: str) -> list[tuple]:
    connection = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        cursor = connection.execute(_INCOMING_MESSAGES_SQL, (recipient,))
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
                "enum": ["approve", "reject", "edit", "backlog_reference", "hold", "ambiguous"],
                "description": "Use 'backlog_reference' when the reply is clearly about something listed as being in the backlog, not about whatever is currently pending. Use 'hold' only when the pending item is a backlog offer (the user was asked to submit it today or hold it in the backlog) and the reply clearly asks to hold/keep it for later; never otherwise. Use 'ambiguous' whenever it isn't clearly one of the others.",
            },
            "edit_target": {
                "type": "string",
                "enum": ["resume", "cover_letter", "answers", "materials", ""],
                "description": (
                    "Which material the feedback is about, only when category is 'edit'; empty string otherwise. "
                    "Use 'materials' when it applies to both the resume and the cover letter, or when it does not "
                    "name a document (for example new information about the applicant). Use 'answers' only for "
                    "feedback about the application-question answers."
                ),
            },
            "feedback": {
                "type": "string",
                "description": "The specific feedback to apply, only when category is 'edit'; empty string otherwise.",
            },
            "backlog_index": {
                "type": "integer",
                "description": "0-based index into the backlog list named in the prompt, only when category is 'backlog_reference'; -1 otherwise.",
            },
            "facts": {
                "type": "array",
                "description": (
                    "Lasting facts the user states about themselves in this reply, each as one first-person "
                    "sentence (for example 'I am a British citizen.' or 'I have written PRDs.'). Only facts that "
                    "would be true for any application, not instructions about this one. Empty if none."
                ),
                "items": {"type": "string"},
            },
        },
        "required": ["category", "edit_target", "feedback", "backlog_index", "facts"],
        "additionalProperties": False,
    },
}


# Emitted by _build_reply_context when the pending decision is a backlog
# offer -- the only kind of decision where "hold it" is a valid answer.
_HOLD_OPTION_CONTEXT_LINE = "Offered as a choice: submit it today, or hold it in the backlog for later."


def build_classification_prompt(message_text: str, context: str) -> str:
    if _HOLD_OPTION_CONTEXT_LINE in context:
        hold_instruction = (
            "The pending item was offered as a choice between submitting it today and "
            "holding it in the backlog. If the reply clearly asks to hold/keep/save it "
            "for later, use 'hold'; a clear go-ahead to submit it is 'approve'. "
        )
    else:
        hold_instruction = "No hold option was offered for the pending item, so never use 'hold'. "
    return (
        f"{context}\n\n"
        f"The user just replied: {message_text!r}\n\n"
        "Classify this reply. If a 'Backlog:' list is shown above and the reply is "
        "clearly about one of those entries rather than whatever is pending, use "
        f"'backlog_reference' with that entry's index. {hold_instruction}Use 'ambiguous' "
        "whenever it isn't clearly an approval, a rejection, specific editing feedback, "
        "a backlog reference, or (when offered) a hold -- never guess. For editing "
        "feedback, use 'materials' as the target when it applies to both the resume and the "
        "cover letter or names neither. List under facts anything lasting the user states "
        "about themselves. Call the classify_reply tool exactly once."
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
        "facts": [" ".join(fact.split()) for fact in raw.get("facts", []) if fact.strip()],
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


_DECISION_REPLY_LINE = "Reply: approve / reject / or tell me what to change"
_OFFER_REPLY_LINE = "Reply: submit today / hold in backlog / or tell me what to change"
_REVISION_REPLY_LINE = "Reply: approve / reject / or tell me what else to change"
# Without the materials in the text, a silently dropped attachment would
# otherwise be invisible to the reader.
_ATTACHMENTS_LINE = "Attached: your resume and cover letter as PDFs. If they're missing, tell me."
_EDIT_TARGET_NAMES = {
    "resume": "resume", "cover_letter": "cover letter", "answers": "answers",
    "materials": "resume and cover letter",
}


_OTHER_LOCATIONS_SHOWN = 5


def _posting_block(first_line_label: str, posting: JobPosting) -> str:
    lines = [f"{first_line_label}: {posting.title}", f"{posting.company} · {posting.location}"]
    # A role open in several cities is one opportunity: say where else it is.
    others = list(posting.other_locations)
    if others:
        shown = ", ".join(others[:_OTHER_LOCATIONS_SHOWN])
        hidden = len(others) - _OTHER_LOCATIONS_SHOWN
        lines.append(f"Also in: {shown}" + (f" and {hidden} more" if hidden > 0 else ""))
    lines.append(posting.url)
    return "\n".join(lines)


def _why_block(scored: ScoredPosting) -> str | None:
    if not scored.reasons:
        return None
    reason = scored.reasons[-1]
    tier = scored.relevance_tier
    if tier is None:
        return f"Why: {reason}"
    prefix = f"relevance ({tier}): "
    if reason.startswith(prefix):
        reason = reason[len(prefix):]
    return f"Why: {tier[:1].upper()}{tier[1:]}. {reason[:1].upper()}{reason[1:]}"


def _attention_block(materials: TailoredMaterials) -> str | None:
    """A count and a short summary; the detail is in the PDFs."""
    facts = attention_facts(materials)
    summary = materials.attention_summary or fallback_attention_summary(facts)
    if not summary:
        return None
    gaps = gap_total(facts)
    label = f" ({gaps} gap{'' if gaps == 1 else 's'})" if gaps else ""
    return f"Needs your attention{label}: {summary}"


def _titles_block(materials: TailoredMaterials, baseline: ResumeDocument | None) -> str | None:
    """Names any job title that differs from the owner's own resume."""
    if baseline is None:
        return None
    changed = changed_titles(baseline, materials.resume)
    if not changed:
        return None
    return "Titles used: " + "; ".join(
        f"{heading} as {title}{' (new)' if is_new else ''}" for heading, title, is_new in changed
    )


def _answers_block(materials: TailoredMaterials) -> str | None:
    if not materials.question_answers:
        return None
    lines = ["Your answers to the application questions:"]
    for label, answer in materials.question_answers:
        lines.append(f"{label}\n{answer}")
    return "\n".join(lines)


def _join_blocks(*blocks: str | None) -> str:
    return "\n\n".join(block for block in blocks if block)


def format_decision_message(
    scored: ScoredPosting, materials: TailoredMaterials, baseline: ResumeDocument | None = None,
) -> str:
    return _join_blocks(
        _posting_block("Today's pick", scored.posting), _why_block(scored),
        _attention_block(materials), _titles_block(materials, baseline),
        _answers_block(materials), _DECISION_REPLY_LINE, _ATTACHMENTS_LINE,
    )


def format_backlog_offer_message(
    scored: ScoredPosting, materials: TailoredMaterials, baseline: ResumeDocument | None = None,
) -> str:
    return _join_blocks(
        _posting_block("Also cleared the bar today", scored.posting), _why_block(scored),
        _attention_block(materials), _titles_block(materials, baseline),
        _answers_block(materials), _OFFER_REPLY_LINE, _ATTACHMENTS_LINE,
    )


def format_backlog_offer_message_from_entry(entry: BacklogEntry, baseline: ResumeDocument | None = None) -> str:
    return _join_blocks(
        _posting_block("From your backlog", entry.posting),
        _attention_block(entry.materials), _titles_block(entry.materials, baseline),
        _answers_block(entry.materials), _OFFER_REPLY_LINE, _ATTACHMENTS_LINE,
    )


def _facts_block(saved_facts: list[str]) -> str | None:
    if not saved_facts:
        return None
    return "Noted for future applications:\n" + "\n".join(f"- {fact}" for fact in saved_facts)


def format_no_change_message(saved_facts: list[str]) -> str:
    return _join_blocks(
        "That didn't change anything in the documents, so I haven't resent them. "
        "Tell me what to change and in which document: the resume, the cover letter, or both.",
        _facts_block(saved_facts),
    )


def format_revision_message(
    posting: JobPosting, materials: TailoredMaterials, edit_target: str, baseline: ResumeDocument | None = None,
    saved_facts: list[str] | None = None,
) -> str:
    return _join_blocks(
        f"Updated {_EDIT_TARGET_NAMES[edit_target]} for {posting.title} at {posting.company}",
        _facts_block(saved_facts or []),
        _attention_block(materials), _titles_block(materials, baseline),
        _answers_block(materials), _REVISION_REPLY_LINE, _ATTACHMENTS_LINE,
    )


def format_backlog_footer(backlog: list[BacklogEntry]) -> str:
    if not backlog:
        return ""
    names = ", ".join(f"{entry.posting.title} at {entry.posting.company}" for entry in backlog)
    return f"\n\nStill in your backlog: {names}"


def format_attachments_failed_message() -> str:
    return (
        "The PDFs for the message above failed to send -- please ignore that message. "
        "Nothing is waiting on a reply to it."
    )


def format_attachment_warning() -> str:
    return (
        "Heads up: I couldn't confirm the PDFs were delivered. If you don't see "
        "your resume and cover letter above, tell me."
    )


def format_pool_exhausted_message() -> str:
    return "Nothing cleared today -- every candidate in today's pool was rejected."


def format_clarification_message() -> str:
    return "Not sure what you meant -- could you clarify? (approve / reject / tell me what to change)"


def format_answers_refetch_failed_message() -> str:
    return (
        "Couldn't re-fetch this posting's application questions right now, so I haven't "
        "changed the answers -- the previous drafts are kept. Try the edit again later."
    )


def format_approval_confirmation(posting: JobPosting) -> str:
    return f"Got it -- {posting.title} at {posting.company} is marked approved and ready."


def format_hold_confirmation(posting: JobPosting) -> str:
    return f"Got it -- holding {posting.title} at {posting.company} in your backlog for later."


def format_processing_failed_message() -> str:
    return (
        "Something went wrong while acting on your last reply, so I stopped partway -- "
        "anything I already confirmed still stands. I won't re-read that reply; if "
        "you're still waiting on something, reply again."
    )


def send_materials_message(
    text: str,
    files: MaterialFiles,
    recipient: str,
    send_call: Callable[[str, str], None] | None = None,
    send_file_call: Callable[[str, str], None] | None = None,
    confirm_call: Callable[[list[str], str], bool | None] | None = None,
) -> str:
    """Send the text, then both PDFs. Returns the UTC time the text went out:
    anything the user sends after that can be a reply to it."""
    send_imessage(text, recipient, send_call)
    sent_at = _utc_iso(None)
    try:
        send_attachment(files.resume_pdf, recipient, send_file_call)
        send_attachment(files.cover_letter_pdf, recipient, send_file_call)
    except Exception:
        # The text is already on the user's phone without its attachments.
        try:
            send_imessage(format_attachments_failed_message(), recipient, send_call)
        except Exception:
            logger.exception("Could not tell the user the attachments failed to send.")
        raise
    filenames = [Path(files.resume_pdf).name, Path(files.cover_letter_pdf).name]
    # A scripted send can succeed while Messages silently drops the file. The
    # check is advisory: whatever happens in it must not undo a completed send.
    try:
        delivered = (confirm_call or confirm_attachments_delivered)(filenames, sent_at)
        if delivered is False:
            logger.warning("Attachments %s were not confirmed delivered.", filenames)
            send_imessage(format_attachment_warning(), recipient, send_call)
    except Exception:
        logger.exception("Attachment delivery check failed; delivery is unconfirmed.")
    return sent_at


def _resolve_outbox_dir(outbox_dir: Path | None) -> Path:
    resolved = outbox_dir if outbox_dir is not None else DEFAULT_OUTBOX_DIR
    if Path.home() / "Pictures" not in resolved.expanduser().resolve().parents:
        logger.warning(
            "Outbox %s is not under ~/Pictures -- Messages may silently drop the attachments.", resolved,
        )
    return resolved


def _files_exist(files: MaterialFiles | None) -> bool:
    return files is not None and Path(files.resume_pdf).is_file() and Path(files.cover_letter_pdf).is_file()


DEFAULT_BASELINE_PATH = Path("data/baseline-resume.json")
DEFAULT_VOICE_SAMPLES_DIR = Path("data/voice-samples")
DEFAULT_FACTS_PATH = Path("data/confirmed-facts.md")


def _render(materials: TailoredMaterials, pick_folder: Path) -> MaterialFiles:
    return render_material_files(
        materials.resume, materials.cover_letter_subject, materials.cover_letter_text, pick_folder,
    )


def _baseline_or_none(baseline_path: Path | None) -> ResumeDocument | None:
    """The owner's own resume, for naming changed titles; None when it isn't there."""
    path = baseline_path or DEFAULT_BASELINE_PATH
    return load_baseline(path) if path.exists() else None


def _title_reference(baseline: ResumeDocument | None, resume: ResumeDocument) -> ResumeDocument:
    """What the resume's titles are compared against for the "Titles used" line.

    Without the owner's baseline there is nothing to compare with, so every
    title is named: a title must never reach the owner unannounced.
    """
    if baseline is not None:
        return baseline
    return replace(resume, experience=[replace(entry, title="") for entry in resume.experience])


def _render_for_posting(posting: JobPosting, materials: TailoredMaterials, outbox_dir: Path, now: str) -> MaterialFiles:
    return _render(materials, outbox_folder(outbox_dir, posting, now))


def _files_for_entry(entry: BacklogEntry, outbox_dir: Path, now: str) -> MaterialFiles:
    if _files_exist(entry.files):
        return entry.files
    return _render_for_posting(entry.posting, entry.materials, outbox_dir, now)


def _rerender_pending(pending: PendingDecision, materials: TailoredMaterials, outbox_dir: Path, now: str) -> MaterialFiles:
    # Replaces the PDFs in the pick's folder: only the latest version is kept.
    if pending.files is not None:
        return _render(materials, Path(pending.files.resume_pdf).parent)
    return _render_for_posting(pending.posting, materials, outbox_dir, now)


TAILORABLE_TIERS = ("strong fit", "worth considering")


def format_nothing_cleared_message(ranked: list[ScoredPosting]) -> str:
    if all(s.relevance_tier is None for s in ranked):
        return (
            "Nothing cleared the bar today: the relevance step did not run, "
            "so no role was judged. Check the logs."
        )
    judged = sum(1 for s in ranked if s.relevance_tier is not None)
    return (
        f"Nothing cleared the bar today: none of the {judged} roles read was "
        "a strong fit or worth considering."
    )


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
    send_file_call: Callable[[str, str], None] | None = None,
    outbox_dir: Path | None = None,
    confirm_call: Callable[[list[str], str], bool | None] | None = None,
    baseline_path: Path | None = None,
    voice_samples_dir: Path | None = None,
    summary_api_call: Callable[[str, str], object] | None = None,
    facts_path: Path | None = None,
) -> None:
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

    # Only a role the relevance step judged a fit may be tailored and sent.
    top_pick = next((s for s in ranked if s.relevance_tier in TAILORABLE_TIERS), None)
    if top_pick is None:
        send_imessage(format_nothing_cleared_message(ranked), recipient, send_call)
        return
    materials = tailor_top_pick(
        top_pick, resume_archive_path, answers_archive_path,
        baseline_path or DEFAULT_BASELINE_PATH, voice_samples_dir or DEFAULT_VOICE_SAMPLES_DIR,
        resume_api_call=resume_api_call, cover_letter_api_call=cover_letter_api_call,
        answers_api_call=answers_api_call, summary_api_call=summary_api_call,
        facts_path=facts_path or DEFAULT_FACTS_PATH,
    )
    baseline = _baseline_or_none(baseline_path)

    rest = [s for s in ranked if s is not top_pick]
    queued_offers = [s for s in rest if s.relevance_tier == "strong fit"]
    # The reject cascade only ever offers "worth considering" postings --
    # never "not a fit" or unjudged ones.
    remaining_pool = [s for s in rest if s.relevance_tier == "worth considering"]

    files = _render_for_posting(top_pick.posting, materials, _resolve_outbox_dir(outbox_dir), _utc_iso(now))
    message = format_decision_message(top_pick, materials, _title_reference(baseline, materials.resume)) + format_backlog_footer(state.backlog)
    text_sent_at = send_materials_message(message, files, recipient, send_call, send_file_call, confirm_call)
    # Stamped when the text went out (not after the file sends and the delivery
    # check), so a quick reply is never older than the decision it answers.
    sent_at = _utc_iso(now) if now is not None else text_sent_at

    new_state = replace(
        state,
        pending=PendingDecision(
            posting=top_pick.posting, materials=materials,
            remaining_pool=remaining_pool, kind="top_pick", sent_at=sent_at, files=files,
        ),
        queued_offers=queued_offers,
    )
    save_state(new_state, state_path)


def _build_reply_context(pending: PendingDecision | None, backlog: list[BacklogEntry]) -> str:
    if pending is not None:
        lines = [f"Pending: {pending.posting.title} at {pending.posting.company}"]
        if pending.kind == "backlog_offer":
            lines.append(_HOLD_OPTION_CONTEXT_LINE)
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
    send_file_call: Callable[[str, str], None] | None = None,
    outbox_dir: Path | None = None,
    confirm_call: Callable[[list[str], str], bool | None] | None = None,
    baseline_path: Path | None = None,
    voice_samples_dir: Path | None = None,
    summary_api_call: Callable[[str, str], object] | None = None,
    facts_path: Path | None = None,
) -> None:
    now = _utc_iso(now)
    state = load_state(state_path)
    if state.pending is None and not state.backlog:
        return

    # Never look further back than the current pending decision's own send
    # time: a message older than that can't be a reply to it, even when
    # last_checked_at is stale (e.g. never advanced while nothing was pending).
    since = _latest_timestamp(
        state.last_checked_at, state.pending.sent_at if state.pending else None,
    ) or "1970-01-01T00:00:00+00:00"
    messages = fetch_new_messages(since, recipient, db_path=db_path, query_call=query_call)
    if not messages:
        return

    latest = messages[-1]
    outbox = _resolve_outbox_dir(outbox_dir)
    baseline = _baseline_or_none(baseline_path)
    baseline_file = baseline_path or DEFAULT_BASELINE_PATH
    voice_dir = voice_samples_dir or DEFAULT_VOICE_SAMPLES_DIR
    facts_file = facts_path or DEFAULT_FACTS_PATH
    context = _build_reply_context(state.pending, state.backlog)
    classification = classify_reply(latest["text"], context, api_call=classify_api_call)
    category = classification["category"]

    # From here on this reply counts as processed. The advanced watermark is
    # carried in `state` (every update below derives from it), and state is
    # saved even if a later step raises -- so a downstream failure can never
    # make the same reply get re-processed on the next poll. Each user
    # decision is recorded in `state` before its acknowledgment is sent; a new
    # pending decision is only recorded once the message presenting it is sent.
    state = replace(state, last_checked_at=_latest_timestamp(now, latest["date"]))
    try:
        if category == "backlog_reference":
            index = classification["backlog_index"]
            if not 0 <= index < len(state.backlog):
                # The index didn't resolve to a real entry -- treat as unrecognized.
                category = "ambiguous"

        if category == "backlog_reference":
            entry = state.backlog[index]
            if state.pending is not None:
                acknowledgment = (
                    f"Got it -- I'll come back to {entry.posting.title} at {entry.posting.company} "
                    f"once we've sorted {state.pending.posting.title}."
                )
                new_request = QueuedBacklogRequest(posting_url=entry.posting.url, requested_at=now)
                state = replace(state, queued_backlog_requests=[*state.queued_backlog_requests, new_request])
                send_imessage(acknowledgment, recipient, send_call)
            else:
                new_backlog = [e for e in state.backlog if e.posting.url != entry.posting.url]
                files = _files_for_entry(entry, outbox, now)
                send_materials_message(format_backlog_offer_message_from_entry(entry, _title_reference(baseline, entry.materials.resume)), files, recipient, send_call, send_file_call, confirm_call)
                state = replace(
                    state,
                    pending=PendingDecision(posting=entry.posting, materials=entry.materials, remaining_pool=[], kind="backlog_offer", sent_at=now, files=files),
                    backlog=new_backlog,
                )

        elif state.pending is not None:
            pending = state.pending

            if category == "hold" and pending.kind != "backlog_offer":
                # Only a backlog offer was ever offered a hold option -- never guess.
                category = "ambiguous"

            if category == "approve":
                approval = ApprovedDecision(posting=pending.posting, materials=pending.materials, approved_at=now, files=pending.files)
                state = replace(state, pending=None, approved=[*state.approved, approval])
                send_imessage(format_approval_confirmation(pending.posting), recipient, send_call)

            elif category == "hold":
                held = BacklogEntry(posting=pending.posting, materials=pending.materials, added_at=now, files=pending.files)
                backlog = [e for e in state.backlog if e.posting.url != held.posting.url]
                state = replace(state, pending=None, backlog=[*backlog, held])
                send_imessage(format_hold_confirmation(pending.posting), recipient, send_call)

            elif category == "reject":
                if pending.remaining_pool:
                    next_candidate, *rest_pool = pending.remaining_pool
                    # If tailoring fails nothing new was shown, so the rejected
                    # pick stays pending and "reply again" retries the reject.
                    materials = tailor_top_pick(
                        next_candidate, resume_archive_path, answers_archive_path, baseline_file, voice_dir,
                        summary_api_call=summary_api_call, facts_path=facts_file,
                    )
                    files = _render_for_posting(next_candidate.posting, materials, outbox, now)
                    # From here the next pick may reach the user's phone: if the
                    # send then fails, an "approve" must not land on the posting
                    # they just rejected.
                    state = replace(state, pending=None)
                    send_materials_message(
                        format_decision_message(next_candidate, materials, _title_reference(baseline, materials.resume)) + format_backlog_footer(state.backlog),
                        files, recipient, send_call, send_file_call, confirm_call,
                    )
                    state = replace(
                        state,
                        pending=PendingDecision(posting=next_candidate.posting, materials=materials, remaining_pool=rest_pool, kind="top_pick", sent_at=now, files=files),
                    )
                else:
                    state = replace(state, pending=None)
                    send_imessage(format_pool_exhausted_message(), recipient, send_call)

            elif category == "edit" and classification["edit_target"] in _EDIT_TARGET_NAMES:
                posting = pending.posting
                # Anything lasting the owner said about themselves is saved first,
                # so this revision and every later application can use it.
                saved_facts = append_confirmed_facts(facts_file, classification.get("facts", []), now)
                resume_archive = read_resume_archive(resume_archive_path, facts_file)
                answers_archive = answers_archive_path.read_text()
                materials = pending.materials
                files = pending.files
                feedback = classification["feedback"]
                target = classification["edit_target"]
                voice_samples = load_voice_samples(voice_dir)
                revised_materials = materials
                refetch_failed = False
                if target in ("resume", "materials"):
                    # Without the baseline file, the pending resume itself carries
                    # the fixed parts (identity, dates, allowed titles).
                    revised = revise_resume(
                        posting, baseline or materials.resume, resume_archive, materials.resume, feedback,
                        api_call=revise_resume_api_call,
                    )
                    revised, resume_notes = fit_resume_to_page(revised, posting, resume_archive, api_call=revise_resume_api_call)
                    letter_notes = [note for note in revised_materials.layout_notes if note.startswith("cover letter")]
                    revised_materials = replace(revised_materials, resume=revised, layout_notes=resume_notes + letter_notes)
                if target in ("cover_letter", "materials"):
                    # After the resume, so the letter is written against the revised one.
                    revised = revise_cover_letter(
                        posting, resume_archive, answers_archive, revised_materials.resume, materials.cover_letter_text,
                        feedback, voice_samples, api_call=revise_cover_letter_api_call,
                    )
                    revised, letter_notes = fit_cover_letter_to_page(
                        revised, materials.cover_letter_subject, revised_materials.resume.name, posting, voice_samples,
                        api_call=revise_cover_letter_api_call,
                    )
                    resume_notes = [note for note in revised_materials.layout_notes if not note.startswith("cover letter")]
                    revised_materials = replace(revised_materials, cover_letter_text=revised, layout_notes=resume_notes + letter_notes)
                if target == "answers":
                    from accio.applications import fetch_application_questions
                    questions = fetch_application_questions(posting)
                    if questions is None:
                        # None is a genuine fetch failure, not "zero questions" -- don't
                        # revise (that would wipe the drafted answers); keep them as-is.
                        refetch_failed = True
                        send_imessage(format_answers_refetch_failed_message(), recipient, send_call)
                    elif questions:
                        revised = revise_answers(
                            posting, questions, resume_archive, answers_archive,
                            materials.resume_text, materials.cover_letter_text,
                            materials.question_answers, feedback, api_call=revise_answers_api_call,
                        )
                        revised_materials = replace(materials, question_answers=revised)
                unchanged = (
                    revised_materials.resume == materials.resume
                    and revised_materials.cover_letter_text == materials.cover_letter_text
                    and revised_materials.question_answers == materials.question_answers
                )
                if unchanged:
                    # Never report an update that changed nothing.
                    if not refetch_failed:
                        send_imessage(format_no_change_message(saved_facts), recipient, send_call)
                else:
                    materials = with_attention_summary(revised_materials, api_call=summary_api_call)
                    files = _rerender_pending(pending, materials, outbox, now)
                    try:
                        send_materials_message(
                            format_revision_message(posting, materials, target, _title_reference(baseline, materials.resume), saved_facts),
                            files, recipient, send_call, send_file_call, confirm_call,
                        )
                    except Exception:
                        # The revision never reached the owner, and only one version is
                        # kept on disk: put back the PDFs they last saw.
                        _rerender_pending(pending, pending.materials, outbox, now)
                        raise
                state = replace(state, pending=replace(pending, materials=materials, files=files))

            else:
                send_imessage(format_clarification_message(), recipient, send_call)

            # Queued backlog requests (explicit, user-initiated) take priority over
            # queued_offers (same-day strong-fit postings the user never asked about).
            if state.pending is None and state.queued_backlog_requests:
                remaining_requests = list(state.queued_backlog_requests)
                promoted = None
                while remaining_requests and promoted is None:
                    next_request = remaining_requests.pop(0)
                    # A request whose entry vanished from the backlog since it was
                    # made is stale -- drop it and try the next one.
                    promoted = next((e for e in state.backlog if e.posting.url == next_request.posting_url), None)
                if promoted is not None:
                    new_backlog = [e for e in state.backlog if e.posting.url != promoted.posting.url]
                    files = _files_for_entry(promoted, outbox, now)
                    send_materials_message(format_backlog_offer_message_from_entry(promoted, _title_reference(baseline, promoted.materials.resume)), files, recipient, send_call, send_file_call, confirm_call)
                    state = replace(
                        state,
                        pending=PendingDecision(posting=promoted.posting, materials=promoted.materials, remaining_pool=[], kind="backlog_offer", sent_at=now, files=files),
                        backlog=new_backlog, queued_backlog_requests=remaining_requests,
                    )
                else:
                    # Every queued request was stale -- fall through to queued_offers below.
                    state = replace(state, queued_backlog_requests=[])

            if state.pending is None and state.queued_offers:
                next_offer, *rest = state.queued_offers
                offer_materials = tailor_top_pick(
                    next_offer, resume_archive_path, answers_archive_path, baseline_file, voice_dir,
                    resume_api_call=promote_resume_api_call, cover_letter_api_call=promote_cover_letter_api_call,
                    answers_api_call=promote_answers_api_call, summary_api_call=summary_api_call,
                    facts_path=facts_file,
                )
                files = _render_for_posting(next_offer.posting, offer_materials, outbox, now)
                send_materials_message(format_backlog_offer_message(next_offer, offer_materials, _title_reference(baseline, offer_materials.resume)), files, recipient, send_call, send_file_call, confirm_call)
                state = replace(
                    state,
                    pending=PendingDecision(posting=next_offer.posting, materials=offer_materials, remaining_pool=[], kind="backlog_offer", sent_at=now, files=files),
                    queued_offers=rest,
                )

        # else: nothing pending and nothing actionable -- stay quiet (but still
        # save below, so the watermark moves past this message).
    except Exception:
        logger.exception("Failed while acting on a reply; saving state with the watermark advanced.")
        try:
            send_imessage(format_processing_failed_message(), recipient, send_call)
        except Exception:
            logger.exception("Could not send the failure notice either.")
        save_state(state, state_path)
        raise

    save_state(state, state_path)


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
    parser.add_argument("--baseline", type=Path, default=None, help="Your current resume as data (default: data/baseline-resume.json)")
    parser.add_argument("--voice-samples", type=Path, default=None, help="Folder of your own writing (default: data/voice-samples)")
    parser.add_argument("--facts", type=Path, default=None, help="Facts you have confirmed in replies (default: data/confirmed-facts.md)")
    parser.add_argument(
        "--outbox", type=Path, default=None,
        help="Folder for outgoing PDFs (default: ~/Pictures/accio-outbox; Messages only delivers from under ~/Pictures)",
    )
    args = parser.parse_args()

    recipient = os.environ.get("ACCIO_RECIPIENT_HANDLE")
    if not recipient:
        print("ACCIO_RECIPIENT_HANDLE is not set (add it to .env)", file=sys.stderr)
        raise SystemExit(1)

    if args.action == "send":
        run_send_step(
            args.targets, args.log, args.profile, args.resume_archive, args.answers_archive,
            args.state, recipient, outbox_dir=args.outbox,
            baseline_path=args.baseline, voice_samples_dir=args.voice_samples, facts_path=args.facts,
        )
    else:
        run_check_replies_step(
            args.state, args.resume_archive, args.answers_archive, recipient, outbox_dir=args.outbox,
            baseline_path=args.baseline, voice_samples_dir=args.voice_samples, facts_path=args.facts,
        )


if __name__ == "__main__":
    main()
