"""A local journal of one turn's or build's model requests, and its recovery.

Usage used to reach the server only when a turn or a build ended, so a process that
was killed, crashed or cut off by an outer time limit reported nothing. Now every
request is written to a journal file when it is sent and again when it is answered,
and the usage is reported from what was written:

* a coding turn reports at its end (as before), then removes its journal;
* a knowledge-base build reports after each request returns;
* the next signed-in command (``keeplane code``, ``usage``, ``knowledge build``)
  reports and removes any journal left behind by a process that stopped, so a case or
  session that timed out still shows every request it sent. A request that was sent
  and never answered is reported as one request with no usage, priced at the
  dearest request of its model (ADR 035 section 9).

One report ID is sent with every report, the same on every resend, and the server adds
a report with an ID it has already had only once.

The journal is one file of JSON lines in a ``usage-journal`` folder next to the
credential profile, mode 0600 in a folder of mode 0700, both owned by the user; a
link or a file of another owner is refused. It holds numbers and the model's name: the
server, project and account IDs, each request's number, time, model and counts, and the
report IDs. It never holds a token, a key, a prompt, an answer or a provider's error
text. Writing it never fails a turn: when a write fails the turn carries on and reports
at its end as it always did.
"""

import fcntl
import json
import os
import re
import stat
import threading
import time
import uuid
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

if __package__:
    from . import usage, usage_relay
else:
    import usage
    import usage_relay

FOLDER = "usage-journal"
FORMAT = "keeplane-usage-journal-v1"
SUFFIX = ".jsonl"
NAME = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\.jsonl"
)
# A journal this old is reported if it can be, and removed whatever happens.
MAX_AGE = 30 * 24 * 3600
# More than this is not a journal of ours (a request is about 150 bytes).
MAX_BYTES = 16 * 1024 * 1024
MAX_MODEL = 256
# The longest text a stored payload may hold, per field: the model id as long as the
# server takes, the project id a UUID, any other text (a charge, a mode) short.
MAX_TEXT = 64
TEXT_LIMITS = {"model": MAX_MODEL, "project_id": 36}
CHARGE_FIELDS = ("provider_charge_usd", "provider_charge_requests")


class JournalError(Exception):
    pass


def now_text():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def private_file(info):
    return (
        stat.S_ISREG(info.st_mode)
        and info.st_uid == os.geteuid()
        and info.st_nlink == 1
        and stat.S_IMODE(info.st_mode) == 0o600
    )


def open_folder(profile_path, create):
    """The journal folder next to the profile, as an open directory, or None.

    ``None`` when it doesn't exist and ``create`` is false. A link, a folder of
    another owner or one that is not exactly mode 0700 raises ``JournalError``.
    """
    try:
        root = Path(profile_path).expanduser().absolute()
        path = root.parent.resolve(strict=True) / FOLDER
        made = False
        if create:
            try:
                os.mkdir(path, 0o700)
                made = True
            except FileExistsError:
                pass
        try:
            descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        except FileNotFoundError:
            return None
    except OSError:
        raise JournalError("The usage journal folder is unavailable.") from None
    try:
        if made:
            os.fchmod(descriptor, 0o700)
        info = os.fstat(descriptor)
        if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise JournalError("The usage journal folder must be private.")
    except (OSError, JournalError):
        os.close(descriptor)
        raise JournalError("The usage journal folder is unsafe.") from None
    return descriptor


def whole_line(record):
    return (json.dumps(record, separators=(",", ":")) + "\n").encode("ascii")


def write_all(descriptor, data):
    while data:
        written = os.write(descriptor, data)
        data = data[written:]


def report_id(journal_id, model, numbers):
    """The ID of one report: the same for the same requests of the same journal."""
    name = model + "|" + ",".join(str(number) for number in sorted(numbers))
    return str(uuid.uuid5(uuid.UUID(journal_id), name))


class Journal:
    """The journal of one unit (a turn or a build); safe to use from several threads.

    Every method is silent about failure: once a write fails the journal stops writing
    (``usable`` is false) and the unit carries on without it.
    """

    def __init__(self, issuer, project_id, actor_id):
        self.id = str(uuid.uuid4())
        self.issuer, self.project_id, self.actor_id = issuer, project_id, actor_id
        self.lock = threading.Lock()
        self.folder = None
        self.file = None
        self.name = self.id + SUFFIX
        self.last = 0
        self.models = {}  # request number -> model
        self.waiting = set()  # sent and not yet written as answered
        self.counted = set()  # answered and counted: each is owed to a report
        # A request belongs to exactly one report for ever: once a ``reporting`` line
        # names a set of numbers, they are only ever sent again as that same set, with
        # that same ID and payload. ``batches`` is every report so far, in order.
        self.batched = set()
        self.batches = {}  # report ID -> {"model", "numbers", "payload", "done"}

    @classmethod
    def start(cls, profile_path, issuer, project_id, actor_id):
        """A journal for a new unit. Without a usable folder it is one that writes nothing."""
        journal = cls(issuer, project_id, actor_id)
        try:
            folder = open_folder(profile_path, True)
            if folder is None:
                return journal
            journal.folder = folder
            descriptor = os.open(
                journal.name,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_APPEND,
                0o600,
                dir_fd=folder,
            )
            journal.file = descriptor
            os.fchmod(descriptor, 0o600)
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            journal.write(
                {
                    "event": "header",
                    "format": FORMAT,
                    "id": journal.id,
                    "issuer": issuer,
                    "project_id": project_id,
                    "actor_id": actor_id,
                    "started": now_text(),
                }
            )
        except (OSError, JournalError):
            journal.give_up()
        return journal

    @property
    def usable(self):
        return self.file is not None

    def write(self, record):
        """Append one whole line; never raises."""
        with self.lock:
            if self.file is None:
                return
            try:
                write_all(self.file, whole_line(record))
            except (OSError, ValueError, UnicodeError):
                self.give_up_locked()

    def give_up(self):
        with self.lock:
            self.give_up_locked()

    def give_up_locked(self):
        """Stop writing; a journal that lost a line is removed, not trusted."""
        file, folder, name = self.file, self.folder, self.name
        self.file = None
        if file is not None:
            try:
                os.close(file)
            except OSError:
                pass
            try:
                os.unlink(name, dir_fd=folder)
            except OSError:
                pass
        if folder is not None:
            try:
                os.close(folder)
            except OSError:
                pass
            self.folder = None

    def sent(self, model):
        """Write a request as sent; its number."""
        with self.lock:
            self.last += 1
            number = self.last
            self.models[number] = model
            self.waiting.add(number)
        self.write(
            {"event": "sent", "n": number, "model": model[:MAX_MODEL], "at": now_text()}
        )
        return number

    def answered(
        self, number, counted, found=None, reported=True, charge=None, status=0
    ):
        """Write a request as answered, with its counts by kind.

        ``counted`` is false for a refusal or a connection that never answered.
        ``found`` is ``(new, cache write, cache read, output, kinds known)`` or None
        for an answer with no usage; ``reported`` says the answer had a cache field;
        ``charge`` is the provider's charge; ``status`` the class of the HTTP status
        (2, 4 or 5; 0 for none).
        """
        with self.lock:
            self.waiting.discard(number)
            if counted:
                self.counted.add(number)
        record = {
            "event": "answered",
            "n": number,
            "counted": bool(counted),
            "status": status if status in (2, 4, 5) else 0,
        }
        if counted:
            if found is not None:
                record["found"] = [int(x) for x in found[:4]] + [bool(found[4])]
            record["reported"] = bool(reported)
            if charge is not None:
                record["charge"] = format(charge, "f")
        self.write(record)

    def reporting(self, report, model, numbers, payload):
        """Write the exact report about to be sent (counts only) and the requests it covers.

        The numbers may not overlap an earlier report's: that is a programming error.
        """
        numbers = sorted(numbers)
        with self.lock:
            assert not self.batched.intersection(numbers), "a request is in one report"
            self.batched.update(numbers)
            self.batches[report] = {
                "model": model,
                "numbers": numbers,
                "payload": payload,
                "done": False,
            }
        self.write(
            {
                "event": "reporting",
                "id": report,
                "model": model[:MAX_MODEL],
                "numbers": numbers,
                "payload": payload,
            }
        )

    def reported(self, report):
        """Write that the server accepted a report (it answered 204)."""
        with self.lock:
            batch = self.batches[report]
            batch["done"] = True
        self.write(
            {
                "event": "reported",
                "id": report,
                "model": batch["model"][:MAX_MODEL],
                "numbers": batch["numbers"],
                "at": now_text(),
            }
        )

    def unbatched(self, model):
        """The numbers of this model's requests that are in no report yet."""
        with self.lock:
            return sorted(
                n
                for n, m in self.models.items()
                if m == model and n not in self.batched
            )

    def pending(self):
        """The reports written and not accepted, in order: ``[(ID, batch)]``."""
        with self.lock:
            return [(i, dict(b)) for i, b in self.batches.items() if not b["done"]]

    def settled(self):
        """True when every counted request is in a report the server accepted."""
        with self.lock:
            return not self.waiting and all(
                number in self.batched for number in self.counted
            ) and all(b["done"] for b in self.batches.values())

    def close(self, remove=False):
        """Let go of the file (and its lock); with ``remove`` delete it too."""
        with self.lock:
            file, folder, name = self.file, self.folder, self.name
            self.file = self.folder = None
        if file is not None:
            if remove:
                try:
                    os.unlink(name, dir_fd=folder)
                except OSError:
                    pass
            try:
                os.close(file)
            except OSError:
                pass
        if folder is not None:
            try:
                os.close(folder)
            except OSError:
                pass

    def __del__(self):
        try:
            self.close()
        except Exception:  # noqa: BLE001
            pass


def report(journal, issuer, project_id, credential, rows, numbers=None, **options):
    """Send ``rows`` (a model's counts each) with report IDs; ``(warning, all accepted)``.

    ``numbers`` says which requests each model's row covers (default: all of its
    requests in no report yet). The journal gets a ``reporting`` line, holding the exact
    payload, before a report is sent and a ``reported`` line after the server accepted
    it. A report that was not accepted is sent again only with ``send_pending``, as
    it was. The other options are those of ``usage.report_turn``.
    """
    rows = rows or {}
    numbers = {
        model: list((numbers or {}).get(model) or journal.unbatched(model))
        for model in rows
    }
    ids = {model: report_id(journal.id, model, numbers[model]) for model in rows}
    sent, accepted = set(), set()

    def before(model, payload):
        sent.add(model)
        journal.reporting(ids[model], model, numbers[model], payload)

    def after(model):
        accepted.add(model)
        journal.reported(ids[model])

    warning = usage.report_turn(
        issuer,
        project_id,
        credential,
        rows,
        ids=ids,
        before=before,
        after=after,
        **options,
    )
    return warning, sent == accepted


def send_pending(journal, issuer, credential):
    """Send again each report of this journal the server has not accepted, as it was.

    Returns ``(warning, all accepted)``. A request is never put in a new report.
    """
    failed = []
    for ident, batch in journal.pending():
        if usage.send_payload(issuer, credential, batch["payload"]):
            journal.reported(ident)
        else:
            failed.append(batch["model"])
    if not failed:
        return "", True
    return usage.NOT_RECORDED.format(models=usage.joined(failed)) + "\n", False


def add_rows(total, row):
    """Add one request's amounts (``Tally.record``'s answer) to a model's row."""
    for name, amount in row.items():
        if name == "provider_charge_usd":
            total[name] = format(Decimal(total.get(name, "0")) + Decimal(amount), "f")
        else:
            total[name] = total.get(name, 0) + amount
    return total


# ---------------------------------------------------------------------- recovery

# One command never waits long for recovery: what is not sent stays for the next one.
POST_SECONDS = 5
TOTAL_SECONDS = 15
MAX_CHARGE = Decimal(1000)  # the relay reads a larger charge as none


def valid_count(value):
    return type(value) is int and 0 <= value <= 10**12


def checked_payload(value, model, project, ident):
    """The payload a ``reporting`` line holds, if it is one this CLI wrote."""
    if not (
        isinstance(value, dict)
        and len(value) <= 64
        and value.get("model") == model
        and value.get("project_id") == project
        and value.get("report_id") == ident
        and all(isinstance(k, str) and len(k) <= MAX_TEXT for k in value)
        and all(
            v is None
            or isinstance(v, (str, bool, int))
            and len(str(v)) <= TEXT_LIMITS.get(k, MAX_TEXT)
            for k, v in value.items()
        )
    ):
        return None
    return value


def read_events(raw, project=None):
    """``(header, requests, answered in order, batches)`` of a journal's text.

    A line that is not whole (the end of a file cut off while writing) or not valid is
    ignored: a request whose answer line is lost is then one that was never answered.
    ``batches`` lists the reports in the order they were written.
    """
    header = None
    requests, order, batches = {}, [], {}
    for line in raw.split(b"\n"):
        try:
            event = json.loads(line)
        except (ValueError, RecursionError, UnicodeError):
            continue
        if not isinstance(event, dict):
            continue
        kind, number = event.get("event"), event.get("n")
        if kind == "header" and header is None:
            header = event
            project = header.get("project_id")
        elif kind == "sent":
            model = event.get("model")
            if (
                type(number) is int
                and number > 0
                and isinstance(model, str)
                and (0 < len(model) <= MAX_MODEL)
            ):
                requests.setdefault(number, {"model": model, "answer": None})
        elif kind == "answered":
            request = requests.get(number) if type(number) is int else None
            answer = checked_answer(event)
            if request is not None and request["answer"] is None:
                request["answer"] = answer
                order.append(number)
        elif kind in ("reporting", "reported"):
            name, numbers = event.get("id"), event.get("numbers")
            try:
                name = str(uuid.UUID(name))
            except (ValueError, TypeError, AttributeError):
                continue
            model = event.get("model")
            if not (
                isinstance(numbers, list)
                and isinstance(model, str)
                and all(type(n) is int and n > 0 for n in numbers)
                and 0 < len(model) <= MAX_MODEL
            ):
                continue
            batch = batches.setdefault(
                name,
                {
                    "model": model,
                    "numbers": sorted(set(numbers)),
                    "done": False,
                    "payload": None,
                },
            )
            if kind == "reporting" and batch["payload"] is None:
                batch["payload"] = checked_payload(
                    event.get("payload"), model, project, name
                )
            if kind == "reported":
                batch["done"] = True
    return header, requests, order, batches


def checked_answer(event):
    """The answer line's fields in a safe shape.

    A line that isn't a whole answer reads as a request never answered. A count or
    charge that can't be used is dropped from that request: it counts with no usage,
    or with no charge, and the journal is kept no longer for it.
    """
    if not isinstance(event.get("counted"), bool):
        return None
    answer = {
        "counted": event["counted"],
        "found": None,
        "reported": True,
        "charge": None,
    }
    if not answer["counted"]:
        return answer
    found = event.get("found")
    if (
        isinstance(found, list)
        and len(found) == 5
        and all(valid_count(x) for x in found[:4])
        and isinstance(found[4], bool)
    ):
        answer["found"] = tuple(found)
    if isinstance(event.get("reported"), bool):
        answer["reported"] = event["reported"]
    charge = event.get("charge")
    if answer["found"] is not None and isinstance(charge, str) and len(charge) <= 40:
        try:
            charge = Decimal(charge)
            if charge.is_finite() and 0 <= charge <= MAX_CHARGE:
                answer["charge"] = charge.quantize(Decimal("0.00000001"))
        except (InvalidOperation, ValueError):
            pass
    return answer


def request_amounts(requests, order):
    """What each request added: ``{number: (model, amounts)}``, as the live count had it.

    The answered requests count in the order they were answered, then each request
    that was sent and never answered counts as one with no usage (estimated).
    """
    tally = usage_relay.Tally()
    amounts = {}
    for number in order:
        request = requests[number]
        answer = request["answer"]
        if answer is not None and answer["counted"]:
            amounts[number] = (
                request["model"],
                tally.record(
                    request["model"],
                    answer["found"],
                    answer["reported"],
                    answer["charge"],
                ),
            )
    for number in sorted(n for n, r in requests.items() if r["answer"] is None):
        amounts[number] = (
            requests[number]["model"],
            tally.record(requests[number]["model"], None),
        )
    return amounts


def work_to_do(journal_id, project, requests, order, batches, old):
    """``[(report ID, model, numbers, payload)]`` still to be sent, in order.

    A request is in one report for ever. A report written and not accepted is sent
    again verbatim, with its ID, unless the journal is old (its ID may have been
    forgotten by the server). A report that names a request an earlier one has is
    cut to the requests no earlier report has, and sent as a new report. Requests no
    report covers go in one new report for each model.
    """
    amounts = request_amounts(requests, order)
    covered, todo = set(), []

    def rebuilt(model, numbers):
        row = {}
        for number in numbers:
            if number in amounts:
                add_rows(row, amounts[number][1])
        ident = report_id(journal_id, model, numbers)
        for _, payload in usage.payloads(project, {model: row}):
            payload["report_id"] = ident
            return (ident, model, list(numbers), payload)
        return None

    for name, batch in batches.items():
        numbers = batch["numbers"]
        clash = covered.intersection(numbers)
        remaining = [n for n in numbers if n not in covered]
        covered.update(numbers)
        if batch["done"] or old:
            continue
        if not clash and batch["payload"] is not None:
            todo.append((name, batch["model"], numbers, batch["payload"]))
        elif remaining:
            item = rebuilt(batch["model"], remaining)
            if item:
                todo.append(item)
    left = {}
    for number, (model, _) in sorted(amounts.items()):
        if number not in covered:
            left.setdefault(model, []).append(number)
    for model, numbers in sorted(left.items()):
        item = rebuilt(model, numbers)
        if item:
            todo.append(item)
    return todo


def recover(profile_path, credential, now=None):
    """Report and remove the journals earlier processes left; return ``""``.

    Only journals for this credential's server and account are reported; others are
    left alone (unless older than 30 days, when they are removed). Never raises: a
    journal that can't be read or reported stays for the next command. It spends at
    most ``TOTAL_SECONDS`` and ``POST_SECONDS`` for one report; the rest is left.
    """
    try:
        folder = open_folder(profile_path, False)
    except JournalError:
        return ""
    if folder is None:
        return ""
    deadline = time.monotonic() + TOTAL_SECONDS
    try:
        for name in sorted(os.listdir(folder)):
            if NAME.fullmatch(name):
                try:
                    recover_one(folder, name, credential, now, deadline)
                except Exception:  # noqa: BLE001  nothing here may fail a command
                    continue
    except OSError:
        pass
    finally:
        os.close(folder)
    return ""


def recover_one(folder, name, credential, now, deadline):
    info = os.stat(name, dir_fd=folder, follow_symlinks=False)
    if not private_file(info) or info.st_size > MAX_BYTES:
        return
    descriptor = os.open(
        name, os.O_RDWR | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder
    )
    try:
        if not private_file(os.fstat(descriptor)):
            return
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return  # a turn that is still running holds it
        raw = b""
        while True:
            piece = os.read(descriptor, 1 << 20)
            if not piece:
                break
            raw += piece
        old = (now or time.time()) - info.st_mtime > MAX_AGE
        header, requests, order, batches = read_events(raw)
        mine = (
            isinstance(header, dict)
            and header.get("format") == FORMAT
            and header.get("issuer") == credential.issuer
            and header.get("actor_id") == credential.actor_id
        )
        project = header.get("project_id") if isinstance(header, dict) else None
        try:
            journal_id = str(uuid.UUID(str(header.get("id"))))
            if journal_id + SUFFIX != name:
                raise ValueError
        except (ValueError, AttributeError):
            journal_id = None
        if not mine or journal_id is None or not isinstance(project, str):
            if old:
                os.unlink(name, dir_fd=folder)
            return
        complete = True
        for ident, model, numbers, payload in work_to_do(
            journal_id, project, requests, order, batches, old
        ):
            left = deadline - time.monotonic()
            if left <= 0:
                complete = False
                break
            if batches.get(ident) is None or batches[ident]["payload"] is None:
                write_all(
                    descriptor,
                    whole_line(
                        {
                            "event": "reporting",
                            "id": ident,
                            "model": model,
                            "numbers": numbers,
                            "payload": payload,
                        }
                    ),
                )
            if usage.send_payload(
                credential.issuer,
                credential.access_token,
                payload,
                timeout=min(POST_SECONDS, left),
            ):
                write_all(
                    descriptor,
                    whole_line(
                        {
                            "event": "reported",
                            "id": ident,
                            "model": model,
                            "numbers": numbers,
                            "at": now_text(),
                        }
                    ),
                )
            else:
                complete = False
        if complete or old:
            os.unlink(name, dir_fd=folder)
    finally:
        os.close(descriptor)
