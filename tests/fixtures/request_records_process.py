"""Run request-record writes in a process of its own, one command a line.

Used by tests/integration/test_request_records_databases.py. Prints one JSON
line for each command. Nothing here reaches a gateway or a provider.
"""

import json
import sys
import threading
import time

import django

django.setup()

from django.core.management import call_command  # noqa: E402
from django.db import connection, connections, transaction  # noqa: E402

from request_records import receiver, store  # noqa: E402
from request_records.models import (  # noqa: E402
    IssuedRequestId,
    RecordCount,
    RequestRecord,
)

from tests.support.record_posts import attributes, post  # noqa: E402


def migrate(_):
    call_command("migrate", verbosity=0)
    from accounts.models import User

    User.objects.create(username="records-developer", role="developer")
    return {}


counts, writer = store.Counts(), store.BoundedWrite()


def developer():
    from accounts.models import User

    return User.objects.get(username="records-developer").pk


USER = []


def give(_):
    if not USER:
        USER.append(developer())
    started = time.monotonic()
    request_id = store.give_id(writer, counts, USER[0], "project", "model")
    return {"id": request_id, "seconds": time.monotonic() - started}


def locked_give(_):
    """An id while another connection holds the table."""
    give(_)
    held, release = threading.Event(), threading.Event()

    def hold():
        with transaction.atomic():
            if connection.vendor == "sqlite":
                RecordCount.objects.create(name="held", count=1)
            else:
                with connection.cursor() as cursor:
                    cursor.execute(
                        "LOCK TABLE request_records_issuedrequestid IN ACCESS EXCLUSIVE MODE"
                    )
            held.set()
            release.wait(20)
        connections.close_all()

    thread = threading.Thread(target=hold)
    thread.start()
    held.wait(20)
    result = give(_)
    time.sleep(0.5)
    release.set()
    thread.join()
    return result


def stored(_):
    return {
        "ids": IssuedRequestId.objects.count(),
        "records": RequestRecord.objects.count(),
        "counts": dict(RecordCount.objects.values_list("name", "count")),
        "waiting": counts.pending(),
    }


def races(number):
    """Each id's record delivered to two receivers at the same moment."""
    other = store.Counts()
    for _ in range(number):
        request_id = give(None)["id"]
        records = receiver_records(attributes(request_id))
        start = threading.Barrier(2)

        def deliver(where):
            start.wait()
            store.keep(records, where, time.monotonic() + 8)
            connections.close_all()

        threads = [threading.Thread(target=deliver, args=(c,)) for c in (counts, other)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
    return stored(None)


def receiver_records(*pairs):
    from integrations.gateway.selection import record_reader

    return record_reader()(post(*pairs))


def posts_beside_ids(number):
    """600-record posts written one after another while ids are asked for."""
    ids = [give(None)["id"] for _ in range(number)]
    batches = [
        receiver_records(*[attributes(i) for i in ids[start : start + 600]])
        for start in range(0, number, 600)
    ]
    holds, done = [], threading.Event()
    real = store.transaction_within

    class Timed:
        def __init__(self, seconds):
            self.inner = real(seconds)

        def __enter__(self):
            value = self.inner.__enter__()
            self.started = time.monotonic()
            return value

        def __exit__(self, *args):
            try:
                return self.inner.__exit__(*args)
            finally:
                holds.append(time.monotonic() - self.started)

    def write():
        try:
            store.transaction_within = Timed
            for batch in batches:
                # Only the receiver's thread is timed.
                store.keep(batch, counts, time.monotonic() + receiver.ANSWER_SECONDS)
        finally:
            done.set()
            connections.close_all()

    thread = threading.Thread(target=write)
    thread.start()
    asked, failed, longest = 0, 0, 0.0
    while not done.is_set():
        result = give(None)
        asked += 1
        failed += result["id"] is None
        longest = max(longest, result["seconds"])
    thread.join()
    store.transaction_within = real
    return {"asked": asked, "failed": failed, "longest_id": longest,
            "longest_hold": max(holds), "records": RequestRecord.objects.count()}


COMMANDS = {f.__name__: f for f in (migrate, give, locked_give, stored, races, posts_beside_ids)}

for line in sys.stdin:
    name, argument = json.loads(line)
    print(json.dumps(COMMANDS[name](argument)), flush=True)
