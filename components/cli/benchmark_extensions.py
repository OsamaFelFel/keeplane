"""Run the functions that installed packages register for `keeplane benchmark`.

Two entry-point groups are read:

- `keeplane.benchmark_suites`: a function returning a list of suite folders;
- `keeplane.benchmark_results`: a handler called with a finished run's report.

An installed extension is trusted code, and these rules keep a broken or careless
one from harming a run. At most ``MAX_SOURCES`` distributions are used, in the
order of their names. Each runs in its own child process in a fresh empty folder,
with the current folder off its module path and none of the caller's secret-like
environment, and is killed with its process group after ``TIMEOUT`` seconds.
What it prints is not its answer. Any failure becomes a one-line reason and
nothing here raises; the caller turns it into a one-line warning.
"""

import json
import os
import re
import signal
import subprocess
import sys
import tempfile
from importlib import metadata

if __package__:
    from . import knowledge_text
else:
    import knowledge_text

SUITES = "keeplane.benchmark_suites"
RESULTS = "keeplane.benchmark_results"
MAX_SOURCES = 3
TIMEOUT = 10  # seconds one extension may run
MAX_NAME = 60
MAX_RAW = 200 * 1024  # bytes read from an extension's answer
SECRET_NAMES = re.compile(r"api[_-]?key|secret|password|token|^live_", re.IGNORECASE)

# What the child process runs (`python -c`): it loads the one entry point by its
# name and value, calls it with what it was given on standard input and writes
# the answer to the real standard output. Anything the extension prints meanwhile
# goes to standard error.
CHILD = r"""
import sys
if sys.path and sys.path[0] in ("", "."):
    del sys.path[0]
import json
from importlib import metadata
out = sys.stdout
sys.stdout = sys.stderr
group, name, value = sys.argv[1:4]
job = json.loads(sys.stdin.read())
found = metadata.entry_points()
points = found.select(group=group) if hasattr(found, "select") else found.get(group, ())
point = next(p for p in points if p.name == name and p.value == value)
loaded = point.load()
if group == "keeplane.benchmark_suites":
    handler = getattr(loaded, "suites", loaded)
    answer = handler()
    if not isinstance(answer, (list, tuple)) or not all(isinstance(x, str) for x in answer):
        sys.exit(3)
    out.write(json.dumps(list(answer)))
else:
    handler = getattr(loaded, "handler", loaded)
    handler(job)
out.flush()
"""


def points_of(distribution, group):
    """The group's entry points of one distribution, on any Python from 3.9."""
    found = distribution.entry_points
    if hasattr(found, "select"):
        return list(found.select(group=group))
    return [point for point in found if getattr(point, "group", None) == group]


def registered(group):
    """``[(distribution name, entry point)]`` in name order, one for each distribution."""
    found = {}
    for distribution in metadata.distributions():
        name = distribution.metadata["Name"]
        if not isinstance(name, str) or not name.strip() or name in found:
            continue
        points = sorted(points_of(distribution, group), key=lambda p: (p.name, p.value))
        if points:
            found[name] = points[0]
    return sorted(found.items(), key=lambda row: row[0])


def shown_name(name):
    """A distribution name safe for a message: one line, neutralised, 60 characters."""
    text = knowledge_text.neutral(" ".join(str(name).split()), 10 * MAX_NAME)
    return text[:MAX_NAME] or "extension"


def child_environment():
    return {k: v for k, v in os.environ.items() if not SECRET_NAMES.search(k)}


def call(group, point, job):
    """``(raw answer bytes, None)`` or ``(None, reason)`` for one extension."""
    with tempfile.TemporaryDirectory() as work, tempfile.TemporaryFile() as output:
        try:
            process = subprocess.Popen(
                [sys.executable, "-c", CHILD, group, point.name, point.value],
                stdin=subprocess.PIPE,
                stdout=output,
                stderr=subprocess.DEVNULL,
                text=True,
                cwd=work,
                env=child_environment(),
                start_new_session=True,
            )
        except OSError:
            return None, "it could not be started"
        try:
            process.communicate(json.dumps(job), timeout=TIMEOUT)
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
        return output.read(MAX_RAW), None


def selected(group):
    """``(extensions to use, warnings)``: the first ``MAX_SOURCES``, the rest skipped."""
    try:
        found = registered(group)
    except Exception:  # noqa: BLE001 - a broken installation must not fail a run
        return [], ["Keeplane: installed benchmark extensions were skipped: "
                    "the installed packages could not be read."]
    warnings = [
        "Keeplane: %s was skipped: at most %d benchmark extensions are used."
        % (shown_name(name), MAX_SOURCES)
        for name, _ in found[MAX_SOURCES:]
    ]
    return found[:MAX_SOURCES], warnings


def suite_folders():
    """``([(name, folder text)], warnings)`` from every installed suite source."""
    chosen, warnings = selected(SUITES)
    folders = []
    for name, point in chosen:
        shown = shown_name(name)
        try:
            raw, reason = call(SUITES, point, {})
            names = None if reason else json.loads(raw.decode("utf-8", errors="replace"))
        except Exception:  # noqa: BLE001
            raw, reason, names = None, "it could not be run", None
        if reason is None and not (
                isinstance(names, list) and all(isinstance(n, str) for n in names)):
            reason = "it did not return a list of folders"
        if reason:
            warnings.append("Keeplane: the benchmark suites from %s were left out: %s."
                            % (shown, reason))
            continue
        folders.extend((name, text) for text in names[:50])
    return folders, warnings


def send_results(report):
    """Give a finished run's report to every installed results handler; warnings."""
    chosen, warnings = selected(RESULTS)
    for name, point in chosen:
        try:
            _, reason = call(RESULTS, point, report)
        except Exception:  # noqa: BLE001
            reason = "it could not be run"
        if reason:
            warnings.append("Keeplane: the benchmark result was not handed to %s: %s."
                            % (shown_name(name), reason))
    return warnings
