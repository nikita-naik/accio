import pytest

import accio.relevance
import accio.tailoring


def _blocked_api_call(*args, **kwargs) -> object:
    raise RuntimeError("real Anthropic API call attempted in tests")


@pytest.fixture(autouse=True)
def _block_real_anthropic_api_calls(monkeypatch):
    """Structural backstop: any test that reaches a real Anthropic API call
    (because it forgot to inject a fake api_call) fails loudly instead of
    making a network request."""
    monkeypatch.setattr(accio.relevance, "_default_api_call", _blocked_api_call)
    monkeypatch.setattr(accio.tailoring, "_default_text_api_call", _blocked_api_call)
    monkeypatch.setattr(accio.tailoring, "_default_answers_api_call", _blocked_api_call)
