"""A closing note that an installed package adds after a coding turn.

A package installed beside Keeplane may register one handler under the
entry-point group `keeplane.turn_notes`. The entry point loads an object with
`handler(knowledge_dir, index_dir, task, calls) -> str`
(the two folders as paths), or such a function
itself. `task` is the task text; `calls` is a list of `{"tool": name,
"argument": text}`, one for each question tool the model called in the turn.

The tool server appends each call to a record in the index folder
(see ``knowledge_turn_record``); the CLI clears it when a turn starts and reads
it when the turn ends. A missing or unreadable record means no calls.

An installed extension is trusted code. These rules keep a broken or careless
one from harming the turn:

- at most three distributions' handlers run, in the order of distribution name;
- each runs in a child process, killed after ``TIMEOUT`` seconds, and its
  standard output is the text;
- the texts share ``BUDGET`` characters, cut with a count, and are neutralised
  like the answers of question tools;
- the distribution name in the heading is neutralised and cut to 60 characters;
- any failure becomes a one-line warning. Nothing here raises.

With no handler installed nothing is added.
"""

import json
import os
import signal
import subprocess
import sys
import tempfile
from importlib import metadata

if __package__:
    from . import knowledge_text, knowledge_turn_record, substitution
else:
    import knowledge_text
    import knowledge_turn_record
    import substitution

GROUP = "keeplane.turn_notes"
MAX_HANDLERS = 3
BUDGET = 6000  # characters of text, shared by the handlers
TIMEOUT = 10  # seconds one handler may run
MAX_NAME = 60
MAX_RAW = 200 * 1024  # bytes read from a handler's output


def points_of(distribution):
    """The group's entry points of one distribution, on any Python from 3.9."""
    found = distribution.entry_points
    if hasattr(found, "select"):
        return list(found.select(group=GROUP))
    return [point for point in found if getattr(point, "group", None) == GROUP]


def registered():
    """``[(distribution name, entry point)]`` in name order, one for each distribution."""
    found = {}
    for distribution in metadata.distributions():
        name = distribution.metadata["Name"]
        if not isinstance(name, str) or not name.strip() or name in found:
            continue
        points = sorted(points_of(distribution), key=lambda p: (p.name, p.value))
        if points:
            found[name] = points[0]
    return sorted(found.items(), key=lambda row: row[0])


def shown_name(name):
    """A distribution name safe for a heading: one line, neutralised, 60 characters."""
    text = knowledge_text.neutral(" ".join(str(name).split()), 10 * MAX_NAME)
    return text[:MAX_NAME] or "extension"


# What the child process runs (`python -c`): it loads the one entry point by its
# name and value, calls the handler with what it was given on standard input, and
# writes the text to the real standard output. Anything the extension prints
# meanwhile goes to standard error.
CHILD = r"""
import sys
if sys.path and sys.path[0] in ("", "."):
    del sys.path[0]
import json
from pathlib import Path
from importlib import metadata
out = sys.stdout
sys.stdout = sys.stderr
group, name, value = sys.argv[1:4]
job = json.loads(sys.stdin.read())
found = metadata.entry_points()
points = found.select(group=group) if hasattr(found, "select") else found.get(group, ())
point = next(p for p in points if p.name == name and p.value == value)
loaded = point.load()
handler = getattr(loaded, "handler", loaded)
text = handler(Path(job["knowledge"]), Path(job["index"]), job["task"], job["calls"])
if not isinstance(text, str):
    sys.exit(3)
out.write(text)
out.flush()
"""


def run_child(point, knowledge, index, task, calls):
    """``(text, None)`` or ``(None, reason)`` for one handler, run in a child process."""
    job = json.dumps(
        {
            "knowledge": str(knowledge),
            "index": str(index),
            "task": task,
            "calls": calls,
        }
    )
    # A fresh empty folder: the index folder may not exist, and nothing of the repo is there.
    with tempfile.TemporaryDirectory() as work, tempfile.TemporaryFile() as output:
        try:
            process = subprocess.Popen(
                [sys.executable, "-c", CHILD, GROUP, point.name, point.value],
                stdin=subprocess.PIPE,
                stdout=output,
                stderr=subprocess.DEVNULL,
                text=True,
                cwd=work,
                start_new_session=True,
            )
        except OSError:
            return None, "it could not be started"
        try:
            process.communicate(job, timeout=TIMEOUT)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                process.kill()
            process.communicate()
            return None, "it did not finish within %d seconds" % TIMEOUT
        except OSError:
            return None, "it could not be run"
        if process.returncode:
            return None, "it failed"
        output.seek(0)
        raw = output.read(MAX_RAW)
    return raw.decode("utf-8", errors="replace"), None


def collect(knowledge, index, task):
    """``(text, warnings)``: the closing notes for the turn that just ended.

    ``text`` is empty when no handler is installed or none had anything to say.
    Never raises.
    """
    try:
        handlers = registered()
    except Exception:  # a broken installation must not fail a turn
        return "", [
            "Keeplane: closing notes were skipped: the installed packages could not be read."
        ]
    if not handlers:
        return "", []
    calls = knowledge_turn_record.read_calls(index)
    sections, warnings, left = [], [], BUDGET
    for name, point in handlers[:MAX_HANDLERS]:
        shown = shown_name(name)
        try:
            text, reason = run_child(point, knowledge, index, task, calls)
        except Exception:
            text, reason = None, "it could not be run"
        if reason:
            warnings.append(
                "Keeplane: the closing note from %s was skipped: %s." % (shown, reason)
            )
            continue
        text = substitution.neutralise(text.replace("\0", "")).strip()
        if not text:
            continue
        if left <= 0:
            warnings.append(
                "Keeplane: the closing note from %s was left out: the 6,000 "
                "characters were used (%d characters)." % (shown, len(text))
            )
            continue
        if len(text) > left:
            text = text[:left].rstrip() + "\n[cut: %d more characters]" % (
                len(text) - left
            )
            left = 0
        else:
            left -= len(text)
        sections.append("## Note from %s\n%s" % (shown, text))
    for name, _ in handlers[MAX_HANDLERS:]:
        warnings.append(
            "Keeplane: the closing note from %s was skipped: at most %d are used."
            % (shown_name(name), MAX_HANDLERS)
        )
    return "\n\n".join(sections), warnings


def add_to_answer(stdout, text):
    """The runtime's output with ``text`` added to the model's answer.

    The runtime prints JSON events; the last ``text`` event is the answer's end,
    so the note goes into it. With no such event a text event is added; output
    that is not events is extended as plain text.
    """
    lines = stdout.splitlines()
    events = []
    for number, line in enumerate(lines):
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict) and "type" in event:
            events.append((number, event))
    if not events:
        return (
            stdout + ("" if not stdout or stdout.endswith("\n") else "\n") + text + "\n"
        )
    for number, event in reversed(events):
        part = event.get("part")
        if event.get("type") == "text":
            holder = part if isinstance(part, dict) else event
            if isinstance(holder.get("text"), str):
                holder["text"] = holder["text"].rstrip() + "\n\n" + text
                lines[number] = json.dumps(event, ensure_ascii=False)
                return "\n".join(lines) + "\n"
    lines.append(json.dumps({"type": "text", "part": {"type": "text", "text": text}}))
    return "\n".join(lines) + "\n"
