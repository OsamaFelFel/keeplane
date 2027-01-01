"""The numbers a benchmark task needs from the turn: how the gateway answered, and why it stopped.

A benchmark run names a file in ``KEEPLANE_BENCHMARK_ANSWERS_FILE``; ``keeplane code``
then writes one small JSON object of numbers there on every exit (a finished turn, a
timeout, an expired sign-in). Nothing is printed, and
no text from a provider is ever kept. Without the variable none of this runs.

The file belongs to the user the turn runs as, and so can be rewritten by the task's own code
before the benchmark reads it; the benchmark checks the folder, the owner and an echoed
marker, which keeps out stale and accidental content but not a task that sets out to forge it.
A "not run" is therefore a report, never proof. Scoring comes first, so a task that finished
cannot be hidden by it.

The object: ``ok``, ``client`` and ``server`` (answers of class 2xx, 4xx and 5xx), ``last``
(the status of the last answer, or null), ``last_model`` (the model that answer was for) and
``cause`` (null, ``sign_in`` when Keeplane's own sign-in expired, ``not_allowed`` when
Keeplane did not allow the model, ``not_installed`` when Keeplane refused the model as not set
up for use, and otherwise, when the command ended without success
before its relay to the gateway started, so that no request was made to the model,
``no_request`` or, for a crash, ``no_request_crash``). Beside ``no_request`` stands ``reason``,
a code from the closed list ``NO_REQUEST_REASONS``; no message is ever written.
"""

import json
import os
import stat

ENV = "KEEPLANE_BENCHMARK_ANSWERS_FILE"
MARK_ENV = "KEEPLANE_BENCHMARK_ANSWERS_MARK"
NO_REQUEST = "no_request"
NO_REQUEST_CRASH = "no_request_crash"
NO_REQUEST_CAUSES = (NO_REQUEST, NO_REQUEST_CRASH)
CAUSES = ("sign_in", "not_allowed", "not_installed", *NO_REQUEST_CAUSES)
# Why `keeplane code` refused before its relay started: a closed list of codes, and the
# only words a report says for each.
NO_REQUEST_REASONS = {
    "signed_out": "no usable Keeplane sign-in on this computer",
    "machine_settings": "machine-wide OpenCode settings are on this computer",
    "project_settings": "a Keeplane settings file could not be used",
    "server_unreachable": "Keeplane or its gateway was not reachable",
    "no_model": "Keeplane has no model for this project",
    "no_runtime": "OpenCode was not found",
    "other": "keeplane code stopped before any request to the model",
}
CRASHED = "keeplane code failed before any request to the model"
# A provider refusing the request for a reason that is not the model's doing: the sign-in
# or key, the account's spending, or a rate limit.
REFUSED_STATUSES = (401, 402, 403, 429)
MAX_BYTES = 2048
MAX_COUNT = 10**9

# What this process knows, never read back from the file: a task can write to the file
# while its turn runs, so only what this process itself recorded is ever written.
_state = {"ok": 0, "client": 0, "server": 0, "last": None, "last_model": None, "cause": None}
# Whether this command's relay, the only way to the model, has started. Not written.
_relay = {"started": False}


def _path():
    path = os.environ.get(ENV)
    return path if path and os.path.isabs(path) else None


def _save():
    """Replace the file's content whole, in place (the folder is not ours to change).

    The benchmark made the file and gave it to this user; it is never created or renamed here.
    When it cannot be written, it is emptied if possible, so an older content cannot pass for
    this turn's numbers: the benchmark then reads it as unknown.
    """
    path = _path()
    if path is None:
        return
    mark = os.environ.get(MARK_ENV)
    data = dict(_state, mark=mark if isinstance(mark, str) else None)
    try:
        try:
            os.chmod(path, 0o600)  # a task may have made it read-only
        except OSError:
            pass
        descriptor = os.open(path, os.O_WRONLY | os.O_TRUNC | os.O_NOFOLLOW)
        try:
            os.write(descriptor, json.dumps(data, separators=(",", ":")).encode())
        finally:
            os.close(descriptor)
    except (OSError, ValueError):
        try:
            os.truncate(path, 0)
        except OSError:
            pass


def begin():
    """A coding command starts: no relay yet."""
    _relay["started"] = False
    _relay.pop("reason", None)


def relay_started():
    _relay["started"] = True


def ended_without_success(crashed=False):
    """Record that no request was made, when the command's relay never started.

    A cause already recorded (the sign-in, a model not allowed) is kept.
    """
    if not _relay["started"] and _state["cause"] is None:
        if not crashed:
            _state["reason"] = _relay.get("reason", "other")
        mark(NO_REQUEST_CRASH if crashed else NO_REQUEST)


def refused_for(code):
    """Keep why the command is refusing, as a code of ``NO_REQUEST_REASONS``."""
    _relay["reason"] = code


def write(by_class, last, last_model=None):
    """Record the relay's numbers."""
    _state.update(ok=by_class["2xx"], client=by_class["4xx"], server=by_class["5xx"],
                  last=last, last_model=last_model)
    _save()


def mark(cause):
    """Record that Keeplane itself, not the provider, stopped the turn."""
    if cause not in CAUSES:
        return
    _state["cause"] = cause
    _save()


STOP_CAUSES = {
    "sign_in": "the Keeplane sign-in expired",
    "not_allowed": "the project does not allow this model",
    "not_installed": "the model is not set up for use right now",
}


def refusal_of(answers):
    """``(reason text, kind, status, model)`` when the turn ended in a refusal, else None.

    ``answers`` are the checked numbers of the turn (``read``). Keeplane's own refusals
    (the sign-in, a model the project does not allow or that is not set up for use) are named
    as such; otherwise a last answer of 401, 402, 403 or 429 is the provider's. The reason has
    the status number only, never the provider's words. ``not_installed`` counts only when the
    gateway's last answer was 403.
    """
    if not answers:
        return None
    cause = answers["cause"]
    if cause == "not_installed" and answers["last"] != 403:
        cause = None  # the relay's own count does not bear the cause out
    if cause in STOP_CAUSES:
        return STOP_CAUSES[cause], cause, None, None
    if answers["last"] in REFUSED_STATUSES:
        return (f"provider refused the request (HTTP {answers['last']})", "provider",
                answers["last"], answers["last_model"])
    return None


def read(path, models=(), *, folder_owner=None, file_owner=None, mark=None):
    """The file's numbers checked, or None ("unknown") when anything is not as the benchmark left it.

    With owners given: the folder must be owned by ``folder_owner`` and not writable by anyone
    else, and the file must be a regular file with one link owned by ``file_owner``. With
    ``mark`` given the file must echo it. The file is opened without following a link, only a
    small one is read, and nothing but numbers and the names of ``models`` is taken from it.
    """
    try:
        if folder_owner is not None:
            folder = os.lstat(os.path.dirname(path))
            if (not stat.S_ISDIR(folder.st_mode) or folder.st_uid != folder_owner
                    or folder.st_mode & 0o022):
                return None
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_NONBLOCK", 0))
        try:
            info = os.fstat(descriptor)
            if (not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600
                    or info.st_size > MAX_BYTES or info.st_nlink != 1
                    or (file_owner is not None and info.st_uid != file_owner)):
                return None
            raw = os.read(descriptor, MAX_BYTES + 1)
        finally:
            os.close(descriptor)
        data = json.loads(raw)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or (mark is not None and data.get("mark") != mark):
        return None
    found = {}
    for name in ("ok", "client", "server"):
        value = data.get(name)
        if type(value) is not int or not 0 <= value <= MAX_COUNT:
            return None
        found[name] = value
    last = data.get("last")
    if last is not None and (type(last) is not int or not 100 <= last <= 599):
        return None
    found["last"] = last
    model = data.get("last_model")
    found["last_model"] = model if isinstance(model, str) and model in models else None
    cause = data.get("cause")
    if cause is not None and cause not in CAUSES:
        return None
    found["cause"] = cause
    if cause == NO_REQUEST:
        # A code of the list, or "other": what the file holds is never passed on.
        code = data.get("reason")
        found["reason"] = (code if isinstance(code, str) and code in NO_REQUEST_REASONS
                           else "other")
    return found
