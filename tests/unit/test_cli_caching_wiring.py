"""Task 015-06: the resolved switches reach `keeplane code`, and `keeplane caching show`.

Cases: tests/unit/caching-settings-cases.md.
"""

import json
import subprocess
import uuid
from decimal import Decimal

import pytest

from components.cli import coding, keeplane, knowledge_access, opencode_adapter
from tests.unit.test_cli_project_profile import (  # noqa: F401
    code,
    command,
    connected,
    runtime,
)

CEILINGS = {"provider_caching": True, "stored_answers": True}


@pytest.fixture
def adapter(monkeypatch):
    """The adapter's arguments, with no runtime started."""
    seen = []

    def run(*args, **kwargs):
        seen.append(kwargs)
        return subprocess.CompletedProcess(args, 0, "Done.\n", "")

    monkeypatch.setattr(opencode_adapter, "run", run)
    return seen


def server_says(connected, ceilings=CEILINGS, organisation=None):
    connected.caching_status = 200
    connected.caching_reply = {"ceilings": ceilings, "organisation": organisation}


def write_project(directory, data):
    (directory / ".keeplane").mkdir(exist_ok=True)
    (directory / ".keeplane" / "caching.json").write_text(json.dumps(data))


def test_an_older_server_leaves_todays_behaviour(connected, runtime, adapter, monkeypatch, tmp_path):  # noqa: F811
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path) == 0
    assert adapter[0]["prompt_cache"] is False  # the stub's prompt-caching answer is not "true"
    assert any(row[1].endswith("/caching-settings") for row in connected.calls)


def test_a_project_file_with_an_unknown_key_stops_before_anything_is_sent(  # noqa: F811
    connected, runtime, adapter, monkeypatch, tmp_path, capsys
):
    write_project(tmp_path, {"version": 1, "turbo": True})
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path) == 1
    assert "unknown key 'turbo'" in capsys.readouterr().err
    assert connected.calls == [] and adapter == []


def test_similar_answers_outside_chat_is_refused_before_anything_is_sent(  # noqa: F811
    connected, runtime, adapter, monkeypatch, tmp_path, capsys
):
    write_project(tmp_path, {"version": 1, "use_cases": {"ci": {"similar_answers": True}}})
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path) == 1
    assert "Answers for similar questions are for chat only." in capsys.readouterr().err
    assert connected.calls == []


def test_stored_answers_for_coding_is_refused(connected, runtime, adapter, monkeypatch, tmp_path, capsys):  # noqa: F811
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path, "--stored-answers") == 1
    assert "CI use case only" in capsys.readouterr().err
    assert connected.calls == []


def test_the_use_case_flag_only_takes_coding_or_ci(connected, runtime, monkeypatch, tmp_path):  # noqa: F811
    with pytest.raises(SystemExit):
        code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path, "--use-case", "chat")


def test_a_project_can_turn_provider_caching_off(connected, runtime, adapter, monkeypatch, tmp_path):  # noqa: F811
    write_project(tmp_path, {"version": 1, "use_cases": {"coding": {"provider_caching": False}}})
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path) == 0
    assert adapter[0]["prompt_cache"] is False
    # The server is still asked (it also names the provider kind); the project's choice wins.
    assert any("/prompt-caching" in row[1] for row in connected.calls)


def test_a_project_can_turn_knowledge_off_even_with_a_knowledge_base(  # noqa: F811
    connected, runtime, adapter, monkeypatch, tmp_path
):
    # The runtime fixture replaces subprocess.run, so Git isn't asked here.
    monkeypatch.setattr(coding.knowledge_access, "index_folder", lambda *a: tmp_path / "idx")
    monkeypatch.setattr(coding.knowledge_access, "freshness", lambda *a: "")
    knowledge = tmp_path / "docs" / "knowledge"
    knowledge.mkdir(parents=True)
    (knowledge / "README.md").write_text("# Overview\n")
    (knowledge / "index.json").write_text("{}")
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path) == 0
    assert "knowledge" in adapter[0]
    adapter.clear()
    write_project(tmp_path, {"version": 1, "use_cases": {"coding": {"knowledge_layers": False}}})
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path) == 0
    assert "knowledge" not in adapter[0]


def test_required_knowledge_tools_are_refused_when_knowledge_is_off(connected, runtime, adapter, monkeypatch, tmp_path, capsys):  # noqa: F811
    monkeypatch.setattr(coding.knowledge_access, "index_folder", lambda *a: tmp_path / "idx")
    monkeypatch.setattr(coding.knowledge_access, "freshness", lambda *a: "")
    knowledge = tmp_path / "docs" / "knowledge"
    knowledge.mkdir(parents=True)
    (knowledge / "README.md").write_text("# Overview\n")
    (knowledge / "index.json").write_text("{}")
    flag = "--require-knowledge-tools"
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path, flag) == 0
    assert adapter[0]["require_knowledge_tools"] is True
    adapter.clear()
    write_project(tmp_path, {"version": 1, "use_cases": {"coding": {"knowledge_layers": False}}})
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path, flag) != 0
    assert adapter == [] and "knowledge_layers" in capsys.readouterr().err


def test_a_turn_with_no_tools_offered_prints_one_notice(connected, runtime, adapter, monkeypatch, tmp_path, capsys):  # noqa: F811
    monkeypatch.setattr(coding.knowledge_access, "index_folder", lambda *a: tmp_path / "idx")
    monkeypatch.setattr(coding.knowledge_access, "freshness", lambda *a: "")
    knowledge = tmp_path / "docs" / "knowledge"
    knowledge.mkdir(parents=True)
    (knowledge / "README.md").write_text("# Overview\n")
    (knowledge / "index.json").write_text("{}")

    def run(*args, **kwargs):
        result = subprocess.CompletedProcess(args, 0, "Done.\n", "")
        result.offered_tools = []
        return result

    monkeypatch.setattr(opencode_adapter, "run", run)
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path) == 0
    err = capsys.readouterr().err
    assert "Knowledge tools offered to the model: 0" in err
    assert err.count("No knowledge tools reached the model") == 1


@pytest.mark.parametrize("end", ["normal", "cap", "time"])
def test_the_offered_line_is_printed_at_every_kind_of_end(end, connected, runtime, adapter, monkeypatch, tmp_path, capsys):  # noqa: F811
    monkeypatch.setattr(coding.knowledge_access, "index_folder", lambda *a: tmp_path / "idx")
    monkeypatch.setattr(coding.knowledge_access, "freshness", lambda *a: "")
    knowledge = tmp_path / "docs" / "knowledge"
    knowledge.mkdir(parents=True)
    (knowledge / "README.md").write_text("# Overview\n")
    (knowledge / "index.json").write_text("{}")
    names = ["keeplane_kb_locate", "keeplane_kb_uses"]

    def run(*args, **kwargs):
        if end == "normal":
            result = subprocess.CompletedProcess(args, 0, "Done.\n", "")
            result.offered_tools = names
            return result
        stopped = (opencode_adapter.CostCapped if end == "cap" else subprocess.TimeoutExpired)(
            args, 1, output="partial\n")
        stopped.offered_tools = names
        if end == "cap":
            stopped.cap = Decimal("1")
        raise stopped

    monkeypatch.setattr(opencode_adapter, "run", run)
    status = code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path)
    assert status == {"normal": 0, "cap": 125, "time": 124}[end]
    captured = capsys.readouterr()
    line = "Knowledge tools offered to the model: 2 (keeplane_kb_locate, keeplane_kb_uses)"
    assert (captured.out + captured.err).count(line) == 1


def test_caching_show_prints_the_table_signed_out(monkeypatch, tmp_path, capsys):
    write_project(tmp_path, {"version": 1, "allow": {"trimming": False}})
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setattr("sys.argv", [
        "keeplane", "caching", "show", "--profile", str(tmp_path / "nobody"),
        "--use-case", "ci", "--directory", str(tmp_path)])
    assert keeplane.main() == 0
    output = capsys.readouterr().out
    assert "Use case: ci" in output and "project file" in output
    assert "Signed out" in output and "stored answers" in output


def test_a_data_class_ceiling_from_the_server_narrows_the_turn(connected, runtime, adapter, monkeypatch, tmp_path, capsys):  # noqa: F811
    server_says(connected, {"provider_caching": False, "stored_answers": False})
    project = str(uuid.uuid4())
    assert code(monkeypatch, connected, runtime, project, tmp_path, "--use-case", "ci") == 0
    assert adapter[0]["prompt_cache"] is False
    assert command(monkeypatch, connected, "caching", "show", "--project", project,
                   "--use-case", "ci", "--directory", str(tmp_path)) == 0
    output = capsys.readouterr().out
    assert "data class" in output and "Includes the server's levels" in output


def test_an_answer_the_cli_cannot_use_never_widens_and_never_stops_the_turn(  # noqa: F811
    connected, runtime, adapter, monkeypatch, tmp_path, capsys
):
    monkeypatch.setenv("KEEPLANE_ANSWER_STORE", str(tmp_path / "answers"))
    server_says(connected, {"stored_answers": "yes"})
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path,
                "--use-case", "ci", "--stored-answers") == 0
    assert "answers" not in adapter[0] and adapter[0]["prompt_cache"] is False
    error = capsys.readouterr().err
    assert "could not be read" in error and "cannot be turned on" in error


def test_an_older_server_cannot_say_a_data_class_allows_stored_answers(  # noqa: F811
    connected, runtime, adapter, monkeypatch, tmp_path, capsys
):
    # No caching-settings route (the stub's default): stored answers are not allowed.
    monkeypatch.setenv("KEEPLANE_ANSWER_STORE", str(tmp_path / "answers"))
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path,
                "--use-case", "ci", "--stored-answers") == 0
    assert "answers" not in adapter[0]
    assert "cannot be turned on" in capsys.readouterr().err
    assert not (tmp_path / "answers").exists()


def test_caching_show_names_the_repo_it_is_given(connected, monkeypatch, tmp_path, capsys):  # noqa: F811
    project = str(uuid.uuid4())
    repo = tmp_path / "elsewhere"
    repo.mkdir()
    assert command(monkeypatch, connected, "caching", "show", "--project", project,
                   "--directory", str(repo)) == 0
    assert any(row[1] == f"/api/runtime/projects/{project}/caching-settings"
               for row in connected.calls)


def test_caching_show_with_an_expired_sign_in_says_so(connected, monkeypatch, tmp_path, capsys):  # noqa: F811
    connected.status = 401
    connected.caching_status = 401
    assert command(monkeypatch, connected, "caching", "show", "--project", str(uuid.uuid4()),
                   "--directory", str(tmp_path)) == 1
    assert "sign-in has expired" in capsys.readouterr().err


def test_trimming_is_on_by_default_and_the_project_can_turn_it_off(  # noqa: F811
    connected, runtime, adapter, monkeypatch, tmp_path
):
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path) == 0
    assert adapter[0].get("trimming") is not None and adapter[0].get("tools") is not None
    adapter.clear()
    write_project(tmp_path, {"version": 1, "use_cases": {"coding": {"trimming": False}}})
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path) == 0
    assert adapter[0].get("trimming") is None and adapter[0].get("tools") is not None


def test_the_trimming_switch_and_numbers_reach_the_relay(  # noqa: F811
    connected, runtime, adapter, monkeypatch, tmp_path
):
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path) == 0
    trimming = adapter[0].get("trimming")
    assert trimming is not None and (trimming.keep, trimming.threshold, trimming.batch) == (6, 24000, 8)
    adapter.clear()
    write_project(tmp_path, {"version": 1,
                             "trimming": {"keep": 10, "characters": 50000, "batch": 16}})
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path) == 0
    trimming = adapter[0]["trimming"]
    assert (trimming.keep, trimming.threshold, trimming.batch) == (10, 50000, 16)
    adapter.clear()
    write_project(tmp_path, {"version": 1, "use_cases": {"coding": {"tool_result_cache": False}}})
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path) == 0
    assert adapter[0].get("trimming") is not None and adapter[0]["tools"].get("no_cache") is True
    adapter.clear()
    write_project(tmp_path, {"version": 1, "use_cases": {"coding": {"trimming": False, "tool_result_cache": False}}})
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path) == 0
    assert adapter[0].get("trimming") is None and adapter[0].get("tools") is None


def test_the_trim_flag_stays_valid_and_turns_trimming_on_within_what_is_allowed(  # noqa: F811
    connected, runtime, adapter, monkeypatch, tmp_path
):
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path, "--trim") == 0
    assert adapter[0].get("trimming") is not None
    adapter.clear()
    write_project(tmp_path, {"version": 1, "use_cases": {"coding": {"trimming": False}}})
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path, "--trim") == 0
    assert adapter[0].get("trimming") is not None  # the flag turns it on again
    adapter.clear()
    write_project(tmp_path, {"version": 1, "allow": {"trimming": False}})
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path, "--trim") == 0
    assert adapter[0].get("trimming") is None
    adapter.clear()
    write_project(tmp_path, {"version": 1})
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path, "--no-trim") == 0
    assert adapter[0].get("trimming") is None and adapter[0].get("tools") is None


def test_the_tool_cache_off_with_trimming_on_keeps_recall_but_not_answers(  # noqa: F811
    connected, runtime, adapter, monkeypatch, tmp_path
):
    write_project(tmp_path, {"version": 1, "use_cases": {"coding": {"tool_result_cache": False}}})
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path) == 0
    assert adapter[0].get("trimming") is not None
    tools = adapter[0]["tools"]
    assert tools.get("no_cache") is True
    # The reviewed server entry carries the flag, and the settings check accepts it.
    entry = knowledge_access.server_entry(None, None, tools["repo"], tools["results"], True)
    assert "--no-tool-cache" in entry["command"]
    assert knowledge_access.entry_is_reviewed(
        entry, None, None, tools["repo"], tools["results"], True)
    assert not knowledge_access.entry_is_reviewed(
        entry, None, None, tools["repo"], tools["results"])
    adapter.clear()
    # With the switch left on, the server keeps answers as before.
    write_project(tmp_path, {"version": 1})
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path) == 0
    assert "no_cache" not in adapter[0]["tools"]


def test_the_no_result_cache_flag_keeps_recall_but_not_answers(  # noqa: F811
    connected, runtime, adapter, monkeypatch, tmp_path
):
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path,
                "--trim", "--no-result-cache") == 0
    assert adapter[0].get("trimming") is not None
    assert adapter[0]["tools"].get("no_cache") is True
    adapter.clear()
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path) == 0
    assert "no_cache" not in adapter[0]["tools"]


def test_an_unusable_organisation_object_narrows_and_the_turn_goes_on(  # noqa: F811
    connected, runtime, adapter, monkeypatch, tmp_path, capsys
):
    server_says(connected, organisation={"turbo": True})
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path) == 0
    assert adapter[0]["prompt_cache"] is False
    assert "could not be read" in capsys.readouterr().err


def test_a_tool_server_without_the_answer_cache_keeps_recall_only(tmp_path):
    from components.cli import result_tools

    class Refused(Exception):
        pass

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "a.txt").write_text("one\n")
    results = tmp_path / "results"
    for cache_answers in (True, False):
        tools = result_tools.Tools(Refused, str(repo), str(results), cache_answers)
        assert "recall" in tools.names
        calls = []
        tools.keep("read", {"path": "a.txt"}, ("x",), lambda: calls.append(1) or "text", exact=False)
        tools.keep("read", {"path": "a.txt"}, ("x",), lambda: calls.append(1) or "text", exact=False)
        assert len(calls) == (1 if cache_answers else 2)


def test_the_context_window_from_the_server_reaches_the_relay(  # noqa: F811
    connected, runtime, adapter, monkeypatch, tmp_path
):
    from components.cli import coding, server_connection

    monkeypatch.setattr(coding, "turn_cache_adapter",
                        lambda *a: server_connection.CachingAnswer(True, "anthropic", 200000))
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path) == 0
    assert adapter[0]["context_window"] == 200000 and adapter[0]["provider_kind"] == "anthropic"
    adapter.clear()
    monkeypatch.setattr(coding, "turn_cache_adapter", lambda *a: (False, "other"))
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path) == 0
    assert adapter[0]["context_window"] is None
