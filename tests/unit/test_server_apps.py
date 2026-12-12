"""Server apps that an installed package adds (`keeplane.server_apps`).

Cases: tests/unit/extension-points-cases.md (EXT-01 to EXT-06). The test-only app is
tests/support/sample_server_app/; tests register it in their own `.dist-info` folders.
"""

import importlib
import sys
from pathlib import Path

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
def test_ext_02_an_app_is_accepted(register):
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
    ],
)
def test_ext_03_a_bad_registration_is_dropped_with_a_warning(
    point, reason, register, capsys
):
    register({"zz_bad": point})
    assert extensions.load() == []
    err = capsys.readouterr().err
    assert "zz_bad" in err and reason in err


def test_ext_03_two_apps_with_one_label_keep_the_first(register, capsys):
    register({"a_first": "GOOD", "b_second": "GOOD"})
    assert [app.label for app in extensions.load()] == ["sample_ext_app"]
    assert "already used" in capsys.readouterr().err


# EXT-04 The settings module and the URLs pick the app up.
def test_ext_04_settings_and_urls_pick_the_app_up(register, monkeypatch):
    register({"sample": "GOOD"})
    import config.urls

    try:
        importlib.reload(config.urls)
        paths = [str(pattern.pattern) for pattern in config.urls.urlpatterns]
        assert "api/ext/sample_ext_app/" in paths
        with override_settings(
            ROOT_URLCONF="config.urls",
            INSTALLED_APPS=[*settings.INSTALLED_APPS, "sample_ext_app"],
        ):
            clear_url_caches()
            answer = Client().get("/api/ext/sample_ext_app/ping")
            assert (answer.status_code, answer.json()) == (200, {"ping": "pong"})
    finally:
        extensions._cache["apps"] = []  # as if nothing were installed
        importlib.reload(config.urls)
        clear_url_caches()
    assert "api/ext/sample_ext_app/" not in [
        str(pattern.pattern) for pattern in config.urls.urlpatterns
    ]


# EXT-05 At most three apps.
def test_ext_05_at_most_three_apps(register, monkeypatch, capsys):
    module = importlib.import_module("sample_ext_registration")
    points = {}
    for number in range(4):
        monkeypatch.setattr(
            module,
            "EXTRA_%d" % number,
            module.Registration("sample_ext_app", "sample_ext_app.urls"),
            raising=False,
        )
    # Distinct labels need distinct importable packages: reuse the one package under
    # other names in the module table.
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
        points["copy_%d" % number] = "COPY_%d" % number
    register(points)
    try:
        found = [app.label for app in extensions.load()]
    finally:
        for number in range(4):
            sys.modules.pop("sample_ext_copy_%d" % number, None)
            sys.modules.pop("sample_ext_copy_%d.urls" % number, None)
    assert len(found) == 3 and "sample_ext_copy_3" not in found
    assert "at most 3" in capsys.readouterr().err


# EXT-06 The admin's Editions page lists them, for admins only.
def test_ext_06_the_listing_route_is_for_admins(register, monkeypatch):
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
