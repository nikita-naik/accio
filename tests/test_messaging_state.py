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
