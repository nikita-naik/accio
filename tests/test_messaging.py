import logging
from datetime import date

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
    parse_classification,
    send_imessage,
)
from accio.messaging_state import BacklogEntry, MessagingState, PendingDecision, load_state, save_state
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

    messaging._default_send_call('Say "hi"', "user@example.com")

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
    # Mac absolute time: nanoseconds since 2001-01-01T00:00:00. This value
    # corresponds to 2026-11-29T09:05:00 -- computed as
    # int((datetime(2026, 11, 29, 9, 5, 0) - datetime(2001, 1, 1)).total_seconds() * 1e9)
    fake_rows = [("yes, looks good", 817635900000000000)]

    def fake_query_call(db_path):
        return fake_rows

    messages = fetch_new_messages(
        since="2026-11-29T00:00:00", query_call=fake_query_call, db_path=tmp_path / "chat.db"
    )

    assert messages == [{"text": "yes, looks good", "date": "2026-11-29T09:05:00"}]


def test_fetch_new_messages_handles_empty_text():
    def fake_query_call(db_path):
        return [(None, 817635900000000000)]

    messages = fetch_new_messages(
        since="2026-11-29T00:00:00", query_call=fake_query_call, db_path="unused"
    )

    assert messages == [{"text": "", "date": "2026-11-29T09:05:00"}]


def test_fetch_new_messages_returns_empty_list_when_no_rows():
    messages = fetch_new_messages(
        since="2026-11-29T00:00:00", query_call=lambda db_path: [], db_path="unused"
    )

    assert messages == []


def test_fetch_new_messages_filters_out_rows_at_or_before_since():
    # Row exactly at `since` and one before it should both be excluded;
    # only the strictly-newer row should be returned.
    since_ns = 817635900000000000  # 2026-11-29T09:05:00
    at_since_row = ("at since", since_ns)
    before_since_row = ("before since", since_ns - 1_000_000_000)  # 1s earlier
    after_since_row = ("after since", since_ns + 1_000_000_000)  # 1s later

    def fake_query_call(db_path):
        return [before_since_row, at_since_row, after_since_row]

    messages = fetch_new_messages(
        since="2026-11-29T09:05:00", query_call=fake_query_call, db_path="unused"
    )

    assert messages == [{"text": "after since", "date": "2026-11-29T09:05:01"}]


def test_fetch_new_messages_defaults_to_chat_db_under_home_and_default_query_call(monkeypatch):
    captured = []

    def fake_default_query_call(db_path):
        captured.append(db_path)
        return []

    monkeypatch.setattr(messaging, "_default_query_call", fake_default_query_call)

    fetch_new_messages(since="2026-11-29T00:00:00")

    assert len(captured) == 1
    assert captured[0] == messaging.Path.home() / "Library" / "Messages" / "chat.db"


def test_default_query_call_opens_db_readonly_and_runs_expected_query(monkeypatch, tmp_path):
    captured_calls = []

    class FakeCursor:
        def fetchall(self):
            return [("hi", 817635900000000000)]

    class FakeConnection:
        def execute(self, sql):
            captured_calls.append(sql)
            return FakeCursor()

        def close(self):
            captured_calls.append("closed")

    def fake_connect(uri_str, uri):
        captured_calls.append((uri_str, uri))
        return FakeConnection()

    monkeypatch.setattr(messaging.sqlite3, "connect", fake_connect)

    db_path = tmp_path / "chat.db"
    rows = messaging._default_query_call(db_path)

    assert rows == [("hi", 817635900000000000)]
    assert captured_calls[0] == (f"file:{db_path}?mode=ro", True)
    sql = captured_calls[1]
    assert "FROM message" in sql
    assert "is_from_me = 0" in sql
    assert "ORDER BY date ASC" in sql
    assert captured_calls[-1] == "closed"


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

    assert result == {"category": "approve", "edit_target": "", "feedback": "", "backlog_index": -1}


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

    assert messaging._default_classification_api_call("System.", "Prompt.") == "response"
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
