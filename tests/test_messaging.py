import json
import logging
import sys
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

import accio.messaging as messaging
from accio import messaging as messaging_module
from accio.messaging import (
    _applescript_string_literal,
    build_classification_prompt,
    classify_reply,
    fetch_new_messages,
    format_approval_confirmation,
    format_backlog_footer,
    format_backlog_offer_message,
    format_backlog_offer_message_from_entry,
    format_clarification_message,
    format_decision_message,
    format_pool_exhausted_message,
    format_revision_message,
    parse_classification,
    send_imessage,
)
from accio.messaging import _default_send_call as _original_default_send_call
from accio.messaging import _default_query_call as _original_default_query_call
from accio.messaging import _default_send_file_call as _original_default_send_file_call
from accio.messaging import (
    _default_attachment_status_call as _original_default_attachment_status_call,
)
from accio.messaging import (
    _default_classification_api_call as _original_default_classification_api_call,
)
from accio.messaging_state import (
    BacklogEntry,
    MessagingState,
    PendingDecision,
    QueuedBacklogRequest,
    load_state,
    save_state,
)
from accio.models import JobPosting
from accio.pdf_render import MaterialFiles
from accio.scoring import ScoredPosting
from accio.resume_model import ResumeDocument, ResumeEntry, SkillLine, resume_to_dict
from accio.tailoring import TailoredMaterials


def _no_confirm(*args, **kwargs):
    return None


def _posting(title: str = "Solutions Architect") -> JobPosting:
    return JobPosting(
        source="greenhouse", company="Anthropic", title=title,
        department="Solutions", location="London",
        url="https://example.com/1", posted_date=date(2026, 11, 26),
    )


class _FakeTextBlock:
    def __init__(self, text: str):
        self.type = "text"
        self.text = text


class _FakeTextResponse:
    def __init__(self, text: str, stop_reason: str = "end_turn"):
        self.content = [_FakeTextBlock(text)]
        self.stop_reason = stop_reason


def _must_not_be_called(*args, **kwargs):
    raise AssertionError("should not be called")


def _resume_doc(body: str = "resume") -> ResumeDocument:
    return ResumeDocument(
        name="Jane Doe", link="https://example.com/in/jane", contact=["jane@example.com"],
        tldr="Summary.", skills=[SkillLine("Skills", "python")],
        experience=[
            ResumeEntry("Acme", "Analytics Lead", ["Analytics Lead", "Solutions Lead"], ["2024 — Present"], [body]),
            ResumeEntry("Beta", "Analyst", ["Analyst"], ["2020 — 2024"], ["Did a thing"]),
        ],
        education=[ResumeEntry("Example University", "BSc", ["BSc"], ["2018"], [])],
    )


def _tm(resume_text="resume", cover_letter_text="letter", question_answers=None, summary="", notes=None) -> TailoredMaterials:
    """Materials whose resume carries `resume_text` as its first bullet."""
    return TailoredMaterials(
        resume=_resume_doc(resume_text), cover_letter_subject="Subject: Application",
        cover_letter_text=cover_letter_text, question_answers=question_answers or [],
        attention_summary=summary, layout_notes=notes or [],
    )


def _materials() -> TailoredMaterials:
    return _tm(
        resume_text="resume", cover_letter_text="letter",
        question_answers=[("Why us?", "Because...")],
    )


def test_applescript_string_literal_escapes_quotes_and_backslashes():
    result = _applescript_string_literal('Say "hi" \\ bye')

    assert result == '"Say \\"hi\\" \\\\ bye"'


def test_applescript_string_literal_escapes_backslash_before_quote():
    # A naive implementation that escapes quotes before backslashes would
    # double-escape the backslash introduced by the quote-escaping step.
    result = _applescript_string_literal('\\"')

    assert result == '"\\\\\\""'


def test_applescript_string_literal_handles_empty_string():
    result = _applescript_string_literal("")

    assert result == '""'


def test_applescript_string_literal_joins_multiline_text_with_return():
    result = _applescript_string_literal("line one\nline two")

    assert result == '"line one" & return & "line two"'


def test_applescript_string_literal_handles_quotes_and_newlines_together():
    result = _applescript_string_literal('say "hi"\nbye \\ now')

    assert result == '"say \\"hi\\"" & return & "bye \\\\ now"'


def test_send_imessage_calls_injected_send_call_with_text_and_recipient():
    captured = []

    def fake_send_call(text, recipient):
        captured.append((text, recipient))

    send_imessage("Hello", "user@example.com", send_call=fake_send_call)

    assert captured == [("Hello", "user@example.com")]


def test_send_imessage_defaults_to_default_send_call(monkeypatch):
    captured = []
    monkeypatch.setattr(
        messaging,
        "_default_send_call",
        lambda text, recipient: captured.append((text, recipient)),
    )

    send_imessage("Hello", "user@example.com")

    assert captured == [("Hello", "user@example.com")]


def test_default_send_call_invokes_osascript_with_script_containing_recipient_and_text(
    monkeypatch,
):
    captured_calls = []

    def fake_run(args, **kwargs):
        captured_calls.append((args, kwargs))

        class FakeResult:
            returncode = 0

        return FakeResult()

    monkeypatch.setattr(messaging.subprocess, "run", fake_run)

    _original_default_send_call('Say "hi"', "user@example.com")

    assert len(captured_calls) == 1
    args, kwargs = captured_calls[0]
    assert args[0] == "osascript"
    assert args[1] == "-e"
    script = args[2]
    assert 'tell application "Messages"' in script
    assert 'set targetBuddy to "user@example.com"' in script
    assert '\\"hi\\"' in script
    assert kwargs.get("check") is True


def test_fetch_new_messages_converts_rows_to_dicts(tmp_path):
    # Mac absolute time: nanoseconds since 2001-01-01T00:00:00 UTC. This value
    # corresponds to 2026-11-29T09:05:00 UTC -- computed as
    # int((datetime(2026, 11, 29, 9, 5, 0) - datetime(2001, 1, 1)).total_seconds() * 1e9)
    fake_rows = [("yes, looks good", None, 817635900000000000)]

    def fake_query_call(db_path, recipient):
        return fake_rows

    messages = fetch_new_messages(
        since="2026-11-29T00:00:00+00:00", recipient="user@example.com",
        query_call=fake_query_call, db_path=tmp_path / "chat.db",
    )

    assert messages == [{"text": "yes, looks good", "date": "2026-11-29T09:05:00+00:00"}]


def test_fetch_new_messages_passes_recipient_to_query_call():
    seen = []

    def fake_query_call(db_path, recipient):
        seen.append(recipient)
        return []

    fetch_new_messages(
        since="2026-11-29T00:00:00+00:00", recipient="user@example.com",
        query_call=fake_query_call, db_path="unused",
    )

    assert seen == ["user@example.com"]


def test_fetch_new_messages_treats_naive_since_as_utc():
    # A naive `since` (e.g. a pre-fix state file) is interpreted as UTC, the
    # same frame chat.db's timestamps decode to -- never as local wall time.
    messages = fetch_new_messages(
        since="2026-11-29T09:04:59", recipient="user@example.com",
        query_call=lambda db_path, recipient: [("hi", None, 817635900000000000)], db_path="unused",
    )

    assert messages == [{"text": "hi", "date": "2026-11-29T09:05:00+00:00"}]


def test_fetch_new_messages_compares_non_utc_offsets_correctly():
    # 10:04:59+01:00 is 09:04:59 UTC, one second before the 09:05:00 UTC message.
    messages = fetch_new_messages(
        since="2026-11-29T10:04:59+01:00", recipient="user@example.com",
        query_call=lambda db_path, recipient: [("hi", None, 817635900000000000)], db_path="unused",
    )

    assert [m["text"] for m in messages] == ["hi"]


def test_fetch_new_messages_skips_rows_with_no_text_and_logs_a_warning(caplog):
    def fake_query_call(db_path, recipient):
        return [
            ("first", None, 817635900000000000),
            (None, None, 817635901000000000),  # attributedBody-only row, undecodable
            ("", None, 817635902000000000),
        ]

    with caplog.at_level(logging.WARNING):
        messages = fetch_new_messages(
            since="2026-11-29T00:00:00+00:00", recipient="user@example.com",
            query_call=fake_query_call, db_path="unused",
        )

    assert messages == [{"text": "first", "date": "2026-11-29T09:05:00+00:00"}]
    assert any("2" in r.message and "skipped" in r.message.lower() for r in caplog.records)


def _attributed_body_blob(text: str) -> bytes:
    # Minimal shape of a typedstream-encoded NSAttributedString as stored in
    # chat.db's attributedBody: ... NSString, class-info bytes, '+', length, UTF-8.
    encoded = text.encode("utf-8")
    if len(encoded) < 0x80:
        length = bytes([len(encoded)])
    else:
        length = b"\x81" + len(encoded).to_bytes(2, "little")
    return (
        b"\x04\x0bstreamtyped\x81\xe8\x03\x84\x01@\x84\x84\x84\x12NSAttributedString\x00"
        b"\x84\x84\x08NSObject\x00\x85\x92\x84\x84\x84\x08NSString\x01\x94\x84\x01+"
        + length + encoded + b"\x86\x84\x02iI\x01"
    )


def test_fetch_new_messages_falls_back_to_attributed_body_when_text_is_null():
    messages = fetch_new_messages(
        since="2026-11-29T00:00:00+00:00", recipient="user@example.com",
        query_call=lambda db_path, recipient: [(None, _attributed_body_blob("looks good ✅"), 817635900000000000)],
        db_path="unused",
    )

    assert messages == [{"text": "looks good ✅", "date": "2026-11-29T09:05:00+00:00"}]


def test_decode_attributed_body_handles_long_text_and_garbage():
    long_text = "x" * 300
    assert messaging._decode_attributed_body(_attributed_body_blob(long_text)) == long_text
    assert messaging._decode_attributed_body(None) is None
    assert messaging._decode_attributed_body(b"") is None
    assert messaging._decode_attributed_body(b"no marker here") is None
    assert messaging._decode_attributed_body(b"NSString\x01\x94\x84\x01+\x81") is None  # truncated length
    assert messaging._decode_attributed_body(b"NSString\x01\x94\x84\x01+\x05ab") is None  # truncated body


def test_fetch_new_messages_returns_empty_list_when_no_rows():
    messages = fetch_new_messages(
        since="2026-11-29T00:00:00+00:00", recipient="user@example.com",
        query_call=lambda db_path, recipient: [], db_path="unused",
    )

    assert messages == []


def test_fetch_new_messages_filters_out_rows_at_or_before_since():
    # Row exactly at `since` and one before it should both be excluded;
    # only the strictly-newer row should be returned.
    since_ns = 817635900000000000  # 2026-11-29T09:05:00 UTC
    at_since_row = ("at since", None, since_ns)
    before_since_row = ("before since", None, since_ns - 1_000_000_000)  # 1s earlier
    after_since_row = ("after since", None, since_ns + 1_000_000_000)  # 1s later

    def fake_query_call(db_path, recipient):
        return [before_since_row, at_since_row, after_since_row]

    messages = fetch_new_messages(
        since="2026-11-29T09:05:00+00:00", recipient="user@example.com",
        query_call=fake_query_call, db_path="unused",
    )

    assert messages == [{"text": "after since", "date": "2026-11-29T09:05:01+00:00"}]


def test_fetch_new_messages_defaults_to_chat_db_under_home_and_default_query_call(monkeypatch):
    captured = []

    def fake_default_query_call(db_path, recipient):
        captured.append((db_path, recipient))
        return []

    monkeypatch.setattr(messaging, "_default_query_call", fake_default_query_call)

    fetch_new_messages(since="2026-11-29T00:00:00+00:00", recipient="user@example.com")

    assert captured == [(messaging.Path.home() / "Library" / "Messages" / "chat.db", "user@example.com")]


def test_default_query_call_opens_db_readonly_and_filters_to_recipient_1to1_chat(monkeypatch, tmp_path):
    captured_calls = []

    class FakeCursor:
        def fetchall(self):
            return [("hi", None, 817635900000000000)]

    class FakeConnection:
        def execute(self, sql, params=()):
            captured_calls.append((sql, params))
            return FakeCursor()

        def close(self):
            captured_calls.append("closed")

    def fake_connect(uri_str, uri):
        captured_calls.append((uri_str, uri))
        return FakeConnection()

    monkeypatch.setattr(messaging.sqlite3, "connect", fake_connect)

    db_path = tmp_path / "chat.db"
    rows = _original_default_query_call(db_path, "user@example.com")

    assert rows == [("hi", None, 817635900000000000)]
    assert captured_calls[0] == (f"file:{db_path}?mode=ro", True)
    sql, params = captured_calls[1]
    assert "FROM message" in sql
    assert "attributedBody" in sql
    assert "is_from_me = 0" in sql
    assert "JOIN handle" in sql
    assert "JOIN chat_message_join" in sql
    assert "JOIN chat " in sql
    assert "chat.style = 45" in sql  # 45 = 1:1 conversation (43 = group)
    assert "handle.id" in sql and "?" in sql
    assert "user@example.com" not in sql  # bound as a parameter, never interpolated
    assert params == ("user@example.com",)
    assert "ORDER BY message.date ASC" in sql
    assert captured_calls[-1] == "closed"


def test_default_query_call_sql_only_returns_inbound_1to1_messages_from_recipient(tmp_path):
    # Runs the real SQL against a throwaway SQLite file holding the relevant
    # slice of chat.db's schema (never the real ~/Library/Messages/chat.db).
    import sqlite3

    db_path = tmp_path / "fake_chat.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE handle (ROWID INTEGER PRIMARY KEY, id TEXT);
        CREATE TABLE chat (ROWID INTEGER PRIMARY KEY, chat_identifier TEXT, style INTEGER);
        CREATE TABLE message (ROWID INTEGER PRIMARY KEY, text TEXT, attributedBody BLOB,
                              date INTEGER, is_from_me INTEGER, handle_id INTEGER);
        CREATE TABLE chat_message_join (chat_id INTEGER, message_id INTEGER);
        INSERT INTO handle VALUES (1, 'User@Example.com'), (2, '+15550000000');
        INSERT INTO chat VALUES (10, 'User@Example.com', 45), (11, 'chat123', 43), (12, '+15550000000', 45);
        INSERT INTO message VALUES
            (100, 'from user 1:1', NULL, 3, 0, 1),
            (101, 'from user in group', NULL, 2, 0, 1),
            (102, 'from stranger', NULL, 4, 0, 2),
            (103, 'sent by accio', NULL, 5, 1, 1),
            (104, 'earlier from user 1:1', NULL, 1, 0, 1);
        INSERT INTO chat_message_join VALUES (10, 100), (11, 101), (12, 102), (10, 103), (10, 104);
        """
    )
    conn.commit()
    conn.close()

    rows = _original_default_query_call(db_path, "user@example.com")

    assert rows == [("earlier from user 1:1", None, 1), ("from user 1:1", None, 3)]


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

    assert result == {"category": "edit", "edit_target": "cover_letter", "feedback": "make it shorter", "backlog_index": -1, "facts": []}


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

    assert result == {"category": "backlog_reference", "edit_target": "", "feedback": "", "backlog_index": 1, "facts": []}


def test_parse_classification_raises_when_no_tool_use_block():
    response = _FakeToolResponse(content=[], stop_reason="end_turn")

    with pytest.raises(ValueError, match="No tool_use block"):
        parse_classification(response)


def test_classify_reply_normalizes_fields_irrelevant_to_category():
    def fake_api_call(system, prompt):
        return _FakeToolResponse(content=[
            _FakeToolUseBlock({"category": "approve", "edit_target": "resume", "feedback": "some stray text", "backlog_index": 3})
        ])

    result = classify_reply("yes", "Pending: Role at Co", api_call=fake_api_call)

    assert result == {"category": "approve", "edit_target": "", "feedback": "", "backlog_index": -1, "facts": []}


def test_default_classification_api_call_uses_auto_tool_choice_and_strict_tool(monkeypatch):
    """Forced tool_choice 400s on this model family. Uses a fake `anthropic`
    module, so no network is touched."""
    import sys
    import types

    captured = {}

    class _FakeMessages:
        def create(self, **kwargs):
            captured.update(kwargs)
            return "response"

    class _FakeClient:
        messages = _FakeMessages()

    fake_anthropic = types.ModuleType("anthropic")
    fake_anthropic.Anthropic = lambda: _FakeClient()
    monkeypatch.setitem(sys.modules, "anthropic", fake_anthropic)

    assert _original_default_classification_api_call("System.", "Prompt.") == "response"
    assert captured["tool_choice"] == {"type": "auto"}
    assert captured["tools"] == [messaging.CLASSIFICATION_TOOL]
    assert captured["system"] == "System."


def test_classification_tool_is_strict_with_no_additional_properties():
    assert messaging.CLASSIFICATION_TOOL["strict"] is True
    assert messaging.CLASSIFICATION_TOOL["input_schema"]["additionalProperties"] is False


def test_classify_reply_raises_on_api_call_failure():
    def failing_api_call(system, prompt):
        raise RuntimeError("simulated failure")

    with pytest.raises(RuntimeError):
        classify_reply("yes", "Pending: Role at Co", api_call=failing_api_call)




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
        send_file_call=lambda path, recipient: None, confirm_call=_no_confirm,
    )

    assert len(captured_sends) == 1
    assert "Top Pick" in captured_sends[0][0]
    assert captured_sends[0][1] == "user@example.com"

    state = load_state(state_path)
    assert state.pending.posting.title == "Top Pick"
    assert state.pending.kind == "top_pick"
    assert state.pending.sent_at == "2026-11-29T09:00:00+00:00"  # normalized to aware UTC
    assert [s.posting.title for s in state.pending.remaining_pool] == ["Second"]
    assert state.queued_offers == []


def test_run_send_step_separates_strong_fit_postings_into_queued_offers(tmp_path, monkeypatch):
    state_path = tmp_path / "state.json"

    def fake_run_pipeline(*args, **kwargs):
        return [
            ScoredPosting(posting=_posting("Top Pick"), score=16.0, reasons=[], relevance_tier="strong fit"),
            ScoredPosting(posting=_posting("Another Strong Fit"), score=15.0, reasons=[], relevance_tier="strong fit"),
            ScoredPosting(posting=_posting("Worth Considering"), score=10.0, reasons=[], relevance_tier="worth considering"),
            ScoredPosting(posting=_posting("Not A Fit"), score=9.0, reasons=[], relevance_tier="not a fit"),
            ScoredPosting(posting=_posting("Also Worth Considering"), score=8.0, reasons=[], relevance_tier="worth considering"),
            ScoredPosting(posting=_posting("Unjudged"), score=7.0, reasons=[], relevance_tier=None),
        ]

    monkeypatch.setattr(messaging_module, "run_pipeline", fake_run_pipeline)
    monkeypatch.setattr(messaging_module, "tailor_top_pick", lambda *a, **k: _materials())

    messaging_module.run_send_step(
        tmp_path / "targets.yaml", tmp_path / "log.csv", tmp_path / "profile.md",
        tmp_path / "resume.md", tmp_path / "answers.md", state_path, "user@example.com",
        send_call=lambda text, recipient: None, now="2026-11-29T09:00:00",
        send_file_call=lambda path, recipient: None, confirm_call=_no_confirm,
    )

    state = load_state(state_path)
    assert [s.posting.title for s in state.queued_offers] == ["Another Strong Fit"]
    # Only "worth considering" feeds the reject cascade -- "not a fit" and
    # unjudged postings are never offered.
    assert [s.posting.title for s in state.pending.remaining_pool] == ["Worth Considering", "Also Worth Considering"]


def test_run_send_step_preserves_backlog_requests_and_approved_history(tmp_path, monkeypatch):
    from accio.messaging_state import ApprovedDecision

    state_path = tmp_path / "state.json"
    approved = ApprovedDecision(posting=_posting("Old Approval"), materials=_materials(), approved_at="2026-11-28T10:00:00+00:00")
    save_state(MessagingState(pending=None, backlog=[], queued_offers=[], last_checked_at=None, approved=[approved]), state_path)

    monkeypatch.setattr(
        messaging_module, "run_pipeline",
        lambda *a, **k: [ScoredPosting(posting=_posting("Top Pick"), score=16.0, reasons=[], relevance_tier="strong fit")],
    )
    monkeypatch.setattr(messaging_module, "tailor_top_pick", lambda *a, **k: _materials())

    messaging_module.run_send_step(
        tmp_path / "targets.yaml", tmp_path / "log.csv", tmp_path / "profile.md",
        tmp_path / "resume.md", tmp_path / "answers.md", state_path, "user@example.com",
        send_call=lambda text, recipient: None, now="2026-11-29T09:00:00",
        send_file_call=lambda path, recipient: None, confirm_call=_no_confirm,
    )

    assert load_state(state_path).approved == [approved]


def test_run_send_step_default_now_is_timezone_aware_utc(tmp_path, monkeypatch):
    from datetime import datetime, timezone

    state_path = tmp_path / "state.json"
    monkeypatch.setattr(
        messaging_module, "run_pipeline",
        lambda *a, **k: [ScoredPosting(posting=_posting("Top Pick"), score=16.0, reasons=[], relevance_tier="strong fit")],
    )
    monkeypatch.setattr(messaging_module, "tailor_top_pick", lambda *a, **k: _materials())

    before = datetime.now(timezone.utc)
    messaging_module.run_send_step(
        tmp_path / "targets.yaml", tmp_path / "log.csv", tmp_path / "profile.md",
        tmp_path / "resume.md", tmp_path / "answers.md", state_path, "user@example.com",
        send_call=lambda text, recipient: None,
        send_file_call=lambda path, recipient: None, confirm_call=_no_confirm,
    )
    after = datetime.now(timezone.utc)

    sent_at = datetime.fromisoformat(load_state(state_path).pending.sent_at)
    assert sent_at.utcoffset().total_seconds() == 0
    assert before <= sent_at <= after


def test_run_send_step_does_not_resend_when_a_decision_is_already_pending(tmp_path, monkeypatch, caplog):
    state_path = tmp_path / "state.json"
    existing_pending = PendingDecision(
        posting=_posting("Already Pending"), materials=_materials(),
        remaining_pool=[], kind="top_pick", sent_at="2026-11-28T09:00:00",
    )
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
            send_file_call=lambda path, recipient: None, confirm_call=_no_confirm,
        )

    assert called["run_pipeline"] is False
    assert any("pending" in record.message.lower() for record in caplog.records)

    state = load_state(state_path)
    assert state.pending.posting.title == "Already Pending"


def _run_send_step_with(tmp_path, monkeypatch, ranked):
    """Run the send step on a fixed ranked list; returns (texts sent, titles
    tailored, files sent, state path)."""
    state_path = tmp_path / "state.json"
    texts, tailored, files = [], [], []

    def fake_tailor(scored, *args, **kwargs):
        tailored.append(scored.posting.title)
        return _materials()

    monkeypatch.setattr(messaging_module, "run_pipeline", lambda *a, **k: ranked)
    monkeypatch.setattr(messaging_module, "tailor_top_pick", fake_tailor)

    messaging_module.run_send_step(
        tmp_path / "targets.yaml", tmp_path / "log.csv", tmp_path / "profile.md",
        tmp_path / "resume.md", tmp_path / "answers.md", state_path, "user@example.com",
        send_call=lambda text, recipient: texts.append(text), now="2026-11-29T09:00:00",
        send_file_call=lambda path, recipient: files.append(path), confirm_call=_no_confirm,
    )
    return texts, tailored, files, state_path


def test_run_send_step_skips_a_top_ranked_not_a_fit_for_a_worth_considering(tmp_path, monkeypatch):
    ranked = [
        ScoredPosting(posting=_posting("Not A Fit"), score=20.0, reasons=[], relevance_tier="not a fit"),
        ScoredPosting(posting=_posting("Worth Considering"), score=12.0, reasons=[], relevance_tier="worth considering"),
        ScoredPosting(posting=_posting("Unjudged"), score=11.0, reasons=[], relevance_tier=None),
        ScoredPosting(posting=_posting("Also Worth"), score=10.0, reasons=[], relevance_tier="worth considering"),
    ]

    texts, tailored, _files, state_path = _run_send_step_with(tmp_path, monkeypatch, ranked)

    assert tailored == ["Worth Considering"]
    assert "Worth Considering" in texts[0]
    state = load_state(state_path)
    assert state.pending.posting.title == "Worth Considering"
    assert [s.posting.title for s in state.pending.remaining_pool] == ["Also Worth"]
    assert state.queued_offers == []


def test_run_send_step_sends_one_short_text_when_nothing_clears_the_bar(tmp_path, monkeypatch):
    ranked = [
        ScoredPosting(posting=_posting("Not A Fit"), score=20.0, reasons=[], relevance_tier="not a fit"),
        ScoredPosting(posting=_posting("Unjudged"), score=11.0, reasons=[], relevance_tier=None),
    ]

    texts, tailored, files, state_path = _run_send_step_with(tmp_path, monkeypatch, ranked)

    assert tailored == []
    assert files == []
    assert len(texts) == 1
    assert "nothing cleared the bar" in texts[0].lower()
    assert "did not run" not in texts[0]
    assert load_state(state_path).pending is None


def test_run_send_step_says_relevance_did_not_run_when_everything_is_unjudged(tmp_path, monkeypatch):
    ranked = [
        ScoredPosting(posting=_posting("Unjudged A"), score=20.0, reasons=[], relevance_tier=None),
        ScoredPosting(posting=_posting("Unjudged B"), score=11.0, reasons=[], relevance_tier=None),
    ]

    texts, tailored, files, state_path = _run_send_step_with(tmp_path, monkeypatch, ranked)

    assert tailored == []
    assert files == []
    assert len(texts) == 1
    assert "nothing cleared the bar" in texts[0].lower()
    assert "relevance step did not run" in texts[0]
    assert load_state(state_path).pending is None


def test_run_check_replies_step_exits_cleanly_when_no_new_messages(tmp_path, monkeypatch):
    state_path = tmp_path / "state.json"
    pending = PendingDecision(posting=_posting(), materials=_materials(), remaining_pool=[], kind="top_pick", sent_at="2026-11-29T09:00:00")
    save_state(MessagingState(pending=pending, backlog=[], queued_offers=[], last_checked_at=None), state_path)

    messaging_module.run_check_replies_step(
        state_path, tmp_path / "resume.md", tmp_path / "answers.md", "user@example.com",
        query_call=lambda db_path, recipient: [],
        send_call=lambda text, recipient: (_ for _ in ()).throw(AssertionError("should not send")),
        send_file_call=lambda path, recipient: None, confirm_call=_no_confirm,
    )

    state = load_state(state_path)
    assert state.pending.posting.title == _posting().title  # unchanged


def test_run_check_replies_step_exits_cleanly_when_nothing_pending(tmp_path):
    state_path = tmp_path / "state.json"  # file doesn't exist -> empty state, pending=None

    messaging_module.run_check_replies_step(
        state_path, tmp_path / "resume.md", tmp_path / "answers.md", "user@example.com",
        query_call=lambda db_path, recipient: [("yes", None, 819233100000000000)],
        send_call=lambda text, recipient: (_ for _ in ()).throw(AssertionError("should not send")),
        send_file_call=lambda path, recipient: None, confirm_call=_no_confirm,
    )

    assert load_state(state_path).pending is None


def test_run_check_replies_step_approves_and_promotes_queued_offer(tmp_path, monkeypatch):
    state_path = tmp_path / "state.json"
    pending = PendingDecision(posting=_posting("Top Pick"), materials=_materials(), remaining_pool=[], kind="top_pick", sent_at="2026-11-29T09:00:00")
    queued = ScoredPosting(posting=_posting("Queued Role"), score=15.0, reasons=[], relevance_tier="strong fit")
    save_state(MessagingState(pending=pending, backlog=[], queued_offers=[queued], last_checked_at=None), state_path)

    sends = []
    monkeypatch.setattr(
        messaging_module, "classify_reply",
        lambda text, context, api_call=None: {"category": "approve", "edit_target": "", "feedback": "", "backlog_index": -1},
    )
    monkeypatch.setattr(messaging_module, "tailor_top_pick", lambda *a, **k: _materials())

    messaging_module.run_check_replies_step(
        state_path, tmp_path / "resume.md", tmp_path / "answers.md", "user@example.com",
        query_call=lambda db_path, recipient: [("yes", None, 819319500000000000)],
        send_call=lambda text, recipient: sends.append(text),
        send_file_call=lambda path, recipient: None, confirm_call=_no_confirm,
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
    save_state(MessagingState(pending=pending, backlog=[], queued_offers=[], last_checked_at=None), state_path)

    sends = []
    monkeypatch.setattr(
        messaging_module, "classify_reply",
        lambda text, context, api_call=None: {"category": "reject", "edit_target": "", "feedback": "", "backlog_index": -1},
    )
    monkeypatch.setattr(messaging_module, "tailor_top_pick", lambda *a, **k: _materials())

    messaging_module.run_check_replies_step(
        state_path, tmp_path / "resume.md", tmp_path / "answers.md", "user@example.com",
        query_call=lambda db_path, recipient: [("no", None, 819319500000000000)],
        send_call=lambda text, recipient: sends.append(text),
        send_file_call=lambda path, recipient: None, confirm_call=_no_confirm,
        now="2026-11-29T10:00:00",
    )

    assert any("Next Candidate" in s for s in sends)
    state = load_state(state_path)
    assert state.pending.posting.title == "Next Candidate"
    assert state.pending.remaining_pool == []


def test_run_check_replies_step_rejects_last_candidate_and_clears_pending(tmp_path, monkeypatch):
    state_path = tmp_path / "state.json"
    pending = PendingDecision(posting=_posting("Top Pick"), materials=_materials(), remaining_pool=[], kind="top_pick", sent_at="2026-11-29T09:00:00")
    save_state(MessagingState(pending=pending, backlog=[], queued_offers=[], last_checked_at=None), state_path)

    sends = []
    monkeypatch.setattr(
        messaging_module, "classify_reply",
        lambda text, context, api_call=None: {"category": "reject", "edit_target": "", "feedback": "", "backlog_index": -1},
    )

    messaging_module.run_check_replies_step(
        state_path, tmp_path / "resume.md", tmp_path / "answers.md", "user@example.com",
        query_call=lambda db_path, recipient: [("no", None, 819319500000000000)],
        send_call=lambda text, recipient: sends.append(text),
        send_file_call=lambda path, recipient: None, confirm_call=_no_confirm,
        now="2026-11-29T10:00:00",
    )

    assert any("Nothing cleared" in s for s in sends)
    assert load_state(state_path).pending is None


def test_run_check_replies_step_edits_cover_letter_and_keeps_pending(tmp_path, monkeypatch):
    state_path = tmp_path / "state.json"
    pending = PendingDecision(posting=_posting("Top Pick"), materials=_materials(), remaining_pool=[], kind="top_pick", sent_at="2026-11-29T09:00:00")
    save_state(MessagingState(pending=pending, backlog=[], queued_offers=[], last_checked_at=None), state_path)

    sends = []
    monkeypatch.setattr(
        messaging_module, "classify_reply",
        lambda text, context, api_call=None: {"category": "edit", "edit_target": "cover_letter", "feedback": "shorter", "backlog_index": -1},
    )
    monkeypatch.setattr(messaging_module, "revise_cover_letter", lambda *a, **k: "REVISED LETTER")
    (tmp_path / "resume.md").write_text("resume archive")
    (tmp_path / "answers.md").write_text("answers archive")

    messaging_module.run_check_replies_step(
        state_path, tmp_path / "resume.md", tmp_path / "answers.md", "user@example.com",
        query_call=lambda db_path, recipient: [("shorter please", None, 819319500000000000)],
        send_call=lambda text, recipient: sends.append(text),
        send_file_call=lambda path, recipient: None, confirm_call=_no_confirm,
        now="2026-11-29T10:00:00",
    )

    assert any(s.startswith("Updated cover letter for ") for s in sends)
    state = load_state(state_path)
    assert state.pending.materials.cover_letter_text == "REVISED LETTER"
    assert state.pending.posting.title == "Top Pick"  # still the same posting pending


def test_run_check_replies_step_sends_clarification_for_ambiguous_reply(tmp_path, monkeypatch):
    state_path = tmp_path / "state.json"
    pending = PendingDecision(posting=_posting("Top Pick"), materials=_materials(), remaining_pool=[], kind="top_pick", sent_at="2026-11-29T09:00:00")
    save_state(MessagingState(pending=pending, backlog=[], queued_offers=[], last_checked_at=None), state_path)

    sends = []
    monkeypatch.setattr(
        messaging_module, "classify_reply",
        lambda text, context, api_call=None: {"category": "ambiguous", "edit_target": "", "feedback": "", "backlog_index": -1},
    )

    messaging_module.run_check_replies_step(
        state_path, tmp_path / "resume.md", tmp_path / "answers.md", "user@example.com",
        query_call=lambda db_path, recipient: [("maybe?", None, 819319500000000000)],
        send_call=lambda text, recipient: sends.append(text),
        send_file_call=lambda path, recipient: None, confirm_call=_no_confirm,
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
    save_state(MessagingState(pending=pending, backlog=[], queued_offers=[], last_checked_at=None), state_path)

    sends = []
    monkeypatch.setattr(
        messaging_module, "classify_reply",
        lambda text, context, api_call=None: {"category": "edit", "edit_target": "", "feedback": "make it better", "backlog_index": -1},
    )

    messaging_module.run_check_replies_step(
        state_path, tmp_path / "resume.md", tmp_path / "answers.md", "user@example.com",
        query_call=lambda db_path, recipient: [("make it better", None, 819319500000000000)],
        send_call=lambda text, recipient: sends.append(text),
        send_file_call=lambda path, recipient: None, confirm_call=_no_confirm,
        now="2026-11-29T10:00:00",
    )

    assert any("clarify" in s.lower() for s in sends)
    state = load_state(state_path)
    assert state.pending.materials == _materials()  # unchanged -- nothing was revised




def test_run_check_replies_step_queues_backlog_reference_while_pending(tmp_path, monkeypatch):
    state_path = tmp_path / "state.json"
    pending = PendingDecision(posting=_posting("Databricks Role"), materials=_materials(), remaining_pool=[], kind="top_pick", sent_at="2026-11-29T09:00:00")
    backlog_entry = BacklogEntry(posting=_posting("Palantir Role"), materials=_materials(), added_at="2026-11-28T09:00:00")
    save_state(MessagingState(pending=pending, backlog=[backlog_entry], queued_offers=[], last_checked_at=None), state_path)

    sends = []
    monkeypatch.setattr(
        messaging_module, "classify_reply",
        lambda text, context, api_call=None: {"category": "backlog_reference", "edit_target": "", "feedback": "", "backlog_index": 0},
    )

    messaging_module.run_check_replies_step(
        state_path, tmp_path / "resume.md", tmp_path / "answers.md", "user@example.com",
        query_call=lambda db_path, recipient: [("go ahead and submit the Palantir one", None, 819319500000000000)],
        send_call=lambda text, recipient: sends.append(text),
        send_file_call=lambda path, recipient: None, confirm_call=_no_confirm,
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
        query_call=lambda db_path, recipient: [("yes", None, 819319500000000000)],
        send_call=lambda text, recipient: sends.append(text),
        send_file_call=lambda path, recipient: None, confirm_call=_no_confirm,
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
        query_call=lambda db_path, recipient: [("yes", None, 819319500000000000)],
        send_call=lambda text, recipient: sends.append(text),
        send_file_call=lambda path, recipient: None, confirm_call=_no_confirm,
        now="2026-11-29T10:00:00",
    )

    state = load_state(state_path)
    assert state.pending.posting.title == "Requested Role"  # the explicit request wins
    assert [o.posting.title for o in state.queued_offers] == ["Same-Day Offer"]  # untouched, still waiting its turn


def test_run_check_replies_step_actions_backlog_reference_immediately_when_nothing_pending(tmp_path, monkeypatch):
    state_path = tmp_path / "state.json"
    backlog_entry = BacklogEntry(posting=_posting("Palantir Role"), materials=_materials(), added_at="2026-11-28T09:00:00")
    save_state(MessagingState(pending=None, backlog=[backlog_entry], queued_offers=[], last_checked_at="2026-11-28T09:00:00"), state_path)

    sends = []
    monkeypatch.setattr(
        messaging_module, "classify_reply",
        lambda text, context, api_call=None: {"category": "backlog_reference", "edit_target": "", "feedback": "", "backlog_index": 0},
    )

    messaging_module.run_check_replies_step(
        state_path, tmp_path / "resume.md", tmp_path / "answers.md", "user@example.com",
        query_call=lambda db_path, recipient: [("submit the Palantir one", None, 819319500000000000)],
        send_call=lambda text, recipient: sends.append(text),
        send_file_call=lambda path, recipient: None, confirm_call=_no_confirm,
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
    save_state(MessagingState(pending=pending, backlog=[backlog_entry], queued_offers=[], last_checked_at=None), state_path)

    sends = []
    monkeypatch.setattr(
        messaging_module, "classify_reply",
        lambda text, context, api_call=None: {"category": "backlog_reference", "edit_target": "", "feedback": "", "backlog_index": 7},
    )

    messaging_module.run_check_replies_step(
        state_path, tmp_path / "resume.md", tmp_path / "answers.md", "user@example.com",
        query_call=lambda db_path, recipient: [("something unclear", None, 819319500000000000)],
        send_call=lambda text, recipient: sends.append(text),
        send_file_call=lambda path, recipient: None, confirm_call=_no_confirm,
        now="2026-11-29T10:00:00",
    )

    assert any("clarify" in s.lower() for s in sends)
    state = load_state(state_path)
    assert state.pending.posting.title == "Top Pick"  # unchanged
    assert state.queued_backlog_requests == []  # nothing queued from a bad index


def test_run_check_replies_step_stays_quiet_on_unrecognized_reply_when_nothing_pending(tmp_path, monkeypatch):
    state_path = tmp_path / "state.json"
    backlog_entry = BacklogEntry(posting=_posting("Backlog Role"), materials=_materials(), added_at="2026-11-28T09:00:00")
    save_state(MessagingState(pending=None, backlog=[backlog_entry], queued_offers=[], last_checked_at="2026-11-28T09:00:00"), state_path)

    monkeypatch.setattr(
        messaging_module, "classify_reply",
        lambda text, context, api_call=None: {"category": "ambiguous", "edit_target": "", "feedback": "", "backlog_index": -1},
    )

    messaging_module.run_check_replies_step(
        state_path, tmp_path / "resume.md", tmp_path / "answers.md", "user@example.com",
        query_call=lambda db_path, recipient: [("something unrelated", None, 819319500000000000)],
        send_call=lambda text, recipient: (_ for _ in ()).throw(AssertionError("should not send anything")),
        send_file_call=lambda path, recipient: None, confirm_call=_no_confirm,
        now="2026-11-29T10:00:00",
    )

    state = load_state(state_path)
    assert state.pending is None
    assert state.backlog == [backlog_entry]  # unchanged


def test_build_reply_context_lists_pending_and_indexed_backlog():
    pending = PendingDecision(posting=_posting("Top Pick"), materials=_materials(), remaining_pool=[], kind="top_pick", sent_at="2026-11-29T09:00:00")
    backlog = [
        BacklogEntry(posting=_posting("First Role"), materials=_materials(), added_at="2026-11-28T09:00:00"),
        BacklogEntry(posting=_posting("Second Role"), materials=_materials(), added_at="2026-11-28T09:00:00"),
    ]

    context = messaging_module._build_reply_context(pending, backlog)

    assert "Pending: Top Pick at Anthropic" in context
    assert "[0] First Role at Anthropic" in context
    assert "[1] Second Role at Anthropic" in context


def test_build_reply_context_with_nothing_pending_and_empty_backlog():
    context = messaging_module._build_reply_context(None, [])

    assert context == "Nothing is currently pending."


def test_run_check_replies_step_passes_backlog_context_to_classifier(tmp_path, monkeypatch):
    state_path = tmp_path / "state.json"
    pending = PendingDecision(posting=_posting("Top Pick"), materials=_materials(), remaining_pool=[], kind="top_pick", sent_at="2026-11-29T09:00:00")
    backlog_entry = BacklogEntry(posting=_posting("Palantir Role"), materials=_materials(), added_at="2026-11-28T09:00:00")
    save_state(MessagingState(pending=pending, backlog=[backlog_entry], queued_offers=[], last_checked_at=None), state_path)

    seen = {}

    def fake_classify(text, context, api_call=None):
        seen["text"], seen["context"] = text, context
        return {"category": "ambiguous", "edit_target": "", "feedback": "", "backlog_index": -1}

    monkeypatch.setattr(messaging_module, "classify_reply", fake_classify)

    messaging_module.run_check_replies_step(
        state_path, tmp_path / "resume.md", tmp_path / "answers.md", "user@example.com",
        query_call=lambda db_path, recipient: [("older", None, 819319400000000000), ("latest", None, 819319500000000000)],
        send_call=lambda text, recipient: None,
        send_file_call=lambda path, recipient: None, confirm_call=_no_confirm,
        now="2026-11-29T10:00:00",
    )

    assert seen["text"] == "latest"
    assert "Pending: Top Pick" in seen["context"]
    assert "[0] Palantir Role" in seen["context"]


def test_run_check_replies_step_acts_on_the_indexed_backlog_entry_only(tmp_path, monkeypatch):
    # Distinct URLs so the url-based lookup/removal is actually exercised.
    state_path = tmp_path / "state.json"
    first = BacklogEntry(posting=replace(_posting("First Role"), url="https://example.com/first"), materials=_materials(), added_at="2026-11-28T09:00:00")
    second = BacklogEntry(posting=replace(_posting("Second Role"), url="https://example.com/second"), materials=_materials(), added_at="2026-11-28T09:00:00")
    save_state(MessagingState(pending=None, backlog=[first, second], queued_offers=[], last_checked_at="2026-11-28T09:00:00"), state_path)

    sends = []
    monkeypatch.setattr(
        messaging_module, "classify_reply",
        lambda text, context, api_call=None: {"category": "backlog_reference", "edit_target": "", "feedback": "", "backlog_index": 1},
    )

    messaging_module.run_check_replies_step(
        state_path, tmp_path / "resume.md", tmp_path / "answers.md", "user@example.com",
        query_call=lambda db_path, recipient: [("submit the second one", None, 819319500000000000)],
        send_call=lambda text, recipient: sends.append(text),
        send_file_call=lambda path, recipient: None, confirm_call=_no_confirm,
        now="2026-11-29T10:00:00",
    )

    assert len(sends) == 1 and "Second Role" in sends[0] and "First Role" not in sends[0]
    state = load_state(state_path)
    assert state.pending.posting.title == "Second Role"
    assert [e.posting.title for e in state.backlog] == ["First Role"]


def test_run_check_replies_step_skips_stale_queued_request_and_promotes_next_valid_one(tmp_path, monkeypatch):
    # A queued request whose entry has vanished from the backlog must be
    # dropped without stranding valid requests queued behind it.
    state_path = tmp_path / "state.json"
    pending = PendingDecision(posting=replace(_posting("Top Pick"), url="https://example.com/top"), materials=_materials(), remaining_pool=[], kind="top_pick", sent_at="2026-11-29T09:00:00")
    valid_entry = BacklogEntry(posting=replace(_posting("Valid Role"), url="https://example.com/valid"), materials=_materials(), added_at="2026-11-28T09:00:00")
    stale_request = QueuedBacklogRequest(posting_url="https://example.com/gone", requested_at="2026-11-29T09:10:00")
    valid_request = QueuedBacklogRequest(posting_url="https://example.com/valid", requested_at="2026-11-29T09:20:00")
    save_state(
        MessagingState(
            pending=pending, backlog=[valid_entry], queued_offers=[],
            last_checked_at=None, queued_backlog_requests=[stale_request, valid_request],
        ),
        state_path,
    )

    sends = []
    monkeypatch.setattr(
        messaging_module, "classify_reply",
        lambda text, context, api_call=None: {"category": "approve", "edit_target": "", "feedback": "", "backlog_index": -1},
    )

    messaging_module.run_check_replies_step(
        state_path, tmp_path / "resume.md", tmp_path / "answers.md", "user@example.com",
        query_call=lambda db_path, recipient: [("yes", None, 819319500000000000)],
        send_call=lambda text, recipient: sends.append(text),
        send_file_call=lambda path, recipient: None, confirm_call=_no_confirm,
        now="2026-11-29T10:00:00",
    )

    state = load_state(state_path)
    assert state.pending.posting.title == "Valid Role"
    assert state.queued_backlog_requests == []
    assert state.backlog == []


def test_run_check_replies_step_answers_edit_keeps_answers_when_questions_cannot_be_refetched(tmp_path, monkeypatch):
    # None from fetch_application_questions is a genuine fetch failure (not
    # "zero questions") -- the edit must not go through and must not wipe
    # the previously drafted answers.
    state_path = tmp_path / "state.json"
    pending = PendingDecision(posting=_posting("Top Pick"), materials=_materials(), remaining_pool=[], kind="top_pick", sent_at="2026-11-29T09:00:00")
    save_state(MessagingState(pending=pending, backlog=[], queued_offers=[], last_checked_at=None), state_path)
    (tmp_path / "resume.md").write_text("resume archive")
    (tmp_path / "answers.md").write_text("answers archive")

    sends = []
    monkeypatch.setattr(
        messaging_module, "classify_reply",
        lambda text, context, api_call=None: {"category": "edit", "edit_target": "answers", "feedback": "punchier", "backlog_index": -1},
    )
    monkeypatch.setattr("accio.applications.fetch_application_questions", lambda posting: None)
    monkeypatch.setattr(
        messaging_module, "revise_answers",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("revise_answers must not be called")),
    )

    messaging_module.run_check_replies_step(
        state_path, tmp_path / "resume.md", tmp_path / "answers.md", "user@example.com",
        query_call=lambda db_path, recipient: [("make the answers punchier", None, 819319500000000000)],
        send_call=lambda text, recipient: sends.append(text),
        send_file_call=lambda path, recipient: None, confirm_call=_no_confirm,
        now="2026-11-29T10:00:00",
    )

    assert len(sends) == 1 and "couldn't re-fetch" in sends[0].lower()
    state = load_state(state_path)
    assert state.pending.materials.question_answers == _materials().question_answers
    assert state.pending.posting.title == "Top Pick"


def test_run_check_replies_step_all_stale_queued_requests_fall_through_to_queued_offers(tmp_path, monkeypatch):
    state_path = tmp_path / "state.json"
    pending = PendingDecision(posting=_posting("Top Pick"), materials=_materials(), remaining_pool=[], kind="top_pick", sent_at="2026-11-29T09:00:00")
    stale_requests = [
        QueuedBacklogRequest(posting_url="https://example.com/gone-1", requested_at="2026-11-29T09:10:00"),
        QueuedBacklogRequest(posting_url="https://example.com/gone-2", requested_at="2026-11-29T09:20:00"),
    ]
    queued = ScoredPosting(posting=_posting("Queued Role"), score=15.0, reasons=[], relevance_tier="strong fit")
    save_state(
        MessagingState(
            pending=pending, backlog=[], queued_offers=[queued],
            last_checked_at=None, queued_backlog_requests=stale_requests,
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
        query_call=lambda db_path, recipient: [("yes", None, 819319500000000000)],
        send_call=lambda text, recipient: sends.append(text),
        send_file_call=lambda path, recipient: None, confirm_call=_no_confirm,
        now="2026-11-29T10:00:00",
    )

    assert any("Queued Role" in s for s in sends)
    state = load_state(state_path)
    assert state.pending.posting.title == "Queued Role"
    assert state.pending.kind == "backlog_offer"
    assert state.queued_backlog_requests == []
    assert state.queued_offers == []


def test_run_check_replies_step_promotes_queued_backlog_request_after_reject_exhausts_pool(tmp_path, monkeypatch):
    state_path = tmp_path / "state.json"
    pending = PendingDecision(posting=_posting("Top Pick"), materials=_materials(), remaining_pool=[], kind="top_pick", sent_at="2026-11-29T09:00:00")
    backlog_entry = BacklogEntry(posting=_posting("Requested Role"), materials=_materials(), added_at="2026-11-28T09:00:00")
    queued_request = QueuedBacklogRequest(posting_url=backlog_entry.posting.url, requested_at="2026-11-29T09:30:00")
    save_state(
        MessagingState(pending=pending, backlog=[backlog_entry], queued_offers=[], last_checked_at=None, queued_backlog_requests=[queued_request]),
        state_path,
    )

    sends = []
    monkeypatch.setattr(
        messaging_module, "classify_reply",
        lambda text, context, api_call=None: {"category": "reject", "edit_target": "", "feedback": "", "backlog_index": -1},
    )

    messaging_module.run_check_replies_step(
        state_path, tmp_path / "resume.md", tmp_path / "answers.md", "user@example.com",
        query_call=lambda db_path, recipient: [("no", None, 819319500000000000)],
        send_call=lambda text, recipient: sends.append(text),
        send_file_call=lambda path, recipient: None, confirm_call=_no_confirm,
        now="2026-11-29T10:00:00",
    )

    assert "Nothing cleared" in sends[0]
    assert "Requested Role" in sends[1]
    state = load_state(state_path)
    assert state.pending.posting.title == "Requested Role"
    assert state.queued_backlog_requests == []


def test_conftest_blocks_real_send_call():
    with pytest.raises(RuntimeError, match="real osascript"):
        messaging_module._default_send_call("text", "recipient")


def test_conftest_blocks_real_query_call(tmp_path):
    with pytest.raises(RuntimeError, match="real chat.db"):
        messaging_module._default_query_call(tmp_path / "chat.db")


def test_conftest_blocks_real_classification_api_call():
    with pytest.raises(RuntimeError, match="real Anthropic API call"):
        messaging_module._default_classification_api_call("sys", "prompt")


def test_main_exits_with_status_1_when_recipient_handle_missing(monkeypatch, capsys):
    monkeypatch.delenv("ACCIO_RECIPIENT_HANDLE", raising=False)
    monkeypatch.setattr(messaging_module, "_load_dotenv", lambda *a, **k: None)

    send_calls = []
    check_calls = []
    monkeypatch.setattr(messaging_module, "run_send_step", lambda *a, **k: send_calls.append((a, k)))
    monkeypatch.setattr(messaging_module, "run_check_replies_step", lambda *a, **k: check_calls.append((a, k)))
    monkeypatch.setattr(sys, "argv", ["accio", "send"])

    with pytest.raises(SystemExit) as exc_info:
        messaging_module.main()

    assert exc_info.value.code == 1
    captured = capsys.readouterr()
    assert "ACCIO_RECIPIENT_HANDLE" in captured.err
    assert send_calls == []
    assert check_calls == []


def test_main_dispatches_send_action_with_recipient_and_default_paths(monkeypatch):
    monkeypatch.setenv("ACCIO_RECIPIENT_HANDLE", "user@example.com")
    monkeypatch.setattr(messaging_module, "_load_dotenv", lambda *a, **k: None)

    send_calls = []
    check_calls = []
    monkeypatch.setattr(messaging_module, "run_send_step", lambda *a, **k: send_calls.append((a, k)))
    monkeypatch.setattr(messaging_module, "run_check_replies_step", lambda *a, **k: check_calls.append((a, k)))
    monkeypatch.setattr(sys, "argv", ["accio", "send"])

    messaging_module.main()

    assert check_calls == []
    assert len(send_calls) == 1
    args, kwargs = send_calls[0]
    assert kwargs == {"outbox_dir": None, "baseline_path": None, "voice_samples_dir": None, "facts_path": None}
    assert args == (
        Path("data/targets.yaml"),
        Path("data/applications_log.csv"),
        Path("data/relevance_profile.md"),
        Path("data/repository-resume.md"),
        Path("data/repository-application-answers.md"),
        Path("data/messaging_state.json"),
        "user@example.com",
    )


def test_main_dispatches_check_replies_action_with_recipient_and_default_paths(monkeypatch):
    monkeypatch.setenv("ACCIO_RECIPIENT_HANDLE", "user@example.com")
    monkeypatch.setattr(messaging_module, "_load_dotenv", lambda *a, **k: None)

    send_calls = []
    check_calls = []
    monkeypatch.setattr(messaging_module, "run_send_step", lambda *a, **k: send_calls.append((a, k)))
    monkeypatch.setattr(messaging_module, "run_check_replies_step", lambda *a, **k: check_calls.append((a, k)))
    monkeypatch.setattr(sys, "argv", ["accio", "check-replies"])

    messaging_module.main()

    assert send_calls == []
    assert len(check_calls) == 1
    args, kwargs = check_calls[0]
    assert kwargs == {"outbox_dir": None, "baseline_path": None, "voice_samples_dir": None, "facts_path": None}
    assert args == (
        Path("data/messaging_state.json"),
        Path("data/repository-resume.md"),
        Path("data/repository-application-answers.md"),
        "user@example.com",
    )


# --- Final-review fixes: UTC watermarks, stale since, hold, approvals, failures ---

from datetime import datetime, timedelta, timezone  # noqa: E402

from accio.messaging_state import ApprovedDecision  # noqa: E402

_MAC_EPOCH_UTC = datetime(2001, 1, 1, tzinfo=timezone.utc)


def _mac_ns(dt: datetime) -> int:
    """chat.db `date` value (ns since 2001-01-01 UTC) for an aware datetime."""
    return ((dt - _MAC_EPOCH_UTC) // timedelta(microseconds=1)) * 1000


def _classification(category, edit_target="", feedback="", backlog_index=-1):
    return {"category": category, "edit_target": edit_target, "feedback": feedback, "backlog_index": backlog_index}


@pytest.fixture
def local_timezone(request):
    """Run the test with the process's local timezone set to request.param."""
    import os
    import time

    previous = os.environ.get("TZ")
    os.environ["TZ"] = request.param
    time.tzset()
    try:
        yield request.param
    finally:
        if previous is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = previous
        time.tzset()


@pytest.mark.parametrize("local_timezone", ["America/Los_Angeles", "Asia/Tokyo", "UTC"], indirect=True)
def test_run_check_replies_step_real_clock_polls_never_reprocess_the_same_message(tmp_path, monkeypatch, local_timezone):
    # Two consecutive polls with NO injected `now`: the first must process
    # the reply exactly once, the second must see nothing new. With naive
    # local-time watermarks vs. UTC chat.db timestamps, a machine west of UTC
    # re-processes the same reply every poll, and one east of UTC misses it.
    real_now = datetime.now(timezone.utc)
    sent_at = (real_now - timedelta(minutes=10)).isoformat()
    message_ns = _mac_ns(real_now - timedelta(minutes=5))

    state_path = tmp_path / "state.json"
    pending = PendingDecision(posting=_posting("Top Pick"), materials=_materials(), remaining_pool=[], kind="top_pick", sent_at=sent_at)
    save_state(MessagingState(pending=pending, backlog=[], queued_offers=[], last_checked_at=sent_at), state_path)

    classified = []
    sends = []

    def fake_classify(text, context, api_call=None):
        classified.append(text)
        return _classification("ambiguous")  # keeps pending, so poll 2 still looks

    monkeypatch.setattr(messaging_module, "classify_reply", fake_classify)

    for _ in range(2):
        messaging_module.run_check_replies_step(
            state_path, tmp_path / "resume.md", tmp_path / "answers.md", "user@example.com",
            query_call=lambda db_path, recipient: [("hmm, not sure", None, message_ns)],
            send_call=lambda text, recipient: sends.append(text),
            send_file_call=lambda path, recipient: None, confirm_call=_no_confirm,
        )

    assert classified == ["hmm, not sure"]
    assert len(sends) == 1
    watermark = datetime.fromisoformat(load_state(state_path).last_checked_at)
    assert watermark.utcoffset().total_seconds() == 0  # persisted as aware UTC
    # Never ahead of the real clock (east of UTC, a local-time watermark would
    # sit hours in the future and swallow every reply until it caught up).
    assert real_now - timedelta(minutes=5) <= watermark <= datetime.now(timezone.utc)

    # A genuinely new reply right after is still seen on the next poll.
    fresh_ns = _mac_ns(datetime.now(timezone.utc) + timedelta(seconds=1))
    messaging_module.run_check_replies_step(
        state_path, tmp_path / "resume.md", tmp_path / "answers.md", "user@example.com",
        query_call=lambda db_path, recipient: [("hmm, not sure", None, message_ns), ("ok, approve", None, fresh_ns)],
        send_call=lambda text, recipient: sends.append(text),
        send_file_call=lambda path, recipient: None, confirm_call=_no_confirm,
    )
    assert classified == ["hmm, not sure", "ok, approve"]


def test_run_check_replies_step_since_is_never_older_than_current_pending_sent_at(tmp_path, monkeypatch):
    # The user replied "thanks" to an earlier confirmation; nothing was
    # pending so last_checked_at never advanced past it. A NEW decision was
    # sent afterwards. That old "thanks" must not be read as a reply to it.
    state_path = tmp_path / "state.json"
    stale_last_checked = "2026-11-29T08:00:00+00:00"
    pending_sent_at = "2026-11-29T10:00:00+00:00"
    old_thanks_ns = _mac_ns(datetime(2026, 11, 29, 9, 0, tzinfo=timezone.utc))
    pending = PendingDecision(posting=_posting("Brand New Pick"), materials=_materials(), remaining_pool=[], kind="top_pick", sent_at=pending_sent_at)
    save_state(MessagingState(pending=pending, backlog=[], queued_offers=[], last_checked_at=stale_last_checked), state_path)

    monkeypatch.setattr(
        messaging_module, "classify_reply",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("the old message must not be classified")),
    )

    messaging_module.run_check_replies_step(
        state_path, tmp_path / "resume.md", tmp_path / "answers.md", "user@example.com",
        query_call=lambda db_path, recipient: [("thanks", None, old_thanks_ns)],
        send_call=lambda text, recipient: (_ for _ in ()).throw(AssertionError("should not send")),
        send_file_call=lambda path, recipient: None, confirm_call=_no_confirm,
        now="2026-11-29T10:30:00+00:00",
    )

    state = load_state(state_path)
    assert state.pending == pending
    assert state.approved == []


def test_run_check_replies_step_watermark_covers_a_message_newer_than_now(tmp_path, monkeypatch):
    # If the processed message is timestamped after `now` (it landed while
    # this poll was running), the watermark must still move past it.
    state_path = tmp_path / "state.json"
    pending = PendingDecision(posting=_posting(), materials=_materials(), remaining_pool=[], kind="top_pick", sent_at="2026-11-29T09:00:00+00:00")
    save_state(MessagingState(pending=pending, backlog=[], queued_offers=[], last_checked_at=None), state_path)
    monkeypatch.setattr(messaging_module, "classify_reply", lambda *a, **k: _classification("ambiguous"))
    message_dt = datetime(2026, 11, 29, 10, 0, 5, tzinfo=timezone.utc)

    messaging_module.run_check_replies_step(
        state_path, tmp_path / "resume.md", tmp_path / "answers.md", "user@example.com",
        query_call=lambda db_path, recipient: [("?", None, _mac_ns(message_dt))],
        send_call=lambda text, recipient: None,
        send_file_call=lambda path, recipient: None, confirm_call=_no_confirm,
        now="2026-11-29T10:00:00+00:00",
    )

    assert datetime.fromisoformat(load_state(state_path).last_checked_at) == message_dt


def test_run_check_replies_step_passes_recipient_to_query_call(tmp_path, monkeypatch):
    state_path = tmp_path / "state.json"
    pending = PendingDecision(posting=_posting(), materials=_materials(), remaining_pool=[], kind="top_pick", sent_at="2026-11-29T09:00:00+00:00")
    save_state(MessagingState(pending=pending, backlog=[], queued_offers=[], last_checked_at=None), state_path)
    seen = []

    def fake_query_call(db_path, recipient):
        seen.append(recipient)
        return []

    messaging_module.run_check_replies_step(
        state_path, tmp_path / "resume.md", tmp_path / "answers.md", "user@example.com",
        query_call=fake_query_call, send_call=lambda text, recipient: None,
        send_file_call=lambda path, recipient: None, confirm_call=_no_confirm,
        now="2026-11-29T10:00:00+00:00",
    )

    assert seen == ["user@example.com"]


def test_run_check_replies_step_skips_empty_text_row_and_classifies_the_real_reply(tmp_path, monkeypatch):
    # An empty-text (attributedBody-only, undecodable) row timestamped AFTER a
    # real reply must not displace it as "the latest message" -- and must
    # never itself be sent to the classifier.
    state_path = tmp_path / "state.json"
    pending = PendingDecision(posting=_posting(), materials=_materials(), remaining_pool=[], kind="top_pick", sent_at="2026-11-29T09:00:00+00:00")
    save_state(MessagingState(pending=pending, backlog=[], queued_offers=[], last_checked_at=None), state_path)
    classified = []

    def fake_classify(text, context, api_call=None):
        classified.append(text)
        return _classification("ambiguous")

    monkeypatch.setattr(messaging_module, "classify_reply", fake_classify)
    real_ns = _mac_ns(datetime(2026, 11, 29, 9, 30, tzinfo=timezone.utc))

    messaging_module.run_check_replies_step(
        state_path, tmp_path / "resume.md", tmp_path / "answers.md", "user@example.com",
        query_call=lambda db_path, recipient: [("real reply", None, real_ns), (None, None, real_ns + 60_000_000_000)],
        send_call=lambda text, recipient: None,
        send_file_call=lambda path, recipient: None, confirm_call=_no_confirm,
        now="2026-11-29T10:00:00+00:00",
    )

    assert classified == ["real reply"]


def test_classification_tool_includes_hold_category():
    category = messaging.CLASSIFICATION_TOOL["input_schema"]["properties"]["category"]
    assert category["enum"] == ["approve", "reject", "edit", "backlog_reference", "hold", "ambiguous"]
    assert "'hold'" in category["description"]


def test_build_reply_context_marks_hold_as_available_only_for_backlog_offers():
    offer = PendingDecision(posting=_posting("Offer Role"), materials=_materials(), remaining_pool=[], kind="backlog_offer", sent_at="2026-11-29T09:00:00+00:00")
    top_pick = replace(offer, kind="top_pick")

    assert messaging_module._HOLD_OPTION_CONTEXT_LINE in messaging_module._build_reply_context(offer, [])
    assert messaging_module._HOLD_OPTION_CONTEXT_LINE not in messaging_module._build_reply_context(top_pick, [])
    assert messaging_module._HOLD_OPTION_CONTEXT_LINE not in messaging_module._build_reply_context(None, [])


def test_build_classification_prompt_explains_hold_only_when_it_is_offered():
    offer_context = f"Pending: Role at Co\n{messaging_module._HOLD_OPTION_CONTEXT_LINE}"
    with_hold = build_classification_prompt("keep it for later", offer_context)
    without_hold = build_classification_prompt("keep it for later", "Pending: Role at Co")

    assert "use 'hold'" in with_hold.lower()
    assert "never use 'hold'" not in with_hold.lower()
    assert "never use 'hold'" in without_hold.lower()


def test_classify_reply_returns_hold():
    def fake_api_call(system, prompt):
        return _FakeToolResponse(content=[_FakeToolUseBlock(_classification("hold", "resume", "x", 2))])

    assert classify_reply("hold it", "Pending: Role at Co", api_call=fake_api_call) == {**_classification("hold"), "facts": []}


def test_run_check_replies_step_hold_on_backlog_offer_adds_to_backlog_and_promotes_next(tmp_path, monkeypatch):
    state_path = tmp_path / "state.json"
    offer = PendingDecision(
        posting=replace(_posting("Offer Role"), url="https://example.com/offer"), materials=_materials(),
        remaining_pool=[], kind="backlog_offer", sent_at="2026-11-29T09:00:00+00:00",
    )
    next_offer = ScoredPosting(posting=replace(_posting("Next Offer"), url="https://example.com/next"), score=15.0, reasons=[], relevance_tier="strong fit")
    save_state(MessagingState(pending=offer, backlog=[], queued_offers=[next_offer], last_checked_at=None), state_path)

    sends = []
    monkeypatch.setattr(messaging_module, "classify_reply", lambda *a, **k: _classification("hold"))
    monkeypatch.setattr(messaging_module, "tailor_top_pick", lambda *a, **k: _materials())

    messaging_module.run_check_replies_step(
        state_path, tmp_path / "resume.md", tmp_path / "answers.md", "user@example.com",
        query_call=lambda db_path, recipient: [("hold it", None, 819319500000000000)],
        send_call=lambda text, recipient: sends.append(text),
        send_file_call=lambda path, recipient: None, confirm_call=_no_confirm,
        now="2026-11-29T10:00:00+00:00",
    )

    assert "Offer Role" in sends[0] and "backlog" in sends[0].lower()  # acknowledgment
    assert "Next Offer" in sends[1]  # promotion check ran
    state = load_state(state_path)
    assert state.backlog == [BacklogEntry(posting=offer.posting, materials=offer.materials, added_at="2026-11-29T10:00:00+00:00")]
    assert state.pending.posting.title == "Next Offer"
    assert state.queued_offers == []
    assert state.approved == []


def test_run_check_replies_step_hold_with_nothing_else_queued_leaves_nothing_pending(tmp_path, monkeypatch):
    state_path = tmp_path / "state.json"
    offer = PendingDecision(posting=_posting("Offer Role"), materials=_materials(), remaining_pool=[], kind="backlog_offer", sent_at="2026-11-29T09:00:00+00:00")
    save_state(MessagingState(pending=offer, backlog=[], queued_offers=[], last_checked_at=None), state_path)
    sends = []
    monkeypatch.setattr(messaging_module, "classify_reply", lambda *a, **k: _classification("hold"))

    messaging_module.run_check_replies_step(
        state_path, tmp_path / "resume.md", tmp_path / "answers.md", "user@example.com",
        query_call=lambda db_path, recipient: [("hold", None, 819319500000000000)],
        send_call=lambda text, recipient: sends.append(text),
        send_file_call=lambda path, recipient: None, confirm_call=_no_confirm,
        now="2026-11-29T10:00:00+00:00",
    )

    assert len(sends) == 1
    state = load_state(state_path)
    assert state.pending is None
    assert [e.posting.title for e in state.backlog] == ["Offer Role"]


def test_run_check_replies_step_hold_on_top_pick_falls_through_to_clarification(tmp_path, monkeypatch):
    # The daily top pick was never offered a hold option -- never guess.
    state_path = tmp_path / "state.json"
    pending = PendingDecision(posting=_posting("Top Pick"), materials=_materials(), remaining_pool=[], kind="top_pick", sent_at="2026-11-29T09:00:00+00:00")
    queued = ScoredPosting(posting=_posting("Queued Role"), score=15.0, reasons=[], relevance_tier="strong fit")
    save_state(MessagingState(pending=pending, backlog=[], queued_offers=[queued], last_checked_at=None), state_path)
    sends = []
    monkeypatch.setattr(messaging_module, "classify_reply", lambda *a, **k: _classification("hold"))

    messaging_module.run_check_replies_step(
        state_path, tmp_path / "resume.md", tmp_path / "answers.md", "user@example.com",
        query_call=lambda db_path, recipient: [("hold", None, 819319500000000000)],
        send_call=lambda text, recipient: sends.append(text),
        send_file_call=lambda path, recipient: None, confirm_call=_no_confirm,
        now="2026-11-29T10:00:00+00:00",
    )

    assert len(sends) == 1 and "clarify" in sends[0].lower()
    state = load_state(state_path)
    assert state.pending == pending
    assert state.backlog == []
    assert [o.posting.title for o in state.queued_offers] == ["Queued Role"]


@pytest.mark.parametrize("kind", ["top_pick", "backlog_offer"])
def test_run_check_replies_step_approve_records_an_approved_decision(tmp_path, monkeypatch, kind):
    state_path = tmp_path / "state.json"
    materials = _tm(resume_text="exact resume", cover_letter_text="exact letter", question_answers=[("Q", "A")])
    pending = PendingDecision(posting=_posting("Approved Role"), materials=materials, remaining_pool=[], kind=kind, sent_at="2026-11-29T09:00:00+00:00")
    earlier = ApprovedDecision(posting=_posting("Earlier"), materials=_materials(), approved_at="2026-11-28T10:00:00+00:00")
    save_state(MessagingState(pending=pending, backlog=[], queued_offers=[], last_checked_at=None, approved=[earlier]), state_path)
    monkeypatch.setattr(messaging_module, "classify_reply", lambda *a, **k: _classification("approve"))

    messaging_module.run_check_replies_step(
        state_path, tmp_path / "resume.md", tmp_path / "answers.md", "user@example.com",
        query_call=lambda db_path, recipient: [("yes", None, 819319500000000000)],
        send_call=lambda text, recipient: None,
        send_file_call=lambda path, recipient: None, confirm_call=_no_confirm,
        now="2026-11-29T10:00:00+00:00",
    )

    state = load_state(state_path)  # read back from disk: survives the JSON round-trip
    assert state.approved == [
        earlier,
        ApprovedDecision(posting=pending.posting, materials=materials, approved_at="2026-11-29T10:00:00+00:00"),
    ]
    assert state.pending is None


def test_run_check_replies_step_promotion_failure_still_saves_watermark_and_notifies(tmp_path, monkeypatch):
    # Approve -> confirmation sent -> promoting the queued offer calls
    # tailor_top_pick, which blows up. The already-processed reply must not
    # be re-processed next poll: state is saved with the watermark advanced
    # and the approval kept, the user gets one failure notice, and the error
    # still surfaces to the caller (launchd logs a non-zero exit).
    state_path = tmp_path / "state.json"
    pending = PendingDecision(posting=_posting("Top Pick"), materials=_materials(), remaining_pool=[], kind="top_pick", sent_at="2026-11-29T09:00:00+00:00")
    queued = ScoredPosting(posting=_posting("Queued Role"), score=15.0, reasons=[], relevance_tier="strong fit")
    save_state(MessagingState(pending=pending, backlog=[], queued_offers=[queued], last_checked_at="2026-11-29T09:00:00+00:00"), state_path)

    sends = []
    monkeypatch.setattr(messaging_module, "classify_reply", lambda *a, **k: _classification("approve"))

    def failing_tailor(*args, **kwargs):
        raise RuntimeError("tailoring API is down")

    monkeypatch.setattr(messaging_module, "tailor_top_pick", failing_tailor)

    with pytest.raises(RuntimeError, match="tailoring API is down"):
        messaging_module.run_check_replies_step(
            state_path, tmp_path / "resume.md", tmp_path / "answers.md", "user@example.com",
            query_call=lambda db_path, recipient: [("yes", None, 819319500000000000)],
            send_call=lambda text, recipient: sends.append(text),
            send_file_call=lambda path, recipient: None, confirm_call=_no_confirm,
            now="2026-11-29T10:00:00+00:00",
        )

    assert "Top Pick" in sends[0]  # the approval confirmation went out first
    assert len(sends) == 2 and "went wrong" in sends[1].lower()  # exactly one failure notice
    state = load_state(state_path)
    assert datetime.fromisoformat(state.last_checked_at) >= datetime(2026, 11, 29, 10, 0, tzinfo=timezone.utc)
    assert [a.posting.title for a in state.approved] == ["Top Pick"]
    assert state.pending is None
    assert [o.posting.title for o in state.queued_offers] == ["Queued Role"]  # kept for a later retry

    # And the next poll does not re-process that same "yes".
    monkeypatch.setattr(
        messaging_module, "classify_reply",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not re-classify")),
    )
    messaging_module.run_check_replies_step(
        state_path, tmp_path / "resume.md", tmp_path / "answers.md", "user@example.com",
        query_call=lambda db_path, recipient: [("yes", None, 819319500000000000)],
        send_call=lambda text, recipient: sends.append(text),
        send_file_call=lambda path, recipient: None, confirm_call=_no_confirm,
        now="2026-11-29T10:05:00+00:00",
    )
    assert len(sends) == 2


def test_run_check_replies_step_reject_cascade_failure_keeps_pending_and_advances_watermark(tmp_path, monkeypatch):
    state_path = tmp_path / "state.json"
    next_candidate = ScoredPosting(posting=_posting("Next Candidate"), score=10.0, reasons=[], relevance_tier="worth considering")
    pending = PendingDecision(posting=_posting("Top Pick"), materials=_materials(), remaining_pool=[next_candidate], kind="top_pick", sent_at="2026-11-29T09:00:00+00:00")
    save_state(MessagingState(pending=pending, backlog=[], queued_offers=[], last_checked_at=None), state_path)
    sends = []
    monkeypatch.setattr(messaging_module, "classify_reply", lambda *a, **k: _classification("reject"))
    monkeypatch.setattr(messaging_module, "tailor_top_pick", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))

    with pytest.raises(RuntimeError, match="boom"):
        messaging_module.run_check_replies_step(
            state_path, tmp_path / "resume.md", tmp_path / "answers.md", "user@example.com",
            query_call=lambda db_path, recipient: [("no", None, 819319500000000000)],
            send_call=lambda text, recipient: sends.append(text),
            send_file_call=lambda path, recipient: None, confirm_call=_no_confirm,
            now="2026-11-29T10:00:00+00:00",
        )

    assert len(sends) == 1 and "went wrong" in sends[0].lower()
    state = load_state(state_path)
    assert state.pending == pending  # nothing half-applied
    assert state.last_checked_at is not None


def test_run_check_replies_step_approval_is_recorded_even_if_confirmation_send_fails(tmp_path, monkeypatch):
    # The user's "yes" is what matters: it is recorded before the (purely
    # informational) confirmation send, so a Messages.app failure can't lose
    # it -- and a failing failure-notice send never masks the original error.
    state_path = tmp_path / "state.json"
    pending = PendingDecision(posting=_posting("Top Pick"), materials=_materials(), remaining_pool=[], kind="top_pick", sent_at="2026-11-29T09:00:00+00:00")
    save_state(MessagingState(pending=pending, backlog=[], queued_offers=[], last_checked_at=None), state_path)
    monkeypatch.setattr(messaging_module, "classify_reply", lambda *a, **k: _classification("approve"))

    def failing_send(text, recipient):
        raise OSError("Messages.app unreachable")

    with pytest.raises(OSError, match="unreachable"):
        messaging_module.run_check_replies_step(
            state_path, tmp_path / "resume.md", tmp_path / "answers.md", "user@example.com",
            query_call=lambda db_path, recipient: [("yes", None, 819319500000000000)],
            send_call=failing_send,
            send_file_call=lambda path, recipient: None, confirm_call=_no_confirm,
            now="2026-11-29T10:00:00+00:00",
        )

    state = load_state(state_path)
    assert state.last_checked_at is not None
    assert state.pending is None
    assert [a.posting.title for a in state.approved] == ["Top Pick"]


def test_send_attachment_calls_injected_send_file_call():
    captured = []
    messaging.send_attachment("/x/resume.pdf", "user@example.com", send_file_call=lambda p, r: captured.append((p, r)))
    assert captured == [("/x/resume.pdf", "user@example.com")]


def test_send_attachment_defaults_to_default_send_file_call(monkeypatch):
    captured = []
    monkeypatch.setattr(messaging, "_default_send_file_call", lambda p, r: captured.append((p, r)))
    messaging.send_attachment("/x/resume.pdf", "user@example.com")
    assert captured == [("/x/resume.pdf", "user@example.com")]


def test_default_send_file_call_builds_script_with_escaped_path_and_recipient(tmp_path, monkeypatch):
    pdf = tmp_path / 'we "quote".pdf'
    pdf.write_bytes(b"%PDF-1.4")
    calls = []
    monkeypatch.setattr(messaging.subprocess, "run", lambda argv, **kw: calls.append((argv, kw)))
    _original_default_send_file_call(str(pdf), "user@example.com")
    argv, kwargs = calls[0]
    assert argv[:2] == ["osascript", "-e"]
    assert 'POSIX file "' in argv[2] and 'we \\"quote\\".pdf' in argv[2]
    assert 'participant "user@example.com" of account id targetService' in argv[2]
    assert "send theFile to theBuddy" in argv[2]
    assert kwargs["check"] is True


def test_default_send_file_call_raises_before_osascript_when_file_missing(tmp_path, monkeypatch):
    def should_not_run(*args, **kwargs):
        raise AssertionError("osascript should not run")

    monkeypatch.setattr(messaging.subprocess, "run", should_not_run)
    with pytest.raises(FileNotFoundError):
        _original_default_send_file_call(str(tmp_path / "missing.pdf"), "user@example.com")


def test_conftest_blocks_real_send_file_call():
    with pytest.raises(RuntimeError, match="file send attempted"):
        messaging._default_send_file_call("/x/resume.pdf", "user@example.com")


def test_conftest_redirects_default_outbox_away_from_real_pictures():
    assert Path.home() / "Pictures" not in messaging.DEFAULT_OUTBOX_DIR.parents


def _scored() -> ScoredPosting:
    return ScoredPosting(
        posting=_posting(), score=16.0,
        reasons=["relevance (strong fit): Great match."], relevance_tier="strong fit",
    )


def test_format_decision_message_matches_the_agreed_layout():
    scored = _scored()
    materials = _tm(
        resume_text="A [GAP: no Spark experience] B [GAP: team size unknown]",
        cover_letter_text="C [GAP: why this city]", question_answers=[],
    )
    posting = scored.posting
    assert format_decision_message(scored, materials) == (
        f"Today's pick: {posting.title}\n"
        f"{posting.company} · {posting.location}\n"
        f"{posting.url}\n\n"
        "Why: Strong fit. Great match.\n\n"
        "Needs your attention (3 gaps): 2 gaps in the resume and 1 in the cover letter.\n\n"
        "Reply: approve / reject / or tell me what to change\n\n"
        "Attached: resume.pdf and cover_letter.pdf. If they're missing, tell me."
    )


def test_format_decision_message_omits_gap_block_when_there_are_none():
    message = format_decision_message(_scored(), _tm("clean", "clean", []))
    assert "Needs your attention" not in message




def test_format_decision_message_never_contains_resume_or_cover_letter_text():
    materials = _tm("UNIQUE-RESUME-BODY", "UNIQUE-LETTER-BODY", [])
    message = format_decision_message(_scored(), materials)
    assert "UNIQUE-RESUME-BODY" not in message and "UNIQUE-LETTER-BODY" not in message


def test_format_decision_message_includes_answers_when_present():
    materials = _tm("r", "c", [("Why us?", "Because.")])
    message = format_decision_message(_scored(), materials)
    assert "Your answers to the application questions:\nWhy us?\nBecause." in message


def test_format_decision_message_omits_why_block_without_reasons():
    scored = ScoredPosting(posting=_posting(), score=1.0, reasons=[], relevance_tier=None)
    assert "Why:" not in format_decision_message(scored, _materials())


def test_format_decision_message_shows_reason_alone_without_a_tier():
    scored = ScoredPosting(posting=_posting(), score=1.0, reasons=["list match: +5.0"], relevance_tier=None)
    assert "Why: list match: +5.0\n" in format_decision_message(scored, _materials())




def test_format_backlog_offer_message_offers_submit_or_hold():
    message = format_backlog_offer_message(_scored(), _materials())
    assert message.startswith("Also cleared the bar today: Solutions Architect\n")
    assert message.endswith("Reply: submit today / hold in backlog / or tell me what to change\n\nAttached: resume.pdf and cover_letter.pdf. If they're missing, tell me.")


def test_format_backlog_offer_message_from_entry_has_no_why_block():
    entry = BacklogEntry(posting=_posting("Role B"), materials=_materials(), added_at="2026-11-28T09:00:00+00:00")
    message = format_backlog_offer_message_from_entry(entry)
    assert message.startswith("From your backlog: Role B\n") and "Why:" not in message
    assert message.endswith("Reply: submit today / hold in backlog / or tell me what to change\n\nAttached: resume.pdf and cover_letter.pdf. If they're missing, tell me.")


def test_format_revision_message_names_what_changed():
    message = format_revision_message(_posting(), _materials(), "cover_letter")
    assert message.startswith("Updated cover letter for Solutions Architect at Anthropic\n")
    assert message.endswith("Reply: approve / reject / or tell me what else to change\n\nAttached: resume.pdf and cover_letter.pdf. If they're missing, tell me.")


from pypdf import PdfReader


def _pdf_text(path) -> str:
    return "\n".join(page.extract_text() for page in PdfReader(str(path)).pages)


def _recorder():
    events = []

    def send_call(text, recipient):
        events.append(("text", text))

    def send_file_call(path, recipient):
        events.append(("file", Path(path).name))

    return events, send_call, send_file_call


def _one_reply(text):
    return lambda db_path, recipient: [(text, None, 819319500000000000)]


def _write_archives(tmp_path):
    (tmp_path / "resume.md").write_text("resume archive")
    (tmp_path / "answers.md").write_text("answers archive")


def _save_pending_with_rendered_files(tmp_path, kind="top_pick", remaining_pool=()):
    files = messaging._render(_materials(), tmp_path / "outbox" / "2026-11-29-anthropic-top-pick")
    pending = PendingDecision(
        posting=_posting("Top Pick"), materials=_materials(), remaining_pool=list(remaining_pool),
        kind=kind, sent_at="2026-11-29T09:00:00+00:00", files=files,
    )
    state_path = tmp_path / "state.json"
    save_state(MessagingState(pending=pending, backlog=[], queued_offers=[], last_checked_at=None), state_path)
    return state_path, files


def _classified(monkeypatch, category, edit_target="", feedback="", backlog_index=-1):
    monkeypatch.setattr(
        messaging_module, "classify_reply",
        lambda text, context, api_call=None: {
            "category": category, "edit_target": edit_target, "feedback": feedback, "backlog_index": backlog_index,
        },
    )


def test_send_materials_message_sends_text_then_resume_then_cover_letter():
    events, send_call, send_file_call = _recorder()
    files = MaterialFiles(resume_pdf="/x/resume.pdf", cover_letter_pdf="/x/cover_letter.pdf")
    messaging.send_materials_message("hello", files, "user@example.com", send_call, send_file_call, confirm_call=_no_confirm)
    assert events == [("text", "hello"), ("file", "resume.pdf"), ("file", "cover_letter.pdf")]


def test_run_send_step_sends_pdfs_and_records_their_paths(tmp_path, monkeypatch):
    events, send_call, send_file_call = _recorder()
    monkeypatch.setattr(messaging, "run_pipeline", lambda *a, **k: [_scored()])
    monkeypatch.setattr(messaging, "tailor_top_pick", lambda *a, **k: _materials())
    messaging.run_send_step(
        tmp_path / "t", tmp_path / "l", tmp_path / "p", tmp_path / "r", tmp_path / "a",
        tmp_path / "state.json", "user@example.com",
        send_call=send_call, send_file_call=send_file_call, confirm_call=_no_confirm, outbox_dir=tmp_path / "outbox",
        now="2026-11-29T09:00:00+00:00",
    )
    assert events[0][0] == "text" and events[0][1].startswith("Today's pick: ")
    assert events[1:] == [("file", "resume.pdf"), ("file", "cover_letter.pdf")]
    files = load_state(tmp_path / "state.json").pending.files
    assert Path(files.resume_pdf).exists() and Path(files.cover_letter_pdf).exists()
    pick_folder = Path(files.resume_pdf).parent.parent
    assert pick_folder.parent == tmp_path / "outbox"
    assert pick_folder.name.startswith("2026-11-29-anthropic-solutions-architect-")


def test_run_send_step_uses_default_outbox_when_none_given(tmp_path, monkeypatch):
    monkeypatch.setattr(messaging, "run_pipeline", lambda *a, **k: [_scored()])
    monkeypatch.setattr(messaging, "tailor_top_pick", lambda *a, **k: _materials())
    messaging.run_send_step(
        tmp_path / "t", tmp_path / "l", tmp_path / "p", tmp_path / "r", tmp_path / "a",
        tmp_path / "state.json", "user@example.com",
        send_call=lambda t, r: None, send_file_call=lambda p, r: None, confirm_call=_no_confirm,
        now="2026-11-29T09:00:00+00:00",
    )
    files = load_state(tmp_path / "state.json").pending.files
    assert messaging.DEFAULT_OUTBOX_DIR in Path(files.resume_pdf).parents


def test_run_send_step_records_nothing_pending_when_a_file_send_fails(tmp_path, monkeypatch):
    monkeypatch.setattr(messaging, "run_pipeline", lambda *a, **k: [_scored()])
    monkeypatch.setattr(messaging, "tailor_top_pick", lambda *a, **k: _materials())

    def failing(path, recipient):
        raise RuntimeError("messages unavailable")

    with pytest.raises(RuntimeError):
        messaging.run_send_step(
            tmp_path / "t", tmp_path / "l", tmp_path / "p", tmp_path / "r", tmp_path / "a",
            tmp_path / "state.json", "user@example.com",
            send_call=lambda t, r: None, send_file_call=failing, confirm_call=_no_confirm, outbox_dir=tmp_path / "outbox",
        )
    assert load_state(tmp_path / "state.json").pending is None


def test_cover_letter_edit_resends_both_files_and_leaves_resume_content_unchanged(tmp_path, monkeypatch):
    state_path, files = _save_pending_with_rendered_files(tmp_path)
    resume_before = _pdf_text(files.resume_pdf)
    events, send_call, send_file_call = _recorder()
    _classified(monkeypatch, "edit", edit_target="cover_letter", feedback="shorter")
    monkeypatch.setattr(messaging, "revise_cover_letter", lambda *a, **k: "REVISED LETTER")
    _write_archives(tmp_path)
    messaging.run_check_replies_step(
        state_path, tmp_path / "resume.md", tmp_path / "answers.md", "user@example.com",
        query_call=_one_reply("shorter please"), send_call=send_call, send_file_call=send_file_call, confirm_call=_no_confirm,
        outbox_dir=tmp_path / "outbox", now="2026-11-29T10:00:00+00:00",
    )
    assert [e[0] for e in events] == ["text", "file", "file"]
    assert events[0][1].startswith("Updated cover letter for ")
    after = load_state(state_path).pending.files
    assert after != files
    assert Path(after.resume_pdf).parent.parent == Path(files.resume_pdf).parent.parent
    assert _pdf_text(after.resume_pdf) == resume_before
    assert "REVISED LETTER" in _pdf_text(after.cover_letter_pdf)
    assert "REVISED LETTER" not in _pdf_text(files.cover_letter_pdf)  # what was shown before is untouched


def test_approve_records_paths_to_pdfs_that_exist(tmp_path, monkeypatch):
    state_path, files = _save_pending_with_rendered_files(tmp_path)
    _classified(monkeypatch, "approve")
    messaging.run_check_replies_step(
        state_path, tmp_path / "resume.md", tmp_path / "answers.md", "user@example.com",
        query_call=_one_reply("yes"), send_call=lambda t, r: None, send_file_call=lambda p, r: None, confirm_call=_no_confirm,
        outbox_dir=tmp_path / "outbox", now="2026-11-29T10:00:00+00:00",
    )
    approved = load_state(state_path).approved[-1]
    assert approved.files == files and Path(approved.files.resume_pdf).exists()


def test_hold_carries_pdf_paths_into_the_backlog(tmp_path, monkeypatch):
    state_path, files = _save_pending_with_rendered_files(tmp_path, kind="backlog_offer")
    _classified(monkeypatch, "hold")
    messaging.run_check_replies_step(
        state_path, tmp_path / "resume.md", tmp_path / "answers.md", "user@example.com",
        query_call=_one_reply("hold it"), send_call=lambda t, r: None, send_file_call=lambda p, r: None, confirm_call=_no_confirm,
        outbox_dir=tmp_path / "outbox", now="2026-11-29T10:00:00+00:00",
    )
    state = load_state(state_path)
    assert state.pending is None and state.backlog[-1].files == files


def test_backlog_entry_without_files_gets_pdfs_rendered_when_resurfaced(tmp_path, monkeypatch):
    state_path = tmp_path / "state.json"
    entry = BacklogEntry(posting=_posting("Backlog Role"), materials=_materials(), added_at="2026-11-28T09:00:00+00:00")
    save_state(MessagingState(pending=None, backlog=[entry], queued_offers=[], last_checked_at="2026-11-28T09:00:00+00:00"), state_path)
    events, send_call, send_file_call = _recorder()
    _classified(monkeypatch, "backlog_reference", backlog_index=0)
    messaging.run_check_replies_step(
        state_path, tmp_path / "resume.md", tmp_path / "answers.md", "user@example.com",
        query_call=_one_reply("the backlog one"), send_call=send_call, send_file_call=send_file_call, confirm_call=_no_confirm,
        outbox_dir=tmp_path / "outbox", now="2026-11-29T10:00:00+00:00",
    )
    assert [e[0] for e in events] == ["text", "file", "file"]
    files = load_state(state_path).pending.files
    assert Path(files.resume_pdf).exists() and Path(files.cover_letter_pdf).exists()


def test_backlog_entry_whose_pdfs_were_deleted_gets_them_rendered_again(tmp_path, monkeypatch):
    state_path = tmp_path / "state.json"
    gone = MaterialFiles(str(tmp_path / "gone" / "resume.pdf"), str(tmp_path / "gone" / "cover_letter.pdf"))
    entry = BacklogEntry(posting=_posting("Backlog Role"), materials=_materials(), added_at="2026-11-28T09:00:00+00:00", files=gone)
    save_state(MessagingState(pending=None, backlog=[entry], queued_offers=[], last_checked_at="2026-11-28T09:00:00+00:00"), state_path)
    _classified(monkeypatch, "backlog_reference", backlog_index=0)
    messaging.run_check_replies_step(
        state_path, tmp_path / "resume.md", tmp_path / "answers.md", "user@example.com",
        query_call=_one_reply("the backlog one"), send_call=lambda t, r: None, send_file_call=lambda p, r: None, confirm_call=_no_confirm,
        outbox_dir=tmp_path / "outbox", now="2026-11-29T10:00:00+00:00",
    )
    files = load_state(state_path).pending.files
    assert files != gone and Path(files.resume_pdf).exists()


def test_reject_cascade_sends_pdfs_for_the_next_candidate(tmp_path, monkeypatch):
    next_candidate = ScoredPosting(posting=_posting("Next Candidate"), score=10.0, reasons=[], relevance_tier="worth considering")
    state_path, files = _save_pending_with_rendered_files(tmp_path, remaining_pool=[next_candidate])
    events, send_call, send_file_call = _recorder()
    _classified(monkeypatch, "reject")
    monkeypatch.setattr(messaging, "tailor_top_pick", lambda *a, **k: _materials())
    messaging.run_check_replies_step(
        state_path, tmp_path / "resume.md", tmp_path / "answers.md", "user@example.com",
        query_call=_one_reply("no"), send_call=send_call, send_file_call=send_file_call, confirm_call=_no_confirm,
        outbox_dir=tmp_path / "outbox", now="2026-11-29T10:00:00+00:00",
    )
    assert [e[0] for e in events] == ["text", "file", "file"]
    pending = load_state(state_path).pending
    assert pending.posting.title == "Next Candidate"
    assert "next-candidate" in Path(pending.files.resume_pdf).parent.parent.name
    assert pending.files != files


def test_promoted_same_day_offer_sends_pdfs(tmp_path, monkeypatch):
    state_path, _ = _save_pending_with_rendered_files(tmp_path)
    state = load_state(state_path)
    offer = ScoredPosting(posting=_posting("Queued Role"), score=15.0, reasons=[], relevance_tier="strong fit")
    save_state(replace(state, queued_offers=[offer]), state_path)
    events, send_call, send_file_call = _recorder()
    _classified(monkeypatch, "approve")
    monkeypatch.setattr(messaging, "tailor_top_pick", lambda *a, **k: _materials())
    messaging.run_check_replies_step(
        state_path, tmp_path / "resume.md", tmp_path / "answers.md", "user@example.com",
        query_call=_one_reply("yes"), send_call=send_call, send_file_call=send_file_call, confirm_call=_no_confirm,
        outbox_dir=tmp_path / "outbox", now="2026-11-29T10:00:00+00:00",
    )
    assert [e[0] for e in events] == ["text", "text", "file", "file"]
    pending = load_state(state_path).pending
    assert pending.posting.title == "Queued Role" and Path(pending.files.resume_pdf).exists()


@pytest.mark.parametrize("action,step_name", [("send", "run_send_step"), ("check-replies", "run_check_replies_step")])
def test_main_passes_outbox_to_both_steps(monkeypatch, action, step_name):
    monkeypatch.setenv("ACCIO_RECIPIENT_HANDLE", "user@example.com")
    monkeypatch.setattr(messaging_module, "_load_dotenv", lambda *a, **k: None)
    calls = []
    monkeypatch.setattr(messaging_module, step_name, lambda *a, **k: calls.append(k))
    monkeypatch.setattr(sys, "argv", ["accio", action, "--outbox", "/tmp/o"])
    messaging_module.main()
    assert calls[0]["outbox_dir"] == Path("/tmp/o")


import sqlite3


def test_confirm_returns_true_when_every_file_has_a_delivered_row():
    rows = [("resume.pdf", 5, 1, 0), ("cover_letter.pdf", 5, 1, 0)]
    assert messaging.confirm_attachments_delivered(
        ["resume.pdf", "cover_letter.pdf"], "2026-11-29T09:00:00+00:00",
        status_call=lambda db, names, ns: rows, sleep=lambda s: None) is True


def test_confirm_passes_the_send_time_as_mac_nanoseconds():
    seen = []

    def status_call(db, names, ns):
        seen.append((names, ns))
        return [("resume.pdf", 5, 1, 0)]

    messaging.confirm_attachments_delivered(
        ["resume.pdf"], "2026-11-29T09:05:00+00:00", status_call=status_call, sleep=lambda s: None)
    assert seen == [(["resume.pdf"], 817635900000000000)]


def test_confirm_polls_until_delivered():
    answers = iter([[], [("resume.pdf", 5, 1, 0)]])
    sleeps = []
    assert messaging.confirm_attachments_delivered(
        ["resume.pdf"], "2026-11-29T09:00:00+00:00",
        status_call=lambda db, names, ns: next(answers), sleep=sleeps.append, interval=3.0) is True
    assert sleeps == [3.0]


def test_confirm_returns_false_after_all_attempts():
    sleeps = []
    assert messaging.confirm_attachments_delivered(
        ["resume.pdf"], "2026-11-29T09:00:00+00:00",
        status_call=lambda db, names, ns: [("resume.pdf", 0, 0, 0)], sleep=sleeps.append, attempts=3) is False
    assert len(sleeps) == 2


def test_confirm_returns_false_when_only_one_of_two_files_is_delivered():
    assert messaging.confirm_attachments_delivered(
        ["resume.pdf", "cover_letter.pdf"], "2026-11-29T09:00:00+00:00",
        status_call=lambda db, names, ns: [("resume.pdf", 5, 1, 0)], sleep=lambda s: None, attempts=2) is False


def test_confirm_returns_none_when_database_cannot_be_opened(caplog):
    calls = []

    def denied(db, names, ns):
        calls.append(1)
        raise sqlite3.OperationalError("authorization denied")

    with caplog.at_level(logging.WARNING):
        assert messaging.confirm_attachments_delivered(
            ["resume.pdf"], "2026-11-29T09:00:00+00:00", status_call=denied, sleep=lambda s: None) is None
    assert len(calls) == 1
    assert "unconfirmed" in caplog.text.lower()


def test_send_materials_message_warns_user_when_delivery_is_not_confirmed():
    events, send_call, send_file_call = _recorder()
    files = MaterialFiles("/x/resume.pdf", "/x/cover_letter.pdf")
    messaging.send_materials_message("hello", files, "u@example.com", send_call, send_file_call, confirm_call=lambda *a, **k: False)
    assert len(events) == 4 and events[-1] == ("text", messaging.format_attachment_warning())


def test_send_materials_message_stays_quiet_when_delivery_cannot_be_checked():
    events, send_call, send_file_call = _recorder()
    files = MaterialFiles("/x/resume.pdf", "/x/cover_letter.pdf")
    messaging.send_materials_message("hello", files, "u@example.com", send_call, send_file_call, confirm_call=lambda *a, **k: None)
    assert len(events) == 3


def test_send_materials_message_asks_about_both_filenames_sent_after_now():
    asked = []

    def confirm_call(filenames, sent_after):
        asked.append((filenames, sent_after))
        return True

    files = MaterialFiles("/x/resume.pdf", "/x/cover_letter.pdf")
    messaging.send_materials_message("hello", files, "u@example.com", lambda t, r: None, lambda p, r: None, confirm_call=confirm_call)
    filenames, sent_after = asked[0]
    assert filenames == ["resume.pdf", "cover_letter.pdf"]
    assert sent_after.endswith("+00:00")


def test_run_send_step_passes_confirm_call_through(tmp_path, monkeypatch):
    monkeypatch.setattr(messaging, "run_pipeline", lambda *a, **k: [_scored()])
    monkeypatch.setattr(messaging, "tailor_top_pick", lambda *a, **k: _materials())
    sends = []
    messaging.run_send_step(
        tmp_path / "t", tmp_path / "l", tmp_path / "p", tmp_path / "r", tmp_path / "a",
        tmp_path / "state.json", "user@example.com",
        send_call=lambda text, recipient: sends.append(text), send_file_call=lambda p, r: None,
        confirm_call=lambda *a, **k: False, outbox_dir=tmp_path / "outbox",
    )
    assert sends[-1] == messaging.format_attachment_warning()
    assert load_state(tmp_path / "state.json").pending is not None


def test_default_attachment_status_call_reads_only_outgoing_rows_after_the_send(tmp_path, monkeypatch):
    db_path = tmp_path / "fake_chat.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE message (ROWID INTEGER PRIMARY KEY, date INTEGER, is_from_me INTEGER, is_sent INTEGER, error INTEGER);
        CREATE TABLE attachment (ROWID INTEGER PRIMARY KEY, transfer_name TEXT, transfer_state INTEGER);
        CREATE TABLE message_attachment_join (message_id INTEGER, attachment_id INTEGER);
        INSERT INTO message VALUES (1, 200, 1, 1, 0), (2, 50, 1, 1, 0), (3, 200, 0, 0, 0), (4, 200, 1, 1, 0);
        INSERT INTO attachment VALUES (10, 'resume.pdf', 5), (11, 'resume.pdf', 5), (12, 'resume.pdf', 5), (13, 'other.pdf', 5);
        INSERT INTO message_attachment_join VALUES (1, 10), (2, 11), (3, 12), (4, 13);
        """
    )
    conn.commit()
    conn.close()

    opened = []
    real_connect = sqlite3.connect

    def recording_connect(target, **kwargs):
        opened.append((target, kwargs))
        return real_connect(target, **kwargs)

    monkeypatch.setattr(messaging.sqlite3, "connect", recording_connect)
    rows = _original_default_attachment_status_call(db_path, ["resume.pdf", "cover_letter.pdf"], 100)
    assert rows == [("resume.pdf", 5, 1, 0)]
    assert opened == [(f"file:{db_path}?mode=ro", {"uri": True})]


def test_attachment_row_delivered_rule():
    assert messaging._attachment_row_delivered(("resume.pdf", 5, 1, 0)) is True
    assert messaging._attachment_row_delivered(("resume.pdf", 5, 1, 22)) is False
    assert messaging._attachment_row_delivered(("resume.pdf", 0, 1, 0)) is False
    assert messaging._attachment_row_delivered(("resume.pdf", 5, 0, 0)) is False


def test_conftest_blocks_real_attachment_status_call():
    with pytest.raises(RuntimeError, match="attachment read attempted"):
        messaging._default_attachment_status_call(Path("/x/chat.db"), ["resume.pdf"], 0)


from datetime import datetime, timezone








def test_every_materials_message_says_what_is_attached():
    line = "Attached: resume.pdf and cover_letter.pdf. If they're missing, tell me."
    entry = BacklogEntry(posting=_posting(), materials=_materials(), added_at="2026-11-28T09:00:00+00:00")
    for message in (
        format_decision_message(_scored(), _materials()),
        format_backlog_offer_message(_scored(), _materials()),
        format_backlog_offer_message_from_entry(entry),
        format_revision_message(_posting(), _materials(), "resume"),
    ):
        assert message.endswith(line)


def test_send_materials_message_tells_the_user_when_a_file_fails_to_send_then_raises():
    texts = []

    def failing(path, recipient):
        raise RuntimeError("messages unavailable")

    files = MaterialFiles("/x/resume.pdf", "/x/cover_letter.pdf")
    with pytest.raises(RuntimeError, match="messages unavailable"):
        messaging.send_materials_message("hello", files, "u@example.com", lambda t, r: texts.append(t), failing, confirm_call=_no_confirm)
    assert texts == ["hello", messaging.format_attachments_failed_message()]


def test_send_materials_message_survives_an_unexpected_delivery_check_error():
    events, send_call, send_file_call = _recorder()

    def broken(*args, **kwargs):
        raise ValueError("schema changed")

    files = MaterialFiles("/x/resume.pdf", "/x/cover_letter.pdf")
    messaging.send_materials_message("hello", files, "u@example.com", send_call, send_file_call, confirm_call=broken)
    assert len(events) == 3


def test_send_materials_message_survives_a_failed_warning_send():
    texts = []

    def send_call(text, recipient):
        if texts:
            raise RuntimeError("messages unavailable")
        texts.append(text)

    files = MaterialFiles("/x/resume.pdf", "/x/cover_letter.pdf")
    messaging.send_materials_message("hello", files, "u@example.com", send_call, lambda p, r: None, confirm_call=lambda *a, **k: False)
    assert texts == ["hello"]


def test_run_send_step_stamps_sent_at_before_the_delivery_check_runs(tmp_path, monkeypatch):
    monkeypatch.setattr(messaging, "run_pipeline", lambda *a, **k: [_scored()])
    monkeypatch.setattr(messaging, "tailor_top_pick", lambda *a, **k: _materials())
    check_started = []

    def confirm_call(filenames, sent_after):
        import time

        time.sleep(0.02)
        check_started.append(datetime.now(timezone.utc))
        time.sleep(0.02)
        return None

    messaging.run_send_step(
        tmp_path / "t", tmp_path / "l", tmp_path / "p", tmp_path / "r", tmp_path / "a",
        tmp_path / "state.json", "user@example.com",
        send_call=lambda t, r: None, send_file_call=lambda p, r: None, confirm_call=confirm_call,
        outbox_dir=tmp_path / "outbox",
    )
    sent_at = datetime.fromisoformat(load_state(tmp_path / "state.json").pending.sent_at)
    assert sent_at <= check_started[0]


def test_failed_reject_cascade_send_does_not_leave_the_rejected_posting_pending(tmp_path, monkeypatch):
    next_candidate = ScoredPosting(posting=_posting("Next Candidate"), score=10.0, reasons=[], relevance_tier="worth considering")
    state_path, _ = _save_pending_with_rendered_files(tmp_path, remaining_pool=[next_candidate])
    _classified(monkeypatch, "reject")
    monkeypatch.setattr(messaging, "tailor_top_pick", lambda *a, **k: _materials())

    def failing(path, recipient):
        raise RuntimeError("messages unavailable")

    with pytest.raises(RuntimeError):
        messaging.run_check_replies_step(
            state_path, tmp_path / "resume.md", tmp_path / "answers.md", "user@example.com",
            query_call=_one_reply("no"), send_call=lambda t, r: None, send_file_call=failing, confirm_call=_no_confirm,
            outbox_dir=tmp_path / "outbox", now="2026-11-29T10:00:00+00:00",
        )
    assert load_state(state_path).pending is None


def test_failed_edit_resend_keeps_pending_on_the_pdfs_the_user_last_saw(tmp_path, monkeypatch):
    state_path, files = _save_pending_with_rendered_files(tmp_path)
    letter_before = _pdf_text(files.cover_letter_pdf)
    _classified(monkeypatch, "edit", edit_target="cover_letter", feedback="shorter")
    monkeypatch.setattr(messaging, "revise_cover_letter", lambda *a, **k: "REVISED LETTER")
    _write_archives(tmp_path)

    def failing(text, recipient):
        raise RuntimeError("messages unavailable")

    with pytest.raises(RuntimeError):
        messaging.run_check_replies_step(
            state_path, tmp_path / "resume.md", tmp_path / "answers.md", "user@example.com",
            query_call=_one_reply("shorter"), send_call=failing, send_file_call=lambda p, r: None, confirm_call=_no_confirm,
            outbox_dir=tmp_path / "outbox", now="2026-11-29T10:00:00+00:00",
        )
    pending = load_state(state_path).pending
    assert pending.files == files and pending.materials.cover_letter_text == "letter"
    assert _pdf_text(pending.files.cover_letter_pdf) == letter_before


def test_approved_pdfs_survive_a_same_day_offer_for_the_same_company_and_title(tmp_path, monkeypatch):
    london = _posting("Solutions Architect")
    london_materials = _tm("RESUME FOR LONDON", "letter", [])
    files = messaging._render(london_materials, messaging.outbox_folder(tmp_path / "outbox", london, "2026-11-29T09:00:00+00:00"))
    new_york = replace(london, location="New York", url="https://example.com/2")
    offer = ScoredPosting(posting=new_york, score=15.0, reasons=[], relevance_tier="strong fit")
    state_path = tmp_path / "state.json"
    save_state(MessagingState(
        pending=PendingDecision(london, london_materials, [], "top_pick", "2026-11-29T09:00:00+00:00", files=files),
        backlog=[], queued_offers=[offer], last_checked_at=None,
    ), state_path)
    _classified(monkeypatch, "approve")
    monkeypatch.setattr(messaging, "tailor_top_pick", lambda *a, **k: _tm("RESUME FOR NEW YORK", "letter", []))
    messaging.run_check_replies_step(
        state_path, tmp_path / "resume.md", tmp_path / "answers.md", "user@example.com",
        query_call=_one_reply("yes"), send_call=lambda t, r: None, send_file_call=lambda p, r: None, confirm_call=_no_confirm,
        outbox_dir=tmp_path / "outbox", now="2026-11-29T10:00:00+00:00",
    )
    state = load_state(state_path)
    assert "RESUME FOR LONDON" in _pdf_text(state.approved[-1].files.resume_pdf)
    assert "RESUME FOR NEW YORK" in _pdf_text(state.pending.files.resume_pdf)
    assert state.approved[-1].files != state.pending.files


def test_message_shows_summary_and_count_not_a_list():
    materials = _tm("[GAP: no Spark] [GAP: no Java]", summary="Mostly missing platform experience.")
    message = format_decision_message(_scored(), materials)
    assert "Needs your attention (2 gaps): Mostly missing platform experience." in message
    assert "- resume:" not in message and "no Spark" not in message


def test_message_uses_fallback_when_summary_is_empty():
    message = format_decision_message(_scored(), _tm("[GAP: a]"))
    assert "Needs your attention (1 gap): 1 gap in the resume.\n" in message


def test_message_counts_gaps_in_answers():
    materials = _tm("clean", "clean", [("Why us?", "Because [GAP: no stated reason]"), ("Salary?", "[GAP: not in archive]")])
    assert "Needs your attention (2 gaps): 2 gaps in the answers." in format_decision_message(_scored(), materials)


def test_message_reports_placeholders_and_unprintable_characters_without_a_gap_count():
    materials = _tm("Shipped 🚀 for [Client]", "clean")
    message = format_decision_message(_scored(), materials)
    assert "Needs your attention: 1 unfilled placeholder; 1 character the PDF can't print." in message


def test_message_reports_layout_notes():
    message = format_decision_message(_scored(), _tm(notes=["resume still runs to 2 pages"]))
    assert "Needs your attention: resume still runs to 2 pages." in message


def test_message_has_no_attention_block_when_nothing_needs_it():
    assert "Needs your attention" not in format_decision_message(_scored(), _tm("clean", "clean"))


def test_message_never_truncates():
    summary = ("word " * 200).strip()
    assert summary in format_decision_message(_scored(), _tm("[GAP: a]", summary=summary))


def test_message_names_changed_titles_and_marks_new_ones():
    baseline = _resume_doc()
    resume = replace(baseline, experience=[
        replace(baseline.experience[0], title="Solutions Lead"),
        replace(baseline.experience[1], title="Chief Wizard"),
    ])
    materials = replace(_tm(), resume=resume)
    message = format_decision_message(_scored(), materials, baseline)
    assert "Titles used: Acme as Solutions Lead; Beta as Chief Wizard (new)" in message


def test_message_has_no_titles_line_when_unchanged_or_without_a_baseline():
    assert "Titles used" not in format_decision_message(_scored(), _tm(), _resume_doc())
    assert "Titles used" not in format_decision_message(_scored(), _tm())


def test_resume_edit_is_refitted_and_resummarised_before_resend(tmp_path, monkeypatch):
    state_path, files = _save_pending_with_rendered_files(tmp_path)
    events, send_call, send_file_call = _recorder()
    _classified(monkeypatch, "edit", edit_target="resume", feedback="lead with pricing")
    order = []
    revised = _resume_doc("REVISED BULLET [GAP: pricing depth]")

    def fake_revise(posting, baseline, resume_archive, previous, feedback, api_call=None):
        order.append(("revise", feedback, previous.experience[0].bullets[0]))
        return revised

    def fake_fit(doc, posting, resume_archive, api_call=None, **kwargs):
        order.append(("fit", doc.experience[0].bullets[0]))
        return doc, ["1 line still ends short"]

    monkeypatch.setattr(messaging, "revise_resume", fake_revise)
    monkeypatch.setattr(messaging, "fit_resume_to_page", fake_fit)
    _write_archives(tmp_path)
    messaging.run_check_replies_step(
        state_path, tmp_path / "resume.md", tmp_path / "answers.md", "user@example.com",
        query_call=_one_reply("lead with pricing"), send_call=send_call, send_file_call=send_file_call, confirm_call=_no_confirm,
        summary_api_call=lambda s, p: _FakeTextResponse("Pricing depth is unsupported."),
        outbox_dir=tmp_path / "outbox", now="2026-11-29T10:00:00+00:00",
    )
    assert order == [("revise", "lead with pricing", "resume"), ("fit", "REVISED BULLET [GAP: pricing depth]")]
    assert [e[0] for e in events] == ["text", "file", "file"]
    assert "Needs your attention (1 gap): Pricing depth is unsupported." in events[0][1]
    pending = load_state(state_path).pending
    assert pending.materials.resume == revised and pending.materials.layout_notes == ["1 line still ends short"]
    assert "REVISED BULLET" in _pdf_text(pending.files.resume_pdf) and pending.files != files


def test_cover_letter_edit_is_refitted_before_resend(tmp_path, monkeypatch):
    state_path, _files = _save_pending_with_rendered_files(tmp_path)
    _classified(monkeypatch, "edit", edit_target="cover_letter", feedback="shorter")
    order = []
    monkeypatch.setattr(messaging, "revise_cover_letter", lambda *a, **k: order.append("revise") or "REVISED LETTER")

    def fake_fit(body, subject, name, posting, voice_samples, api_call=None, **kwargs):
        order.append(("fit", body, subject, name))
        return "FITTED LETTER", []

    monkeypatch.setattr(messaging, "fit_cover_letter_to_page", fake_fit)
    _write_archives(tmp_path)
    messaging.run_check_replies_step(
        state_path, tmp_path / "resume.md", tmp_path / "answers.md", "user@example.com",
        query_call=_one_reply("shorter"), send_call=lambda t, r: None, send_file_call=lambda p, r: None, confirm_call=_no_confirm,
        summary_api_call=_must_not_be_called,
        outbox_dir=tmp_path / "outbox", now="2026-11-29T10:00:00+00:00",
    )
    assert order == ["revise", ("fit", "REVISED LETTER", "Subject: Application", "Jane Doe")]
    pending = load_state(state_path).pending
    assert pending.materials.cover_letter_text == "FITTED LETTER"
    assert "FITTED LETTER" in _pdf_text(pending.files.cover_letter_pdf)


def test_send_step_passes_baseline_and_voice_samples_to_tailoring(tmp_path, monkeypatch):
    captured = {}

    def fake_tailor(top_pick, resume_archive_path, answers_archive_path, baseline_path, voice_samples_dir, **kwargs):
        captured["baseline"] = baseline_path
        captured["voice"] = voice_samples_dir
        return _materials()

    monkeypatch.setattr(messaging, "run_pipeline", lambda *a, **k: [_scored()])
    monkeypatch.setattr(messaging, "tailor_top_pick", fake_tailor)
    messaging.run_send_step(
        tmp_path / "t", tmp_path / "l", tmp_path / "p", tmp_path / "r", tmp_path / "a",
        tmp_path / "state.json", "user@example.com",
        send_call=lambda t, r: None, send_file_call=lambda p, r: None, confirm_call=_no_confirm,
        outbox_dir=tmp_path / "outbox", baseline_path=tmp_path / "base.json", voice_samples_dir=tmp_path / "voice",
    )
    assert captured == {"baseline": tmp_path / "base.json", "voice": tmp_path / "voice"}


def test_send_step_names_changed_titles_using_the_baseline_file(tmp_path, monkeypatch):
    baseline = _resume_doc()
    (tmp_path / "base.json").write_text(json.dumps(resume_to_dict(baseline)))
    tailored = replace(_materials(), resume=replace(baseline, experience=[
        replace(baseline.experience[0], title="Solutions Lead"), baseline.experience[1],
    ]))
    monkeypatch.setattr(messaging, "run_pipeline", lambda *a, **k: [_scored()])
    monkeypatch.setattr(messaging, "tailor_top_pick", lambda *a, **k: tailored)
    texts = []
    messaging.run_send_step(
        tmp_path / "t", tmp_path / "l", tmp_path / "p", tmp_path / "r", tmp_path / "a",
        tmp_path / "state.json", "user@example.com",
        send_call=lambda t, r: texts.append(t), send_file_call=lambda p, r: None, confirm_call=_no_confirm,
        outbox_dir=tmp_path / "outbox", baseline_path=tmp_path / "base.json",
    )
    assert "Titles used: Acme as Solutions Lead" in texts[0]


@pytest.mark.parametrize("action,step_name", [("send", "run_send_step"), ("check-replies", "run_check_replies_step")])
def test_main_passes_baseline_and_voice_samples(monkeypatch, action, step_name):
    monkeypatch.setenv("ACCIO_RECIPIENT_HANDLE", "user@example.com")
    monkeypatch.setattr(messaging_module, "_load_dotenv", lambda *a, **k: None)
    calls = []
    monkeypatch.setattr(messaging_module, step_name, lambda *a, **k: calls.append(k))
    monkeypatch.setattr(sys, "argv", ["accio", action, "--baseline", "/tmp/b.json", "--voice-samples", "/tmp/voice"])
    messaging_module.main()
    assert calls[0]["baseline_path"] == Path("/tmp/b.json") and calls[0]["voice_samples_dir"] == Path("/tmp/voice")


def test_send_step_names_every_title_when_the_baseline_file_is_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(messaging, "run_pipeline", lambda *a, **k: [_scored()])
    monkeypatch.setattr(messaging, "tailor_top_pick", lambda *a, **k: _materials())
    texts = []
    messaging.run_send_step(
        tmp_path / "t", tmp_path / "l", tmp_path / "p", tmp_path / "r", tmp_path / "a",
        tmp_path / "state.json", "user@example.com",
        send_call=lambda t, r: texts.append(t), send_file_call=lambda p, r: None, confirm_call=_no_confirm,
        outbox_dir=tmp_path / "outbox", baseline_path=tmp_path / "missing.json",
    )
    assert "Titles used: Acme as Analytics Lead; Beta as Analyst" in texts[0]


def test_defaults_for_owner_files_are_redirected_in_tests():
    assert not messaging.DEFAULT_BASELINE_PATH.exists() and not messaging.DEFAULT_VOICE_SAMPLES_DIR.exists()
    assert "data" not in messaging.DEFAULT_BASELINE_PATH.parts[:1]


def test_message_lists_other_cities_for_a_merged_role():
    posting = replace(_posting(), other_locations=("Amsterdam", "Munich"))
    scored = replace(_scored(), posting=posting)
    message = format_decision_message(scored, _materials())
    assert "Anthropic · London\nAlso in: Amsterdam, Munich\nhttps://example.com/1" in message


def test_message_caps_the_other_cities_it_lists():
    posting = replace(_posting(), other_locations=tuple(f"City {i}" for i in range(8)))
    message = format_decision_message(replace(_scored(), posting=posting), _materials())
    assert "Also in: City 0, City 1, City 2, City 3, City 4 and 3 more\n" in message


def test_message_has_no_also_in_line_for_a_single_location():
    assert "Also in" not in format_decision_message(_scored(), _materials())


def test_backlog_offer_from_entry_lists_other_cities():
    entry = BacklogEntry(posting=replace(_posting("Role B"), other_locations=("Paris",)), materials=_materials(), added_at="2026-11-28T09:00:00+00:00")
    assert "Also in: Paris\n" in format_backlog_offer_message_from_entry(entry)


# ---- edits that span documents, and facts the owner states

def test_classification_tool_allows_a_materials_target_and_facts():
    properties = messaging.CLASSIFICATION_TOOL["input_schema"]["properties"]
    assert "materials" in properties["edit_target"]["enum"]
    assert properties["facts"]["type"] == "array"
    assert "facts" in messaging.CLASSIFICATION_TOOL["input_schema"]["required"]


def test_classification_prompt_explains_materials_and_facts():
    prompt = build_classification_prompt("i am a british citizen", "Pending: Role at Co")
    assert "'materials'" in prompt and "facts" in prompt


def test_classify_reply_returns_cleaned_facts():
    response = _FakeToolResponse(content=[_FakeToolUseBlock({
        "category": "edit", "edit_target": "materials", "feedback": "add PRD work",
        "backlog_index": -1, "facts": ["  I have written PRDs. ", ""],
    })])
    result = classify_reply("x", "Pending: Role at Co", api_call=lambda s, p: response)
    assert result["edit_target"] == "materials" and result["facts"] == ["I have written PRDs."]


def test_classify_reply_tolerates_a_response_without_facts():
    response = _FakeToolResponse(content=[_FakeToolUseBlock({"category": "approve", "edit_target": "", "feedback": "", "backlog_index": -1})])
    assert classify_reply("yes", "Pending: Role at Co", api_call=lambda s, p: response)["facts"] == []


def _classified_with_facts(monkeypatch, edit_target, facts, feedback="apply these"):
    monkeypatch.setattr(
        messaging_module, "classify_reply",
        lambda text, context, api_call=None: {
            "category": "edit", "edit_target": edit_target, "feedback": feedback, "backlog_index": -1, "facts": facts,
        },
    )


def _run_edit(tmp_path, state_path, send_call, send_file_call=lambda p, r: None, **kwargs):
    messaging.run_check_replies_step(
        state_path, tmp_path / "resume.md", tmp_path / "answers.md", "user@example.com",
        query_call=_one_reply("edit"), send_call=send_call, send_file_call=send_file_call, confirm_call=_no_confirm,
        summary_api_call=lambda s, p: _FakeTextResponse(""), outbox_dir=tmp_path / "outbox",
        facts_path=tmp_path / "facts.md", now="2026-11-29T10:00:00+00:00", **kwargs,
    )


def test_materials_edit_revises_resume_then_letter_and_resends_both(tmp_path, monkeypatch):
    state_path, files = _save_pending_with_rendered_files(tmp_path)
    events, send_call, send_file_call = _recorder()
    _classified_with_facts(monkeypatch, "materials", [])
    order = []
    revised_resume = _resume_doc("REVISED BULLET")

    def fake_revise_resume(posting, baseline, resume_archive, previous, feedback, api_call=None):
        order.append("resume")
        return revised_resume

    def fake_revise_letter(posting, resume_archive, answers_archive, resume, previous, feedback, voice_samples, api_call=None):
        order.append(("letter", resume.experience[0].bullets[0]))
        return "REVISED LETTER"

    monkeypatch.setattr(messaging, "revise_resume", fake_revise_resume)
    monkeypatch.setattr(messaging, "revise_cover_letter", fake_revise_letter)
    monkeypatch.setattr(messaging, "fit_resume_to_page", lambda doc, posting, archive, api_call=None: (doc, []))
    monkeypatch.setattr(messaging, "fit_cover_letter_to_page", lambda body, subject, name, posting, voice, api_call=None: (body, []))
    _write_archives(tmp_path)
    _run_edit(tmp_path, state_path, send_call, send_file_call)
    assert order == ["resume", ("letter", "REVISED BULLET")]
    assert [e[0] for e in events] == ["text", "file", "file"]
    assert events[0][1].startswith("Updated resume and cover letter for Top Pick at Anthropic")
    pending = load_state(state_path).pending
    assert pending.materials.resume == revised_resume and pending.materials.cover_letter_text == "REVISED LETTER"
    assert pending.files != files and "REVISED BULLET" in _pdf_text(pending.files.resume_pdf)


def test_facts_in_a_reply_are_saved_and_given_to_the_revision(tmp_path, monkeypatch):
    state_path, _files = _save_pending_with_rendered_files(tmp_path)
    texts = []
    _classified_with_facts(monkeypatch, "resume", ["I am a British citizen.", "I have written PRDs."])
    archives = []

    def fake_revise_resume(posting, baseline, resume_archive, previous, feedback, api_call=None):
        archives.append(resume_archive)
        return _resume_doc("REVISED")

    monkeypatch.setattr(messaging, "revise_resume", fake_revise_resume)
    monkeypatch.setattr(messaging, "fit_resume_to_page", lambda doc, posting, archive, api_call=None: (doc, []))
    _write_archives(tmp_path)
    _run_edit(tmp_path, state_path, lambda t, r: texts.append(t))
    saved = (tmp_path / "facts.md").read_text()
    assert "- (2026-11-29) I am a British citizen.\n" in saved and "- (2026-11-29) I have written PRDs.\n" in saved
    assert "I am a British citizen." in archives[0] and "settled facts" in archives[0]
    assert "Noted for future applications:\n- I am a British citizen.\n- I have written PRDs." in texts[0]


def test_an_edit_that_changes_nothing_says_so_and_sends_no_files(tmp_path, monkeypatch):
    state_path, files = _save_pending_with_rendered_files(tmp_path)
    events, send_call, send_file_call = _recorder()
    _classified_with_facts(monkeypatch, "answers", [])
    import accio.applications as applications_module
    monkeypatch.setattr(applications_module, "fetch_application_questions", lambda posting: [])
    _write_archives(tmp_path)
    before = load_state(state_path).pending.materials
    _run_edit(tmp_path, state_path, send_call, send_file_call)
    assert [e[0] for e in events] == ["text"]
    assert "didn't change anything" in events[0][1] and "Updated" not in events[0][1]
    pending = load_state(state_path).pending
    assert pending.files == files and pending.materials.question_answers == before.question_answers


def test_send_step_passes_the_facts_file_to_tailoring(tmp_path, monkeypatch):
    captured = {}

    def fake_tailor(*args, **kwargs):
        captured.update(kwargs)
        return _materials()

    monkeypatch.setattr(messaging, "run_pipeline", lambda *a, **k: [_scored()])
    monkeypatch.setattr(messaging, "tailor_top_pick", fake_tailor)
    messaging.run_send_step(
        tmp_path / "t", tmp_path / "l", tmp_path / "p", tmp_path / "r", tmp_path / "a",
        tmp_path / "state.json", "user@example.com",
        send_call=lambda t, r: None, send_file_call=lambda p, r: None, confirm_call=_no_confirm,
        outbox_dir=tmp_path / "outbox", facts_path=tmp_path / "facts.md",
    )
    assert captured["facts_path"] == tmp_path / "facts.md"


def test_default_facts_file_is_redirected_in_tests():
    assert not messaging.DEFAULT_FACTS_PATH.exists() and messaging.DEFAULT_FACTS_PATH.parts[0] != "data"


def test_why_line_starts_each_sentence_with_a_capital():
    scored = ScoredPosting(posting=_posting("Role"), score=1.0, relevance_tier="strong fit",
                           reasons=["relevance (strong fit): customer-embedded role"])
    assert "Why: Strong fit. Customer-embedded role\n" in format_decision_message(scored, _materials())
