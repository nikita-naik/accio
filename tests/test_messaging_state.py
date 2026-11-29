# tests/test_messaging_state.py
import json
from datetime import date

import pytest

import accio.messaging_state as messaging_state_module
from accio.messaging_state import (
    ApprovedDecision,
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
from accio.resume_model import ResumeDocument, ResumeEntry, SkillLine
from accio.tailoring import TailoredMaterials


def _posting(title: str = "Solutions Architect") -> JobPosting:
    return JobPosting(
        source="greenhouse", company="Anthropic", title=title,
        department="Solutions", location="London",
        url="https://example.com/1", posted_date=date(2026, 11, 26),
    )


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


def test_save_and_load_state_round_trips_other_locations_of_a_merged_role(tmp_path):
    from dataclasses import replace

    merged = replace(_posting(), other_locations=("Paris, France", "Dublin"))
    scored = ScoredPosting(posting=merged, score=10.0, reasons=[], relevance_tier="worth considering")
    pending = PendingDecision(
        posting=merged, materials=_materials(),
        remaining_pool=[scored], kind="top_pick", sent_at="2026-11-29T09:00:00",
    )
    state = MessagingState(pending=pending, backlog=[], queued_offers=[scored], last_checked_at=None)
    path = tmp_path / "state.json"

    save_state(state, path)
    loaded = load_state(path)

    assert loaded == state
    assert loaded.pending.posting.other_locations == ("Paris, France", "Dublin")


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


def test_messaging_state_approved_defaults_to_empty_list():
    state = MessagingState(pending=None, backlog=[], queued_offers=[], last_checked_at=None)

    assert state.approved == []


def test_save_and_load_state_round_trips_approved_decisions(tmp_path):
    approved = ApprovedDecision(posting=_posting("Approved Role"), materials=_materials(), approved_at="2026-11-29T10:00:00+00:00")
    state = MessagingState(pending=None, backlog=[], queued_offers=[], last_checked_at=None, approved=[approved])
    path = tmp_path / "state.json"

    save_state(state, path)
    loaded = load_state(path)

    assert loaded == state
    assert loaded.approved[0].materials.question_answers == [("Why us?", "Because...")]


def test_load_state_tolerates_state_file_without_approved_key(tmp_path):
    path = tmp_path / "state.json"
    save_state(MessagingState(pending=None, backlog=[], queued_offers=[], last_checked_at=None), path)
    data = json.loads(path.read_text())
    del data["approved"]
    path.write_text(json.dumps(data))

    assert load_state(path).approved == []


def test_save_state_writes_a_temp_file_then_atomically_replaces_the_target(tmp_path, monkeypatch):
    path = tmp_path / "state.json"
    replaced = []
    real_replace = messaging_state_module.os.replace

    def spy_replace(src, dst):
        replaced.append((str(src), str(dst)))
        real_replace(src, dst)

    monkeypatch.setattr(messaging_state_module.os, "replace", spy_replace)

    save_state(MessagingState(pending=None, backlog=[], queued_offers=[], last_checked_at=None), path)

    assert len(replaced) == 1
    src, dst = replaced[0]
    assert dst == str(path)
    assert src != str(path)
    assert str(tmp_path) == str(messaging_state_module.Path(src).parent)  # same dir -> same filesystem
    assert load_state(path).pending is None


def test_save_state_leaves_existing_file_intact_and_no_temp_file_when_replace_fails(tmp_path, monkeypatch):
    path = tmp_path / "state.json"
    original = MessagingState(pending=None, backlog=[], queued_offers=[], last_checked_at="2026-11-29T09:00:00+00:00")
    save_state(original, path)

    def failing_replace(src, dst):
        raise OSError("simulated crash before the rename")

    monkeypatch.setattr(messaging_state_module.os, "replace", failing_replace)

    with pytest.raises(OSError):
        save_state(MessagingState(pending=None, backlog=[], queued_offers=[], last_checked_at="2026-11-30T09:00:00+00:00"), path)

    assert load_state(path) == original
    assert [p.name for p in tmp_path.iterdir()] == ["state.json"]


def test_material_files_round_trip_on_pending_backlog_and_approved(tmp_path):
    files = MaterialFiles(resume_pdf="/x/resume.pdf", cover_letter_pdf="/x/cover_letter.pdf")
    state = MessagingState(
        pending=PendingDecision(_posting(), _materials(), [], "top_pick", "2026-11-29T09:00:00+00:00", files=files),
        backlog=[BacklogEntry(_posting("B"), _materials(), "2026-11-28T09:00:00+00:00", files=files)],
        queued_offers=[], last_checked_at=None,
        approved=[ApprovedDecision(_posting("C"), _materials(), "2026-11-28T10:00:00+00:00", files=files)],
    )
    path = tmp_path / "state.json"
    save_state(state, path)
    assert load_state(path) == state


def test_state_written_before_pdf_paths_existed_loads_with_files_none(tmp_path):
    path = tmp_path / "state.json"
    save_state(MessagingState(
        pending=PendingDecision(_posting(), _materials(), [], "top_pick", "2026-11-29T09:00:00+00:00"),
        backlog=[BacklogEntry(_posting("B"), _materials(), "2026-11-28T09:00:00+00:00")],
        queued_offers=[], last_checked_at=None,
        approved=[ApprovedDecision(_posting("C"), _materials(), "2026-11-28T10:00:00+00:00")],
    ), path)
    data = json.loads(path.read_text())
    for record in (data["pending"], data["backlog"][0], data["approved"][0]):
        record.pop("files", None)
    path.write_text(json.dumps(data))
    state = load_state(path)
    assert state.pending.files is None
    assert state.backlog[0].files is None
    assert state.approved[0].files is None


def test_structured_materials_round_trip_through_saved_state(tmp_path):
    materials = _tm("Bullet with [GAP: x]", "Letter body.", [("Why us?", "Because.")], summary="One gap.", notes=["1 line still ends short"])
    state = MessagingState(
        pending=PendingDecision(_posting(), materials, [], "top_pick", "2026-11-29T09:00:00+00:00"),
        backlog=[], queued_offers=[], last_checked_at=None,
    )
    path = tmp_path / "state.json"
    save_state(state, path)
    loaded = load_state(path).pending.materials
    assert loaded == materials
    assert loaded.resume.experience[0].title_options == ["Analytics Lead", "Solutions Lead"]
    assert loaded.cover_letter_subject == "Subject: Application" and loaded.layout_notes == ["1 line still ends short"]


def test_state_from_an_older_version_fails_with_instructions(tmp_path):
    path = tmp_path / "state.json"
    save_state(MessagingState(
        pending=PendingDecision(_posting(), _materials(), [], "top_pick", "2026-11-29T09:00:00+00:00"),
        backlog=[], queued_offers=[], last_checked_at=None,
    ), path)
    data = json.loads(path.read_text())
    data["pending"]["materials"] = {"resume_text": "old", "cover_letter_text": "old", "question_answers": []}
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="older version.*Move it aside"):
        load_state(path)
