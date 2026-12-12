"""Server apps that an installed package can add (ADR 034 section 8).

A package installed beside the server registers an entry point under the group
`keeplane.server_apps`. It loads an object with:

- `label`: the app's name, matching `^[a-z][a-z0-9_]{1,30}$`, which is also the
  importable package of a Django app (added to INSTALLED_APPS, with its own
  tables and migrations);
- `urls`: the dotted name of the app's URL module.

The server mounts the URLs under `/api/ext/<label>/`, behind the server's sign-in
(see ``common.extension_access``).

Rules, each skipping the registration with a warning on standard error:

- one app for each installed package (distribution): the first entry point by
  name is used and the others are skipped; at most ``MAX_APPS`` apps in all;
- the label is not one of the server's own packages, which includes every
  top-level package in the server's folder and Django's own;
- the app package and the URL module can be found;
- the app loads: when the server starts serving (a gunicorn process; not a
  migration Job or a management command), each app is started in a child
  process (Django set up with the app, its URL module imported). The children
  run side by side and share one deadline of ``PROBE_TIMEOUT`` seconds in all;
  a child still running then is killed with its whole process group. An app
  that fails or hangs there is dropped, so a broken package cannot stop the
  server. The 15 seconds fit well inside the app container's liveness probe
  (20-second period, 3 failures);
- a URL module that still fails to import when the routes are built is skipped
  (``url_patterns``).

An installed app is trusted code, loaded in the server's process. Loading never
raises. With nothing installed nothing changes: no app, no URL, an empty list on
the admin's Editions page, and no child process.

This module imports no Django at the top, because the settings module loads it.
"""

import os
import re
import signal
import subprocess
import sys
import time
from importlib import metadata
from importlib.util import find_spec
from pathlib import Path

GROUP = "keeplane.server_apps"
LABEL = re.compile(r"^[a-z][a-z0-9_]{1,30}$")
MODULE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*$")
MAX_APPS = 3
PROBE_TIMEOUT = 15  # seconds in all for the child processes that try the apps
PROBE_ENV = "KEEPLANE_SERVER_APP_PROBE"
SERVER_DIR = Path(__file__).resolve().parent.parent
# Apps of the server itself, and Django's: an extension may not take their labels.
RESERVED = frozenset(
    {
        "common",
        "accounts",
        "model_registry",
        "gateway_publications",
        "data_classes",
        "projects",
        "audit",
        "usage",
        "personal_data",
        "integrations",
        "licenses",
        "oauth2_provider",
        "rest_framework",
        "contenttypes",
        "auth",
        "sessions",
        "django",
        "config",
        "ext",
    }
)

_cache = {}


class ServerApp:
    def __init__(self, label, urls):
        self.label = label
        self.urls = urls

    @property
    def prefix(self):
        return "api/ext/%s/" % self.label


def warn(label, reason):
    print("Keeplane: ignoring server app %s: %s" % (label, reason), file=sys.stderr)


def registered():
    """``[(distribution name, entry point)]`` ordered by distribution and entry-point name."""
    rows = []
    for distribution in metadata.distributions():
        name = distribution.metadata["Name"]
        if not isinstance(name, str) or not name.strip():
            continue
        found = distribution.entry_points
        if hasattr(found, "select"):
            points = list(found.select(group=GROUP))
        else:
            points = [p for p in found if getattr(p, "group", None) == GROUP]
        for point in points:
            rows.append((name, point))
    return sorted(rows, key=lambda row: (row[0], row[1].name, row[1].value))


def spec_of(name):
    try:
        return find_spec(name)
    except (ImportError, ValueError, AttributeError):
        return None


def server_own(label):
    """Whether this top-level name is a package of the server itself."""
    spec = spec_of(label)
    places = list(getattr(spec, "submodule_search_locations", None) or [])
    if spec is not None and spec.origin and spec.origin != "namespace":
        places.append(spec.origin)
    for place in places:
        try:
            Path(place).resolve().relative_to(SERVER_DIR)
        except ValueError:
            continue
        return True
    return False


def check(label, loaded, taken):
    app_label = getattr(loaded, "label", None)
    if not isinstance(app_label, str) or not LABEL.match(app_label):
        warn(label, "its label must match ^[a-z][a-z0-9_]{1,30}$")
        return None
    if app_label in RESERVED or app_label in taken or server_own(app_label):
        warn(label, "the label %s is already used" % app_label)
        return None
    urls = getattr(loaded, "urls", None)
    if not isinstance(urls, str) or not MODULE.match(urls):
        warn(label, "its urls must be the dotted name of a module")
        return None
    if spec_of(app_label) is None:
        warn(label, "the app %s cannot be imported" % app_label)
        return None
    if spec_of(urls) is None:
        warn(label, "the module %s cannot be imported" % urls)
        return None
    return ServerApp(app_label, urls)


# What the child process runs: set Django up with the app added, and import its URLs.
PROBE = r"""
import importlib, os, sys
import django
django.setup()
importlib.import_module(sys.argv[1])
"""


def serving():
    """Whether this process is the web server (gunicorn), the only place apps are tried."""
    return os.path.basename(sys.argv[0] if sys.argv else "").startswith("gunicorn")


def start_probe(app):
    environment = dict(os.environ)
    environment[PROBE_ENV] = "%s %s" % (app.label, app.urls)
    environment.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    environment["PYTHONPATH"] = os.pathsep.join(
        [str(SERVER_DIR), *(p for p in sys.path if p)]
    )
    return subprocess.Popen(
        [sys.executable, "-c", PROBE, app.urls],
        env=environment,
        cwd=str(SERVER_DIR),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def stop(process):
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except (OSError, ProcessLookupError):
        pass
    try:
        process.wait(timeout=5)
    except Exception:
        pass


def probe_all(apps):
    """``{label: reason or None}``: each app tried in its own child, all at once, under
    one deadline of ``PROBE_TIMEOUT`` seconds. Hung children are killed with their group."""
    running, answers = {}, {}
    for app in apps:
        try:
            running[app.label] = start_probe(app)
        except OSError as error:
            answers[app.label] = "it could not be tried (%s)" % type(error).__name__
    deadline = time.monotonic() + PROBE_TIMEOUT
    try:
        for label, process in running.items():
            try:
                code = process.wait(max(deadline - time.monotonic(), 0))
            except subprocess.TimeoutExpired:
                answers[label] = "it did not start within %d seconds" % PROBE_TIMEOUT
                continue
            answers[label] = None if code == 0 else "it failed to start"
    finally:
        for process in running.values():
            if process.poll() is None:
                stop(process)
    return answers


def load(probing=None):
    """The accepted apps, in a fixed order; never raises.

    ``probing`` says whether to try each app in a child process; by default it
    does so only in the web server (``serving``).
    """
    candidate = os.environ.get(PROBE_ENV)
    if candidate:
        # In a probe's child process: just the one app being tried.
        label, urls = candidate.split(" ", 1)
        return [ServerApp(label, urls)]
    if probing is None:
        probing = serving()
    accepted = {}
    seen = set()
    try:
        rows = registered()
    except Exception as error:
        warn(GROUP, "the entry points could not be read (%s)" % type(error).__name__)
        return []
    labels = {}
    for distribution, point in rows:
        label = "%s (%s)" % (point.name, point.value)
        if distribution in seen:
            warn(label, "%s already added an app; one app for each package" % distribution)
            continue
        try:
            loaded = point.load()
            app = check(label, loaded, accepted)
        except (Exception, SystemExit) as error:
            warn(label, "it could not be loaded (%s)" % type(error).__name__)
            continue
        if app is None:
            continue
        if len(accepted) >= MAX_APPS:
            warn(label, "at most %d server apps are used" % MAX_APPS)
            continue
        seen.add(distribution)
        accepted[app.label] = app
        labels[app.label] = label
    if probing and accepted:
        for app_label, reason in probe_all(list(accepted.values())).items():
            if reason:
                warn(labels[app_label], reason)
                del accepted[app_label]
    return list(accepted.values())


def server_apps():
    """The accepted apps, loaded once for the process."""
    if "apps" not in _cache:
        _cache["apps"] = load()
    return _cache["apps"]


def url_patterns():
    """The routes of the accepted apps; an app whose URL module fails to import is skipped."""
    from importlib import import_module

    from django.urls import include, path

    patterns = []
    for app in server_apps():
        try:
            patterns.append(path(app.prefix, include(import_module(app.urls))))
        except (Exception, SystemExit) as error:
            warn(app.label, "its URLs could not be loaded (%s)" % type(error).__name__)
    return patterns


def listing():
    """What the admin's Editions page shows: label and mount path of each app."""
    return [{"label": app.label, "path": "/" + app.prefix} for app in server_apps()]
