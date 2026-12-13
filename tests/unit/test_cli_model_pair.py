"""An executor model with an advisor model (ADR 035 section 5, task 017-05).

Cases: tests/unit/cli-model-pair-cases.md (PR-01 to PR-24). A stand-in gateway answers
for both models; the runtime is played by the tests, which send the executor's requests
to the turn's relay as the runtime would.
"""

import http.client
import json
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest

from components.cli import coding, model_pair, usage, usage_relay
from components.cli.server_connection import ConnectionError, SignInExpired
from tests.unit import test_cli_project_profile as profile_tests

GRANT = "kpc_" + "g" * 43
TOKEN = "runtime-token"
EXECUTOR, ADVISOR = "cheap-coder", "strong-advisor"
PROJECT = str(uuid.uuid4())
fake_runtime = profile_tests.runtime
connected = profile_tests.connected


class Gateway(BaseHTTPRequestHandler):
    """Answers the executor with a line and the advisor with ``advice``."""

    protocol_version = "HTTP/1.1"
    seen = []
    advisor_status = 200
    advice = "Check the parser first."
    advisor_extra = {}

    def log_message(self, *args):
        pass

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        data = json.loads(body)
        type(self).seen.append({"headers": dict(self.headers), "body": data, "raw": body})
        if data["model"] == ADVISOR:
            status = type(self).advisor_status
            message = {"role": "assistant", "content": type(self).advice,
                       **type(self).advisor_extra}
            answer = {"choices": [{"message": message}],
                      "usage": {"prompt_tokens": 50, "completion_tokens": 20}}
        else:
            status = 200
            answer = {"choices": [{"message": {"role": "assistant", "content": "ok"}}],
                      "usage": {"prompt_tokens": 100, "completion_tokens": 10}}
        payload = json.dumps(answer).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


@pytest.fixture
def gateway():
    Gateway.seen, Gateway.advisor_status = [], 200
    Gateway.advice, Gateway.advisor_extra = "Check the parser first.", {}
    server = ThreadingHTTPServer(("127.0.0.1", 0), Gateway)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield SimpleNamespace(url=f"http://127.0.0.1:{server.server_port}/v1")
    server.shutdown()
    server.server_close()
    thread.join(timeout=5)


def advisor_requests():
    return [row for row in Gateway.seen if row["body"]["model"] == ADVISOR]


def executor_requests():
    return [row for row in Gateway.seen if row["body"]["model"] == EXECUTOR]


def make_turn(limit=4, note=None):
    return model_pair.Turn(model_pair.Pair("duo", EXECUTOR, ADVISOR, limit, note), PROJECT)


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "parser.py").write_text("x = 1\n")
    (tmp_path / "README.md").write_text("hello\n")
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "config").write_text("secret")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "left-pad.js").write_text("")
    return tmp_path


@pytest.fixture
def started(gateway, folder):
    """A relay with a pair turn whose plan has been asked, and the prompt it made."""
    turn = make_turn()
    with usage_relay.Relay(gateway.url, grant=GRANT, token=TOKEN, pair=turn) as relay:
        prompt = turn.begin(relay, folder, "Fix the parser so the tests pass.")
        yield SimpleNamespace(relay=relay, turn=turn, prompt=prompt)


def counted(relay):
    """The relay's counts once every answer still on its way has been counted."""
    relay.close()
    return relay.usage()


def post(relay, body, model=EXECUTOR, token=TOKEN):
    url = urlsplit(relay.url)
    connection = http.client.HTTPConnection(url.hostname, url.port, timeout=10)
    payload = json.dumps({"model": model, "stream": False, **body}).encode()
    connection.request(
        "POST", url.path + "/chat/completions", payload,
        {"Authorization": "Bearer " + token, "Content-Type": "application/json",
         "X-Keeplane-Project-ID": PROJECT},
    )
    answer = connection.getresponse()
    data = answer.read()
    connection.close()
    return answer.status, data


def call_message(call_id, name, arguments):
    return {"role": "assistant", "content": None, "tool_calls": [{
        "id": call_id, "type": "function",
        "function": {"name": name, "arguments": json.dumps(arguments)}}]}


def result(call_id, text, **extra):
    return {"role": "tool", "tool_call_id": call_id, "content": text, **extra}


def shell_fail(call_id, command="pytest -q", code=1):
    return [call_message(call_id, "bash", {"command": command}),
            result(call_id, "1 failed\nExited with code %d" % code)]


def shell_pass(call_id, command="pytest -q"):
    return [call_message(call_id, "bash", {"command": command}),
            result(call_id, "all passed\nExited with code 0")]


def start_messages(prompt):
    return [{"role": "system", "content": "You are a coding assistant."},
            {"role": "user", "content": prompt}]


# PR-01 A pair: the executor runs, and the advisor is asked once for a plan at the
# start, given the task and the files (not hidden or dependency folders). The plan goes
# on the executor's first message marked as advice, cut to 300 words, with `{env:` and
# `{file:` made safe.
def test_pr_01_the_advisor_is_asked_for_a_plan(gateway, folder):
    Gateway.advice = ("word " * 400) + "{env:SECRET} {file:/etc/passwd}"
    turn = make_turn()
    with usage_relay.Relay(gateway.url, grant=GRANT, token=TOKEN, pair=turn) as relay:
        prompt = turn.begin(relay, folder, "Fix the parser.")
    [asked] = advisor_requests()
    sent = asked["body"]
    assert sent["messages"][1]["role"] == "user"
    text = sent["messages"][1]["content"]
    assert "Fix the parser." in text and "src/parser.py" in text and "README.md" in text
    assert ".git" not in text and "left-pad" not in text
    assert "At most 300 words" in text
    assert asked["headers"]["Authorization"] == "Bearer " + GRANT
    assert asked["headers"]["X-Keeplane-Project-ID"] == PROJECT
    assert prompt.startswith("Fix the parser.\n\n" + model_pair.HEADING + "\n")
    plan = prompt.split(model_pair.HEADING + "\n", 1)[1]
    assert len(plan.split()) <= 300 and "{env:" not in plan and "{file:" not in plan
    assert turn.summary()["asked"] == 1


# PR-02 The advisor never edits: its request has no tools and no tool_choice, is not
# streamed, and only the text of its answer is kept.
def test_pr_02_advisor_requests_carry_no_tools(gateway, folder):
    Gateway.advisor_extra = {"tool_calls": [{"id": "x", "type": "function", "function": {
        "name": "edit", "arguments": "{}"}}]}
    turn = make_turn()
    with usage_relay.Relay(gateway.url, grant=GRANT, token=TOKEN, pair=turn) as relay:
        prompt = turn.begin(relay, folder, "Fix it.")
    sent = advisor_requests()[0]["body"]
    assert set(sent) == {"model", "messages", "stream"} and sent["stream"] is False
    assert "edit" not in prompt and Gateway.advice in prompt


# PR-03 A request for the advisor that reaches the relay from the runtime has any tools
# taken out; a model that is not in the pair is refused and nothing is sent on.
def test_pr_03_the_grant_covers_the_pair_only(started):
    before = len(Gateway.seen)
    status, _ = post(started.relay, {"messages": start_messages("x"), "tools": [
        {"type": "function", "function": {"name": "edit"}}], "tool_choice": "auto"},
        model=ADVISOR)
    assert status == 200
    sent = Gateway.seen[before]["body"]
    assert "tools" not in sent and "tool_choice" not in sent
    status, _ = post(started.relay, {"messages": start_messages("x")}, model="another")
    assert status == 403
    status, _ = post(started.relay, {"messages": start_messages("x")}, model=EXECUTOR,
                     token="wrong")
    assert status == 403
    assert len(Gateway.seen) == before + 1


# PR-04 Stuck: the same call failing twice in a row. The advisor is asked first, and its
# answer rides on the executor's next request, marked as advice.
def test_pr_04_stuck_asks_the_advisor_first(started):
    messages = start_messages(started.prompt) + shell_fail("c1") + shell_fail("c2")
    asked_before = len(advisor_requests())
    status, _ = post(started.relay, {"messages": messages})
    assert status == 200
    assert len(advisor_requests()) == asked_before + 1
    # The advisor's question was sent before the executor's request.
    kinds = [row["body"]["model"] for row in Gateway.seen]
    assert kinds[-2:] == [ADVISOR, EXECUTOR]
    question = advisor_requests()[-1]["body"]["messages"][1]["content"]
    assert "Fix the parser" in question and "pytest -q" in question
    assert "failed twice in a row" in question and "failed: 1 failed" in question
    assert "tools" not in advisor_requests()[-1]["body"]
    sent = executor_requests()[-1]["body"]["messages"]
    assert len(sent) == len(messages) + 1
    assert sent[-1] == {"role": "user", "content": model_pair.HEADING + "\n"
                        + "Check the parser first."}
    assert sent[:-1] == messages


# PR-05 Only repeated identical failures count: different arguments, a failure then a
# success, one failure, or a different tool in between with the same arguments do not.
@pytest.mark.parametrize("history", [
    shell_fail("c1") + shell_fail("c2", command="pytest -q tests/a.py"),
    shell_fail("c1") + shell_pass("c2"),
    shell_fail("c1") + shell_pass("c2") + shell_fail("c3"),
    shell_fail("c1"),
    shell_pass("c1") + shell_pass("c2"),
    shell_fail("c1", code=0) + shell_fail("c2", code=0),
    [call_message("c1", "read", {"path": "a"}), result("c1", "text"),
     call_message("c2", "read", {"path": "a"}), result("c2", "text")],
])
def test_pr_05_no_stuck_without_repeated_identical_failures(started, history):
    before = len(advisor_requests())
    post(started.relay, {"messages": start_messages(started.prompt) + history})
    assert len(advisor_requests()) == before
    sent = executor_requests()[-1]["body"]["messages"]
    assert not any(model_pair.HEADING in str(m.get("content")) for m in sent[2:])


# PR-06 What a failed call is: an error flag on the result, a result that starts with
# `Error:`, or a shell command with a non-zero exit status; nothing else.
@pytest.mark.parametrize("tool,message,expected", [
    ("edit", {"content": "ok", "is_error": True}, True),
    ("edit", {"content": "ok", "isError": True}, True),
    ("edit", {"content": "ok", "status": "error"}, True),
    ("edit", {"content": [{"type": "tool-error", "text": "no"}]}, True),
    ("edit", {"content": "Error: file not found"}, True),
    ("edit", {"content": "the Error: is later"}, False),
    ("bash", {"content": "boom\nExited with code 2"}, True),
    ("bash", {"content": "Command exited with code 127"}, True),
    ("bash", {"content": "<exit_code>1</exit_code>"}, True),
    ("bash", {"content": '{"exit": 3, "output": ""}'}, True),
    ("bash", {"content": "fine\nExited with code 0"}, False),
    ("bash", {"content": "echo exit 1"}, False),
    ("bash", {"content": "see the exit codes below"}, False),
    ("read", {"content": "exit code 2"}, False),
    ("bash", {"content": "failed once\nExited with code 1\nthen\nExited with code 0"}, False),
])
def test_pr_06_a_failed_call(tool, message, expected):
    assert model_pair.failed(tool, {"role": "tool", **message}) is expected


# PR-07 Each distinct stuck point asks once: more failures of the same call do not ask
# again; the same call failing twice again after it worked is a new point.
def test_pr_07_each_stuck_point_once(started):
    base = start_messages(started.prompt)
    first = base + shell_fail("c1") + shell_fail("c2")
    post(started.relay, {"messages": first})
    assert len(advisor_requests()) == 2  # the plan and this point
    third = first + shell_fail("c3")
    post(started.relay, {"messages": third})
    post(started.relay, {"messages": third})
    assert len(advisor_requests()) == 2
    again = third + shell_pass("c4") + shell_fail("c5") + shell_fail("c6")
    post(started.relay, {"messages": again})
    assert len(advisor_requests()) == 3
    assert started.turn.summary()["asked"] == 3


# PR-08 The same test command failing twice counts even with an edit between the runs.
def test_pr_08_a_repeated_test_command(started):
    history = (shell_fail("c1") + [call_message("e1", "edit", {"file": "a"}),
                                   result("e1", "done")] + shell_fail("c2"))
    post(started.relay, {"messages": start_messages(started.prompt) + history})
    assert len(advisor_requests()) == 2


# PR-09 The advice is kept and added again, in the same place, to every later request of
# the turn: the start of the conversation is the same each time.
def test_pr_09_advice_stays_in_place(started):
    base = start_messages(started.prompt)
    first = base + shell_fail("c1") + shell_fail("c2")
    post(started.relay, {"messages": first})
    later = first + [call_message("c3", "read", {"path": "p.py"}), result("c3", "text"),
                     call_message("c4", "edit", {"file": "p.py"}), result("c4", "done")]
    post(started.relay, {"messages": later})
    sent = executor_requests()[-1]["body"]["messages"]
    advice = {"role": "user", "content": model_pair.HEADING + "\nCheck the parser first."}
    assert sent[: len(first)] == first
    assert sent[len(first)] == advice
    assert sent[len(first) + 1:] == later[len(first):]
    # The advisor is not asked again for the same point.
    assert len(advisor_requests()) == 2


# PR-10 Advice never goes between an assistant message's tool calls and their results,
# and a request that is shorter than the place keeps it last.
def test_pr_10_advice_placement():
    items = [(2, "advice")]
    note = {"role": "user", "content": model_pair.HEADING + "\nadvice"}
    first = [{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"}]
    assert model_pair.with_advice(first, items) == first + [note]
    calls = first + [call_message("x", "read", {}), result("x", "r")]
    assert model_pair.with_advice(calls, items) == first + [note] + calls[2:]
    split = [{"role": "user", "content": "a"}, call_message("x", "read", {}),
             result("x", "r")]
    assert model_pair.with_advice(split, [(2, "advice")]) == split + [note]
    assert model_pair.with_advice(first[:1], items) == first[:1] + [note]


# PR-11 The limit: the plan counts. At the limit the executor carries on alone, the
# advisor is not asked, and the turn report says the limit was reached.
def test_pr_11_the_limit(gateway, folder):
    turn = make_turn(limit=2)
    with usage_relay.Relay(gateway.url, grant=GRANT, token=TOKEN, pair=turn) as relay:
        prompt = turn.begin(relay, folder, "Fix it.")
        base = start_messages(prompt)
        one = base + shell_fail("c1") + shell_fail("c2")
        post(relay, {"messages": one})
        two = one + shell_pass("c3") + shell_fail("c4", command="make") \
            + shell_fail("c5", command="make")
        status, _ = post(relay, {"messages": two})
        assert status == 200
        sent = executor_requests()[-1]["body"]["messages"]
    assert len(advisor_requests()) == 2
    assert sum(model_pair.HEADING in str(m.get("content")) for m in sent[2:]) == 1
    summary = turn.summary()
    assert (summary["asked"], summary["limit"], summary["limit_reached"]) == (2, 2, True)
    assert summary["skipped"] == 1
    text = model_pair.report(summary, counted(relay))
    assert "The advice limit was reached, so the executor carried on alone." in text
    assert "asked 2 of 2 times" in text


# PR-12 An advisor that fails in the middle of the task: the executor's request goes on
# as it was, the failed ask counts, and it is not tried again for that point.
def test_pr_12_the_advisor_fails_midway(started):
    Gateway.advisor_status = 503
    messages = start_messages(started.prompt) + shell_fail("c1") + shell_fail("c2")
    status, _ = post(started.relay, {"messages": messages})
    assert status == 200
    assert executor_requests()[-1]["body"]["messages"] == messages
    post(started.relay, {"messages": messages})
    assert len(advisor_requests()) == 2
    summary = started.turn.summary()
    assert summary["failed"] == 1 and summary["asked"] == 2
    assert "1 advice request gave no answer" in model_pair.report(
        summary, counted(started.relay))


# PR-13 If the plan can't be had the task is not started, with the reason: a refusal,
# an unreachable advisor, an empty answer, and an expired sign-in.
@pytest.mark.parametrize("status,words", [
    (403, "HTTP 403"), (500, "HTTP 500"), (200, "gave no answer")])
def test_pr_13_no_plan_no_task(gateway, folder, status, words):
    Gateway.advisor_status = status
    if status == 200:
        Gateway.advice = "  "
    turn = make_turn()
    with usage_relay.Relay(gateway.url, grant=GRANT, token=TOKEN, pair=turn) as relay:
        with pytest.raises(model_pair.AdvisorUnavailable) as error:
            turn.begin(relay, folder, "Fix it.")
    assert words in str(error.value) and "nothing was sent to the executor" in str(error.value)
    assert ADVISOR in str(error.value) and GRANT not in str(error.value)
    assert executor_requests() == []


def test_pr_13_expired_sign_in_and_unreachable(gateway, folder):
    Gateway.advisor_status = 401
    turn = make_turn()
    with usage_relay.Relay(gateway.url, grant=GRANT, token=TOKEN, pair=turn) as relay:
        with pytest.raises(SignInExpired):
            turn.begin(relay, folder, "Fix it.")
    with usage_relay.Relay("http://127.0.0.1:9/v1", grant=GRANT, token=TOKEN,
                           pair=make_turn()) as relay:
        with pytest.raises(model_pair.AdvisorUnavailable) as error:
            relay.pair.begin(relay, folder, "Fix it.")
    assert "could not reach the advisor" in str(error.value)


# PR-14 The plan's request is bounded: a long task and a big folder are cut to a budget.
def test_pr_14_the_plan_request_is_cut(gateway, tmp_path):
    for number in range(900):
        (tmp_path / ("file-%04d-%s.txt" % (number, "x" * 30))).write_text("")
    turn = make_turn()
    with usage_relay.Relay(gateway.url, grant=GRANT, token=TOKEN, pair=turn) as relay:
        turn.begin(relay, tmp_path, "t" * 50000)
    text = advisor_requests()[0]["body"]["messages"][1]["content"]
    assert len(text) < model_pair.TASK_BUDGET + model_pair.FILES_BUDGET + 1000
    assert "[more files not shown]" in text and "[cut]" in text


# PR-15 The stuck question is at most 12,000 characters, oldest steps cut first.
def test_pr_15_the_stuck_question_is_cut(started):
    filler = []
    for number in range(40):
        name = "f%d" % number
        filler += [call_message(name, "read", {"path": "file%d" % number}),
                   result(name, "data %d " % number + "z" * 5000)]
    messages = start_messages(started.prompt) + filler + shell_fail("c1") + shell_fail("c2")
    post(started.relay, {"messages": messages})
    question = advisor_requests()[-1]["body"]["messages"][1]["content"]
    assert len(question) <= model_pair.REQUEST_BUDGET
    assert "[earlier steps cut]" in question
    assert "data 39" in question and "data 0 " not in question
    assert question.index("Exited with code 1") > 0


# PR-16 A second conversation shares the relay and the executor model but is kept
# apart: its failures are not added to the main one's, and its advice goes only
# to it.
def test_pr_16_conversations_are_separate(started):
    main = start_messages(started.prompt)
    other = [{"role": "system", "content": "You are a helper."},
             {"role": "user", "content": "Look for the bug in the parser."}]
    post(started.relay, {"messages": main + shell_fail("c1")})
    post(started.relay, {"messages": other + shell_fail("d1")})
    assert len(advisor_requests()) == 1  # only the plan: one failure in each
    post(started.relay, {"messages": other + shell_fail("d1") + shell_fail("d2")})
    assert len(advisor_requests()) == 2
    post(started.relay, {"messages": main + shell_fail("c1")})
    sent = executor_requests()[-1]["body"]["messages"]
    assert sent == main + shell_fail("c1")
    question = advisor_requests()[-1]["body"]["messages"][1]["content"]
    assert "Look for the bug in the parser." in question and "(none)" in question


# PR-17 Usage shows both: the relay counts each model's tokens, and the report to the
# server has one line for each, with the model's own provider kind.
def test_pr_17_usage_shows_both(started, monkeypatch):
    post(started.relay, {"messages": start_messages(started.prompt)})
    rows = counted(started.relay)
    assert rows[EXECUTOR]["input_tokens"] == 100 and rows[EXECUTOR]["output_tokens"] == 10
    assert rows[ADVISOR]["input_tokens"] == 50 and rows[ADVISOR]["output_tokens"] == 20
    sent = []
    monkeypatch.setattr(usage, "request", lambda *a, **k: sent.append(k["payload"]) or b"")
    warning = usage.report_turn("http://server", PROJECT, "token", rows,
                                provider_kind={EXECUTOR: "openai_compatible",
                                               ADVISOR: "anthropic"})
    assert warning == ""
    assert {row["model"]: row["provider_kind"] for row in sent} == {
        EXECUTOR: "openai_compatible", ADVISOR: "anthropic"}
    assert {row["model"]: row["input_tokens"] for row in sent} == {EXECUTOR: 100, ADVISOR: 50}


def test_pr_17_the_turn_report_names_the_roles(started):
    post(started.relay, {"messages": start_messages(started.prompt)})
    text = model_pair.report(started.turn.summary(), counted(started.relay))
    assert text.splitlines()[0] == "Pair duo:"
    assert "  executor %s: 100 tokens in, 10 out in 1 request" % EXECUTOR in text
    assert "  advisor  %s: 50 tokens in, 20 out in 1 request" % ADVISOR in text
    assert "Advice was asked 1 of 4 times, the plan included." in text
    assert "limit was reached" not in text


# PR-18 The advisor's row never carries a trimming mode.
def test_pr_18_no_trim_mode_for_the_advisor(gateway, folder, tmp_path):
    from components.cli import result_cache, result_trim

    settings = result_trim.Settings(result_cache.Cache(tmp_path / "cache"), str(tmp_path))
    turn = make_turn()
    with usage_relay.Relay(gateway.url, grant=GRANT, token=TOKEN, pair=turn,
                           trimming=settings) as relay:
        prompt = turn.begin(relay, folder, "Fix it.")
        post(relay, {"messages": start_messages(prompt)})
        rows = counted(relay)
    assert "trim_mode" in rows[EXECUTOR] and "trim_mode" not in rows[ADVISOR]


# PR-19 Advice is added before trimming, so trimming still works on the same request.
def test_pr_19_advice_and_trimming_together(gateway, folder, tmp_path):
    from components.cli import result_cache, result_trim

    settings = result_trim.Settings(result_cache.Cache(tmp_path / "cache"), str(tmp_path),
                                    keep=2, threshold=100, batch=2)
    turn = make_turn()
    with usage_relay.Relay(gateway.url, grant=GRANT, token=TOKEN, pair=turn,
                           trimming=settings) as relay:
        prompt = turn.begin(relay, folder, "Fix it.")
        big = []
        for number in range(6):
            big += [call_message("b%d" % number, "read", {"path": "f%d" % number}),
                    result("b%d" % number, "line\n" * 400)]
        messages = start_messages(prompt) + big + shell_fail("c1") + shell_fail("c2")
        post(relay, {"messages": messages})
    sent = executor_requests()[-1]["body"]["messages"]
    assert any(model_pair.HEADING in str(m.get("content")) for m in sent)
    assert any("Keeplane trimmed" in str(m.get("content")) for m in sent)


# PR-20 Without a pair the relay is as it was: any model, nothing added.
def test_pr_20_no_pair_nothing_changes(gateway):
    with usage_relay.Relay(gateway.url, grant=GRANT, token=TOKEN) as relay:
        messages = start_messages("x") + shell_fail("c1") + shell_fail("c2")
        status, _ = post(relay, {"messages": messages}, model="anything")
    assert status == 200 and len(Gateway.seen) == 1
    assert Gateway.seen[0]["body"]["messages"] == messages


# PR-21 The server's answer to the start of a pair task is checked; a refusal's reason
# and an older server are reported plainly.
def test_pr_21_start(monkeypatch):
    def answer(body=None, error=None):
        def fake(issuer, path, credential, **options):
            assert path == "/api/runtime/projects/%s/pair-start" % PROJECT
            assert options["payload"] == {"name": "duo"} and options["method"] == "POST"
            if error:
                raise error
            return json.dumps(body).encode()
        monkeypatch.setattr(model_pair, "request", fake)

    good = {"project_id": PROJECT, "requested": "duo", "note": None, "name": "duo",
            "executor": EXECUTOR, "advisor": ADVISOR, "advice_limit": 4}
    answer(good)
    chosen = model_pair.start("http://s", PROJECT, "duo", "t")
    assert (chosen.name, chosen.executor, chosen.advisor, chosen.limit) == (
        "duo", EXECUTOR, ADVISOR, 4)
    for change in ({"advice_limit": 0}, {"advice_limit": True}, {"advisor": EXECUTOR},
                   {"note": "x" * 500}, {"extra": 1}, {"project_id": "other"},
                   {"requested": "else"}, {"executor": ""}):
        answer({**good, **change})
        with pytest.raises(ConnectionError, match="invalid pair"):
            model_pair.start("http://s", PROJECT, "duo", "t")
    answer(error=ConnectionError("no", 403, "The advisor x is not allowed for this project."))
    with pytest.raises(ConnectionError) as refused:
        model_pair.start("http://s", PROJECT, "duo", "t")
    assert str(refused.value) == "The advisor x is not allowed for this project."
    answer(error=ConnectionError("no", 404))
    with pytest.raises(ConnectionError, match="doesn't support pairs yet"):
        model_pair.start("http://s", PROJECT, "duo", "t")
    answer(error=SignInExpired())
    with pytest.raises(SignInExpired):
        model_pair.start("http://s", PROJECT, "duo", "t")


# PR-22 `keeplane code --pair`: the executor is the runtime's only model, the advisor
# is asked for a plan that is added to the prompt the runtime gets, and the turn report
# shows both models. --pair with --model is refused before anything is sent.
@pytest.fixture
def coding_turn(connected, fake_runtime, gateway, monkeypatch, tmp_path):
    binary, calls = fake_runtime
    monkeypatch.setattr(model_pair, "start", lambda *a: model_pair.Pair(
        "duo", EXECUTOR, ADVISOR, 3, "The pair solo isn't available to you, so this "
        "task uses the pair duo instead."))
    connected.model_ids = [EXECUTOR, ADVISOR, "other"]
    reports = []
    monkeypatch.setattr(usage, "request", lambda *a, **k: reports.append(k["payload"]) or b"")
    monkeypatch.setattr(coding, "turn_cache_adapter", lambda i, p, model, c: (
        False, "openai_compatible" if model == EXECUTOR else "anthropic"))
    notes = []

    def run(**options):
        options.setdefault("pair", "duo")
        return coding.run(connected.path, PROJECT, "Requested", options.pop("model", None),
                          str(binary), tmp_path, gateway.url, "Fix the parser.",
                          notify=notes.append, **options)

    return SimpleNamespace(run=run, calls=calls, reports=reports, notes=notes,
                           connected=connected)


def test_pr_22_code_with_a_pair(coding_turn, monkeypatch):
    run = coding_turn

    def runtime(command, **options):
        run.calls.append((command, options))
        config = json.loads(options["env"]["OPENCODE_CONFIG_CONTENT"])
        # The runtime has one model, and its prompt carries the plan.
        run.config = config
        run.prompt = options["input"]
        base = config["providers"]["keeplane"]["settings"]["baseURL"]
        relay = SimpleNamespace(url=base)
        post(relay, {"messages": start_messages(options["input"])},
             token=options["env"]["KEEPLANE_RUNTIME_GRANT"])
        return model_pair_result(command)

    monkeypatch.setattr(coding.opencode_adapter, "coding_turn", runtime)
    result = run.run()
    assert list(run.config["providers"]["keeplane"]["models"]) == [EXECUTOR]
    assert run.config["model"] == "keeplane/" + EXECUTOR
    assert run.prompt.startswith("Fix the parser.\n\n" + model_pair.HEADING)
    assert "Check the parser first." in run.prompt
    assert run.notes[0].startswith("The pair solo isn't available to you")
    assert "Pair duo:" in result.stderr
    assert "executor %s: 100 tokens in, 10 out" % EXECUTOR in result.stderr
    assert "advisor  %s: 50 tokens in, 20 out" % ADVISOR in result.stderr
    assert {row["model"]: row["provider_kind"] for row in run.reports} == {
        EXECUTOR: "openai_compatible", ADVISOR: "anthropic"}
    assert GRANT not in result.stderr and run.connected.access not in result.stderr


def model_pair_result(command):
    import subprocess

    return subprocess.CompletedProcess(command, 0, "Coding finished.\n", "")


def test_pr_22_pair_and_model_together_are_refused(coding_turn):
    with pytest.raises(ConnectionError, match="--pair chooses the executor model"):
        coding_turn.run(pair="duo", model=EXECUTOR)
    assert Gateway.seen == []


def test_pr_22_the_executor_must_be_allowed(coding_turn):
    coding_turn.connected.model_ids = [EXECUTOR]
    with pytest.raises(ConnectionError, match="not currently allowed"):
        coding_turn.run(pair="duo")
    assert Gateway.seen == []


# PR-23 The command line has --pair, and it reaches coding.run.
def test_pr_23_the_command_line(monkeypatch):
    from components.cli import keeplane

    seen = {}

    def fake(*args, **options):
        seen.update(options)
        return SimpleNamespace(stdout="", stderr="", returncode=0)

    monkeypatch.setattr(keeplane.coding, "run", fake)
    monkeypatch.setattr(keeplane.sign_in_again, "signed_in", lambda profile: True)
    monkeypatch.setattr("sys.argv", ["keeplane", "code", "--pair", "duo", "task"])
    assert keeplane.main() == 0
    assert seen["pair"] == "duo"
    seen.clear()
    monkeypatch.setattr("sys.argv", ["keeplane", "code", "task"])
    keeplane.main()
    assert "pair" not in seen


# PR-24 Reading a conversation: an assistant text and results with no id or no call are
# not calls; a request that ends in unanswered calls waits for the results.
def test_pr_24_odd_conversations(started):
    odd = start_messages(started.prompt) + [
        {"role": "tool", "content": "orphan"}, {"role": "assistant", "content": "hi"},
        "text", {"role": "assistant", "tool_calls": [{"function": "bad"}]}]
    post(started.relay, {"messages": odd})
    messages = start_messages(started.prompt) + shell_fail("c1") + shell_fail("c2")
    messages.append(call_message("c3", "bash", {"command": "pytest -q"}))
    before = len(advisor_requests())
    post(started.relay, {"messages": messages})
    assert len(advisor_requests()) == before
    assert model_pair.stuck_points(messages[:-1])


# PR-25 Review fixes: the advisor's request loses its tools on every route, the limit is
# reported only when a stuck point went without advice, and the question stays in budget.
@pytest.mark.parametrize("path", ["/chat/completions", "/responses", "/v1/messages"])
def test_pr_25_tools_are_stripped_on_every_route(path):
    turn = make_turn()
    body = json.dumps({"model": ADVISOR, "tools": [{"type": "function"}],
                       "tool_choice": "auto", "messages": []}).encode()
    sent = json.loads(turn.handle(path, body, ADVISOR))
    assert "tools" not in sent and "tool_choice" not in sent


def test_pr_25_the_limit_used_up_with_nothing_skipped(started):
    summary = started.turn.summary()
    assert summary["skipped"] == 0 and summary["limit_reached"] is False
    assert "limit was reached" not in model_pair.report(summary, {})


def test_pr_25_the_whole_question_fits_the_budget():
    messages = [{"role": "user", "content": "task"}]
    for number in range(30):
        messages += [call_message("f%d" % number, "read", {"p": number}),
                     result("f%d" % number, "z" * 3000)]
    text = model_pair.steps(messages, 500)
    assert len(text) <= 500 and text.startswith("[earlier steps cut]")
    assert model_pair.steps(messages, 10) == ""
