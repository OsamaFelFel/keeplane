"""Settings layers that an installed package adds (`keeplane.settings_layers`).

Cases: tests/unit/extension-points-cases.md (SLY-01 to SLY-08). The test-only layers are
tests/support/sample_layer_ext/; tests register them in their own `.dist-info` folders.
"""

import importlib
import logging
from pathlib import Path

import pytest

from common import settings_layers

ROOT = Path(__file__).resolve().parents[2]
LAYERS = ROOT / "tests/support/sample_layer_ext"
BASE = {
    "ceilings": {name: True for name in settings_layers.SWITCHES},
    "choices": {name: True for name in settings_layers.SWITCHES},
}
CONTEXT = {"project_id": "11111111-1111-1111-1111-111111111111"}


@pytest.fixture(autouse=True)
def fresh():
    settings_layers.reset()
    yield
    settings_layers.reset()


@pytest.fixture
def register(tmp_path, monkeypatch):
    def add(points, distribution="sample-layer-ext"):
        monkeypatch.syspath_prepend(str(LAYERS))
        site = tmp_path / ("site-" + distribution)
        info = site / (distribution.replace("-", "_") + "-0.0.0.dist-info")
        info.mkdir(parents=True)
        (info / "METADATA").write_text(
            "Metadata-Version: 2.1\nName: %s\nVersion: 0.0.0\n" % distribution
        )
        rows = "".join("%s = sample_layers:%s\n" % pair for pair in points.items())
        (info / "entry_points.txt").write_text("[keeplane.settings_layers]\n" + rows)
        monkeypatch.syspath_prepend(str(site))
        importlib.invalidate_caches()

    return add


def apply(settings=BASE, use_case="ci"):
    return settings_layers.apply(settings, CONTEXT, use_case)


# SLY-01 Nothing installed: what it was given.
def test_sly_01_nothing_installed_changes_nothing():
    assert apply() == BASE
    assert apply(use_case="chat") == BASE


# SLY-02 A layer narrows ceilings and choices, and is told the project and use case.
def test_sly_02_a_layer_narrows(register):
    register({"a": "NARROWING"})
    result = apply()
    assert result["ceilings"]["stored_answers"] is False
    assert result["choices"]["stored_answers"] is False  # not allowed, so not on
    assert result["choices"]["tool_result_cache"] is False  # the layer's choice
    assert result["ceilings"]["tool_result_cache"] is True
    assert result["choices"]["trimming"] is True
    module = importlib.import_module("sample_layers")
    assert module.SEEN[-1] == (CONTEXT, "ci")


# SLY-03 A layer cannot widen what is not allowed or turn on what is not allowed.
def test_sly_03_a_layer_cannot_widen(register):
    register({"a": "WIDENING"})
    narrow_base = {
        "ceilings": {
            **BASE["ceilings"],
            "similar_answers": False,
            "stored_answers": False,
        },
        "choices": {
            **BASE["choices"],
            "similar_answers": False,
            "stored_answers": False,
        },
    }
    result = apply(narrow_base, "coding")
    assert result == narrow_base


def test_sly_03_a_layer_may_choose_within_what_is_allowed(
    register,
):
    # A choice inside what is allowed is not widening: the layer may turn a switch on.
    register({"a": "WIDENING"})
    base = {
        "ceilings": {**BASE["ceilings"], "stored_answers": True},
        "choices": {**BASE["choices"], "stored_answers": False},
    }
    assert apply(base)["choices"]["stored_answers"] is True


def test_sly_03_the_result_never_exceeds_the_input_ceilings(register):
    register({"a": "NARROWING", "b": "WIDENING", "c": "OBJECT"})
    for case in settings_layers.USE_CASES:
        result = apply(BASE, case)
        for name in settings_layers.SWITCHES:
            assert result["ceilings"][name] <= BASE["ceilings"][name]
            assert result["choices"][name] <= result["ceilings"][name]


# SLY-04 A layer that cannot answer fails closed: every ceiling off for that call.
CLOSED = {
    "ceilings": {name: False for name in settings_layers.SWITCHES},
    "choices": {name: False for name in settings_layers.SWITCHES},
}


@pytest.mark.parametrize("point", ["RAISING", "NOT_A_DICT"])
def test_sly_04_a_failing_layer_fails_closed(point, register, caplog):
    register({"a": point})
    with caplog.at_level(logging.WARNING):
        assert apply() == CLOSED
    assert len([r for r in caplog.records if "failed" in r.getMessage()]) == 1
    assert "secret detail" not in caplog.text


def test_sly_04_a_slow_layer_fails_closed_and_is_asked_again(register, monkeypatch, caplog):
    register({"a": "SLOW"})
    monkeypatch.setattr(settings_layers, "TIMEOUT", 0.2)
    with caplog.at_level(logging.WARNING):
        assert apply() == CLOSED
        assert "timed out" in caplog.text
        caplog.clear()
        # Its first call is still running, so it is not started again, and is still closed.
        assert apply() == CLOSED
    assert "still running" in caplog.text


def test_sly_04_a_layer_that_fails_after_a_good_answer_keeps_that_answer(register):
    register({"a": "FLAKY"})
    importlib.import_module("sample_layers").CALLS.clear()
    first = apply()
    assert first["ceilings"]["stored_answers"] is False and first["ceilings"]["trimming"] is True
    assert apply() == first  # the second call fails; the last good answer is applied again
    assert apply(use_case="chat") == CLOSED  # no good answer for this use case yet


def test_sly_04_the_timeout_is_two_seconds():
    assert settings_layers.TIMEOUT == 2


@pytest.mark.parametrize("point", ["NOT_CALLABLE", "NO_SUCH_OBJECT"])
def test_sly_04_a_layer_that_does_not_load_fails_closed(point, register, caplog):
    register({"a": point})
    with caplog.at_level(logging.WARNING):
        assert apply() == CLOSED
    assert "did not load" in caplog.text


# SLY-05 Unknown switches and values that are not true or false are ignored.
def test_sly_05_junk_is_ignored(register):
    register({"a": "JUNK"})
    assert apply() == BASE


# SLY-06 A layer cannot change what the caller holds.
def test_sly_06_the_caller_s_data_is_not_changed(register):
    register({"a": "MUTATING", "b": "NARROWING"})
    context = dict(CONTEXT)
    before = {"ceilings": dict(BASE["ceilings"]), "choices": dict(BASE["choices"])}
    settings_layers.apply(before, context, "ci")
    assert context == CONTEXT
    assert before == BASE


# SLY-07 An object with a layer function works, and an unknown use case is left alone.
def test_sly_07_an_object_with_a_layer_function(register):
    register({"a": "OBJECT"})
    assert apply()["ceilings"]["knowledge_layers"] is False
    assert apply(use_case="nonsense") == BASE


# SLY-08 At most three layers, in order of name.
def test_sly_08_at_most_three_layers(register, caplog):
    register({"a": "NARROWING", "b": "OBJECT", "c": "MUTATING", "d": "WIDENING"})
    with caplog.at_level(logging.WARNING):
        names = [name for name, _ in settings_layers.load()]
    assert names == ["a", "b", "c"]
    assert "at most 3" in caplog.text


# SLY-09 A layer still running is not started twice; one deadline for all layers.
def test_sly_09_a_slow_layer_is_not_started_twice_at_once(register, monkeypatch):
    register({"a": "SLOW"})
    monkeypatch.setattr(settings_layers, "TIMEOUT", 0.2)
    apply()
    thread = settings_layers._cache["running"]["a"]
    apply()
    assert settings_layers._cache["running"]["a"] is thread


def test_sly_09_all_layers_share_one_deadline(register, monkeypatch):
    import time

    register({"a": "SLOW", "b": "SLOW_TOO", "c": "NARROWING"})
    monkeypatch.setattr(settings_layers, "TIMEOUT", 0.3)
    start = time.monotonic()
    result = apply()
    assert time.monotonic() - start < 1.0
    # The first layers timed out and the third found the time up: all fail closed.
    assert result == CLOSED


def test_sly_10_startup_loads_the_layers_once(register, monkeypatch):
    register({"a": "NARROWING"})
    settings_layers.startup()
    seen = []
    monkeypatch.setattr(settings_layers, "load", lambda: seen.append(1) or [])
    apply()
    assert seen == []
