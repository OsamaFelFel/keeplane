"""The organisation level end to end: the server's answer, then the CLI's resolve.

Cases: ADR 034 section 7 (levels, each only narrowing) and section 8 (settings layers).
The layers here are test-only functions behind monkeypatched entry points.
"""

import pytest

from common import settings_layers
from components.cli import caching_settings as cs
from model_registry import caching_settings as server

PROJECT = "11111111-1111-1111-1111-111111111111"


class Point:
    def __init__(self, name, function):
        self.name, self.value, self.function = name, name + ":f", function

    def load(self):
        return self.function


@pytest.fixture(autouse=True)
def fresh():
    settings_layers.reset()
    yield
    settings_layers.reset()


@pytest.fixture
def install(monkeypatch):
    def add(*functions):
        settings_layers.reset()
        points = [Point("layer%d" % i, f) for i, f in enumerate(functions)]
        monkeypatch.setattr(settings_layers, "entry_points", lambda: points)

    return add


def answer(*, ceilings=None, project=None, project_file=None, use_case="ci", requested=None):
    """The server's organisation answer, read the way the CLI reads it."""
    organisation = cs.check_organisation(server.organisation_settings(PROJECT))
    return cs.resolve(
        use_case,
        organisation=organisation,
        ceilings=cs.check_ceilings(ceilings),
        project=cs.check_project(project_file) if project_file else None,
        requested=requested,
    )


def state(resolved, name):
    setting = resolved.switches[name]
    return setting.allowed, setting.on


def test_no_layer_installed_is_no_organisation_level(install):
    install()
    assert server.organisation_settings(PROJECT) is None
    assert state(answer(), "stored_answers") == (True, False)  # the built-in default


def stored_on_for_ci(context, use_case):
    return {"choices": {"stored_answers": True}} if use_case == "ci" else {}


def trimming_off_everywhere(context, use_case):
    return {"choices": {"trimming": False}}


def no_trimming_in_chat(context, use_case):
    return {"ceilings": {"trimming": False}} if use_case == "chat" else {}


def no_knowledge_layers(context, use_case):
    return {"ceilings": {"knowledge_layers": False}}


TABLE = [
    # (layers, call, switch, (allowed, on))
    ([], dict(), "trimming", (True, True)),
    ([stored_on_for_ci], dict(use_case="ci"), "stored_answers", (True, True)),
    ([stored_on_for_ci], dict(use_case="coding"), "stored_answers", (False, False)),
    ([trimming_off_everywhere], dict(use_case="coding"), "trimming", (True, False)),
    ([no_trimming_in_chat], dict(use_case="chat"), "trimming", (False, False)),
    ([no_trimming_in_chat], dict(use_case="coding"), "trimming", (True, True)),
    ([no_knowledge_layers], dict(use_case="ci"), "knowledge_layers", (False, False)),
    # The use case (command line) can turn an organisation choice off again.
    ([trimming_off_everywhere], dict(requested={"trimming": True}), "trimming", (True, True)),
    # The project file chooses within what the organisation allows.
    ([stored_on_for_ci], dict(project_file={"version": 1, "use_cases": {
        "ci": {"stored_answers": False}}}), "stored_answers", (True, False)),
    # The data class has the last word on stored answers, whatever the organisation says.
    ([stored_on_for_ci], dict(ceilings={"stored_answers": False}), "stored_answers", (False, False)),
    ([stored_on_for_ci], dict(ceilings={"stored_answers": False},
                              requested={"stored_answers": True}), "stored_answers", (False, False)),
    # Two layers: the later one sees what the earlier left, and ceilings stay off.
    ([no_knowledge_layers, trimming_off_everywhere], dict(use_case="coding"),
     "knowledge_layers", (False, False)),
]


@pytest.mark.parametrize("layers,call,switch,expected", TABLE)
def test_levels_end_to_end(install, layers, call, switch, expected):
    install(*layers)
    assert state(answer(**call), switch) == expected


def test_an_organisation_that_allows_stored_answers_and_a_data_class_that_does_not(install):
    install(stored_on_for_ci)
    resolved = answer(ceilings={"stored_answers": False})
    assert state(resolved, "stored_answers") == (False, False)
    assert resolved.switches["stored_answers"].allowed_by == "data class"


def test_a_project_cannot_widen_the_organisation(install):
    install(no_knowledge_layers)
    file = {"version": 1, "allow": {"knowledge_layers": True},
            "use_cases": {"ci": {"knowledge_layers": True}}}
    resolved = answer(project_file=file)
    assert state(resolved, "knowledge_layers") == (False, False)
    assert resolved.switches["knowledge_layers"].allowed_by == "organisation, ci"
    assert any("Knowledge layers cannot be turned on" in w for w in resolved.warnings)


def test_a_layer_that_widens_is_ignored(install):
    install(lambda context, use_case: {
        "ceilings": {"stored_answers": True, "similar_answers": True},
        "choices": {"similar_answers": True}})
    assert state(answer(use_case="coding"), "stored_answers") == (False, False)
    assert state(answer(use_case="ci"), "similar_answers") == (False, False)


def failing(context, use_case):
    raise RuntimeError("down")


def test_a_failing_layer_turns_every_ceiling_off(install):
    install(failing)
    for case in cs.USE_CASES:
        resolved = answer(use_case=case)
        for name in cs.SWITCHES:
            assert state(resolved, name) == (False, False), (case, name)


def test_a_failing_layer_keeps_its_last_good_answer(install):
    calls = []

    def flaky(context, use_case):
        calls.append(1)
        if len(calls) > 3:
            raise RuntimeError("down")
        return {"ceilings": {"trimming": False}} if use_case == "ci" else {}

    install(flaky)
    first = answer(use_case="ci")
    assert state(first, "trimming") == (False, False)
    again = answer(use_case="ci")  # the layer fails now; the last good answer holds
    assert state(again, "trimming") == (False, False)
    assert state(again, "knowledge_layers") == (True, True)
