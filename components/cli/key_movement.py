"""What the key behind a run's models spent while the run went on (the key's own reading).

A run's total limit counts the larger of its own figure and the key's movement: the sum,
over the distinct keys the run uses, of the reading now minus that key's reading at the
run's start, each never below zero. So a run may stop earlier than its own figure says,
never later. Without a usable reading the movement is None and nothing changes.

``Watch`` keeps the readings. A reading is taken at the start, after each task or case
and at the end, never inside a turn. One that fails is "no reading" for that check; a key
that changes under a model gives no reading for that model from then on.
"""

import re
from decimal import Decimal, InvalidOperation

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
        else:
            self.model_key[model] = found.key_id
            self.start.setdefault(found.key_id, (found.reading.usage_usd, found.reading.taken_at))
            self.current[found.key_id] = found

    def movement(self):
        """The sum over the keys read at the latest check, or None when none was."""
        if not self.started or not self.start:
            return None
        parts = [max(now.reading.usage_usd - self.start[key][0], Decimal(0))
                 for key, now in self.current.items() if key in self.start]
        with cost_ledger.exact():
            return sum(parts, Decimal(0)) if parts else None

    def summary(self, record_usd=None):
        """The block a results file keeps; None when no reading was ever taken."""
        if not self.answered:
            return None  # no reading ever came: nothing is added to any output
        moved = self.movement()
        found = {
            "start": [_row(k, usd, at) for k, (usd, at) in sorted(self.start.items())],
            "end": [_row(k, r.reading.usage_usd, r.reading.taken_at)
                    for k, r in sorted(self.current.items())],
            "movement_usd": None if moved is None else format(moved, "f"),
            "unexplained_usd": None,
            "notes": list(self.notes),
        }
        if self.before_build and self.start:
            found["before_build"] = True
        found["unexplained_usd"] = unexplained(moved, record_usd)
        return found


def unexplained(moved, record_usd):
    """The movement less the run's cost of record, as a dollar text (it may be negative);
    None when either is not known."""
    try:
        if moved is None or record_usd is None:
            return None
        with cost_ledger.exact():
            return format(Decimal(str(moved)) - Decimal(str(record_usd)), "f")
    except (InvalidOperation, ValueError, TypeError):
        return None


def unexplained_line(block, record_usd, dollars, whole_key=False):
    """The one report line for what the requests do not explain, or None. Only when the
    movement is more than the record by over max($0.01, 5%)."""
    try:
        moved = provider_charge.amount(block.get("movement_usd"))
        record = provider_charge.amount(record_usd)
        if moved is None or record is None or moved <= record:
            return None
        if not provider_charge.differs(record, moved):
            return None
        return "The key's own usage moved %s more than this run's requests explain.%s" % (
            dollars(moved - record),
            " This is the whole key, including other runs on it." if whole_key else "")
    except Exception:  # noqa: BLE001 - a bad stored value gives no line
        return None


def lines(block, record_usd, dollars, whole_key=False, build_outside=False,
          not_compared=None):
    """The report lines for a kept ``key_usage`` block ([] for none or a malformed one)."""
    out = []
    try:
        if not isinstance(block, dict):
            return []
        moved = provider_charge.amount(block.get("movement_usd"))
        if moved is not None:
            out.append("The key's own usage moved %s during the run%s." % (
                dollars(moved),
                " (the whole key, including other runs on it)" if whole_key else ""))
            if not_compared:
                out.append("The key's usage was not compared with this run's requests: %s."
                           % not_compared)
            else:
                extra = unexplained_line(block, record_usd, dollars, whole_key)
                if extra:
                    out.append(extra)
        if build_outside and moved is not None and not not_compared:
            out.append("The knowledge base build ran before the key was first read, so it is "
                       "outside the compared window and is not subtracted.")
        for note in block.get("notes") or []:
            if isinstance(note, str):
                out.append(note[:200])
    except Exception:  # noqa: BLE001
        return []
    return out


def _when(row):
    from datetime import datetime, timezone

    try:
        return datetime.fromisoformat(row["taken_at"])
    except (KeyError, TypeError, ValueError):
        return datetime.min.replace(tzinfo=timezone.utc)


def combine(blocks):
    """One kept ``key_usage`` block from the blocks of several jobs of one run (the two
    halves of a backtest): for each key the earliest start and the latest end, the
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
                if old is None or (_when(row), Decimal(row["usd"])) < (_when(old), Decimal(old["usd"])):
                    starts[row["key_id"]] = row
            for row in block["end"]:
                old = ends.get(row["key_id"])
                if old is None or (_when(row), Decimal(row["usd"])) > (_when(old), Decimal(old["usd"])):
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
            "unexplained_usd": None, "notes": notes,
            **({"before_build": True} if any(b.get("before_build") is True for b in good)
               else {})}


def stop_text(total, limit, own, dollars):
    return STOP_SENTENCE % (dollars(total), dollars(limit), dollars(own))
