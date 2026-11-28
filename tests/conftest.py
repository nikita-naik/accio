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
