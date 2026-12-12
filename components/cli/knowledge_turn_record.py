"""The record of a turn's question-tool calls, kept in the index folder.

The tool server appends one line for each call (``write_call``); the CLI clears
the record when a coding turn starts (``clear``) and reads it when the turn ends
(``read_calls``). A missing or unreadable record means no calls. Pure on
purpose: it imports no process or network module, so the server that imports it
still has none. The record is one small file, outside Git like the index.
"""

import json
import os
from pathlib import Path

RECORD = "turn-calls.jsonl"
MAX_CALLS = 200  # records read
MAX_ARGUMENT = 1000
MAX_RECORD_BYTES = 512 * 1024


def write_call(index_dir, tool, argument):
    """Append one question-tool call to the turn's record; never raises.

    Nothing is created when the index folder is not there, and a link in the
    record's place is not followed.
    """
    try:
        folder = Path(index_dir)
        if not folder.is_dir():
            return
        line = json.dumps({"tool": tool, "argument": argument[:MAX_ARGUMENT]}) + "\n"
        flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC
        handle = os.open(str(folder / RECORD), flags, 0o600)
        try:
            if os.fstat(handle).st_size < MAX_RECORD_BYTES:
                os.write(handle, line.encode("utf-8"))
        finally:
            os.close(handle)
    except (OSError, ValueError, TypeError):
        pass


def clear(index_dir):
    """Remove the previous turn's record (a link is removed, not followed)."""
    try:
        os.unlink(str(Path(index_dir) / RECORD))
    except OSError:
        pass


def read_calls(index_dir):
    """The turn's calls, as dicts; an empty list when the record is missing or unreadable."""
    try:
        handle = os.open(
            str(Path(index_dir) / RECORD), os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC
        )
        with os.fdopen(handle, "rb") as stream:
            raw = stream.read(MAX_RECORD_BYTES + 1024)
    except (OSError, ValueError):
        return []
    calls = []
    for line in raw.decode("utf-8", errors="replace").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if (
            isinstance(row, dict)
            and isinstance(row.get("tool"), str)
            and isinstance(row.get("argument"), str)
        ):
            calls.append({"tool": row["tool"], "argument": row["argument"]})
        if len(calls) >= MAX_CALLS:
            break
    return calls
