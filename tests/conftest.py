import pytest

import accio.relevance


def _blocked_api_call(profile: str, prompt: str) -> object:
    raise RuntimeError("real Anthropic API call attempted in tests")


@pytest.fixture(autouse=True)
def _block_real_anthropic_api_calls(monkeypatch):
    """Structural backstop: any test that reaches the real relevance API call
    (because it forgot to inject a fake api_call) fails loudly instead of
    making a network request."""
    monkeypatch.setattr(accio.relevance, "_default_api_call", _blocked_api_call)
