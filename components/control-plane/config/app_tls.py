"""The app's TLS listener for the gateway's calls, and the plain port's closing.

Both are off unless set, and only the installer sets them:

- ``KEEPLANE_APP_TLS=1`` with ``KEEPLANE_APP_TLS_CERT_FILE`` and
  ``KEEPLANE_APP_TLS_KEY_FILE`` runs a second server process that serves TLS
  and answers only the gateway's installed runtime paths. This process then
  supervises both servers and stops if either stops.
- ``KEEPLANE_APP_TLS_CLOSE_PLAIN=1`` makes the plain port answer nothing under
  ``/internal/runtime/`` for a managed gateway.

A customer-run gateway (``GATEWAY_MODE=existing``) calls the plain port, so it
takes neither setting, and closing needs the listener: the app does not start
with a combination that says otherwise, so removing the listener never opens
closed paths again.

Which server a request reached is fixed by the WSGI module that server loads
(``config.wsgi`` or ``config.tls_wsgi``), never by anything in the request.
"""

import logging
import os
import signal
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ON = "KEEPLANE_APP_TLS"
CERTIFICATE = "KEEPLANE_APP_TLS_CERT_FILE"
KEY = "KEEPLANE_APP_TLS_KEY_FILE"
CLOSE_PLAIN = "KEEPLANE_APP_TLS_CLOSE_PLAIN"
SUPERVISED = "KEEPLANE_APP_TLS_SUPERVISED"
RUNTIME_PREFIX = "/internal/runtime/"
# What a managed gateway calls (integrations/gateway); nothing else is served
# over TLS.
INSTALLED_PATHS = frozenset({
    "/internal/runtime/installed/entry",
    "/internal/runtime/installed/selected",
    "/internal/runtime/installed/operator-validation",
    "/internal/runtime/installed-provider-token",
})
# Seconds a server gets to finish its requests before it is killed.
STOP_GRACE = 35

log = logging.getLogger("keeplane.app_tls")


class SettingRefused(RuntimeError):
    """A start-up refusal; its text names a setting and holds no file content."""


def enabled(environ, name):
    """Whether an on/off setting is on. Anything but "", "0" or "1" is refused."""
    value = environ.get(name, "")
    if value not in {"", "0", "1"}:
        raise SettingRefused(f"{name} must be 1, 0 or unset")
    return value == "1"


def not_found(start_response):
    body = b'{"error": "Not found"}'
    start_response(
        "404 Not Found",
        [("Content-Type", "application/json"), ("Content-Length", str(len(body))),
         ("Cache-Control", "no-store")],
    )
    return [body]


def plain_application(application, environ):
    """The plain port's application: unchanged unless it is closed."""
    closed = enabled(environ, CLOSE_PLAIN)
    # A customer-run gateway calls the plain port; its paths never close. Any
    # other mode closes, so a mistyped one does not leave the port open.
    if not closed or environ.get("GATEWAY_MODE", "managed") == "existing":
        return application

    def closed_plain(request, start_response):
        if request.get("PATH_INFO", "").startswith(RUNTIME_PREFIX):
            return not_found(start_response)
        return application(request, start_response)

    return closed_plain


def tls_application(application):
    """The TLS port's application: the installed runtime paths and no other."""

    def installed_only(request, start_response):
        if request.get("PATH_INFO", "") not in INSTALLED_PATHS:
            return not_found(start_response)
        return application(request, start_response)

    return installed_only


def refuse_contradiction(environ):
    """Refuse settings that cannot both be meant."""
    on, closed = enabled(environ, ON), enabled(environ, CLOSE_PLAIN)
    if (on or closed) and environ.get("GATEWAY_MODE", "managed") == "existing":
        raise SettingRefused(
            f"{ON} and {CLOSE_PLAIN} cannot be set with GATEWAY_MODE=existing: the "
            "gateway you run calls the plain port"
        )
    if closed and not on:
        raise SettingRefused(f"{CLOSE_PLAIN} needs {ON}")


def refuse_asgi(environ):
    """No ASGI server applies these settings, so it must not seem to."""
    if enabled(environ, CLOSE_PLAIN) or enabled(environ, ON):
        raise SettingRefused(f"{ON} and {CLOSE_PLAIN} need the Gunicorn server")


def on_starting(environ=None):
    """Called by the Gunicorn config before it listens.

    With the listener off this checks the settings and returns. With it on,
    this process is replaced by the supervisor, which starts the same Gunicorn
    command again beside the TLS server.
    """
    environ = os.environ if environ is None else environ
    try:
        refuse_contradiction(environ)
        if not enabled(environ, ON) or environ.get(SUPERVISED) == "1":
            return
    except SettingRefused as refusal:
        sys.exit(f"Keeplane cannot start: {refusal}")
    sys.stdout.flush()
    sys.stderr.flush()
    os.execv(
        sys.executable,
        [sys.executable, "-m", "config.app_tls", *sys.orig_argv[1:]],
    )


def check_certificate(environ, now=None):
    """Refuse a certificate and key that cannot serve; warn about a close expiry."""
    from common.certificates import WARNING_DAYS, CertificateError, serving_certificate

    for name in (CERTIFICATE, KEY):
        path = environ.get(name, "")
        if not path:
            raise SettingRefused(f"{ON} needs {name}")
        try:
            with open(path, "rb") as source:
                source.read(1)
        except OSError:
            raise SettingRefused(f"the file named by {name} cannot be read") from None
    now = now or datetime.now(timezone.utc)
    try:
        row = serving_certificate(
            environ[CERTIFICATE], environ[KEY], now, WARNING_DAYS
        )
    except CertificateError as refusal:
        raise SettingRefused(str(refusal).format(CERTIFICATE, KEY)) from None
    if row["status"] == "expired":
        raise SettingRefused(
            f"the certificate named by {CERTIFICATE} expired on {row['expires']}"
        )
    if row["status"] == "not yet valid":
        log.warning("The certificate named by %s is not valid yet", CERTIFICATE)
    elif row["status"] == "expires soon":
        log.warning(
            "The certificate named by %s expires on %s (%s days left)",
            CERTIFICATE, row["expires"], row["days_left"],
        )


def commands(arguments, environ):
    """The two servers: the command this one was started with, and the TLS one.

    The TLS server has the same settings but its own port, certificate and key,
    and no control socket, which the two would share.
    """
    from integrations.gateway.selection import configured_gateway

    shared = {**environ, SUPERVISED: "1"}
    # Extra Gunicorn arguments would override the TLS server's own.
    tls = {name: value for name, value in shared.items() if name != "GUNICORN_CMD_ARGS"}
    return [
        ([sys.executable, *arguments], shared),
        ([sys.executable, "-m", "gunicorn",
          "--config", str(Path(__file__).with_name("gunicorn.conf.py")),
          "--bind", f"0.0.0.0:{configured_gateway(environ).app_tls_port()}",
          "--certfile", environ[CERTIFICATE], "--keyfile", environ[KEY],
          "--no-control-socket", "config.tls_wsgi:application"], tls),
    ]


def supervise(servers, grace=STOP_GRACE):
    """Run every server until one stops or a stop is asked for; return the status.

    Signals are passed on. When a server stops by itself the others are stopped
    and the status is never 0, so the container is restarted. As the first
    process of a container this also reaps processes left to it.
    """
    running, asked = {}, []

    def send(number):
        for process in list(running.values()):
            try:
                os.kill(process.pid, number)
            except ProcessLookupError:
                pass

    def stop(number, _frame):
        asked.append(number)
        send(number)

    for number in (signal.SIGTERM, signal.SIGINT, signal.SIGQUIT):
        signal.signal(number, stop)
    for number in (signal.SIGHUP, signal.SIGUSR1):
        signal.signal(number, lambda number, _frame: send(number))

    started = []
    for command, environ in servers:
        # A session each, so that what a server leaves behind can be ended too.
        process = subprocess.Popen(command, env=environ, start_new_session=True)
        started.append(process)
        running[process.pid] = process

    def reap():
        """The exit status of one of the servers that has stopped, or None."""
        found = None
        while True:
            try:
                pid, status = os.waitpid(-1, os.WNOHANG)
            except ChildProcessError:
                return found
            if not pid:
                return found
            process = running.pop(pid, None)
            if process is not None:
                process.returncode = os.waitstatus_to_exitcode(status)
                found = process.returncode

    first = None
    while first is None and not asked and len(running) == len(servers):
        first = reap()
        if first is None:
            time.sleep(0.2)
    if not asked:
        log.error("A server process stopped; stopping the other")
        send(signal.SIGTERM)
    else:
        send(asked[0])
    deadline = time.monotonic() + grace
    while running and time.monotonic() < deadline:
        reap()
        time.sleep(0.1)
    for process in started:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    reap()
    if asked:
        return 0
    return first if first and first > 0 else 1


def main(arguments):
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        check_certificate(os.environ)
    except SettingRefused as refusal:
        log.error("Keeplane cannot start: %s", refusal)
        return 1
    return supervise(commands(arguments, os.environ))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
