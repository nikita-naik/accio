from pathlib import Path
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
