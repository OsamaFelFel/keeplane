"""A database write with a limit on how long it waits."""

from contextlib import contextmanager
from time import monotonic

from django.db import connection, transaction


def _wait_on_sqlite(seconds):
    with connection.cursor() as cursor:
        cursor.execute(f"PRAGMA busy_timeout = {max(int(seconds * 1000), 1)}")


@contextmanager
def transaction_within(seconds):
    """A transaction whose lock waits and statements stop after ``seconds``.

    Yields a function to call last, before the commit, which on SQLite waits
    again for readers. It does not bound a database server that stops
    answering; ``BoundedWrite`` does that for its caller.
    """
    deadline = monotonic() + seconds
    sqlite = connection.vendor == "sqlite"
    connection.ensure_connection()
    if sqlite:
        _wait_on_sqlite(seconds)
    try:
        with transaction.atomic():
            if not sqlite:
                limit = f"{max(int(seconds * 1000), 1)}ms"
                with connection.cursor() as cursor:
                    for name in ("lock_timeout", "statement_timeout"):
                        cursor.execute("SELECT set_config(%s, %s, true)", [name, limit])

            def before_commit():
                if sqlite:
                    _wait_on_sqlite(deadline - monotonic())

            yield before_commit
    finally:
        if sqlite and connection.connection is not None:
            _wait_on_sqlite(connection.settings_dict["OPTIONS"].get("timeout", 5))
