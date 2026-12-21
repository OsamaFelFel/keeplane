"""The conformance kit for a cost source (ADR 037 section 3.1).

``check(source, samples)`` raises AssertionError when the source breaks the interface;
any implementation, shipped or installed, should pass it. ``samples`` maps each question the
source answers to a list of argument tuples it answers (not None), so that the shape of
a real answer is checked:

- 0: ``(answer,)``; 1: ``(usage, headers)``; 2: ``(connection,)``;
- 3: ``(connection, start, end)``; 4: ``(connection, model, on)``.

What it checks: a valid id that is the same every time it is read; ``answers`` names
questions 0 to 4 and each has its methods; every answer has the shape of the interface
(a ``Tokens``, ``Rates``, ``Reading`` or ``ReportRow``, never a float or a bare number for
money); a question the source does not answer gives ``None`` (``{}`` for the charge
fields); and no call, with real or junk arguments, lets an exception out.
"""

import copy
import dataclasses
import importlib
from datetime import date, datetime
from decimal import Decimal

DAY = date(2026, 1, 1)
DEEP = {}
for _ in range(50):
    DEEP = {"usage": DEEP}
JUNK = (
    None,
    {},
    [],
    "",
    "text",
    7,
    -1,
    1.5,
    float("nan"),
    True,
    b"bytes",
    {"usage": None},
    {"usage": {"prompt_tokens": "x", "completion_tokens": [1]}},
    {"usage": {"prompt_tokens": -5, "completion_tokens": 10**30}},
    {"cost": "free"},
    DEEP,
)
CONNECTIONS = (None, object(), {}, "connection")
DATES = (DAY, None, "yesterday", 0)


def money(value, label):
    assert isinstance(value, Decimal), "%s must be a Decimal, not %s" % (
        label,
        type(value).__name__,
    )
    assert value.is_finite(), "%s must be finite" % label


def count(value, label):
    assert type(value) is int and value >= 0, "%s must be a count" % label


def interfaces():
    """The interface module of each side: a source returns the classes of its own side."""
    return [
        importlib.import_module(n)
        for n in ("components.cli.cost_source", "common.cost_source")
    ]


def is_row(value, name):
    """True when ``value`` is an instance of the interface's own frozen dataclass ``name``."""
    for module in interfaces():
        cls = getattr(module, name)
        if type(value) is cls:
            return dataclasses.is_dataclass(cls) and cls.__dataclass_params__.frozen
    return False


def tokens_ok(found):
    assert is_row(found, "Tokens"), "usage must answer a Tokens or None"
    for name in ("new_input", "cache_write", "cache_read", "output"):
        count(getattr(found, name), name)
    assert type(found.kinds_known) is bool and type(found.cache_reported) is bool


def rates_ok(found):
    assert is_row(found, "Rates"), "rates must answer a Rates or None"
    money(found.input, "input")
    money(found.output, "output")
    for name in ("cache_write", "cache_read"):
        if getattr(found, name) is not None:
            money(getattr(found, name), name)
    assert isinstance(found.source, str) and found.source
    assert found.date is None or isinstance(found.date, date)


def reading_ok(found):
    assert is_row(found, "Reading"), "reading must answer a Reading or None"
    money(found.usage_usd, "usage_usd")
    if found.limit_usd is not None:
        money(found.limit_usd, "limit_usd")
    assert isinstance(found.taken_at, datetime)
    assert found.lag_seconds is None or type(found.lag_seconds) is int


def report_ok(found):
    rows = list(found)
    for row in rows:
        assert is_row(row, "ReportRow"), "report must answer ReportRow items or None"
        assert isinstance(row.day, date)
        assert row.model is None or isinstance(row.model, str)
        money(row.usd, "usd")
        assert row.requests is None or type(row.requests) is int


def charge_ok(found):
    money(found, "charge")
    assert found >= 0 and not (isinstance(found, Decimal) and found.is_nan())


def fields_ok(found):
    assert isinstance(found, dict), "charge_fields must answer a mapping"


def calls(source):
    """``{question: [(name, arguments)]}``: the junk each method is tried with."""
    return {
        0: [("usage", (junk,)) for junk in JUNK],
        1: [("charge", (junk, junk)) for junk in JUNK] + [("charge_fields", ())],
        2: [("reading", (connection,)) for connection in CONNECTIONS],
        3: [
            ("report", (c, a, b)) for c in CONNECTIONS for a in DATES for b in DATES[:2]
        ],
        4: [("rates", (c, m, d)) for c in CONNECTIONS for m in JUNK for d in DATES],
    }


CHECKS = {
    "usage": tokens_ok,
    "rates": rates_ok,
    "reading": reading_ok,
    "report": report_ok,
    "charge": charge_ok,
    "charge_fields": fields_ok,
}


def snapshot(arguments):
    """What each argument looks like now, so that a change shows (plain values by content)."""
    plain = (dict, list, str, int, float, bytes, bool, type(None), date)
    return [
        repr(copy.deepcopy(a)) if isinstance(a, plain) else id(a) for a in arguments
    ]


def call(source, name, arguments):
    """One call: it must not raise, must not change what it was given, and must repeat."""
    before = snapshot(arguments)
    try:
        first = getattr(source, name)(*arguments)
        second = getattr(source, name)(*arguments)
    except Exception as error:  # the point: nothing escapes
        raise AssertionError("%s raised %s" % (name, type(error).__name__)) from None
    assert snapshot(arguments) == before, "%s changed what it was given" % name
    if name != "reading":  # a reading may move between two calls
        if name == "report" and first is not None:
            same = list(first) == list(second)
        else:
            same = first == second
        assert same, "%s gave two different answers to one question" % name
    return first


def check(source, samples=None):
    from components.cli import cost_source as shape

    assert shape.problem(source) is None, shape.problem(source)
    ident, answers = source.id, frozenset(source.answers)
    for _ in range(5):
        assert source.id == ident and frozenset(source.answers) == answers, (
            "id and answers must be stable"
        )
    samples = samples or {}
    assert set(samples) <= answers, "samples only for the questions the source answers"
    for question, junk_calls in calls(source).items():
        for name, arguments in junk_calls:
            found = call(source, name, arguments)
            if question not in answers:
                expected = {} if name == "charge_fields" else None
                assert found == expected, (
                    "%s must say nothing for a question it does not answer" % name
                )
            elif name == "charge_fields":
                fields_ok(found)
            elif found is not None:
                CHECKS[name](found)
    for question in answers:
        given = samples.get(question)
        assert given, "give the kit a sample for question %d" % question
        names = shape.METHODS[question]
        answered = 0
        for arguments in given:
            found = call(source, names[-1], arguments)
            if found is not None:
                answered += 1
                CHECKS[names[-1]](found)
        assert answered, "no sample was answered for question %d" % question
    return ident


def unique(sources):
    """Assert that the sources have different ids."""
    ids = [source.id for source in sources]
    assert len(ids) == len(set(ids)), "ids must be unique: %s" % ids
