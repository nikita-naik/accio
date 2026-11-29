from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import date, datetime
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


# ------------------------------------------------ applications gone quiet

AWAITING_STATUS = "application submitted"
DEFAULT_STALE_WEEKS = 4


def _applied_on(application: LoggedApplication) -> date | None:
    try:
        return datetime.strptime(application.date_applied.strip(), "%d/%m/%Y").date()
    except ValueError:
        return None


def stale_applications(
    applications: list[LoggedApplication], today: date, weeks: int = DEFAULT_STALE_WEEKS,
) -> list[tuple[LoggedApplication, int]]:
    """Applications still marked as submitted after `weeks` with no change,
    oldest first, each with the number of days it has waited."""
    stale = []
    for application in applications:
        applied = _applied_on(application)
        if applied is None or application.status.strip().casefold() != AWAITING_STATUS:
            continue
        waited = (today - applied).days
        if waited >= weeks * 7:
            stale.append((application, waited))
    return sorted(stale, key=lambda item: -item[1])


def format_stale_report(stale: list[tuple[LoggedApplication, int]], weeks: int = DEFAULT_STALE_WEEKS) -> str:
    if not stale:
        return f"No application has been waiting {weeks} weeks or more."
    count = len(stale)
    noun, verb = ("application", "has") if count == 1 else ("applications", "have")
    lines = [f"{count} {noun} {verb} had no reply for {weeks} weeks or more. Consider marking as assumed rejected:"]
    lines += [
        f"- {a.title} at {a.company}: applied {a.date_applied.strip()}, {days} days ago" for a, days in stale
    ]
    return "\n".join(lines)


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="List applications that have had no reply for a while.")
    parser.add_argument("--log", type=Path, default=Path("data/applications_log.csv"))
    parser.add_argument("--weeks", type=int, default=DEFAULT_STALE_WEEKS)
    args = parser.parse_args()
    print(format_stale_report(stale_applications(read_application_log(args.log), date.today(), args.weeks), args.weeks))


if __name__ == "__main__":
    main()
