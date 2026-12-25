"""Marked text for the live checks of the gateway's log and database.

Each request carries a mark of its own, so a check can name the request whose
text it found without ever printing the text. The fixture provider answers as
a request's text asks (``tests/fixtures/cloud_provider.py``).
"""

import json
import secrets

REPLY_AS = "keeplane-fixture-reply"


def mark():
    """Text no other part of a run can produce; the results scan knows it."""
    return "kpmark-" + secrets.token_hex(16)


def _body(model, content, **extra):
    return {
        "model": model,
        "messages": [{"role": "user", "content": content}],
        "max_tokens": 8,
        **extra,
    }


def sends(model):
    """(label, mark, request body, expected statuses) for the gateway."""
    marks = {
        name: mark() for name in ("answered", "messages", "field", "plain", "shape")
    }
    return [
        ("answered", marks["answered"], _body(model, marks["answered"]), (200,)),
        (
            "messages",
            marks["messages"],
            {"model": model, "messages": marks["messages"]},
            (400,),
        ),
        (
            "field",
            marks["field"],
            _body(model, "hi", temperature=marks["field"]),
            (400,),
        ),
        (
            "plain",
            marks["plain"],
            _body(model, f"{REPLY_AS} plain {marks['plain']}"),
            (502, 503),
        ),
        (
            "shape",
            marks["shape"],
            _body(model, f"{REPLY_AS} shape {marks['shape']}"),
            (502, 503),
        ),
    ]


def refused_prompt():
    """(mark, prompt) the fixture provider refuses in a form of its own."""
    text = mark()
    return text, f"{REPLY_AS} refusal {text}"


def found(marks, text):
    """The labels whose mark is in ``text``."""
    return sorted(label for label, value in marks.items() if value in text)


def missing_lines(log, model):
    """What the gateway's log no longer says about the requests; empty when all
    of it is there."""
    lines = [
        line
        for line in log.splitlines()
        if "route=" in line and "duration=" in line and model in line
    ]
    wanted = {
        "an answered request": ("http.status=200", "gen_ai.usage.input_tokens="),
        "a refused request": ("http.status=400", "reason="),
        "a request answered 502": ("http.status=502", "reason="),
    }
    return [
        name
        for name, parts in wanted.items()
        if not any(all(part in line for part in parts) for line in lines)
    ]


# Sends each body to each gateway address from inside the app container, with
# the gateway's own key, which is read there and never printed.
FROM_APP = """
import json, os, pathlib, sys, urllib.error, urllib.request
urls, bodies = json.load(sys.stdin)
key = pathlib.Path(os.environ['GATEWAY_RUNTIME_KEY_FILE']).read_text().strip()
found = []
for url in urls:
    for body in bodies:
        request = urllib.request.Request(url + '/v1/chat/completions',
            json.dumps(body).encode(),
            {'Content-Type': 'application/json', 'Authorization': 'Bearer ' + key})
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                found.append(response.status)
        except urllib.error.HTTPError as error:
            found.append(error.code)
print(json.dumps(found))
"""


def from_inside(model):
    """The requests of ``sends`` also sent from inside the install."""
    return [row for row in sends(model) if row[0] in ("messages", "field")]


def as_json(body):
    return json.dumps(body).encode()
