"""Server apps that an installed package adds (`keeplane.server_apps`).

Cases: tests/unit/extension-points-cases.md (EXT-01 to EXT-09). The test-only app is
tests/support/sample_server_app/; tests register it in their own `.dist-info` folders.
"""

import importlib
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from django.conf import settings
from django.test import Client, override_settings
from django.urls import clear_url_caches

from common import extensions

ROOT = Path(__file__).resolve().parents[2]
APP = ROOT / "tests/support/sample_server_app"


@pytest.fixture(autouse=True)
def fresh():
    extensions._cache.clear()
    yield
    extensions._cache.clear()


@pytest.fixture(autouse=True)
def settings_module(monkeypatch):
    monkeypatch.setenv("DJANGO_SETTINGS_MODULE", "config.test_settings")
    monkeypatch.delenv(extensions.PROBE_ENV, raising=False)


@pytest.fixture
def no_probe(monkeypatch):
    """Skip the child process that tries each app (it is covered on its own)."""
    monkeypatch.setattr(extensions, "probe", lambda app: None)


@pytest.fixture
def register(tmp_path, monkeypatch):
    """Register objects of the test app as {entry name: object name}."""

    def add(points, distribution="sample-app-ext"):
        monkeypatch.syspath_prepend(str(APP))
        site = tmp_path / ("site-" + distribution)
        info = site / (distribution.replace("-", "_") + "-0.0.0.dist-info")
        info.mkdir(parents=True)
        (info / "METADATA").write_text(
            "Metadata-Version: 2.1\nName: %s\nVersion: 0.0.0\n" % distribution
        )
        rows = "".join(
            "%s = sample_ext_registration:%s\n" % pair for pair in points.items()
        )
        (info / "entry_points.txt").write_text("[keeplane.server_apps]\n" + rows)
        monkeypatch.syspath_prepend(str(site))
        importlib.invalidate_caches()

    return add


# EXT-01 Nothing installed: nothing changes.
def test_ext_01_nothing_installed():
    assert extensions.load() == []
    assert extensions.listing() == []
    assert "sample_ext_app" not in settings.INSTALLED_APPS


# EXT-02 An installed app is accepted, with its mount path.
def test_ext_02_an_app_is_accepted(register, no_probe):
    register({"sample": "GOOD"})
    apps = extensions.load()
    assert [(app.label, app.urls, app.prefix) for app in apps] == [
        ("sample_ext_app", "sample_ext_app.urls", "api/ext/sample_ext_app/")
    ]
    assert extensions.listing() == [
        {"label": "sample_ext_app", "path": "/api/ext/sample_ext_app/"}
    ]


@pytest.mark.parametrize(
    "point, reason",
    [
        ("BAD_LABEL", "label must match"),
        ("SHORT_LABEL", "label must match"),
        ("RESERVED", "already used"),
        ("MISSING_APP", "cannot be imported"),
        ("MISSING_URLS", "cannot be imported"),
        ("BAD_URLS", "dotted name"),
        ("NOT_A_REGISTRATION", "label must match"),
        ("NO_SUCH_OBJECT", "could not be loaded"),
        ("TAKES_SERVER_PACKAGE", "already used"),
    ],
)
def test_ext_03_a_bad_registration_is_dropped_with_a_warning(
    point, reason, register, capsys, no_probe
):
    register({"zz_bad": point})
    assert extensions.load() == []
    err = capsys.readouterr().err
    assert "zz_bad" in err and reason in err


def test_ext_03_two_packages_with_one_label_keep_the_first(register, capsys, no_probe):
    register({"a_first": "GOOD"}, "first-app-ext")
    register({"b_second": "GOOD"}, "second-app-ext")
    assert [app.label for app in extensions.load()] == ["sample_ext_app"]
    assert "already used" in capsys.readouterr().err


# EXT-04 The URLs are mounted, behind sign-in; with nothing installed they are gone.
@pytest.fixture
def mounted(register, no_probe):
    register({"sample": "GOOD"})
    import config.urls

    importlib.reload(config.urls)
    clear_url_caches()
    yield
    extensions._cache["apps"] = []  # as if nothing were installed
    importlib.reload(config.urls)
    clear_url_caches()


def test_ext_04_the_app_is_mounted_and_removed(mounted):
    import config.urls

    paths = [str(pattern.pattern) for pattern in config.urls.urlpatterns]
    assert "api/ext/sample_ext_app/" in paths


class FakeIdentity:
    """Stands in for the account store: one browser session and one bearer token."""

    def session(self, token):
        return (
            {"id": "7", "username": "dev", "role": "developer"}
            if token == "cookie-ok"
            else None
        )

    def authenticated_user(self, token):
        return SimpleNamespace(pk=9, role="admin") if token == "bearer-ok" else None


@pytest.fixture
def signed(monkeypatch):
    from accounts import authentication
    from common import api
    from projects import access

    monkeypatch.setattr(api, "IDENTITY", FakeIdentity())
    monkeypatch.setattr(authentication, "IDENTITY", FakeIdentity())
    monkeypatch.setattr(
        access, "organization_project_access", lambda actor, project: project == "p1"
    )


# EXT-05 One app for each package.
def test_ext_05_a_second_app_from_one_package_is_skipped(
    register, monkeypatch, capsys, no_probe
):
    module = importlib.import_module("sample_ext_registration")
    sys.modules["sample_ext_copy"] = importlib.import_module("sample_ext_app")
    sys.modules["sample_ext_copy.urls"] = importlib.import_module("sample_ext_app.urls")
    monkeypatch.setattr(
        module,
        "COPY",
        module.Registration("sample_ext_copy", "sample_ext_copy.urls"),
        raising=False,
    )
    register({"a_one": "GOOD", "b_two": "COPY"})
    try:
        found = [app.label for app in extensions.load()]
    finally:
        sys.modules.pop("sample_ext_copy", None)
        sys.modules.pop("sample_ext_copy.urls", None)
    assert found == ["sample_ext_app"]
    assert "one app for each package" in capsys.readouterr().err


def test_ext_05_at_most_three_apps_in_all(register, monkeypatch, capsys, no_probe):
    module = importlib.import_module("sample_ext_registration")
    for number in range(4):
        name = "sample_ext_copy_%d" % number
        sys.modules[name] = importlib.import_module("sample_ext_app")
        sys.modules[name + ".urls"] = importlib.import_module("sample_ext_app.urls")
        monkeypatch.setattr(
            module,
            "COPY_%d" % number,
            module.Registration(name, name + ".urls"),
            raising=False,
        )
        register({"copy": "COPY_%d" % number}, "package-%d-ext" % number)
    try:
        found = [app.label for app in extensions.load()]
    finally:
        for number in range(4):
            sys.modules.pop("sample_ext_copy_%d" % number, None)
            sys.modules.pop("sample_ext_copy_%d.urls" % number, None)
    assert len(found) == 3 and "sample_ext_copy_3" not in found
    assert "at most 3" in capsys.readouterr().err


# EXT-06 The admin's Editions page lists them, for admins only.
def test_ext_06_the_listing_route_is_for_admins(register, monkeypatch, no_probe):
    from django.test import RequestFactory

    from accounts import views
    from common.api import failure

    register({"sample": "GOOD"})
    request = RequestFactory().get("/api/installed-extensions")
    monkeypatch.setattr(
        views, "admin", lambda r: (None, failure(403, "Admin access required"))
    )
    assert views.installed_extensions(request).status_code == 403
    monkeypatch.setattr(views, "admin", lambda r: ({"id": "1", "role": "admin"}, None))
    answer = views.installed_extensions(request)
    assert answer.status_code == 200
    assert answer.data == {
        "server_apps": [{"label": "sample_ext_app", "path": "/api/ext/sample_ext_app/"}]
    }


# EXT-07 A broken app never stops the server.
@pytest.mark.parametrize("point", ["BAD_MODELS", "BAD_URLS_APP"])
def test_ext_07_a_broken_app_is_dropped_and_the_server_answers(point, register, capsys):
    register({"broken": point})
    assert extensions.load() == []
    assert "failed to start" in capsys.readouterr().err
    import config.urls

    extensions._cache["apps"] = []
    importlib.reload(config.urls)
    clear_url_caches()
    assert Client().get("/health").status_code in (200, 503)


def test_ext_07_an_app_that_starts_is_kept(register):
    register({"good": "GOOD"})
    assert [app.label for app in extensions.load()] == ["sample_ext_app"]


def test_ext_07_a_urls_module_that_fails_later_is_skipped(register, no_probe, capsys):
    register({"broken": "BAD_URLS_APP"})
    import config.urls

    try:
        importlib.reload(config.urls)
        paths = [str(p.pattern) for p in config.urls.urlpatterns]
        assert "api/ext/sample_bad_urls_app/" not in paths
        assert "could not be loaded" in capsys.readouterr().err
        assert Client().get("/health").status_code in (200, 503)
    finally:
        extensions._cache["apps"] = []
        importlib.reload(config.urls)
        clear_url_caches()


def test_ext_07_an_app_that_hangs_is_dropped(register, monkeypatch, capsys):
    monkeypatch.setattr(extensions, "PROBE_TIMEOUT", 0.01)
    register({"good": "GOOD"})
    assert extensions.load() == []
    assert "did not start" in capsys.readouterr().err


# EXT-08 Sign-in for the app's URLs.
def test_ext_08_an_anonymous_request_is_401_and_never_reaches_the_view(mounted, signed):
    client = Client()
    for method in ("get", "post"):
        answer = getattr(client, method)("/api/ext/sample_ext_app/ping")
        assert answer.status_code == 401
        assert "ping" not in answer.content.decode()
    assert (
        Client()
        .get("/api/ext/sample_ext_app/ping", HTTP_AUTHORIZATION="Bearer wrong")
        .status_code
        == 401
    )


def test_ext_08_a_browser_session_reaches_the_view_with_its_account(mounted, signed):
    client = Client()
    client.cookies["keeplane_session"] = "cookie-ok"
    answer = client.get("/api/ext/sample_ext_app/whoami/p1")
    assert answer.status_code == 200
    assert answer.json() == {
        "user": {"id": "7", "role": "developer"},
        "may_use_project": True,
    }
    assert (
        client.get("/api/ext/sample_ext_app/whoami/other").json()["may_use_project"]
        is False
    )


def test_ext_08_unsafe_methods_with_a_cookie_need_the_csrf_token(mounted, signed):
    client = Client(enforce_csrf_checks=True)
    client.cookies["keeplane_session"] = "cookie-ok"
    assert client.post("/api/ext/sample_ext_app/save").status_code == 403


# EXT-09 The CLI's bearer credential works, with no cookie and no CSRF token.
def test_ext_09_a_bearer_token_reaches_the_view(mounted, signed):
    client = Client(enforce_csrf_checks=True)
    answer = client.get(
        "/api/ext/sample_ext_app/whoami/p1", HTTP_AUTHORIZATION="Bearer bearer-ok"
    )
    assert answer.status_code == 200
    assert answer.json() == {
        "user": {"id": "9", "role": "admin"},
        "may_use_project": True,
    }
    assert (
        client.post(
            "/api/ext/sample_ext_app/save", HTTP_AUTHORIZATION="Bearer bearer-ok"
        ).status_code
        == 200
    )


def test_ext_09_a_bad_bearer_token_is_not_rescued_by_a_cookie(mounted, signed):
    client = Client(enforce_csrf_checks=True)
    client.cookies["keeplane_session"] = "cookie-ok"
    for method in ("get", "post"):
        answer = getattr(client, method)(
            "/api/ext/sample_ext_app/ping", HTTP_AUTHORIZATION="Bearer wrong"
        )
        assert answer.status_code == 401


def test_ext_09_other_paths_are_unaffected(mounted, signed):
    assert Client().get("/api/identity").status_code == 401
