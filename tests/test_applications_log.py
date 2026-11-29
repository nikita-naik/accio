from pathlib import Path

import pytest

from accio.applications_log import read_application_log

CSV_CONTENT = (
    "Title,Company,Application Status,Date Applied,Department,"
    "Proposed Compensation,Location\n"
    "Example Role,Example Co,Rejected,01/01/2026,Engineering,"
    "£100k,London\n"
)

def test_read_application_log_parses_rows(tmp_path: Path):
    log_path = tmp_path / "applications_log.csv"
    log_path.write_text(CSV_CONTENT, encoding="utf-8")

    entries = read_application_log(log_path)

    assert len(entries) == 1
    entry = entries[0]
    assert entry.title == "Example Role"
    assert entry.company == "Example Co"
    assert entry.status == "Rejected"
    assert entry.department == "Engineering"

def test_read_application_log_empty_file_returns_empty_list(tmp_path: Path):
    log_path = tmp_path / "applications_log.csv"
    log_path.write_text(
        "Title,Company,Application Status,Date Applied,Department,"
        "Proposed Compensation,Location\n",
        encoding="utf-8",
    )

    assert read_application_log(log_path) == []


def test_read_application_log_handles_bom_prefixed_header(tmp_path: Path):
    """Excel's "CSV UTF-8" export prefixes the file with a BOM. Opening with
    plain utf-8 leaves the BOM glued to the first header name ("﻿Title"
    != "Title"), so every row.get("Title", "") silently falls back to "" for
    every field. utf-8-sig must strip it so fields are populated."""
    log_path = tmp_path / "applications_log.csv"
    log_path.write_bytes(CSV_CONTENT.encode("utf-8-sig"))

    entries = read_application_log(log_path)

    assert len(entries) == 1
    assert entries[0].title == "Example Role"
    assert entries[0].company == "Example Co"
    assert entries[0].title != ""
    assert entries[0].company != ""


def test_read_application_log_missing_required_column_raises(tmp_path: Path):
    log_path = tmp_path / "applications_log.csv"
    log_path.write_text(
        # Missing "Location" column entirely.
        "Title,Company,Application Status,Date Applied,Department,"
        "Proposed Compensation\n"
        "Example Role,Example Co,Rejected,01/01/2026,Engineering,£100k\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="missing expected columns"):
        read_application_log(log_path)


def test_read_application_log_short_row_defaults_to_empty_string_not_none(
    tmp_path: Path,
):
    """A short/malformed row (fewer fields than headers) must not produce
    None values that would crash downstream .strip()/.casefold() calls."""
    log_path = tmp_path / "applications_log.csv"
    log_path.write_text(
        "Title,Company,Application Status,Date Applied,Department,"
        "Proposed Compensation,Location\n"
        "Example Role,Example Co\n",  # short row -- only 2 of 7 fields
        encoding="utf-8",
    )

    entries = read_application_log(log_path)

    assert len(entries) == 1
    entry = entries[0]
    assert entry.title == "Example Role"
    assert entry.company == "Example Co"
    # Missing trailing fields must default to "" (not None).
    assert entry.status == ""
    assert entry.date_applied == ""
    assert entry.department == ""
    assert entry.compensation == ""
    assert entry.location == ""
    # Must not crash on downstream string operations.
    assert entry.status.strip().casefold() == ""


# ---- applications that have gone quiet

from datetime import date

from accio.applications_log import LoggedApplication, format_stale_report, stale_applications


def _logged(company, status, applied):
    return LoggedApplication("Role", company, status, applied, "", "", "London")


def test_stale_applications_are_submitted_ones_older_than_the_cutoff_oldest_first():
    log = [
        _logged("Fresh", "Application submitted", "20/11/2026"),
        _logged("Old", "application submitted", "23/10/2026"),
        _logged("Older", "Application submitted", " 01/10/2026 "),
        _logged("Exactly", "Application submitted", "31/10/2026"),
        _logged("Answered", "Rejected", "01/09/2026"),
        _logged("Talking", "Introductory call", "01/09/2026"),
    ]
    stale = stale_applications(log, today=date(2026, 11, 28), weeks=4)
    assert [(a.company, days) for a, days in stale] == [("Older", 58), ("Old", 36), ("Exactly", 28)]


def test_stale_applications_skips_rows_without_a_readable_date():
    log = [_logged("NoDate", "Application submitted", ""), _logged("Odd", "Application submitted", "last week")]
    assert stale_applications(log, today=date(2026, 11, 28)) == []


def test_stale_report_names_each_application_and_how_long_it_has_waited():
    stale = [(_logged("Old", "Application submitted", "23/10/2026"), 36)]
    report = format_stale_report(stale, weeks=4)
    assert "1 application has had no reply for 4 weeks or more" in report
    assert "Role at Old: applied 23/10/2026, 36 days ago" in report


def test_stale_report_says_so_when_nothing_is_stale():
    assert format_stale_report([], weeks=4) == "No application has been waiting 4 weeks or more."
