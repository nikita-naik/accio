from __future__ import annotations

import subprocess
from typing import Callable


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
