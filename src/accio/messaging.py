from __future__ import annotations

import sqlite3
import subprocess
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable

# Mac absolute time epoch: chat.db's `date` column (macOS 10.13+) stores
# nanoseconds since this instant.
_MAC_EPOCH = datetime(2001, 1, 1)


def _applescript_string_literal(text: str) -> str:
    escaped = text.replace("\\", "\\\\").replace('"', '\\"')
    lines = escaped.split("\n")
    return " & return & ".join(f'"{line}"' for line in lines)


def send_imessage(
    text: str,
    recipient: str,
    send_call: Callable[[str, str], None] | None = None,
) -> None:
    (send_call or _default_send_call)(text, recipient)


def _default_send_call(text: str, recipient: str) -> None:
    script = (
        'tell application "Messages"\n'
        f'    set targetBuddy to "{recipient}"\n'
        "    set targetService to id of 1st service whose service type = iMessage\n"
        "    set theBuddy to buddy targetBuddy of service id targetService\n"
        f"    send {_applescript_string_literal(text)} to theBuddy\n"
        "end tell"
    )
    subprocess.run(["osascript", "-e", script], check=True, capture_output=True, text=True)


def fetch_new_messages(
    since: str,
    db_path: Path | None = None,
    query_call: Callable[[Path], list[tuple]] | None = None,
) -> list[dict]:
    db_path = db_path or Path.home() / "Library" / "Messages" / "chat.db"
    rows = (query_call or _default_query_call)(db_path)
    since_dt = datetime.fromisoformat(since)

    messages = []
    for text, mac_time_ns in rows:
        message_dt = _MAC_EPOCH + timedelta(seconds=mac_time_ns / 1_000_000_000)
        if message_dt <= since_dt:
            continue
        messages.append({"text": text or "", "date": message_dt.isoformat()})
    return messages


def _default_query_call(db_path: Path) -> list[tuple]:
    # NOTE: only the plain-text `text` column is read here. Some messages
    # (rich formatting, certain iOS/macOS versions) store their body only in
    # the binary NSKeyedArchiver-encoded `attributedBody` column instead.
    # Decoding that blob is fragile and out of scope; such rows fall back to
    # an empty string via the `text or ""` handling in fetch_new_messages.
    connection = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        cursor = connection.execute(
            "SELECT text, date FROM message WHERE is_from_me = 0 ORDER BY date ASC"
        )
        return cursor.fetchall()
    finally:
        connection.close()
