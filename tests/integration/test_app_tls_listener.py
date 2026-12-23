"""The real application behind both listeners, and readiness with the listener on.

Cases ATS-11 and ATS-12 in tests/unit/app-tls-listener-cases.md.
"""

import runpy
from pathlib import Path

import pytest
from common import web
from config import app_tls
from django.core.wsgi import get_wsgi_application
from django.test import RequestFactory
from model_registry import runtime_urls

pytestmark = pytest.mark.django_db


def status(application, path):
    seen = []
    environ = RequestFactory()._base_environ(PATH_INFO=path, REQUEST_METHOD="POST")
    list(application(environ, lambda line, headers: seen.append(line)))
    return int(seen[0].split()[0])


RUNTIME = sorted(
    "/" + str(row.pattern)
    for row in runtime_urls.urlpatterns
    if str(row.pattern).startswith("internal/runtime/")
)


@pytest.mark.parametrize("mode", ["managed", "existing"])
def test_ats_11_every_runtime_path_on_each_listener(monkeypatch, mode):
    monkeypatch.setenv("GATEWAY_MODE", mode)
    application = get_wsgi_application()
    tls = app_tls.tls_application(application)
    closing = {app_tls.CLOSE_PLAIN: "1", "GATEWAY_MODE": mode}
    closed = app_tls.plain_application(application, closing)
    for path in RUNTIME:
        answered = status(application, path)
        assert answered != 404, path
        assert status(tls, path) == (answered if path in app_tls.INSTALLED_PATHS else 404), path
        assert status(closed, path) == (answered if mode == "existing" else 404), path
        # Spellings the closing does not match are not routes either.
        for other in ("/" + path, path + "/", path.upper()):
            assert status(application, other) == 404, other


@pytest.mark.parametrize("module", ["wsgi", "tls_wsgi"])
def test_ats_11_each_server_loads_its_own_limits(monkeypatch, module):
    monkeypatch.setenv("GATEWAY_MODE", "managed")
    monkeypatch.setenv(app_tls.CLOSE_PLAIN, "1")
    path = Path(app_tls.__file__).with_name(f"{module}.py")
    application = runpy.run_path(str(path))["application"]
    served = app_tls.INSTALLED_PATHS if module == "tls_wsgi" else set()
    for path in RUNTIME:
        assert (status(application, path) != 404) == (path in served), path
    # The plain server still serves the rest of the app; the TLS server does not.
    assert (status(application, "/health/app") != 404) == (module == "wsgi")


@pytest.mark.parametrize(("answers", "expected"), [(True, 200), (False, 503)])
def test_ats_12_readiness_covers_the_listener_when_it_is_on(monkeypatch, settings, answers, expected):
    settings.CLI_OAUTH_ENABLED = False
    asked = []
    monkeypatch.setenv(app_tls.ON, "1")
    monkeypatch.setattr(web, "listener_answers", lambda port, timeout: asked.append(port) or answers)
    request = RequestFactory().get("/health/ready")
    assert web.readiness(request).status_code == expected
    assert asked == [3443]
    # Liveness is unchanged: it never asks.
    assert web.app_health(RequestFactory().get("/health/app")).status_code == 200
    assert asked == [3443]


def test_ats_12_readiness_does_not_ask_without_the_listener(monkeypatch, settings):
    settings.CLI_OAUTH_ENABLED = False
    monkeypatch.delenv(app_tls.ON, raising=False)
    monkeypatch.setattr(web, "listener_answers", lambda *args, **kwargs: pytest.fail("asked"))
    assert web.readiness(RequestFactory().get("/health/ready")).status_code == 200
