"""The numbers a benchmark reads from `keeplane code`, on every way the command can end.

Cases: tests/unit/benchmark-cases.md (BM-70 to BM-75). The turn is the fakes of
test_cli_model_outage.py; the relay is the real one, told by the test how the gateway
answered. Nothing is printed, nothing sleeps, and no provider text is kept.
"""

import json
import subprocess
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from components.cli import benchmark_answers, opencode_adapter, usage_relay
from tests.unit.test_cli_model_outage import api_error, failed_turn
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


# BM-76
def test_bm_76_an_advisor_refused_before_the_executor_leaves_its_numbers(tmp_path, monkeypatch):
    seen = []

    class Gateway(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            seen.append(self.path)
            body = b'{"error":"refused"}'
            self.send_response(402)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Gateway)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    path = tmp_path / "answers.json"
    path.touch(mode=0o600)
    monkeypatch.setenv(benchmark_answers.ENV, str(path))
    monkeypatch.setattr(benchmark_answers, "_state", dict(benchmark_answers._state,
        ok=0, client=0, server=0, last=None, last_model=None, cause=None))

    class Pair:
        advisor = "advisor-model"

        def accepts(self, model):
            return False

        def begin(self, relay, directory, prompt):
            status, _ = relay.post_gateway(
                "/chat/completions", json.dumps({"model": self.advisor}).encode(), {}, 5)
            raise RuntimeError("the advisor could not answer (HTTP %d)" % status)

    binary = tmp_path / "runtime"
    binary.touch()
    monkeypatch.setattr(opencode_adapter.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(
        a[0], 0, "2.0.27", ""))
    try:
        with pytest.raises(RuntimeError):
            opencode_adapter.run(
                binary, tmp_path, "http://127.0.0.1:%d/v1" % server.server_address[1], "coder",
                "task", "kpc_" + "g" * 43, 5, pair=Pair())
    finally:
        server.shutdown()
    found = benchmark_answers.read(str(path), ("advisor-model", "coder"))
    assert (found["client"], found["last"], found["last_model"]) == (1, 402, "advisor-model")
    assert seen == ["/v1/chat/completions"]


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
