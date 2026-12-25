"""What the TLS server adds when request records are turned on.

``config.tls_wsgi`` wraps its application in ``records_application``; the plain
server never does. With the setting off the application is returned unchanged.
"""

import logging
import tempfile
from pathlib import Path

from integrations.gateway.selection import configured_gateway, record_reader

from . import store
from .gate import Gate, ports_answer, turned_on
from .receiver import PATH, Receiver

# Where the entry check finds the records of the server it was called on.
ENVIRON_KEY = "keeplane.request_records"
# Tells the admin's view, in the other process, that the reader did not load.
_MEMORY = Path("/dev/shm")
READER_FAILED = (
    _MEMORY if _MEMORY.is_dir() else Path(tempfile.gettempdir())
) / "keeplane-request-records-reader-failed"

log = logging.getLogger("keeplane.request_records")


def load_reader(environ):
    try:
        read = record_reader(environ)
    except Exception as error:  # noqa: BLE001 - records off, the app starts
        log.warning(
            "Request records are off: their reader did not load (%s)",
            type(error).__name__,
        )
        read = None
    try:
        if read is None:
            READER_FAILED.touch()
        else:
            READER_FAILED.unlink(missing_ok=True)
    except OSError:
        pass
    return read


class Records:
    def __init__(self, environ, gate=None):
        self.counts = store.Counts()
        self.writer = store.BoundedWrite()
        self.read = load_reader(environ)
        if gate is None:
            port = configured_gateway(environ).app_tls_port()
            gate = Gate(environ, lambda: ports_answer(environ, port))
        self.gate = gate
        self.receiver = Receiver(environ, gate, self.read, self.counts)

    def give(self, user_id, result):
        """An id for a request the entry check allowed, or None.

        Never changes the decision: nothing here may fail the check.
        """
        try:
            if self.read is None or not self.gate.open():
                return None
            return store.give_id(
                self.writer,
                self.counts,
                user_id,
                result["project_id"],
                result["model_id"],
            )
        except Exception as error:  # noqa: BLE001
            log.error("Request records: no id (%s)", type(error).__name__)
            return None


def records_application(application, environ, records=None):
    """``application`` with the receiver's address, when records are turned on."""
    if not turned_on(environ):
        return application
    if records is None:
        records = Records(environ)
        records.gate.start()

    def serve(request, start_response):
        if request.get("PATH_INFO", "") == PATH:
            return records.receiver(request, start_response)
        request[ENVIRON_KEY] = records
        return application(request, start_response)

    return serve
