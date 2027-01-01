"""The numbers a benchmark reads from `keeplane code`, on every way the command can end.

Cases: tests/unit/benchmark-cases.md (BM-70 to BM-75, BM-100 to BM-103, BM-109 to BM-113, BM-115). The turn is the fakes of
test_cli_model_outage.py; the relay is the real one, told by the test how the gateway
answered. Nothing is printed, nothing sleeps, and no provider text is kept.
"""

import json
import subprocess
import uuid

import pytest

from components.cli import (
    benchmark_answers,
    coding,
    keeplane,
    opencode_adapter,
    server_connection,
    settings_file,
    usage_relay,
)
from components.cli.credential_profile import ProfileError
from tests.unit.test_cli_model_outage import NOT_INSTALLED, api_error, failed_turn
from tests.unit.test_cli_project_profile import (  # noqa: F401
    code,
    connected,
    runtime,
)


@pytest.fixture
def answers_file(tmp_path, monkeypatch):
    path = tmp_path / "answers" / "answers.json"
    path.parent.mkdir()
    path.touch(mode=0o600)  # the benchmark makes the file; the turn only rewrites it
    monkeypatch.setenv(benchmark_answers.ENV, str(path))
    monkeypatch.setattr(benchmark_answers, "_state", dict(benchmark_answers._state,
        ok=0, client=0, server=0, last=None, last_model=None, cause=None))
    return path


@pytest.fixture
def relays(monkeypatch):
    """Every relay a turn builds, so a test can say how the gateway answered it."""
    made = []
    original = usage_relay.Relay.__init__

    def init(self, *args, **kwargs):
        original(self, *args, **kwargs)
        made.append(self)

    monkeypatch.setattr(usage_relay.Relay, "__init__", init)
    return made


def answered_with(monkeypatch, turns, relays, status, event=None, raises=None):
    """A turn whose relay saw one answer with ``status``, then ended as told."""

    def turn(command, **options):
        turns[1].append((command, options))
        relays[-1].note_answer(status, "coder")
        if raises is not None:
            raise raises
        stdout = "" if event is None else json.dumps(event) + "\n"
        return subprocess.CompletedProcess(command, 0 if event is None else 1, stdout, "")

    monkeypatch.setattr(opencode_adapter, "coding_turn", turn)


def written(path):
    return benchmark_answers.read(str(path), ("coder",))


# BM-70
def test_bm_70_a_finished_turn_leaves_its_numbers_and_prints_nothing(
    connected, runtime, relays, monkeypatch, tmp_path, capsys, answers_file  # noqa: F811
):
    answered_with(monkeypatch, runtime, relays, 200)
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path) == 0
    assert written(answers_file) == {
        "ok": 1, "client": 0, "server": 0, "last": 200, "last_model": "coder", "cause": None}
    output = capsys.readouterr()
    assert "Provider answers" not in output.out + output.err


# BM-71
def test_bm_71_without_the_variable_nothing_is_written(
    connected, runtime, relays, monkeypatch, tmp_path, capsys  # noqa: F811
):
    monkeypatch.delenv(benchmark_answers.ENV, raising=False)
    answered_with(monkeypatch, runtime, relays, 402)
    code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path)
    assert list(tmp_path.glob("**/answers*.json")) == []


# BM-72
def test_bm_72_a_refused_turn_leaves_the_status_of_the_last_answer(
    connected, runtime, relays, monkeypatch, tmp_path, answers_file  # noqa: F811
):
    answered_with(monkeypatch, runtime, relays, 402, event=api_error(402, "Payment Required"))
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path) == 1
    found = written(answers_file)
    assert (found["client"], found["last"], found["cause"]) == (1, 402, None)


# BM-73
def test_bm_73_a_turn_that_runs_out_of_time_still_leaves_its_numbers(
    connected, runtime, relays, monkeypatch, tmp_path, answers_file  # noqa: F811
):
    answered_with(monkeypatch, runtime, relays, 429,
                  raises=subprocess.TimeoutExpired("runtime", 1, output=b"", stderr=b""))
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path) == 124
    assert written(answers_file)["last"] == 429


# BM-74
def test_bm_74_an_expired_keeplane_sign_in_is_named_apart_from_the_provider(
    connected, runtime, relays, monkeypatch, tmp_path, answers_file  # noqa: F811
):
    answered_with(monkeypatch, runtime, relays, 401, event=api_error(401, "Unauthorized"))
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path) == 1
    found = written(answers_file)
    assert (found["last"], found["cause"]) == (401, "sign_in")
    assert benchmark_run_reason(found) == ("the Keeplane sign-in expired", "sign_in", None, None)


def benchmark_run_reason(found):
    from components.cli import benchmark_run

    return benchmark_run.refusal_of(found)


# BM-75
def test_bm_75_a_model_keeplane_does_not_allow_is_named_apart_from_the_provider(
    connected, runtime, relays, monkeypatch, tmp_path, answers_file  # noqa: F811
):
    connected.model_ids = ["general"]  # the requested model is not allowed
    failed_turn(monkeypatch, runtime, api_error(403))
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path) == 1
    found = written(answers_file)
    assert found["cause"] == "not_allowed" and runtime[1] == []
    assert benchmark_run_reason(found)[1] == "not_allowed"


# BM-111
@pytest.mark.parametrize("event", [
    api_error(403, NOT_INSTALLED),
    {"type": "error", "error": {"data": {
        "message": "Forbidden", "statusCode": 403,
        "responseBody": json.dumps({"error": NOT_INSTALLED})}}},
], ids=["message", "body"])
def test_bm_111_a_model_not_set_up_for_use_is_named_as_keeplanes_refusal(
    connected, runtime, relays, monkeypatch, tmp_path, answers_file, event  # noqa: F811
):
    answered_with(monkeypatch, runtime, relays, 403, event=event)
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path) == 1
    found = written(answers_file)
    assert (found["last"], found["cause"]) == (403, "not_installed")
    assert benchmark_run_reason(found) == (
        "the model is not set up for use right now", "not_installed", None, None)


# BM-112
def test_bm_112_a_providers_403_stays_the_providers(
    connected, runtime, relays, monkeypatch, tmp_path, answers_file  # noqa: F811
):
    answered_with(monkeypatch, runtime, relays, 403, event=api_error(403, "Forbidden"))
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path) == 1
    found = written(answers_file)
    assert found["cause"] is None
    assert benchmark_run_reason(found) == (
        "provider refused the request (HTTP 403)", "provider", 403, "coder")


# BM-113
@pytest.mark.parametrize("events", [
    [api_error(403, "The request failed: " + NOT_INSTALLED)],
    [{"type": "text", "part": {"type": "text", "text": NOT_INSTALLED, "statusCode": 403,
                               "message": NOT_INSTALLED}},
     api_error(403, "Forbidden")],
    [{"type": "tool_use", "part": {"type": "tool", "tool": "read", "state": {
        "status": "error", "statusCode": 403, "message": NOT_INSTALLED,
        "output": json.dumps(api_error(403, NOT_INSTALLED))}}},
     api_error(403, "Forbidden")],
], ids=["quoted", "model-output", "repository-file"])
def test_bm_113_the_words_alone_do_not_make_it_keeplanes_refusal(
    connected, runtime, relays, monkeypatch, tmp_path, answers_file, events  # noqa: F811
):
    def turn(command, **options):
        runtime[1].append((command, options))
        relays[-1].note_answer(403, "coder")
        stdout = "".join(json.dumps(event) + "\n" for event in events)
        return subprocess.CompletedProcess(command, 1, stdout, NOT_INSTALLED)

    monkeypatch.setattr(opencode_adapter, "coding_turn", turn)
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path) == 1
    found = written(answers_file)
    assert found["cause"] is None
    assert benchmark_run_reason(found)[1] == "provider"


# BM-115
@pytest.mark.parametrize("last,expected", [
    (200, None),
    (500, None),
    (429, ("provider refused the request (HTTP 429)", "provider", 429, "coder")),
    (403, ("the model is not set up for use right now", "not_installed", None, None)),
])
def test_bm_115_the_cause_counts_only_when_the_last_answer_was_403(last, expected):
    found = {"cause": "not_installed", "last": last, "last_model": "coder"}
    assert benchmark_run_reason(found) == expected


# BM-77
def test_bm_77_a_file_the_task_wrote_first_is_replaced_not_trusted(
    connected, runtime, relays, monkeypatch, tmp_path, answers_file  # noqa: F811
):
    forged = {"ok": 0, "client": 9, "server": 0, "last": 402, "last_model": "coder",
              "cause": "sign_in", "mark": None}
    answers_file.write_text(json.dumps(forged))
    answered_with(monkeypatch, runtime, relays, 200)
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path) == 0
    found = written(answers_file)
    assert (found["cause"], found["last"], found["client"]) == (None, 200, 0)


# BM-78
def test_bm_78_a_file_that_cannot_be_written_is_emptied_so_it_reads_as_unknown(
    tmp_path, monkeypatch, answers_file  # noqa: F811
):
    answers_file.write_text(json.dumps({"ok": 0, "client": 9, "server": 0, "last": 402,
                                        "last_model": None, "cause": "sign_in"}))
    answers_file.chmod(0o400)
    benchmark_answers.write({"2xx": 1, "4xx": 0, "5xx": 0}, 200, None)
    answers_file.chmod(0o600)
    # A root-run test may write through the mode; either way it never reads as the forgery.
    found = benchmark_answers.read(str(answers_file))
    assert found is None or (found["cause"], found["last"]) == (None, 200)


# BM-79
def test_bm_79_a_folder_or_file_that_is_not_as_the_benchmark_left_it_is_unknown(
    tmp_path, monkeypatch, answers_file  # noqa: F811
):
    import os

    monkeypatch.setenv(benchmark_answers.MARK_ENV, "m1")
    benchmark_answers.write({"2xx": 0, "4xx": 1, "5xx": 0}, 402, "coder")
    me = os.geteuid()
    args = dict(folder_owner=me, file_owner=me, mark="m1")
    assert benchmark_answers.read(str(answers_file), ("coder",), **args)["last"] == 402
    # The marker must be echoed.
    assert benchmark_answers.read(str(answers_file), ("coder",), **{**args, "mark": "other"}) is None
    # A folder that others can write to, or one owned by someone else, is not trusted.
    answers_file.parent.chmod(0o777)
    assert benchmark_answers.read(str(answers_file), ("coder",), **args) is None
    answers_file.parent.chmod(0o755)
    assert benchmark_answers.read(str(answers_file), ("coder",), **{**args, "folder_owner": me + 1}) is None
    # A file owned by someone else, or with another link, is not trusted.
    assert benchmark_answers.read(str(answers_file), ("coder",), **{**args, "file_owner": me + 1}) is None
    os.link(answers_file, tmp_path / "second")
    assert benchmark_answers.read(str(answers_file), ("coder",), **args) is None


# BM-80
def test_bm_80_a_forged_read_only_file_is_replaced_by_the_relay_s_numbers(
    tmp_path, monkeypatch, answers_file  # noqa: F811
):
    answers_file.write_text(json.dumps({"ok": 0, "client": 9, "server": 0, "last": 402,
                                        "last_model": None, "cause": "sign_in", "mark": None}))
    answers_file.chmod(0o400)
    benchmark_answers.write({"2xx": 1, "4xx": 0, "5xx": 0}, 200, None)
    found = benchmark_answers.read(str(answers_file))
    assert found is not None and (found["cause"], found["last"]) == (None, 200)


# BM-81
@pytest.mark.parametrize("mode", [0o400, 0o640, 0o666, 0o700])
def test_bm_81_a_file_with_another_mode_reads_as_unknown(answers_file, mode):  # noqa: F811
    benchmark_answers.write({"2xx": 1, "4xx": 0, "5xx": 0}, 200, None)
    assert benchmark_answers.read(str(answers_file)) is not None
    answers_file.chmod(mode)
    assert benchmark_answers.read(str(answers_file)) is None


NOTHING = {"ok": 0, "client": 0, "server": 0, "last": None, "last_model": None}


def machine_settings(monkeypatch, tmp_path):
    (tmp_path / "opencode.json").write_text("{}")
    monkeypatch.setattr(opencode_adapter, "machine_settings_paths",
                        lambda: [str(tmp_path / "opencode.json")])


# BM-100
def test_bm_100_a_refusal_before_the_relay_says_no_request_was_made(
    connected, runtime, relays, monkeypatch, tmp_path, capsys, answers_file  # noqa: F811
):
    machine_settings(monkeypatch, tmp_path)
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path) == 1
    assert written(answers_file) == {**NOTHING, "cause": "no_request",
                                     "reason": "machine_settings"}
    assert str(tmp_path) not in answers_file.read_text()
    assert relays == [] and runtime[1] == []
    assert "Keeplane does not run beside" in capsys.readouterr().err


# BM-101
def test_bm_101_a_crash_before_the_relay_has_its_own_cause_and_keeps_no_words(
    connected, runtime, relays, monkeypatch, tmp_path, answers_file  # noqa: F811
):
    def crash():
        raise RuntimeError("made-up-exception-text")

    monkeypatch.setattr(opencode_adapter, "refuse_machine_settings", crash)
    with pytest.raises(RuntimeError):
        code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path)
    assert written(answers_file) == {**NOTHING, "cause": "no_request_crash"}
    assert "made-up" not in answers_file.read_text()


# BM-102
def test_bm_102_once_the_relay_has_started_no_end_says_no_request(
    connected, runtime, relays, monkeypatch, tmp_path, answers_file  # noqa: F811
):
    answered_with(monkeypatch, runtime, relays, 200, raises=RuntimeError("after the relay"))
    with pytest.raises(RuntimeError):
        code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path)
    assert written(answers_file)["cause"] is None
    # The next command in the same process starts with no relay again.
    machine_settings(monkeypatch, tmp_path)
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path) == 1
    assert written(answers_file)["cause"] == "no_request"
    assert written(answers_file)["reason"] == "machine_settings"


# BM-103
def test_bm_103_a_file_that_cannot_be_written_stays_unknown(
    connected, runtime, relays, monkeypatch, tmp_path, answers_file  # noqa: F811
):
    machine_settings(monkeypatch, tmp_path)
    real = benchmark_answers.os.open

    def refused(path, flags, *args, **kwargs):
        if str(path) == str(answers_file) and flags & benchmark_answers.os.O_WRONLY:
            raise PermissionError("made up")
        return real(path, flags, *args, **kwargs)

    monkeypatch.setattr(benchmark_answers.os, "open", refused)
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path) == 1
    assert written(answers_file) is None


SECRET_LIKE = "sk-made-up-0000000000"


# BM-109
@pytest.mark.parametrize("content", [
    {SECRET_LIKE: 1}, {"version": 1, SECRET_LIKE: True}, "not json " + SECRET_LIKE])
def test_bm_109_a_repository_s_words_and_paths_reach_no_report(
    connected, runtime, relays, monkeypatch, tmp_path, capsys, answers_file, content  # noqa: F811
):
    from components.cli import benchmark_report, benchmark_run

    folder = tmp_path / "repo" / ".keeplane"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "caching.json").write_text(
        content if isinstance(content, str) else json.dumps(content))
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path / "repo") == 1
    printed = capsys.readouterr().err
    found = written(answers_file)
    assert (found["cause"], found["reason"]) == ("no_request", "project_settings")
    words = benchmark_run.no_request_reason(found)
    row = {"not_run": words}
    for text in (answers_file.read_text(), words,
                 benchmark_report.not_run_reasons({"tasks": [row]})):
        assert SECRET_LIKE not in text and str(tmp_path) not in text
    assert printed  # the developer's own screen still says what is wrong


# BM-110
@pytest.mark.parametrize("error, reason", [
    (ProfileError("/a/path"), "signed_out"),
    (settings_file.SettingsError("/a/path"), "project_settings"),
    (server_connection.Unreachable("/a/path"), "server_unreachable"),
    (coding.unstarted("no_model", "/a/path"), "no_model"),
    (server_connection.ConnectionError("/a/path"), "other")])
def test_bm_110_a_refusal_s_code_comes_from_its_kind_never_its_words(error, reason):
    assert keeplane.refusal_code(error) == reason
    assert reason in benchmark_answers.NO_REQUEST_REASONS
