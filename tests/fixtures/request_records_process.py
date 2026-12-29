"""Run request-record writes in a process of its own, one command a line.

Used by tests/integration/test_request_records_databases.py. Prints one JSON
line for each command. Nothing here reaches a gateway or a provider.
"""

import contextlib
import io
import json
import secrets
import sys
import tempfile
import threading
import time
from pathlib import Path

import django

django.setup()

from django.conf import settings  # noqa: E402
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


def give(_, seconds=store.ID_WRITE_SECONDS):
    if not USER:
        USER.append(developer())
    started = time.monotonic()
    request_id = store.give_id(writer, counts, USER[0], "project", "model", seconds)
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


class Open:
    def open(self):
        return True


def ids_stored(number):
    ids = []
    while len(ids) < number:
        # Asked again if a busy machine cost one: the caller judges its own.
        if request_id := give(None)["id"]:
            ids.append(request_id)
    return ids


@contextlib.contextmanager
def a_receiver():
    """The receiver with keys of its own, and the key a post must carry."""
    key = secrets.token_urlsafe(32)
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "record-key"
        path.write_text(key + "\n")
        path.chmod(0o600)
        callback = Path(folder) / "callback-key"
        callback.write_text(secrets.token_urlsafe(32) + "\n")
        environ = {
            "KEEPLANE_REQUEST_RECORDS_CREDENTIAL_FILE": str(path),
        }
        settings.RUNTIME_AUTHORIZER_KEY_FILE = str(callback)
        from integrations.gateway.selection import record_reader

        yield receiver.Receiver(environ, Open(), record_reader(), counts), key


def send_post(records, key, body):
    """The status the receiver answers one post with."""
    environ = {
        "REQUEST_METHOD": "POST",
        "CONTENT_TYPE": receiver.CONTENT_TYPE,
        "CONTENT_LENGTH": str(len(body)),
        receiver.HEADER: key,
        "wsgi.input": io.BytesIO(body),
    }
    answer = []
    records(environ, lambda line, headers: answer.append(line.split()[0]))
    connections.close_all()
    return answer[0]


def id_beside_a_held_write(_):
    """An id asked for while a 600-record write is open and not committed.

    All 600 records are put in one transaction, which is held before its
    commit until the id has answered, or for ``patience`` seconds if it has
    not. The id's own limit is longer than that, so an id that waits for the
    write is still waiting at the release and is seen to come after it.
    """
    patience, limit = 20, 60
    body = post(*[attributes(i) for i in ids_stored(600)])
    held, release = threading.Event(), threading.Event()
    real, size = store.transaction_within, store.RECORDS_IN_A_TRANSACTION
    answers, given = [], []
    with a_receiver() as (records, key):
        poster = threading.Thread(target=lambda: answers.append(send_post(records, key, body)))

        @contextlib.contextmanager
        def holding(seconds):
            with real(seconds) as before_commit:
                yield before_commit
                if threading.current_thread() is poster:
                    held.set()
                    release.wait(limit)

        def ask():
            given.append(store.give_id(writer, counts, USER[0], "project", "model", limit))
            connections.close_all()

        asker = threading.Thread(target=ask)
        store.transaction_within, store.RECORDS_IN_A_TRANSACTION = holding, 600
        try:
            poster.start()
            was_held = held.wait(limit)
            committed = RequestRecord.objects.count()
            asker.start()
            asker.join(patience)
            before_release = not asker.is_alive()
        finally:
            release.set()
            poster.join()
            if asker.ident:
                asker.join()
            store.transaction_within, store.RECORDS_IN_A_TRANSACTION = real, size
    return {
        "held": was_held,
        "committed_while_held": committed,
        "id": given[0],
        "before_release": before_release,
        "answers": answers,
        "records": RequestRecord.objects.count(),
    }


def posts_beside_ids(argument):
    """600-record posts to the receiver while ``writers`` others ask for ids.

    ``senders`` posts are sent at the same moment, ``rounds`` times over. Each
    writer waits ``pause`` seconds between ids: writers that never wait keep one
    another out of SQLite with no post at all.
    """
    senders, rounds, writers, pause = argument
    ids = ids_stored(600 * senders * rounds)
    bodies = [
        post(*[attributes(i) for i in ids[start : start + 600]])
        for start in range(0, len(ids), 600)
    ]
    with a_receiver() as (records, key):
        answers, holds, posting = [], [], set()
        real, answer_within = store.transaction_within, receiver.ANSWER_SECONDS
        # Nothing is judged by time here: a shared runner can be slow.
        receiver.ANSWER_SECONDS = id_within = 60

        @contextlib.contextmanager
        def timed(seconds):
            started = None
            try:
                with real(seconds) as before_commit:
                    started = time.monotonic()
                    yield before_commit
            finally:
                # With the commit; only the receiver's own transactions.
                if started and threading.current_thread() in posting:
                    holds.append(time.monotonic() - started)

        def send(body, start):
            start.wait()
            answers.append(send_post(records, key, body))

        asked, done = [], threading.Event()

        def ask():
            while not done.is_set():
                before = len(holds)
                result = give(None, id_within)
                # The record transactions that ended while this id was asked for.
                asked.append({**result, "passed_by": len(holds) - before})
                time.sleep(pause)

        writers = [threading.Thread(target=ask) for _ in range(writers)]
        store.transaction_within = timed
        try:
            for writer_thread in writers:
                writer_thread.start()
            for first in range(0, len(bodies), senders):
                start = threading.Barrier(senders)
                threads = [
                    threading.Thread(target=send, args=(body, start))
                    for body in bodies[first : first + senders]
                ]
                posting.update(threads)
                for thread in threads:
                    thread.start()
                for thread in threads:
                    thread.join()
        finally:
            done.set()
            for writer_thread in writers:
                writer_thread.join()
            store.transaction_within, receiver.ANSWER_SECONDS = real, answer_within
    return {
        "answers": answers,
        "asked": len(asked),
        "failed": sum(result["id"] is None for result in asked),
        "longest_id": max(result["seconds"] for result in asked),
        "longest_hold": max(holds),
        "transactions": len(holds),
        "passed_by": max(result["passed_by"] for result in asked),
        "records": RequestRecord.objects.count(),
    }


COMMANDS = {f.__name__: f for f in (migrate, give, locked_give, stored, races, posts_beside_ids,
                                  id_beside_a_held_write)}

for line in sys.stdin:
    name, argument = json.loads(line)
    print(json.dumps(COMMANDS[name](argument)), flush=True)
