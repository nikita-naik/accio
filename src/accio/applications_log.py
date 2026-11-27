from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path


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
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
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
