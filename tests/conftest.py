import pytest

import accio.messaging
import accio.relevance
import accio.tailoring


def _blocked_api_call(*args, **kwargs) -> object:
    raise RuntimeError("real Anthropic API call attempted in tests")


def _blocked_send_call(*args, **kwargs) -> None:
    raise RuntimeError("real osascript/Messages.app call attempted in tests")


def _blocked_send_file_call(*args, **kwargs) -> None:
    raise RuntimeError("real osascript/Messages.app file send attempted in tests")


def _blocked_attachment_status_call(*args, **kwargs) -> list:
    raise RuntimeError("real chat.db attachment read attempted in tests")


def _blocked_query_call(*args, **kwargs) -> list:
    raise RuntimeError("real chat.db read attempted in tests")


@pytest.fixture(autouse=True)
def _block_real_anthropic_api_calls(monkeypatch, tmp_path):
    """Structural backstop: any test that reaches a real Anthropic API call,
    a real osascript send, or a real chat.db read (because it forgot to
    inject a fake) fails loudly instead of making a real call, and nothing
    can be written under the real ~/Pictures outbox."""
    monkeypatch.setattr(accio.relevance, "_default_api_call", _blocked_api_call)
    monkeypatch.setattr(accio.tailoring, "_default_text_api_call", _blocked_api_call)
    monkeypatch.setattr(accio.tailoring, "_default_answers_api_call", _blocked_api_call)
    monkeypatch.setattr(accio.tailoring, "_default_resume_api_call", _blocked_api_call)
    monkeypatch.setattr(accio.tailoring, "_default_summary_api_call", _blocked_api_call)
    monkeypatch.setattr(accio.messaging, "_default_send_call", _blocked_send_call)
    monkeypatch.setattr(accio.messaging, "_default_query_call", _blocked_query_call)
    monkeypatch.setattr(accio.messaging, "_default_send_file_call", _blocked_send_file_call)
    monkeypatch.setattr(accio.messaging, "_default_attachment_status_call", _blocked_attachment_status_call)
    monkeypatch.setattr(accio.messaging, "DEFAULT_OUTBOX_DIR", tmp_path / "accio-outbox-default")
    # Tests must never read the owner's real resume or writing samples.
    monkeypatch.setattr(accio.messaging, "DEFAULT_BASELINE_PATH", tmp_path / "no-baseline" / "baseline-resume.json")
    monkeypatch.setattr(accio.messaging, "DEFAULT_VOICE_SAMPLES_DIR", tmp_path / "no-voice-samples")
    monkeypatch.setattr(accio.messaging, "DEFAULT_FACTS_PATH", tmp_path / "no-facts" / "confirmed-facts.md")
    monkeypatch.setattr(accio.messaging, "_default_classification_api_call", _blocked_api_call)
