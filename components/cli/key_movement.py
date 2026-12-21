"""What the key behind a run's models spent while the run went on (the key's own reading).

A run's total limit counts the larger of its own figure and the key's movement: the sum,
over the distinct keys the run uses, of the reading now minus that key's reading at the
run's start, each never below zero. So a run may stop earlier than its own figure says,
never later. Without a usable reading the movement is None and nothing changes.

``Watch`` keeps the readings. A reading is taken at the start, after each task or case
and at the end, never inside a turn. One that fails is "no reading" for that check; a key
that changes under a model gives no reading for that model from then on.

``compare`` is the one place that sets the key's movement against what the run's own
requests cost; see its docstring for when it gives a figure and when it says "not compared".
"""

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Optional

if __package__:
    from . import cost_ledger, cost_reading, provider_charge
else:
    import cost_ledger
    import cost_reading
    import provider_charge

START_OPTION = "--key-start"
NOT_USED = "the key behind %s was not read, so it does not count against the limit"
STOP_SENTENCE = (
    "The key's own usage since the run began (%s) reached the limit of %s, "
    "though the run's own requests came to %s."
)


def parse_start(text):
    """``(key_id, Decimal)`` from ``<key_id>=<usd>``, or ValueError with a plain reason."""
    key_id, mark, usd = str(text).partition("=")
    if not mark or cost_reading.KEY_ID.fullmatch(key_id) is None:
        raise ValueError("%s takes <key id>=<dollars>, the key id being 16 hex characters."
                         % START_OPTION)
    found = cost_reading.money(usd)
    if found is None:
        raise ValueError("%s takes dollars as a plain number, for example 1.2345." % START_OPTION)
    return key_id, found


def parse_starts(values):
    """``{key_id: usd}`` from the repeated option values, or None when none was given.
    A key given twice is refused."""
    if not values:
        return None
    found = {}
    for value in values:
        key_id, usd = parse_start(value)
        if key_id in found:
            raise ValueError("%s names the key %s twice." % (START_OPTION, key_id))
        found[key_id] = usd
    return found


def start_argument(text):
    """For argparse: the value itself, once it has been checked."""
    import argparse

    try:
        parse_start(text)
    except ValueError as error:
        raise argparse.ArgumentTypeError(str(error)) from None
    return text


def read_from_text(text):
    """A ``RunReading`` from what ``keeplane benchmark reading`` printed, or None."""
    try:
        line = [x for x in str(text).strip().splitlines() if x.strip()][-1]
        return cost_reading.parse(line)
    except Exception:  # noqa: BLE001 - no reading, whatever the reason
        return None


def reading_text(found):
    """What the ``reading`` command prints: the route's own fields, nothing else."""
    import json

    return json.dumps({
        "key_id": found.key_id,
        "usage_usd": format(found.reading.usage_usd, "f"),
        "limit_usd": None if found.reading.limit_usd is None
        else format(found.reading.limit_usd, "f"),
        "taken_at": found.reading.taken_at.isoformat(),
    })


PROJECT_LINE = re.compile(r"^project_id=([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$", re.M)
OFF_STATUS = 3  # what ``keeplane benchmark reading`` exits with when the server has none


class Asker:
    """Asks for readings through ``keeplane benchmark reading``. ``run(arguments, cwd)``
    gives ``(exit code, output, timed out)``. The first ask works out the folder's project
    and records it once; every later ask names that project and makes one request, the
    reading GET. A model the server said has no reading is not asked again."""

    def __init__(self, run):
        self.run = run
        self.project = None
        self.off = set()

    def ask(self, model, cwd):
        if model in self.off:
            return None
        arguments = ["benchmark", "reading", "--model", model]
        if self.project is not None:
            arguments += ["--project", self.project]
        try:
            code, out, timed_out = self.run(arguments, cwd)
        except Exception:  # noqa: BLE001 - no reading, whatever the reason
            return None
        if self.project is None:
            found = PROJECT_LINE.search(out or "")
            self.project = found.group(1) if found else None
        if timed_out:
            return None
        if code == OFF_STATUS:
            self.off.add(model)
            return None
        return read_from_text(out) if code == 0 else None


def _row(key_id, usd, taken_at):
    return {"key_id": key_id, "usd": format(usd, "f"),
            "taken_at": None if taken_at is None else taken_at.isoformat()}


class Watch:
    """The readings of one run. ``handed`` is ``{key_id: usd}`` from ``--key-start``."""

    def __init__(self, handed=None):
        self.handed = None if handed is None else dict(handed)
        self.started = False
        self.start = {}  # key_id -> (usd, taken_at or None)
        self.model_key = {}  # model -> key_id
        self.model_now = {}  # model -> RunReading of the latest check (none when it failed)
        self.lost = set()  # models with no reading for the rest of the run
        self.current = {}  # key_id -> RunReading of the latest check
        self.notes = []
        self.checks = 0
        self.before_build = False  # the handed-in start was taken before a build began
        self.answered = False  # the server gave at least one reading, whatever came of it

    def note(self, text):
        if text not in self.notes:
            self.notes.append(text)

    def take(self, models, asker, cwd):
        """One check, asked from ``cwd``'s project. A model whose reading was lost, or that
        the server has none for, is not asked: with the setting off a run makes one
        request per model, at the start."""
        self.check({m: asker.ask(m, cwd) for m in models
                    if m not in self.lost and m not in asker.off})

    def check(self, readings):
        """Take one check: ``readings`` is ``{model: RunReading or None}``."""
        self.checks += 1
        self.current = {}
        self.model_now = {}
        for model in sorted(readings):
            found = readings[model]
            if model in self.lost:
                continue
            self.answered = self.answered or found is not None
            if not self.started:
                self._first(model, found)
            elif found is None:
                self.note("A reading of the key behind %s failed; that check did not "
                          "count it." % model)
            elif found.key_id != self.model_key.get(model):
                self.lost.add(model)
                self.note("The key behind %s changed during the run, so it is not counted "
                          "from then on." % model)
            else:
                self.current[found.key_id] = found
                self.model_now[model] = found
        self.started = True

    def _first(self, model, found):
        if found is None:
            self.lost.add(model)
            self.note("No reading of the key behind %s could be taken at the start, so it "
                      "is not counted." % model)
        elif self.handed is not None:
            if found.key_id not in self.handed:
                self.lost.add(model)
                self.note("The key behind %s is not one of the keys given with %s (it was "
                          "replaced), so it is not counted." % (model, START_OPTION))
                return
            self.model_key[model] = found.key_id
            self.start.setdefault(found.key_id, (self.handed[found.key_id], None))
            self.current[found.key_id] = found
            self.model_now[model] = found
        else:
            self.model_key[model] = found.key_id
            self.start.setdefault(found.key_id, (found.reading.usage_usd, found.reading.taken_at))
            self.current[found.key_id] = found
            self.model_now[model] = found

    def movement(self):
        """The sum over the keys read at the latest check, or None when none was."""
        if not self.started or not self.start:
            return None
        parts = [max(now.reading.usage_usd - self.start[key][0], Decimal(0))
                 for key, now in self.current.items() if key in self.start]
        with cost_ledger.exact():
            return sum(parts, Decimal(0)) if parts else None

    def models(self):
        """``{model: {"start": [row], "end": [row]}}`` for each model that has a start
        reading: its key's reading at the run's start, and its own reading at the latest
        check (none when that check failed or its key changed)."""
        found = {}
        for model, key in sorted(self.model_key.items()):
            usd, at = self.start[key]
            now = self.model_now.get(model)
            found[model] = {
                "start": [_row(key, usd, at)],
                "end": [] if now is None else [_row(
                    now.key_id, now.reading.usage_usd, now.reading.taken_at)],
            }
        return found

    def summary(self):
        """The block a results file keeps; None when no reading was ever taken. Its
        ``unexplained_usd`` is set only by ``stamp``, from a ``Comparison``."""
        if not self.answered:
            return None  # no reading ever came: nothing is added to any output
        moved = self.movement() if self.checks > 1 else None  # one reading is no movement
        found = {
            "start": [_row(k, usd, at) for k, (usd, at) in sorted(self.start.items())],
            "end": [_row(k, r.reading.usage_usd, r.reading.taken_at)
                    for k, r in sorted(self.current.items())],
            "movement_usd": None if moved is None else format(moved, "f"),
            "unexplained_usd": None,
            "not_compared_reason": None,
            "notes": list(self.notes),
            "by_model": self.models(),
        }
        if self.before_build and self.start:
            found["before_build"] = True
        return found


ZERO = Decimal(0)
EARLIEST = datetime.min.replace(tzinfo=timezone.utc)


def readings_of(rows):
    """``{key_id: (usd, taken_at or None)}`` from the stored start or end rows of a block;
    None when they cannot be read (so the comparison is not made)."""
    try:
        if not isinstance(rows, list):
            return None
        found = {}
        for row in rows:
            key_id, usd = row["key_id"], Decimal(str(row["usd"]))
            if not usd.is_finite() or cost_reading.KEY_ID.fullmatch(str(key_id)) is None:
                return None
            at = row.get("taken_at")
            if at is not None:
                at = datetime.fromisoformat(at)
                at = at if at.tzinfo is not None else at.replace(tzinfo=timezone.utc)
            if key_id in found:
                return None
            found[key_id] = (usd, at)
        return found
    except (KeyError, TypeError, ValueError, InvalidOperation, AttributeError):
        return None


def block_readings(block):
    """``(start, end)`` of a stored block as ``readings_of`` gives them; ``({}, {})`` for no
    block at all (nothing was read)."""
    if not isinstance(block, dict):
        return {}, {}
    return readings_of(block.get("start")), readings_of(block.get("end"))


@dataclass(frozen=True)
class Sender:
    """One thing that sent requests on the run's keys: a backtest half's cases, the
    knowledge base build, one benchmark model. ``cost`` is its cost of record (None when
    not known), ``requests`` the requests it counted (None when not known), ``start`` and
    ``end`` its readings as ``readings_of`` gives them (``{}`` for none, None for
    unreadable)."""

    name: str
    cost: Optional[Decimal]
    requests: Optional[int]
    start: Optional[dict]
    end: Optional[dict]

    def sent(self):
        """True unless it is known that it sent nothing and cost nothing."""
        known = type(self.requests) is int and self.requests >= 0
        priced = isinstance(self.cost, Decimal) and self.cost.is_finite() and self.cost >= 0
        return not known or self.requests > 0 or not priced or self.cost > 0


@dataclass(frozen=True)
class Comparison:
    """The one answer to "how much did the key move that this run's requests do not
    explain": a figure, or no figure with the reason. Only ``compare`` makes one."""

    unexplained_usd: Optional[Decimal]
    reason: Optional[str]
    movement_usd: Optional[Decimal]
    sent_usd: Optional[Decimal]

    def __post_init__(self):
        if self.reason is not None:
            if not isinstance(self.reason, str) or not self.reason or any(
                    x is not None for x in (self.unexplained_usd, self.movement_usd,
                                            self.sent_usd)):
                raise ValueError("a comparison with no figure holds only its reason")
        else:
            if not all(isinstance(x, Decimal) for x in (
                    self.unexplained_usd, self.movement_usd, self.sent_usd)):
                raise ValueError("a comparison holds a figure or a reason")
            with cost_ledger.exact():
                if self.movement_usd - self.sent_usd != self.unexplained_usd:
                    raise ValueError("the figure is the movement less the cost sent")


# The comparison with this run's requests is not built yet: with the switch off every
# caller stores no figure and shows nothing about it. ``compare`` reads it in one place.
COMPARISON_BUILT = False
SWITCHED_OFF = "the comparison with this run's requests is not built yet"


def not_compared(reason):
    return Comparison(None, reason, None, None)


def _order(entry):
    """The reading's own order: a key's usage never goes down, so the amount alone; the
    time of a reading (a start handed in has none) is never used to pick one."""
    return entry[0]


def _before(end, start):
    """True when an end reading cannot follow a start reading: it was taken earlier, or
    the key's usage went down. (A start handed in has no time, so only the amount counts.)"""
    if end[0] < start[0]:
        return True
    return end[1] is not None and start[1] is not None and end[1] < start[1]


def compare(senders):
    """The figure for "the key moved this much more than this run's requests explain", or
    no figure and one plain reason. The only place the figure is worked out.

    It is made only if: at least one sender sent requests; every sender that sent
    requests (cost above zero, cost not known, or any request counted) has a start and an
    end reading on the same keys, no end before its start, and a known cost. The movement
    is the sum over exactly the keys those senders used, each key once, from the earliest
    start to the latest end among the senders on it. A sender that sent nothing is left
    out whole. Anything else, or anything that cannot be read, is "not compared"."""
    if not COMPARISON_BUILT:
        return not_compared(SWITCHED_OFF)
    return compare_inner(senders)


def compare_inner(senders):
    """``compare`` with the switch on: the rule above."""
    try:
        return _compare([s for s in senders])
    except Exception:  # noqa: BLE001 - never a figure from something unreadable
        return not_compared("the readings could not be compared")


def _compare(items):
    for item in items:
        if not isinstance(item, Sender):
            raise TypeError("senders are Sender values")
    sent = [s for s in items if s.sent()]
    if not sent:
        return not_compared("no request of this run was counted")
    starts, ends = {}, {}
    for s in sent:
        if s.start is None or s.end is None:
            return not_compared("the key readings of %s could not be read" % s.name)
        if not s.start:
            return not_compared("%s has no reading at its start" % s.name)
        if not s.end:
            return not_compared("%s has no reading at its end" % s.name)
        if set(s.start) != set(s.end):
            return not_compared("%s has no reading at its end for the key it started with "
                                "(the key changed or later readings failed)" % s.name)
        for key in s.start:
            if _before(s.end[key], s.start[key]):
                return not_compared("%s has a reading at its end that is before its start"
                                    % s.name)
            if key not in starts or _order(s.start[key]) < _order(starts[key]):
                starts[key] = s.start[key]
            if key not in ends or _order(s.end[key]) > _order(ends[key]):
                ends[key] = s.end[key]
    for s in sent:
        if not isinstance(s.cost, Decimal) or not s.cost.is_finite() or s.cost < 0:
            return not_compared("the cost of %s is not known" % s.name)
    with cost_ledger.exact():
        moved = sum((ends[k][0] - starts[k][0] for k in starts), ZERO)
        paid = sum((s.cost for s in sent), ZERO)
        return Comparison(moved - paid, None, moved, paid)


def stamp(block, comparison):
    """Keep a comparison in a stored ``key_usage`` block: the figure as a dollar text (it
    may be negative) or null, and the reason when there is none."""
    if not isinstance(comparison, Comparison):
        raise TypeError("only a comparison can be kept as the unexplained figure")
    block["unexplained_usd"] = (
        None if comparison.unexplained_usd is None else format(comparison.unexplained_usd, "f"))
    block["not_compared_reason"] = comparison.reason


def unexplained_line(comparison, dollars, whole_key=False):
    """The one report line for what the requests do not explain, or None. Only when the
    movement is more than the cost sent by over max($0.01, 5%)."""
    if not isinstance(comparison, Comparison):
        raise TypeError("only a comparison can be shown as the unexplained figure")
    try:
        if comparison.unexplained_usd is None or comparison.unexplained_usd <= 0:
            return None
        if not provider_charge.differs(comparison.sent_usd, comparison.movement_usd):
            return None
        return "The key's own usage moved %s more than this run's requests explain.%s" % (
            dollars(comparison.unexplained_usd),
            " This is the whole key, including other runs on it." if whole_key else "")
    except Exception:  # noqa: BLE001
        return None


def lines(block, comparison, dollars, whole_key=False):
    """The report lines for a kept ``key_usage`` block ([] for none or a malformed one).
    ``comparison`` is a ``Comparison``: nothing else is accepted."""
    if not isinstance(comparison, Comparison):
        raise TypeError("lines take a comparison, not a bare total")
    out = []
    try:
        if not isinstance(block, dict):
            return []
        moved = provider_charge.amount(block.get("movement_usd"))
        if moved is not None:
            out.append("The key's own usage moved %s during the run%s." % (
                dollars(moved),
                " (the whole key, including other runs on it)" if whole_key else ""))
        if not COMPARISON_BUILT:
            pass  # nothing is said about a comparison that is not built
        elif comparison.reason is not None:
            if isinstance(block.get("start"), list):
                out.append("The key's usage was not compared with this run's requests: %s."
                           % comparison.reason)
        else:
            extra = unexplained_line(comparison, dollars, whole_key)
            if extra:
                out.append(extra)
        for note in block.get("notes") or []:
            if isinstance(note, str):
                out.append(note[:200])
    except Exception:  # noqa: BLE001
        return []
    return out


def combine(blocks):
    """One kept ``key_usage`` block from the blocks of several jobs of one run (the two
    halves of a backtest): for each key the lowest start and the highest end (a key's usage never goes down), the
    movement between them, the notes of all. None when none holds a reading; a malformed
    block is left out."""
    good = [b for b in blocks if isinstance(b, dict) and isinstance(b.get("start"), list)
            and isinstance(b.get("end"), list)]
    if not good:
        return None
    if len(good) == 1:
        return good[0]
    starts, ends, notes = {}, {}, []
    try:
        for block in good:
            for row in block["start"]:
                old = starts.get(row["key_id"])
                if old is None or Decimal(row["usd"]) < Decimal(old["usd"]):
                    starts[row["key_id"]] = row
            for row in block["end"]:
                old = ends.get(row["key_id"])
                if old is None or Decimal(row["usd"]) > Decimal(old["usd"]):
                    ends[row["key_id"]] = row
            for note in block.get("notes") or []:
                if isinstance(note, str) and note not in notes:
                    notes.append(note)
        parts = [max(Decimal(ends[k]["usd"]) - Decimal(starts[k]["usd"]), Decimal(0))
                 for k in ends if k in starts]
        with cost_ledger.exact():
            moved = sum(parts, Decimal(0)) if parts else None
    except (KeyError, TypeError, ValueError, InvalidOperation):
        return None
    return {"start": [starts[k] for k in sorted(starts)], "end": [ends[k] for k in sorted(ends)],
            "movement_usd": None if moved is None else format(moved, "f"),
            "unexplained_usd": None, "not_compared_reason": None, "notes": notes,
            **({"before_build": True} if any(b.get("before_build") is True for b in good)
               else {})}


def stop_text(total, limit, own, dollars):
    return STOP_SENTENCE % (dollars(total), dollars(limit), dollars(own))
