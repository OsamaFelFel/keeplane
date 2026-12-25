"""The address a gateway posts its records to, on the TLS server only.

It is a plain WSGI application, outside Django's middleware and the address
lists both servers share. The credential is compared before any byte of the body
is read. Nothing from a body, and no error's text, is logged or answered.
"""

import hmac
import logging
import socket
import threading
from collections import deque
from time import monotonic, sleep

from django.db import DatabaseError, close_old_connections, connections

from . import store
from .gate import credential
from .reader import BadPost, TooManyRecords

PATH = "/internal/records/v1/logs"
HEADER = "HTTP_X_KEEPLANE_RECORD_CREDENTIAL"
CONTENT_TYPE = "application/x-protobuf"
MAX_BYTES = 1024 * 1024
BODY_SECONDS = 5
# The gateway gives up at 10 seconds.
ANSWER_SECONDS = 8
POSTS_AT_ONCE = 2
SENDER_POSTS_A_SECOND = 20
ALL_POSTS_A_SECOND = 50
# A gateway tries again after this, and drops the post at once without it.
RETRY_AFTER = "2"
STATUS_LINES = {
    200: "200 OK",
    400: "400 Bad Request",
    403: "403 Forbidden",
    413: "413 Payload Too Large",
    429: "429 Too Many Requests",
    500: "500 Internal Server Error",
    503: "503 Service Unavailable",
}

log = logging.getLogger("keeplane.request_records")


class Refuse(Exception):
    def __init__(self, status, count):
        super().__init__(count)
        self.status, self.count = status, count


class Rates:
    """Posts counted over the last second, for each sender and in all."""

    def __init__(self, clock=monotonic):
        self.clock = clock
        self._all = deque()
        self._senders = {}
        self._lock = threading.Lock()

    def allow(self, sender):
        with self._lock:
            now = self.clock()
            for name, times in list(self._senders.items()):
                while times and now - times[0] >= 1:
                    times.popleft()
                if not times:
                    del self._senders[name]
            while self._all and now - self._all[0] >= 1:
                self._all.popleft()
            times = self._senders.get(sender, ())
            if (
                len(times) >= SENDER_POSTS_A_SECOND
                or len(self._all) >= ALL_POSTS_A_SECOND
            ):
                return False
            self._senders.setdefault(sender, deque()).append(now)
            self._all.append(now)
            return True


def read_body(environ, length, seconds):
    """``length`` bytes, all of which must arrive within ``seconds``.

    Gunicorn's own reads wait without a limit, so a timer ends the connection's
    reading. Over TLS the answer to such a post may then not be sent; the
    sender sees the connection end.
    """
    raw = environ.get("gunicorn.socket")
    timer = None
    if raw is not None:
        # The base class's shutdown: an SSLSocket's own drops its TLS state,
        # and the answer would then leave unencrypted.
        timer = threading.Timer(seconds, _stop_reading, (raw,))
        timer.daemon = True
        timer.start()
    started, parts, left = monotonic(), [], length
    try:
        while left:
            part = environ["wsgi.input"].read(min(left, 65536))
            if not part or monotonic() - started > seconds:
                raise Refuse(400, "bad_post")
            parts.append(part)
            left -= len(part)
    except OSError:
        raise Refuse(400, "bad_post") from None
    finally:
        if timer is not None:
            timer.cancel()
    return b"".join(parts)


def _stop_reading(raw):
    try:
        socket.socket.shutdown(raw, socket.SHUT_RD)
    except OSError:
        pass


class Receiver:
    def __init__(self, environ, gate, read, counts, clock=monotonic):
        """``read`` is the gateway's reader, or None when it cannot be loaded."""
        self.environ = environ
        self.gate = gate
        self.read = read
        self.counts = counts
        self.rates = Rates(clock)
        self.places = threading.BoundedSemaphore(POSTS_AT_ONCE)
        # One post is decoded and stored at a time.
        self.working = threading.Lock()

    def __call__(self, environ, start_response):
        deadline = monotonic() + ANSWER_SECONDS
        try:
            self._accept(environ, deadline)
            status = 200
        except Refuse as refusal:
            self.counts.add(refusal.count)
            status = refusal.status
        except (DatabaseError, store.OutOfTime):
            self.counts.add("storage_unavailable")
            status = 503
        except Exception as error:  # noqa: BLE001 - never echo or log its text
            log.error("Request records: a post failed (%s)", type(error).__name__)
            self.counts.add("receiver_error")
            status = 500
        headers = [("Content-Length", "0"), ("Cache-Control", "no-store")]
        if status == 200:
            headers.append(("Content-Type", CONTENT_TYPE))
        if status in (429, 503):
            headers.append(("Retry-After", RETRY_AFTER))
        start_response(STATUS_LINES[status], headers)
        return [b""]

    def _accept(self, environ, deadline):
        if self.read is None or not self.gate.open():
            raise Refuse(403, "off")
        expected = credential(self.environ)
        if expected is None:
            raise Refuse(403, "off")
        supplied = environ.get(HEADER, "").encode("latin-1", "replace")
        if not hmac.compare_digest(supplied, expected):
            raise Refuse(403, "bad_credential")
        if not self.rates.allow(environ.get("REMOTE_ADDR", "")):
            raise Refuse(429, "over_rate")
        if not self.places.acquire(blocking=False):
            raise Refuse(429, "over_rate")
        try:
            body = self._body(environ)
            if not self.working.acquire(timeout=max(deadline - monotonic(), 0)):
                raise Refuse(429, "over_rate")
            try:
                self._store(self._records(body), deadline)
            finally:
                # Also between two posts, a waiting id write gets the database.
                sleep(store.PAUSE_SECONDS)
                self.working.release()
        finally:
            self.places.release()

    def _body(self, environ):
        length = environ.get("CONTENT_LENGTH", "")
        if (
            environ.get("REQUEST_METHOD") != "POST"
            or environ.get("CONTENT_TYPE") != CONTENT_TYPE
            or environ.get("HTTP_CONTENT_ENCODING", "identity") != "identity"
            or "HTTP_TRANSFER_ENCODING" in environ
            or not (length.isascii() and length.isdigit())
        ):
            raise Refuse(400, "bad_post")
        if int(length) > MAX_BYTES:
            raise Refuse(413, "too_large")
        return read_body(environ, int(length), BODY_SECONDS)

    def _records(self, body):
        try:
            return self.read(body)
        except BadPost:
            raise Refuse(400, "bad_post") from None
        except TooManyRecords:
            raise Refuse(413, "too_large") from None

    def _store(self, records, deadline):
        close_old_connections()
        try:
            store.keep(records, self.counts, deadline)
        except BaseException:
            # A transaction that could not begin can leave the connection unusable.
            connections.close_all()
            raise
        finally:
            close_old_connections()
