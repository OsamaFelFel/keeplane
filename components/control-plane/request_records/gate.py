"""Whether request records are on. Anything missing or not known means off.

Only the TLS server holds a ``Gate``. ``static_refusal`` and ``credential``
are read from the process's own settings; ``LinkRead`` asks this container's
own two ports. No gateway copy is read and no gateway key is used. That the
asks pass does not show that every gateway copy calls over TLS.
"""

import logging
import re
import threading
from pathlib import Path
from time import monotonic

from common.certificates import listener_presents, plain_runtime_answer
from django.conf import settings
from model_registry.guard_status import per_copy_check

ON = "KEEPLANE_REQUEST_RECORDS"
CREDENTIAL_FILE = "KEEPLANE_REQUEST_RECORDS_CREDENTIAL_FILE"
PLAIN_PORT = 3000
PROBE_SECONDS = 2
READ_EVERY = 30
READ_GOOD_FOR = 60
CREDENTIAL = re.compile(rb"[A-Za-z0-9_-]{32,256}")

log = logging.getLogger("keeplane.request_records")


def turned_on(environ):
    """Only "1". Any other text leaves records off."""
    return environ.get(ON) == "1"


def static_refusal(environ):
    """Why settings that cannot change without a restart keep records off, or None."""
    if (
        environ.get("GATEWAY_MODE", "managed") != "managed"
        or per_copy_check()
        or "GATEWAY_COPY_URLS" in environ
        or "KUBERNETES_SERVICE_HOST" in environ
    ):
        return "not_available"
    if environ.get("KEEPLANE_APP_TLS") != "1":
        return "not_encrypted"
    if environ.get("KEEPLANE_APP_TLS_CLOSE_PLAIN") != "1":
        return "port_open"
    return None


def _key(path):
    """A private credential's bytes, or None when it cannot serve as one."""
    path = Path(path)
    if not path.is_absolute():
        return None
    try:
        with path.open("rb") as source:
            raw = source.read(259)
    except OSError:
        return None
    key = raw.strip()
    return key if len(raw) <= 258 and CREDENTIAL.fullmatch(key) else None


def credential(environ):
    """The record credential, read now; None when there is none to accept.

    It must differ from the callback key, and from the runtime and admin keys
    where this process is given them.
    """
    expected = _key(environ.get(CREDENTIAL_FILE, ""))
    callback = _key(settings.RUNTIME_AUTHORIZER_KEY_FILE)
    if expected is None or callback is None or expected == callback:
        return None
    for name in ("GATEWAY_RUNTIME_KEY_FILE", "GATEWAY_ADMIN_KEY_FILE"):
        if environ.get(name):
            try:
                other = Path(environ[name]).read_bytes().strip()
            except OSError:
                return None
            if other == expected:
                return None
    return expected


def ports_answer(environ, app_tls_port):
    """Port 3000 closed, and this app's TLS server answering as its CA's."""
    path = environ.get("KEEPLANE_APP_TLS_CA_FILE", "")
    try:
        authority = Path(path).read_text("ascii") if path else ""
    except (OSError, UnicodeDecodeError):
        return False
    if not authority:
        return False
    if plain_runtime_answer(PLAIN_PORT, PROBE_SECONDS) != "closed":
        return False
    problem, _ = listener_presents(app_tls_port, None, authority, PROBE_SECONDS)
    return problem is None


class Gate:
    """``ask`` reads the two ports; only ``refresh`` calls it, never a request."""

    def __init__(self, environ, ask, clock=monotonic):
        self.environ = environ
        self.ask = ask
        self.clock = clock
        self.refused = static_refusal(environ)
        self._read = (False, float("-inf"))
        self._stop = threading.Event()

    def refresh(self):
        if self.refused or credential(self.environ) is None:
            return
        try:
            answered = bool(self.ask())
        except Exception:  # noqa: BLE001 - a failed read is "not known"
            answered = False
        self._read = (answered, self.clock())

    def open(self):
        answered, at = self._read
        return (
            not self.refused
            and answered
            and self.clock() - at <= READ_GOOD_FOR
            and credential(self.environ) is not None
        )

    def start(self, first_after=1):
        def watch():
            wait = first_after
            while not self._stop.wait(wait):
                try:
                    self.refresh()
                except Exception:  # noqa: BLE001 - the thread must go on
                    log.warning("Request records: the link could not be read")
                wait = READ_EVERY

        threading.Thread(target=watch, daemon=True, name="records-link").start()

    def stop(self):
        self._stop.set()
