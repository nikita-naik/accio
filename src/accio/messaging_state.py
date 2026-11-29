from __future__ import annotations

import json
import os
import tempfile
from dataclasses import asdict, dataclass, field
from datetime import date
from pathlib import Path

from accio.models import JobPosting
from accio.pdf_render import MaterialFiles
from accio.resume_model import resume_from_dict, resume_to_dict
from accio.scoring import ScoredPosting
from accio.tailoring import TailoredMaterials


@dataclass(frozen=True)
class PendingDecision:
    posting: JobPosting
    materials: TailoredMaterials
    remaining_pool: list[ScoredPosting]
    kind: str
    sent_at: str
    files: MaterialFiles | None = None


@dataclass(frozen=True)
class BacklogEntry:
    posting: JobPosting
    materials: TailoredMaterials
    added_at: str
    files: MaterialFiles | None = None


@dataclass(frozen=True)
class QueuedBacklogRequest:
    posting_url: str
    requested_at: str


@dataclass(frozen=True)
class ApprovedDecision:
    """A posting plus the exact materials the user approved.

    Provisional record for a future submission plan to consume -- its exact
    shape is expected to evolve once that plan exists.
    """

    posting: JobPosting
    materials: TailoredMaterials
    approved_at: str
    files: MaterialFiles | None = None


@dataclass(frozen=True)
class MessagingState:
    pending: PendingDecision | None
    backlog: list[BacklogEntry]
    queued_offers: list[ScoredPosting]
    last_checked_at: str | None
    queued_backlog_requests: list[QueuedBacklogRequest] = field(default_factory=list)
    approved: list[ApprovedDecision] = field(default_factory=list)


def _posting_to_dict(posting: JobPosting) -> dict:
    data = asdict(posting)
    data["posted_date"] = posting.posted_date.isoformat() if posting.posted_date else None
    return data


def _posting_from_dict(data: dict) -> JobPosting:
    data = dict(data)
    data["posted_date"] = date.fromisoformat(data["posted_date"]) if data["posted_date"] else None
    return JobPosting(**data)


def _scored_to_dict(scored: ScoredPosting) -> dict:
    return {
        "posting": _posting_to_dict(scored.posting),
        "score": scored.score,
        "reasons": scored.reasons,
        "relevance_tier": scored.relevance_tier,
    }


def _scored_from_dict(data: dict) -> ScoredPosting:
    return ScoredPosting(
        posting=_posting_from_dict(data["posting"]),
        score=data["score"],
        reasons=data["reasons"],
        relevance_tier=data.get("relevance_tier"),
    )


class _OlderStateFormat(Exception):
    """Materials saved before the resume became structured data."""


def _materials_to_dict(materials: TailoredMaterials) -> dict:
    return {
        "resume": resume_to_dict(materials.resume),
        "cover_letter_subject": materials.cover_letter_subject,
        "cover_letter_text": materials.cover_letter_text,
        "question_answers": [list(pair) for pair in materials.question_answers],
        "attention_summary": materials.attention_summary,
        "layout_notes": list(materials.layout_notes),
    }


def _materials_from_dict(data: dict) -> TailoredMaterials:
    if "resume" not in data:
        raise _OlderStateFormat()
    return TailoredMaterials(
        resume=resume_from_dict(data["resume"]),
        cover_letter_subject=data["cover_letter_subject"],
        cover_letter_text=data["cover_letter_text"],
        question_answers=[tuple(pair) for pair in data["question_answers"]],
        attention_summary=data.get("attention_summary", ""),
        layout_notes=list(data.get("layout_notes", [])),
    )


def _files_to_dict(files: MaterialFiles | None) -> dict | None:
    if files is None:
        return None
    return {"resume_pdf": files.resume_pdf, "cover_letter_pdf": files.cover_letter_pdf}


def _files_from_dict(data: dict | None) -> MaterialFiles | None:
    if data is None:
        return None
    return MaterialFiles(resume_pdf=data["resume_pdf"], cover_letter_pdf=data["cover_letter_pdf"])


def _pending_to_dict(pending: PendingDecision) -> dict:
    return {
        "posting": _posting_to_dict(pending.posting),
        "materials": _materials_to_dict(pending.materials),
        "remaining_pool": [_scored_to_dict(s) for s in pending.remaining_pool],
        "kind": pending.kind,
        "sent_at": pending.sent_at,
        "files": _files_to_dict(pending.files),
    }


def _pending_from_dict(data: dict) -> PendingDecision:
    return PendingDecision(
        posting=_posting_from_dict(data["posting"]),
        materials=_materials_from_dict(data["materials"]),
        remaining_pool=[_scored_from_dict(s) for s in data["remaining_pool"]],
        kind=data["kind"],
        sent_at=data["sent_at"],
        files=_files_from_dict(data.get("files")),
    )


def _backlog_entry_to_dict(entry: BacklogEntry) -> dict:
    return {
        "posting": _posting_to_dict(entry.posting),
        "materials": _materials_to_dict(entry.materials),
        "added_at": entry.added_at,
        "files": _files_to_dict(entry.files),
    }


def _backlog_entry_from_dict(data: dict) -> BacklogEntry:
    return BacklogEntry(
        posting=_posting_from_dict(data["posting"]),
        materials=_materials_from_dict(data["materials"]),
        added_at=data["added_at"],
        files=_files_from_dict(data.get("files")),
    )


def _queued_backlog_request_to_dict(request: QueuedBacklogRequest) -> dict:
    return {"posting_url": request.posting_url, "requested_at": request.requested_at}


def _queued_backlog_request_from_dict(data: dict) -> QueuedBacklogRequest:
    return QueuedBacklogRequest(posting_url=data["posting_url"], requested_at=data["requested_at"])


def _approved_to_dict(approved: ApprovedDecision) -> dict:
    return {
        "posting": _posting_to_dict(approved.posting),
        "materials": _materials_to_dict(approved.materials),
        "approved_at": approved.approved_at,
        "files": _files_to_dict(approved.files),
    }


def _approved_from_dict(data: dict) -> ApprovedDecision:
    return ApprovedDecision(
        posting=_posting_from_dict(data["posting"]),
        materials=_materials_from_dict(data["materials"]),
        approved_at=data["approved_at"],
        files=_files_from_dict(data.get("files")),
    )


def _state_to_dict(state: MessagingState) -> dict:
    return {
        "pending": _pending_to_dict(state.pending) if state.pending else None,
        "backlog": [_backlog_entry_to_dict(e) for e in state.backlog],
        "queued_offers": [_scored_to_dict(s) for s in state.queued_offers],
        "last_checked_at": state.last_checked_at,
        "queued_backlog_requests": [_queued_backlog_request_to_dict(r) for r in state.queued_backlog_requests],
        "approved": [_approved_to_dict(a) for a in state.approved],
    }


def _state_from_dict(data: dict) -> MessagingState:
    return MessagingState(
        pending=_pending_from_dict(data["pending"]) if data["pending"] else None,
        backlog=[_backlog_entry_from_dict(e) for e in data["backlog"]],
        queued_offers=[_scored_from_dict(s) for s in data["queued_offers"]],
        last_checked_at=data["last_checked_at"],
        queued_backlog_requests=[
            _queued_backlog_request_from_dict(r) for r in data.get("queued_backlog_requests", [])
        ],
        approved=[_approved_from_dict(a) for a in data.get("approved", [])],
    )


def load_state(path: Path) -> MessagingState:
    if not path.exists():
        return MessagingState(pending=None, backlog=[], queued_offers=[], last_checked_at=None)
    try:
        return _state_from_dict(json.loads(path.read_text()))
    except _OlderStateFormat:
        raise ValueError(
            f"{path} was written by an older version and cannot be read. "
            f"Move it aside (for example to {path}.old) and run again."
        ) from None


def save_state(state: MessagingState, path: Path) -> None:
    # Write to a temp file in the same directory, then atomically rename it
    # over the target: a crash mid-write can never leave truncated JSON that
    # bricks both the send and check-replies jobs.
    payload = json.dumps(_state_to_dict(state), indent=2)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as tmp_file:
            tmp_file.write(payload)
            tmp_file.flush()
            os.fsync(tmp_file.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except FileNotFoundError:
            pass
        raise
