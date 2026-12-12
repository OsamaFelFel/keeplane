"""Server apps that an installed package can add (ADR 034 section 8).

A package installed beside the server registers entry points under the group
`keeplane.server_apps`. Each loads an object with:

- `label`: the app's name, matching `^[a-z][a-z0-9_]{1,30}$`, which is also the
  importable package of a Django app (added to INSTALLED_APPS, with its own
  tables and migrations);
- `urls`: the dotted name of the app's URL module.

The server mounts the URLs under `/api/ext/<label>/`. A registration that breaks
a rule is dropped with a warning, and loading never raises. At most
``MAX_APPS`` apps are kept, in the order of their entry-point names. An
installed app is trusted code, loaded in the server's process.

With nothing installed nothing changes: no app, no URL, an empty list on the
admin's Editions page.

This module imports no Django, because the settings module loads it.
"""

import re
import sys
from importlib import metadata
from importlib.util import find_spec

GROUP = "keeplane.server_apps"
LABEL = re.compile(r"^[a-z][a-z0-9_]{1,30}$")
MODULE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*$")
MAX_APPS = 3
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


def entry_points():
    found = metadata.entry_points()
    if hasattr(found, "select"):
        chosen = found.select(group=GROUP)
    else:
        chosen = found.get(GROUP, ())
    return sorted(chosen, key=lambda point: (point.name, point.value))


def importable(name):
    try:
        return find_spec(name) is not None
    except (ImportError, ValueError, AttributeError):
        return False


def check(label, loaded, taken):
    app_label = getattr(loaded, "label", None)
    if not isinstance(app_label, str) or not LABEL.match(app_label):
        warn(label, "its label must match ^[a-z][a-z0-9_]{1,30}$")
        return None
    if app_label in RESERVED or app_label in taken:
        warn(label, "the label %s is already used" % app_label)
        return None
    urls = getattr(loaded, "urls", None)
    if not isinstance(urls, str) or not MODULE.match(urls):
        warn(label, "its urls must be the dotted name of a module")
        return None
    if not importable(app_label):
        warn(label, "the app %s cannot be imported" % app_label)
        return None
    if not importable(urls):
        warn(label, "the module %s cannot be imported" % urls)
        return None
    return ServerApp(app_label, urls)


def load():
    """The accepted apps, in a fixed order; never raises."""
    accepted = {}
    try:
        points = entry_points()
    except Exception as error:
        warn(GROUP, "the entry points could not be read (%s)" % type(error).__name__)
        return []
    for point in points:
        label = "%s (%s)" % (point.name, point.value)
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
        accepted[app.label] = app
    return list(accepted.values())


def server_apps():
    """The accepted apps, loaded once for the process."""
    if "apps" not in _cache:
        _cache["apps"] = load()
    return _cache["apps"]


def listing():
    """What the admin's Editions page shows: label and mount path of each app."""
    return [{"label": app.label, "path": "/" + app.prefix} for app in server_apps()]
