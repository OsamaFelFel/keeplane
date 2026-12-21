"""Every page path of the admin UI's router is served the UI by the real server."""

import re
from pathlib import Path

import pytest
from common import web
from django.urls import resolve

APP = Path(__file__).parents[2] / "components/admin-ui/src/App.tsx"
PATHS = sorted(set(re.findall(r'<Route path="(/[^"]*)"', APP.read_text())))


def test_the_router_paths_are_read():
    assert {"/app/cost", "/app/web-access", "/app/models", "/app/"} <= set(PATHS)


@pytest.mark.parametrize("path", PATHS)
def test_each_ui_route_is_served_the_application(path):
    assert resolve(path).func is web.application
