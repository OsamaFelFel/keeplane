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
        self.covered = set()  # numbers in a report the server accepted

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

    def reporting(self, report, model, numbers):
        self.write(
            {
                "event": "reporting",
                "id": report,
                "model": model[:MAX_MODEL],
                "numbers": sorted(numbers),
            }
        )

    def reported(self, report, model, numbers):
        """Write that the server accepted a report (it answered 204)."""
        with self.lock:
            self.covered.update(numbers)
        self.write(
            {
                "event": "reported",
                "id": report,
                "model": model[:MAX_MODEL],
                "numbers": sorted(numbers),
                "at": now_text(),
            }
        )

    def unreported(self, model):
        """The numbers of this model's requests no accepted report has covered."""
        with self.lock:
            return sorted(
                n
                for n, m in self.models.items()
                if m == model and n not in self.covered
            )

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
    requests no accepted report has covered). The journal gets a ``reporting`` line
    before a report is sent and a ``reported`` line after the server accepted it. The
    other options are those of ``usage.report_turn``.
    """
    rows = rows or {}
    numbers = {
        model: list((numbers or {}).get(model) or journal.unreported(model))
        for model in rows
    }
    ids = {model: report_id(journal.id, model, numbers[model]) for model in rows}
    sent, accepted = set(), set()

    def before(model):
        sent.add(model)
        journal.reporting(ids[model], model, numbers[model])

    def after(model):
        accepted.add(model)
        journal.reported(ids[model], model, numbers[model])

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


def add_rows(total, row):
    """Add one request's amounts (``Tally.record``'s answer) to a model's row."""
    for name, amount in row.items():
        if name == "provider_charge_usd":
            total[name] = format(Decimal(total.get(name, "0")) + Decimal(amount), "f")
        else:
            total[name] = total.get(name, 0) + amount
    return total


# ---------------------------------------------------------------------- recovery


def valid_count(value):
    return type(value) is int and 0 <= value <= 10**12


def read_events(raw):
    """``(header, requests, answered in order, batches)`` of a journal's text.

    A line that is not whole (the end of a file cut off while writing) or not valid is
    ignored: a request whose answer line is lost is then one that was never answered.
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
            if request is not None and request["answer"] is None and answer:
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
                name, {"model": model, "numbers": sorted(set(numbers)), "done": False}
            )
            if kind == "reported":
                batch["done"] = True
    return header, requests, order, batches


def checked_answer(event):
    """The answer line's fields in a safe shape, or None when it isn't valid."""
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
    if found is not None:
        if not (
            isinstance(found, list)
            and len(found) == 5
            and all(valid_count(x) for x in found[:4])
            and isinstance(found[4], bool)
        ):
            return None
        answer["found"] = tuple(found)
    if isinstance(event.get("reported"), bool):
        answer["reported"] = event["reported"]
    charge = event.get("charge")
    if charge is not None:
        try:
            charge = Decimal(charge)
        except (InvalidOperation, TypeError, ValueError):
            return None
        if not charge.is_finite() or charge < 0:
            return None
        answer["charge"] = charge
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
        if answer["counted"]:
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


def batches_to_send(journal_id, requests, order, batches):
    """``[(report id, model, numbers, row)]`` still to be sent for this journal.

    A report sent and not confirmed is sent again with the same ID; the requests no
    report covers go in one new report for each model.
    """
    amounts = request_amounts(requests, order)
    covered, todo = set(), []

    def row_of(numbers):
        row = {}
        for number in numbers:
            if number in amounts:
                add_rows(row, amounts[number][1])
        return row

    for name, batch in batches.items():
        covered.update(batch["numbers"])
        if not batch["done"]:
            todo.append(
                (name, batch["model"], batch["numbers"], row_of(batch["numbers"]))
            )
    left = {}
    for number, (model, _) in sorted(amounts.items()):
        if number not in covered:
            left.setdefault(model, []).append(number)
    for model, numbers in sorted(left.items()):
        todo.append(
            (report_id(journal_id, model, numbers), model, numbers, row_of(numbers))
        )
    return [item for item in todo if item[3].get("requests")]


def recover(profile_path, credential, now=None):
    """Report and remove the journals earlier processes left; return ``""``.

    Only journals for this credential's server and account are reported; others are
    left alone (unless older than 30 days, when they are removed). Never raises: a
    journal that can't be read or reported stays for the next command.
    """
    try:
        folder = open_folder(profile_path, False)
    except JournalError:
        return ""
    if folder is None:
        return ""
    try:
        for name in sorted(os.listdir(folder)):
            if NAME.fullmatch(name):
                try:
                    recover_one(folder, name, credential, now)
                except Exception:  # noqa: BLE001  nothing here may fail a command
                    continue
    except OSError:
        pass
    finally:
        os.close(folder)
    return ""


def recover_one(folder, name, credential, now):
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
        for ident, model, numbers, row in batches_to_send(
            journal_id, requests, order, batches
        ):
            accepted = []

            def after(_model, ident=ident, model=model, numbers=numbers):
                accepted.append(True)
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

            usage.report_turn(
                credential.issuer,
                project,
                credential.access_token,
                {model: row},
                ids={model: ident},
                after=after,
            )
            complete = complete and bool(accepted)
        if complete or old:
            os.unlink(name, dir_fd=folder)
    finally:
        os.close(descriptor)
