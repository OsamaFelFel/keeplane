"""Ids, records and counts.

Records never change a usage total and never feed a limit.
"""

import secrets
import threading
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, TimeoutError as Late
from datetime import timedelta
from time import monotonic, sleep

from django.db import IntegrityError, connection, transaction
from django.db.models import F
from django.utils import timezone
from usage import totals

from .bounded import transaction_within
from .models import IssuedRequestId, RecordCount, RequestRecord

# No longest request exists (a started stream is not cut), so an id expires
# after a fixed time and a later record is refused.
ID_LIFETIME = timedelta(hours=2)
# The most an entry check waits for its id to be stored.
ID_WRITE_SECONDS = 0.25
# Rows deleted, of each kind, on one write.
PURGE_ROWS = 20
RECORDS_IN_A_TRANSACTION = 50
RECORD_WRITE_SECONDS = 2
# Between two of those, so that a waiting id write gets the database: SQLite's
# waiting writer only looks again every so often, and misses a shorter gap.
PAUSE_SECONDS = 0.05
# Time allowed between an id and a record's own time.
CLOCK_ALLOWANCE = timedelta(minutes=5)


class Counts:
    """Counts held in memory until a write can take them.

    "id_not_stored" cannot be written to the database that just refused the id,
    so it waits for the next write that works. A restart loses what waits.
    """

    def __init__(self):
        self._pending = Counter()
        self._lock = threading.Lock()

    def add(self, name, number=1):
        with self._lock:
            self._pending[name] += number

    def pending(self):
        with self._lock:
            return dict(self._pending)

    def take(self):
        with self._lock:
            taken, self._pending = self._pending, Counter()
        return taken

    def put_back(self, taken):
        with self._lock:
            self._pending.update(taken)


def write_counts(numbers):
    """Add to the stored counts; inside the caller's transaction."""
    for name, number in sorted(numbers.items()):
        if not number:
            continue
        row = RecordCount.objects.filter(pk=name)
        if not row.update(count=F("count") + number):
            try:
                with transaction.atomic():
                    RecordCount.objects.create(name=name, count=number)
            except IntegrityError:
                row.update(count=F("count") + number)


def delete_old_records(now, limit):
    """Delete at most ``limit`` records past the usage totals' retention."""
    old = RequestRecord.objects.filter(time__lt=totals.retention_cutoff(now))
    rows = list(old.values_list("pk", flat=True)[:limit])
    return RequestRecord.objects.filter(pk__in=rows).delete()[0] if rows else 0


def _purge_expired_ids(now):
    """Delete some expired ids; return how many of them had no record."""
    expired = IssuedRequestId.objects.filter(expires_at__lte=now)
    if connection.features.has_select_for_update_skip_locked:
        expired = expired.select_for_update(skip_locked=True)
    rows = list(expired.order_by("expires_at").values_list("pk", "used")[:PURGE_ROWS])
    if rows:
        IssuedRequestId.objects.filter(pk__in=[pk for pk, _ in rows]).delete()
    return sum(not used for _, used in rows)


class Abandoned(Exception):
    pass


class BoundedWrite:
    """Run a write on another thread, and stop waiting for it after a limit.

    The thread has its own database connection, so opening it, a lock and a
    server that stops answering are all inside the limit. A write the caller has
    given up on is rolled back; one already committing is waited for once more,
    and may still be committed after that.
    """

    def __init__(self, threads=8):
        self._pool = ThreadPoolExecutor(threads, thread_name_prefix="request-id")
        self._places = threading.BoundedSemaphore(threads)

    def run(self, write, seconds, not_committed=lambda: None):
        """Whether ``write`` was committed within ``seconds``.

        ``not_committed`` is called once it is known that it was not and will
        not be, which can be after this has returned.
        """
        if not self._places.acquire(blocking=False):
            not_committed()
            return False
        deadline = monotonic() + seconds
        state = {"given_up": False, "committing": False}
        lock = threading.Lock()

        def job():
            try:
                with transaction_within(deadline - monotonic()) as before_commit:
                    write()
                    before_commit()
                    with lock:
                        if state["given_up"] or monotonic() > deadline:
                            raise Abandoned
                        state["committing"] = True
                return True
            finally:
                connection.close()
                self._places.release()

        future = self._pool.submit(job)
        try:
            return future.result(seconds)
        except Late:
            with lock:
                state["given_up"] = True
                committing = state["committing"]
            if not committing:
                not_committed()
                return False
        except Exception:  # noqa: BLE001 - a failed write only loses the id
            not_committed()
            return False
        try:
            return future.result(seconds)
        except Late:
            # Still committing: how it ends is not known yet.
            future.add_done_callback(
                lambda done: done.exception() is None or not_committed()
            )
            return False
        except Exception:  # noqa: BLE001
            not_committed()
            return False


def give_id(writer, counts, user_id, project_id, model_id, seconds=ID_WRITE_SECONDS):
    """Store a new id for one allowed request and return it, or None."""
    request_id = secrets.token_hex(16)
    taken = counts.take()

    def write():
        now = timezone.now()
        missing = _purge_expired_ids(now)
        delete_old_records(now, PURGE_ROWS)
        IssuedRequestId.objects.create(
            request_id=request_id,
            user_id=user_id,
            project_id=project_id,
            model_id=model_id,
            issued_at=now,
            expires_at=now + ID_LIFETIME,
        )
        write_counts(taken + Counter(no_record_by_expiry=missing))

    # The waiting counts go back only when the write did not store them.
    if writer.run(write, seconds, lambda: counts.put_back(taken)):
        return request_id
    counts.add("id_not_stored")
    return None


class _Expired(Exception):
    pass


def _keep_one(record, now):
    """Store one record; return the name of the count it belongs to."""
    issued = IssuedRequestId.objects.filter(pk=record.request_id).first()
    if issued is None or issued.expires_at <= now:
        if RequestRecord.objects.filter(pk=record.request_id).exists():
            return "sent_again"
        return "unknown_id" if issued is None else "expired_id"
    time = record.time
    if time is None or not (
        issued.issued_at - CLOCK_ALLOWANCE <= time <= now + CLOCK_ALLOWANCE
    ):
        time = now
    try:
        with transaction.atomic():
            # The primary key decides which record of an id is the first.
            RequestRecord.objects.create(
                request_id=issued.request_id,
                user_id=issued.user_id,
                project_id=issued.project_id,
                task=issued.task,
                model_id=issued.model_id,
                time=time,
                provider=record.provider,
                input_tokens=record.input_tokens,
                output_tokens=record.output_tokens,
                cache_read_tokens=record.cache_read_tokens,
                cache_creation_tokens=record.cache_creation_tokens,
                reasoning_tokens=record.reasoning_tokens,
                price_usd=record.price_usd,
                status=record.status,
            )
            live = IssuedRequestId.objects.filter(
                pk=issued.pk, expires_at__gt=timezone.now()
            )
            if not live.update(used=True):
                raise _Expired
    except IntegrityError:
        return "sent_again"
    except _Expired:
        return "expired_id"
    return "received"


class OutOfTime(Exception):
    pass


def keep(records, counts, deadline):
    """Store a post's records in small transactions; each is judged alone.

    OutOfTime leaves the rest unstored: the sender sends the post again, and
    what was stored counts as sent again.
    """
    for start in range(0, max(len(records), 1), RECORDS_IN_A_TRANSACTION):
        if monotonic() >= deadline:
            raise OutOfTime
        if start:
            sleep(PAUSE_SECONDS)
        taken = counts.take()
        try:
            with transaction_within(RECORD_WRITE_SECONDS) as before_commit:
                numbers = Counter(taken)
                now = timezone.now()
                if not start:
                    delete_old_records(now, PURGE_ROWS)
                for record in records[start : start + RECORDS_IN_A_TRANSACTION]:
                    numbers.update(record.notes)
                    numbers[record.refusal or _keep_one(record, now)] += 1
                write_counts(numbers)
                before_commit()
        except BaseException:
            counts.put_back(taken)
            raise
