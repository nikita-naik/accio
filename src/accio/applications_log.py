from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path

REQUIRED_COLUMNS = frozenset(
    {
        "Title",
        "Company",
        "Application Status",
        "Date Applied",
        "Department",
        "Proposed Compensation",
        "Location",
    }
)


@dataclass(frozen=True)
class LoggedApplication:
    title: str
    company: str
    status: str
    date_applied: str
    department: str
    compensation: str
    location: str


def read_application_log(path: Path) -> list[LoggedApplication]:
    # utf-8-sig strips a BOM if present (common from Excel's "CSV UTF-8"
    # export) and is otherwise identical to plain utf-8 -- strictly safer.
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle, restval="")
        missing = REQUIRED_COLUMNS - set(reader.fieldnames or ())
        if missing:
            raise ValueError(
                f"{path} missing expected columns: {sorted(missing)}"
            )
        return [
            LoggedApplication(
                title=row.get("Title", ""),
                company=row.get("Company", ""),
                status=row.get("Application Status", ""),
                date_applied=row.get("Date Applied", ""),
                department=row.get("Department", ""),
                compensation=row.get("Proposed Compensation", ""),
                location=row.get("Location", ""),
            )
            for row in reader
        ]
