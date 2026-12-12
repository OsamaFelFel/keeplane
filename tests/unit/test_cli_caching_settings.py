"""Task 015-06: use cases and project caching settings (ADR 034 section 7).

Cases: tests/unit/caching-settings-cases.md.
"""

import json

import pytest

from components.cli import caching_settings as cs

STUB_ORG = {"allow": {"stored_answers": True}, "on": {}, "use_cases": {}}


def state(resolved, name):
    setting = resolved.switches[name]
    return setting.allowed, setting.on


# --- the built-in defaults ---------------------------------------------------


@pytest.mark.parametrize(
    "use_case,name,expected",
    [
        ("coding", "provider_caching", (True, True)),
        ("coding", "trimming", (True, True)),
        ("coding", "tool_result_cache", (True, True)),
        ("coding", "stored_answers", (False, False)),
        ("coding", "similar_answers", (False, False)),
        ("coding", "knowledge_layers", (True, True)),
        ("ci", "stored_answers", (True, False)),
        ("ci", "similar_answers", (False, False)),
        ("ci", "trimming", (True, True)),
        ("chat", "trimming", (True, True)),
        ("ci", "tool_result_cache", (True, True)),
        ("chat", "tool_result_cache", (True, True)),
        ("chat", "stored_answers", (False, False)),
        ("chat", "similar_answers", (True, False)),
        ("chat", "knowledge_layers", (True, True)),
    ],
)
def test_defaults_follow_the_table(use_case, name, expected):
    assert state(cs.resolve(use_case), name) == expected


def test_an_unknown_use_case_is_refused():
    with pytest.raises(cs.SettingsError):
        cs.resolve("review")


# --- the levels, each only narrowing -------------------------------------------


def test_ci_turns_stored_answers_on_within_what_is_allowed():
    resolved = cs.resolve("ci", requested={"stored_answers": True})
    assert state(resolved, "stored_answers") == (True, True)
    assert resolved.switches["stored_answers"].on_by == "use case"


def test_the_project_file_chooses_for_one_use_case_only():
    project = cs.check_project({"version": 1, "use_cases": {"ci": {"stored_answers": True}}})
    assert state(cs.resolve("ci", project=project), "stored_answers") == (True, True)
    assert state(cs.resolve("coding", project=project), "stored_answers") == (False, False)


def test_the_project_can_turn_a_default_off_and_the_use_case_can_turn_it_on_again():
    project = cs.check_project({"version": 1, "use_cases": {"coding": {"trimming": False}}})
    assert state(cs.resolve("coding", project=project), "trimming") == (True, False)
    # The last level that sets it wins.
    again = cs.resolve("coding", project=project, requested={"trimming": True})
    assert state(again, "trimming") == (True, True)


def test_the_project_can_narrow_a_ceiling_for_every_use_case():
    project = cs.check_project({"version": 1, "allow": {"trimming": False}})
    for case in ("coding", "ci", "chat"):
        assert state(cs.resolve(case, project=project), "trimming") == (False, False)


def test_a_project_cannot_widen_what_is_not_allowed():
    project = cs.check_project({"version": 1, "allow": {"stored_answers": True}})
    for case in ("coding", "chat"):
        assert state(cs.resolve(case, project=project), "stored_answers") == (False, False)


def test_a_project_file_refuses_stored_answers_outside_ci():
    for case in ("coding", "chat"):
        with pytest.raises(cs.SettingsError, match="CI use case only"):
            cs.check_project({"version": 1, "use_cases": {case: {"stored_answers": True}}})
    # Off is fine anywhere, and on is fine for CI.
    cs.check_project({"version": 1, "use_cases": {"coding": {"stored_answers": False},
                                                  "ci": {"stored_answers": True}}})


def test_a_project_cannot_widen_what_the_data_class_took_away():
    project = cs.check_project({"version": 1, "use_cases": {"ci": {"stored_answers": True}}})
    resolved = cs.resolve("ci", project=project, ceilings={"stored_answers": False})
    assert state(resolved, "stored_answers") == (False, False)
    assert resolved.switches["stored_answers"].allowed_by == "data class"
    # Not even the command line gets it back.
    resolved = cs.resolve("ci", project=project, ceilings={"stored_answers": False},
                          requested={"stored_answers": True})
    assert state(resolved, "stored_answers") == (False, False)


def test_a_data_class_that_allows_stored_answers_does_not_turn_them_on():
    resolved = cs.resolve("ci", ceilings={"stored_answers": True})
    assert state(resolved, "stored_answers") == (True, False)


def test_data_class_provider_caching_ceiling_turns_it_off():
    resolved = cs.resolve("coding", ceilings={"provider_caching": False})
    assert state(resolved, "provider_caching") == (False, False)


def test_a_data_class_without_stored_answers_beats_an_organisation_that_allows_them():
    organisation = cs.check_organisation(STUB_ORG)
    organisation["on"]["stored_answers"] = True  # the organisation even turns it on
    resolved = cs.resolve("ci", organisation=organisation,
                          ceilings={"stored_answers": False})
    assert state(resolved, "stored_answers") == (False, False)


def test_the_organisation_can_narrow_and_choose_per_use_case():
    organisation = cs.check_organisation({
        "allow": {"knowledge_layers": False},
        "on": {},
        "use_cases": {"ci": {"allow": {}, "on": {"stored_answers": True}}},
    })
    assert state(cs.resolve("coding", organisation=organisation), "knowledge_layers") == (False, False)
    assert state(cs.resolve("ci", organisation=organisation), "stored_answers") == (True, True)
    assert state(cs.resolve("coding", organisation=organisation), "stored_answers") == (False, False)
    # The project (a later level) can still turn the organisation's choice off.
    project = cs.check_project({"version": 1, "use_cases": {"ci": {"stored_answers": False}}})
    assert state(cs.resolve("ci", organisation=organisation, project=project),
                 "stored_answers") == (True, False)


def test_an_organisation_answer_the_cli_cannot_read_is_an_error_not_a_guess():
    with pytest.raises(cs.SettingsError):
        cs.check_organisation({"allow": {"nonsense": False}})
    with pytest.raises(cs.SettingsError):
        cs.check_organisation(["x"])
    with pytest.raises(cs.SettingsError):
        cs.check_ceilings({"stored_answers": "yes"})


def test_the_use_case_flag_for_stored_answers_outside_ci_is_refused():
    for case in ("coding", "chat"):
        with pytest.raises(cs.SettingsError, match="CI use case only"):
            cs.resolve(case, requested={"stored_answers": True})


# --- answers for similar questions ---------------------------------------------


@pytest.mark.parametrize("case", ["coding", "ci"])
def test_similar_answers_on_outside_chat_is_refused(case):
    with pytest.raises(cs.SettingsError, match="for chat only"):
        cs.resolve(case, requested={"similar_answers": True})
    with pytest.raises(cs.SettingsError, match="Answers for similar questions are for chat only."):
        cs.check_project({"version": 1, "use_cases": {case: {"similar_answers": True}}})


def test_similar_answers_in_chat_is_allowed_but_off_and_not_built():
    project = cs.check_project({"version": 1, "use_cases": {"chat": {"similar_answers": True}}})
    assert state(cs.resolve("chat", project=project), "similar_answers") == (True, False)


# --- the project file ------------------------------------------------------------


def write(tmp_path, data):
    folder = tmp_path / ".keeplane"
    folder.mkdir(exist_ok=True)
    (folder / "caching.json").write_text(
        data if isinstance(data, str) else json.dumps(data), encoding="utf-8")


def test_no_file_means_no_project_level(tmp_path):
    assert cs.read_project_file(tmp_path) is None
    assert state(cs.load(tmp_path, "coding"), "trimming") == (True, True)


def test_the_project_file_can_turn_trimming_off_for_one_use_case(tmp_path):
    write(tmp_path, {"version": 1, "use_cases": {"coding": {"trimming": False}}})
    assert state(cs.load(tmp_path, "coding"), "trimming") == (True, False)
    assert state(cs.load(tmp_path, "ci"), "trimming") == (True, True)


def test_the_run_can_turn_trimming_on_unless_a_level_forbids_it(tmp_path):
    assert state(cs.load(tmp_path, "coding", requested={"trimming": True}),
                 "trimming") == (True, True)
    write(tmp_path, {"version": 1, "allow": {"trimming": False}})
    assert state(cs.load(tmp_path, "coding", requested={"trimming": True}),
                 "trimming") == (False, False)


def test_the_file_is_read_from_the_repo(tmp_path):
    write(tmp_path, {"version": 1, "use_cases": {"coding": {"trimming": False}}})
    assert state(cs.load(tmp_path, "coding"), "trimming") == (True, False)


@pytest.mark.parametrize(
    "data",
    [
        "not json",
        "[]",
        {"use_cases": {}},  # no version
        {"version": 2},
        {"version": True},
        {"version": 1, "extra": 1},
        {"version": 1, "allow": []},
        {"version": 1, "allow": {"speed": False}},
        {"version": 1, "allow": {"trimming": "no"}},
        {"version": 1, "use_cases": {"review": {}}},
        {"version": 1, "use_cases": {"ci": {"speed": True}}},
        {"version": 1, "trimming": {"keep": 5}},
        {"version": 1, "trimming": {"keep": 6.0}},
        {"version": 1, "trimming": {"characters": 1000}},
        {"version": 1, "trimming": {"batch": 65}},
        {"version": 1, "trimming": {"window": 9}},
    ],
)
def test_the_file_is_checked_strictly(tmp_path, data):
    write(tmp_path, data)
    with pytest.raises(cs.SettingsError):
        cs.read_project_file(tmp_path)


def test_a_linked_file_is_refused(tmp_path):
    outside = tmp_path / "outside.json"
    outside.write_text('{"version": 1}')
    folder = tmp_path / "repo" / ".keeplane"
    folder.mkdir(parents=True)
    (folder / "caching.json").symlink_to(outside)
    with pytest.raises(cs.SettingsError):
        cs.read_project_file(tmp_path / "repo")


def test_trimming_numbers_only_move_toward_less_trimming(tmp_path):
    assert cs.resolve("coding").trimming == {"keep": 6, "characters": 24000, "batch": 8}
    write(tmp_path, {"version": 1, "trimming": {"keep": 12, "characters": 100000, "batch": 16}})
    assert cs.load(tmp_path).trimming == {"keep": 12, "characters": 100000, "batch": 16}
    write(tmp_path, {"version": 1, "trimming": {"keep": 50, "characters": 400000, "batch": 64}})
    assert cs.load(tmp_path).trimming["keep"] == 50


def test_the_table_says_where_each_value_came_from():
    project = cs.check_project({"version": 1, "allow": {"trimming": False}})
    text = cs.resolve("ci", project=project, ceilings={"stored_answers": False}).table()
    assert "Use case: ci" in text
    assert "trimming" in text and "project file" in text
    assert "stored answers" in text and "data class" in text
    assert "built-in default" in text
