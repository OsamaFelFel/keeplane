"""Access layers that an installed package adds (`keeplane.access_layers`).

Cases: tests/unit/extension-points-cases.md (ALY-01 to ALY-10). The test-only layers are
tests/support/sample_layer_ext/sample_access.py; tests register them in their own
`.dist-info` folders.
"""

import importlib
import logging
import threading
from pathlib import Path

import pytest

from common import access_layers

ROOT = Path(__file__).resolve().parents[2]
LAYERS = ROOT / "tests/support/sample_layer_ext"
CONTEXT = {"project_id": "11111111-1111-1111-1111-111111111111", "user_id": None}
OFFERED = ["a-model", "b-model", "c-model", "blocked"]


@pytest.fixture(autouse=True)
def fresh():
    access_layers.reset()
    yield
    access_layers.reset()


@pytest.fixture
def register(tmp_path, monkeypatch):
    def add(points, distribution="sample-access-ext"):
        monkeypatch.syspath_prepend(str(LAYERS))
        site = tmp_path / ("site-" + distribution)
        info = site / (distribution.replace("-", "_") + "-0.0.0.dist-info")
        info.mkdir(parents=True)
        (info / "METADATA").write_text(
            "Metadata-Version: 2.1\nName: %s\nVersion: 0.0.0\n" % distribution
        )
        rows = "".join("%s = sample_access:%s\n" % pair for pair in points.items())
        (info / "entry_points.txt").write_text("[keeplane.access_layers]\n" + rows)
        monkeypatch.syspath_prepend(str(site))
        importlib.invalidate_caches()
        access_layers.reset()

    return add


def restrict(offered=OFFERED, kind="models", context=CONTEXT):
    return access_layers.restrict(context, kind, offered)


# ALY-01 Nothing installed: what it was given, and no thread is started.
def test_aly_01_nothing_installed_changes_nothing(monkeypatch):
    def no_thread(*args, **kwargs):
        raise AssertionError("a thread was started")

    monkeypatch.setattr(threading, "Thread", no_thread)
    assert restrict() == (OFFERED, {})
    assert restrict(kind="web_destinations") == (OFFERED, {})


# ALY-02 A layer narrows, and is told the context, the kind and what is offered.
def test_aly_02_a_layer_narrows(register):
    register({"a": "ONLY_A"})
    assert restrict() == (["a-model"], {})
    module = importlib.import_module("sample_access")
    assert module.SEEN[-1] == (CONTEXT, "models", OFFERED)


# ALY-03 Items that were not offered are ignored; the order is the offered order.
def test_aly_03_unoffered_items_are_ignored(register):
    register({"a": "ADDS_UNOFFERED"})
    allowed, reasons = restrict(["x", "y", "z"])
    assert allowed == ["x", "y", "z"]
    assert reasons == {}


# ALY-04 Reasons are kept for items left out, cut and neutralised.
def test_aly_04_reasons(register):
    register({"a": "WITH_REASONS"})
    allowed, reasons = restrict()
    assert allowed == ["a-model", "b-model", "c-model"]
    assert list(reasons) == ["blocked"]
    assert len(reasons["blocked"]) == 200
    assert reasons["blocked"].startswith("not on the list")
    assert "\x1b" not in reasons["blocked"] and "\n" not in reasons["blocked"]


# ALY-05 Failure fails closed with a log line that has no exception text.
@pytest.mark.parametrize(
    "name", ["RAISING", "NOT_A_LIST", "RETURNS_NONE", "NOT_CALLABLE"]
)
def test_aly_05_failure_fails_closed(register, caplog, name):
    register({"a": name})
    with caplog.at_level("WARNING", logger="common.access_layers"):
        assert restrict() == ([], {})
    assert "access layer a" in caplog.text
    assert "secret detail" not in caplog.text


# ALY-06 A layer that takes too long fails closed.
def test_aly_06_timeout_fails_closed(register, monkeypatch, caplog):
    monkeypatch.setattr(access_layers, "TIMEOUT", 0.3)
    register({"a": "SLOW"})
    with caplog.at_level("WARNING", logger="common.access_layers"):
        assert restrict() == ([], {})
    assert "timed out" in caplog.text


# ALY-07 Each layer gets what the one before left, in entry-point name order, at most three.
def test_aly_07_order_and_cap(register, caplog):
    register({"c": "DROP_C", "a": "KEEP_ALL", "b": "DROP_B", "d": "ONLY_A"})
    module = importlib.import_module("sample_access")
    module.SEEN.clear()
    with caplog.at_level("WARNING", logger="common.access_layers"):
        allowed, _ = restrict(["a-model", "b-model", "c-model"])
    assert allowed == ["a-model"]
    assert module.SEEN == [
        ("keep_all", ["a-model", "b-model", "c-model"]),
        ("drop_b", ["a-model", "b-model", "c-model"]),
        ("drop_c", ["a-model", "c-model"]),
    ]
    assert "access layer d was not used" in caplog.text


# ALY-08 A kind that is not known is refused, with or without a layer.
@pytest.mark.parametrize("installed", [False, True])
def test_aly_08_unknown_kind(register, installed):
    if installed:
        register({"a": "ONLY_A"})
    with pytest.raises(ValueError):
        restrict(kind="everything")
    for kind in access_layers.KINDS:
        restrict(kind=kind)


# ALY-09 Either id in the context may be None.
def test_aly_09_unset_ids(register):
    register({"a": "ONLY_A"})
    assert restrict(context={}) == (["a-model"], {})
    module = importlib.import_module("sample_access")
    assert module.SEEN[-1][0] == {"project_id": None, "user_id": None}


# ALY-09 An object with `restrict` works like a function.
def test_aly_09_object_form(register):
    register({"a": "OBJECT"})
    assert restrict(["x", "y"], kind="web_destinations") == (["y"], {})


# ALY-09 An offered item may be a tuple or a list, and is matched by what it holds.
def test_aly_09_tuple_items(register):
    register({"a": "OBJECT"})
    offered = [("m1", "a"), ["m2", ("b", "c")], "x"]
    assert restrict(offered) == ([("m1", "a"), ["m2", ("b", "c")]], {})


# ALY-10 Start-up loads the layers once, so the first request does not.
def test_aly_10_startup_loads_once(monkeypatch):
    calls = []
    monkeypatch.setattr(access_layers, "entry_points", lambda: calls.append(1) or [])
    access_layers.startup()
    restrict()
    restrict()
    assert calls == [1]


# ALY-11 Entry points that cannot be read fail closed, and are read again next time.
def test_aly_11_unreadable_entry_points(monkeypatch):
    def unreadable():
        raise OSError("disk detail")

    monkeypatch.setattr(access_layers, "entry_points", unreadable)
    assert restrict() == ([], {})
    monkeypatch.setattr(access_layers, "entry_points", lambda: [])
    assert restrict() == (OFFERED, {})


# ALY-12 The layers share one deadline: a second layer left too little time fails closed.
def test_aly_12_shared_deadline(register, monkeypatch, caplog):
    monkeypatch.setattr(access_layers, "TIMEOUT", 0.6)
    register({"a": "ONLY_A"})
    assert restrict() == (["a-model"], {})
    access_layers.reset()
    register({"a": "SLEEPY", "b": "SLEEPY_TOO"}, distribution="sample-access-two")
    with caplog.at_level("WARNING", logger="common.access_layers"):
        assert restrict() == ([], {})
    assert "access layer b failed (timed out)" in caplog.text
    assert "access layer a failed" not in caplog.text


# ALY-13 A call still running past its time is not started again.
def test_aly_13_a_stuck_call_is_not_started_again(register, monkeypatch, caplog):
    monkeypatch.setattr(access_layers, "TIMEOUT", 0.2)
    register({"a": "STUCK"})
    starts = importlib.import_module("sample_access").STARTS
    starts.clear()
    assert restrict() == ([], {})
    with caplog.at_level("WARNING", logger="common.access_layers"):
        assert restrict() == ([], {})
    assert starts == [1]
    assert "earlier call is still running" in caplog.text
