import accio.messaging as messaging
from accio.messaging import _applescript_string_literal, send_imessage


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
