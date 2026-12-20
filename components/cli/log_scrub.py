"""Keep a refusal's status in a saved log, and nothing the provider wrote.

The runtime's output holds one JSON event per line. When a provider refuses a request,
the event carries the provider's own message, headers and response body, and those can
name the account. The rules are about the shape of the text, never about one provider,
one model or one kind of id:

* In a JSON event, whatever sits under a key named ``error`` (at any depth) is reduced to
  its ``type`` or ``name`` (a short plain word) and its ``status`` or ``statusCode`` (a
  whole number). A top-level event of type ``error`` keeps only that, its type and time.
* A line that holds an event behind a prefix (a byte order mark, colour codes, text) or
  with junk after it is read as that event.
* Any other line is "loose text". It is kept only when the turn had no trouble: no
  answer of class 4xx or 5xx from the gateway, and no error event in the log. Otherwise
  each run of loose lines becomes one marker line. A line that starts with ``{`` but is
  not a whole event (a cut one) is never kept.
"""

import json
import re

ANSI = re.compile(
    r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)?|[@-Z\\-_])"
)
WORD = re.compile(r"[A-Za-z0-9._-]{1,64}")
DECODER = json.JSONDecoder()


def answers_clean(answers):
    """True when the turn's answer numbers show no answer of class 4xx or 5xx and no stop of
    Keeplane's own. An unknown record (None) is never clean."""
    return (
        isinstance(answers, dict)
        and answers.get("client") == 0
        and answers.get("server") == 0
        and answers.get("cause") is None
    )


def status_number(value):
    """An HTTP status from a whole number or a string of digits, else None."""
    if isinstance(value, str) and re.fullmatch(r"[0-9]{3}", value):
        value = int(value)
    if type(value) is int and 100 <= value <= 599:
        return value
    return None


ERROR_KEYS = ("error", "err", "errors")


def plain_word(value):
    """``value`` when it is a short plain word, else None."""
    return value if isinstance(value, str) and WORD.fullmatch(value) else None


def reduce_error(value):
    """What may be kept of whatever sits under an error key.

    A plain ``type`` or ``name`` and a ``status`` or ``statusCode`` (read from the object
    itself, else from its ``data`` or ``response``): nothing else of any of them. A list is
    reduced item by item.
    """
    if isinstance(value, list):
        return [reduce_error(item) or {} for item in value]
    if not isinstance(value, dict):
        return None if value is None or value is False else {}
    kept = {}
    for name in ("type", "name"):
        if plain_word(value.get(name)):
            kept[name] = value[name]
    for source in (value, value.get("data"), value.get("response")):
        if not isinstance(source, dict):
            continue
        for name in ("status", "statusCode"):
            found = status_number(source.get(name))
            if found is not None and name not in kept:
                kept[name] = found
    return kept


def scrub_value(value):
    """``value`` with every error key reduced, and whether one was found."""
    found = False
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            if isinstance(key, str) and key.lower() in ERROR_KEYS:
                found = found or bool(item)
                result[key] = reduce_error(item)
            else:
                result[key], inner = scrub_value(item)
                found = found or inner
        return result, found
    if isinstance(value, list):
        items = [scrub_value(item) for item in value]
        return [item for item, _ in items], any(inner for _, inner in items)
    return value, False


def is_error_event(event):
    kind = event.get("type")
    return isinstance(kind, str) and kind.lower() == "error"


def scrub_error_event(event):
    """A top-level error event: its type, its time and the reduced error."""
    kept = {"type": plain_word(event.get("type")) or "event"}
    stamp = event.get("timestamp")
    if isinstance(stamp, str):
        kept["timestamp"] = stamp[:64]
    elif isinstance(stamp, (int, float)) and not isinstance(stamp, bool):
        kept["timestamp"] = stamp
    error = {}
    for key, item in event.items():
        if isinstance(key, str) and key.lower() in ERROR_KEYS and key not in kept:
            error = reduce_error(item)
            break
    if not isinstance(error, (dict, list)):
        error = {}
    if isinstance(error, dict):
        for name in ("status", "statusCode"):
            found = status_number(event.get(name))
            if found is not None and name not in error:
                error[name] = found
    kept["error"] = error
    return kept


def read_event(line):
    """``(object, whole)`` when the line holds a JSON object, else ``(None, False)``.

    ``whole`` is true when the object is the whole line, with nothing before or after it.
    """
    text = ANSI.sub("", line.lstrip("\ufeff")).strip()
    start = text.find("{")
    if start < 0:
        return None, False
    try:
        found, end = DECODER.raw_decode(text[start:])
    except (ValueError, RecursionError):
        return None, False
    if not isinstance(found, dict):
        return None, False
    return found, start == 0 and start + end == len(text)


def classify(line):
    """``(kind, text)``: "event" with the rewritten line, "cut", "loose" or "blank"."""
    if not line.strip():
        return "blank", line
    event, whole = read_event(line)
    if event is None:
        text = ANSI.sub("", line.lstrip("\ufeff")).lstrip()
        return ("cut", line) if text.startswith("{") else ("loose", line)
    try:
        if is_error_event(event):
            return "error", json.dumps(scrub_error_event(event), separators=(",", ":"))
        scrubbed, found = scrub_value(event)
        if found:
            if "type" in scrubbed and not plain_word(scrubbed["type"]):
                scrubbed["type"] = "event"
            return "error", json.dumps(scrubbed, separators=(",", ":"))
    except RecursionError:
        return "cut", line
    if not whole:
        return "loose", line  # an object behind a prefix, with no error in it
    return "event", line


def troubled(text, clean=False):
    """True when the log shows trouble: a gateway refusal or error, an error event, a cut event."""
    if not clean:
        return True
    return any(classify(line)[0] in ("error", "cut") for line in text.split("\n"))


def scrub_log(text, clean=False):
    """The text of a log with every refusal reduced to its status.

    ``clean`` says the answers record shows no 4xx or 5xx answer (``answers_clean``).
    """
    lines = text.split("\n")
    sorted_lines = [classify(line) for line in lines]
    loose_kept = clean and not any(kind in ("error", "cut") for kind, _ in sorted_lines)
    out, run = [], 0
    for kind, line in sorted_lines:
        if kind in ("loose", "cut") and not (kind == "loose" and loose_kept):
            run += 1
            continue
        if run:
            out.append(f"[{run} lines of runtime text not kept]")
            run = 0
        out.append(line)
    if run:
        out.append(f"[{run} lines of runtime text not kept]")
    return "\n".join(out)


def stop_text(text, answers):
    """Words about a stopped turn that never come from the provider: the last line of
    plain runtime text when the turn had no trouble, else only the status or a plain note."""
    clean = answers_clean(answers)
    if clean and not troubled(text, True):
        for line in reversed(text.strip().splitlines()):
            line = line.strip()
            if line and not read_event(line)[0] and not line.startswith("{"):
                return " ".join(line.split())[:160]
        return ""
    last = answers.get("last") if isinstance(answers, dict) else None
    if isinstance(last, int) and last >= 400:
        return f"the gateway answered HTTP {last}"
    return "the runtime stopped with an error"
