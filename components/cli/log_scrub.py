"""Keep a refusal's status in a saved log, and nothing the provider wrote.

The runtime's output holds one JSON event per line. When a provider refuses a request
the event carries the provider's own message, headers and response body, and those can
name the account. A saved log keeps only that a refusal happened and its status. The
rule is about the shape of the line, never about one provider or one model.
"""

import json
import re

KEPT_EVENT = ("type", "timestamp")
NAME = re.compile(r"[A-Za-z0-9_.:-]{1,64}")
# "HTTP 402", "status: 402", "statusCode=402", "error 402" and the like.
STATUS = re.compile(
    r"\b(?:http(?:/\d(?:\.\d)?)?|status(?:[ _]?code)?|error)\b[\"']?\s*[:=]?\s*([45]\d\d)\b",
    re.IGNORECASE)
BODY_MARKS = re.compile(r"[{\[\"<:]")


def number(value):
    """An HTTP status as a whole number, else None."""
    if type(value) is int and 100 <= value <= 599:
        return value
    return None


def status_of(error):
    """The status an ``error`` object carries, else None."""
    if not isinstance(error, dict):
        return None
    for source in (error, error.get("data")):
        if isinstance(source, dict):
            for name in ("status", "statusCode"):
                found = number(source.get(name))
                if found is not None:
                    return found
    return None


def kept_error(error):
    """What of an ``error`` object may be kept: its type and its status."""
    kept = {}
    if isinstance(error, dict):
        for name in ("type", "name"):
            value = error.get(name)
            if isinstance(value, str) and NAME.fullmatch(value):
                kept["type"] = value
                break
    status = status_of(error)
    if status is not None:
        kept["status"] = status
    return kept


def scrub_event(event):
    """An event with an error in it, rewritten to keep only the type, time and error type and status."""
    kept = {}
    for name in KEPT_EVENT:
        value = event.get(name)
        if isinstance(value, (str, int, float)) and not isinstance(value, bool):
            kept[name] = value if not isinstance(value, str) else value[:64]
    error = kept_error(event.get("error"))
    if not error and not event.get("error"):
        status = number(event.get("status")) or number(event.get("statusCode"))
        if status is not None:
            error["status"] = status
    kept["error"] = error
    return kept


def scrub_line(line):
    """One line of output with a refusal's words removed."""
    text = line.strip()
    if text.startswith("{"):
        try:
            event = json.loads(text)
        except ValueError:
            event = None
        if isinstance(event, dict):
            if event.get("type") == "error" or isinstance(event.get("error"), (dict, str)) \
                    and event.get("error"):
                return json.dumps(scrub_event(event), separators=(",", ":"))
            return line
    found = STATUS.search(line)
    if found and BODY_MARKS.search(line[found.end():]):
        return line[:found.end()]
    return line


def scrub_log(text):
    """The text of a log with every refusal reduced to its status."""
    return "\n".join(scrub_line(line) for line in text.split("\n"))
