"""The cost-source interface and the loader for its registry (ADR 037 section 3.1).

A cost source answers one or more of five questions about what a request or a
model costs. Each question is optional; a source lists the ones it answers in
``answers``:

- 0, ``usage``: the tokens of one answer;
- 1, ``charge_fields`` and ``charge``: a per-request charge, where the provider gives one;
- 2, ``reading``: the key's or account's own usage;
- 3, ``report``: the provider's cost report;
- 4, ``rates``: a price list, as an estimate.

An installed package adds a source by registering an entry point under the group
``keeplane.cost_sources``; the built-in sources are registered through the same
loader (``load``), so there is no second path. The entry point loads a source
object, or a class or function that returns one. Money is ``Decimal``.

This module imports nothing from the rest of Keeplane, so that the command line
program and the server can each carry it. The two copies,
``components/cli/cost_source.py`` and ``components/control-plane/common/cost_source.py``,
are the same file; a test fails when they differ.

``load`` never raises. A source that does not load, is not valid, repeats an id
that is taken or fails its self-check is left out, and one warning names it
without any text from the error.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Callable, Iterable, Mapping, Optional, Protocol

GROUP = "keeplane.cost_sources"
MAX_SOURCES = 8
ID = re.compile(r"[a-z][a-z0-9-]{1,39}")

USAGE, CHARGE, READING, REPORT, RATES = range(5)
QUESTIONS = frozenset({USAGE, CHARGE, READING, REPORT, RATES})
# The method that answers each question (question 1 has two).
METHODS = {
    USAGE: ("usage",),
    CHARGE: ("charge_fields", "charge"),
    READING: ("reading",),
    REPORT: ("report",),
    RATES: ("rates",),
}


@dataclass(frozen=True)
class Tokens:
    """The tokens of one answer. ``input`` kinds are counted apart (ADR 031 section 6).

    ``kinds_known`` is False when the provider's cache parts did not add up, so that
    all of the input counts as new input. ``cache_reported`` is True when the answer
    carried a cache count at all (a count of 0 is a report).
    """

    new_input: int
    cache_write: int
    cache_read: int
    output: int
    kinds_known: bool
    cache_reported: bool


@dataclass(frozen=True)
class Rates:
    """US dollars per million tokens. ``None`` for a cache kind with no rate of its own."""

    input: Decimal
    output: Decimal
    cache_write: Optional[Decimal]
    cache_read: Optional[Decimal]
    source: str
    date: Optional[date] = None


@dataclass(frozen=True)
class Connection:
    """What a source may know about the connection a model is on.

    ``origin`` is ``"cloud"``, ``"local"`` or ``""`` (not recorded); ``provider`` is the
    provider Keeplane recorded for a cloud model; ``registered`` is the rates the admin
    registered for the model on the connection, if any.

    A reading (question 2) also needs ``base_url`` (the connection's address),
    ``usage_reading`` (the admin's setting for it, or None when it is off) and ``key``,
    a function that returns the connection's key object when called. ``key`` is left
    out of ``repr``, ``str`` and equality, so that the key can not leak through them.
    """

    origin: str = ""
    provider: Optional[str] = None
    registered: Optional[Rates] = None
    base_url: Optional[str] = None
    usage_reading: Optional[Mapping] = None
    key: Optional[Callable] = field(default=None, repr=False, compare=False)


@dataclass(frozen=True)
class Reading:
    """The key's or account's own usage at one moment."""

    usage_usd: Decimal
    limit_usd: Optional[Decimal]
    taken_at: datetime
    lag_seconds: Optional[int] = None


@dataclass(frozen=True)
class ReportRow:
    """One row of a provider's cost report."""

    day: date
    model: Optional[str]
    usd: Decimal
    requests: Optional[int]
    input_tokens: Optional[int] = None
    output_tokens: Optional[int] = None
    # False for a day the provider may still change; a file's rows are final.
    final: bool = True


class CostSource(Protocol):
    """What a cost source provides. ``Source`` below gives every question's default."""

    id: str
    answers: frozenset

    def usage(self, answer: Mapping) -> Optional[Tokens]: ...

    def charge_fields(self) -> Mapping: ...

    def charge(self, usage: Mapping, headers: Mapping) -> Optional[Decimal]: ...

    def reading(self, connection: Optional[Connection]) -> Optional[Reading]: ...

    def report(
        self, connection: Optional[Connection], start: date, end: date
    ) -> Optional[Iterable[ReportRow]]: ...

    def rates(
        self, connection: Optional[Connection], model: str, on: date
    ) -> Optional[Rates]: ...


class Source:
    """A base for a source: every question unanswered, so a source overrides what it answers."""

    id = ""
    answers = frozenset()

    def usage(self, answer):
        return None

    def charge_fields(self):
        return {}

    def charge(self, usage, headers):
        return None

    def reading(self, connection):
        return None

    def report(self, connection, start, end):
        return None

    def rates(self, connection, model, on):
        return None


# The ids of the shipped sources. Each side reserves all of them, so an installed source
# cannot take the place of a built-in one on either side.
RESERVED = frozenset(
    {
        "standard-usage",
        "usage-cost-field",
        "price-list",
        "key-usage-endpoint",
        "report-file",
    }
)

MILLION = Decimal(1_000_000)


def estimate(rates, tokens):
    """The cost in US dollars of ``tokens`` at ``rates``, not rounded.

    Each kind of token is priced at its own rate and the four products are added in the
    order new input, cache write, cache read, output, then divided by a million. Every
    rate must be a ``Decimal``: what a missing cache rate means (the input rate, a
    refusal) is the caller's to settle before the call. Rounding, labels and the other
    rules around an estimate stay with the caller.
    """
    return (
        Decimal(tokens.new_input) * rates.input
        + Decimal(tokens.cache_write) * rates.cache_write
        + Decimal(tokens.cache_read) * rates.cache_read
        + Decimal(tokens.output) * rates.output
    ) / MILLION


def shown(name):
    """A name safe for a message: plain characters only, cut to 60 (like the other groups)."""
    try:
        text = " ".join(str(name).split())
    except Exception:
        return "?"
    return re.sub(r"[^A-Za-z0-9._:-]", "?", text[:60]) or "?"


def inspect(source):
    """``(id, why)``: the id read once, and why the source is not valid (a fixed phrase) or None."""
    ident = getattr(source, "id", None)
    if type(ident) is not str or not ID.fullmatch(ident):
        return None, "its id is not valid"
    answers = getattr(source, "answers", None)
    if type(answers) not in (set, frozenset) or not answers or not answers <= QUESTIONS:
        return None, "it does not say which questions it answers"
    if any(type(item) is not int for item in answers):
        return None, "it does not say which questions it answers"
    for question in answers:
        for name in METHODS[question]:
            if not callable(getattr(source, name, None)):
                return None, "a method it needs is missing"
    return ident, None


def problem(source):
    """Why ``source`` is not a valid cost source, as a short fixed phrase, or None."""
    return inspect(source)[1]


def entry_points():
    """The group's installed entry points, ordered by name then value."""
    from importlib import metadata  # not at import: most runs never ask

    found = metadata.entry_points()
    if hasattr(found, "select"):
        chosen = found.select(group=GROUP)
    else:
        chosen = found.get(GROUP, ())
    return sorted(chosen, key=lambda point: (point.name, point.value))


class Builtin:
    """A built-in source, offered to ``load`` in the shape of an entry point."""

    def __init__(self, name, factory):
        self.name = name
        self.value = name
        self.factory = factory

    def load(self):
        return self.factory


def load(points, warn):
    """``[source]`` from entry points (or ``Builtin``), in order; never raises.

    ``warn(message)`` is called once for each source that is left out. The message
    holds only fixed words and the entry point's name made plain; nothing an extension
    chooses (error text, class names) is passed on. A source that raises, or exits with
    ``SystemExit``, is left out; ``KeyboardInterrupt`` and other ``BaseException``s are
    not an extension's to swallow and go on. Entry points past the limit are not loaded.
    """
    sources = []
    taken = set()
    for point in points:
        label = shown(getattr(point, "name", "?"))
        if len(sources) >= MAX_SOURCES:
            warn(
                "cost source %s was left out: at most %d sources are used"
                % (label, MAX_SOURCES)
            )
            continue
        try:
            loaded = point.load()
            source = loaded
            if isinstance(loaded, type) or (
                not hasattr(loaded, "id") and callable(loaded)
            ):
                source = loaded()
            ident, why = inspect(source)
            if why is None and ident in RESERVED and not isinstance(point, Builtin):
                why = "its id is reserved"
            if why is None and ident in taken:
                why = "its id is taken"
        except (Exception, SystemExit):
            warn("cost source %s was left out: it did not load" % label)
            continue
        if why is not None:
            warn("cost source %s was left out: %s" % (label, why))
            continue
        taken.add(ident)
        sources.append(source)
    return sources
