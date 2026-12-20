"""The gateway client reads an answer the same way for any model (KB-20).

Cases: tests/unit/knowledge-build-cases.md.
"""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import pytest

from components.cli import knowledge_model
from components.cli.server_connection import ConnectionError


def serve(answers):
    """A gateway that gives each request the next answer; returns (server, requests)."""
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            seen.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            raw = json.dumps(answers[min(len(seen), len(answers)) - 1]).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    # A short poll, so shutting the server down does not wait half a second.
    Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
    ).start()
    return server, seen


def reply(content, finish="stop", **message):
    return {
        "choices": [
            {"message": {"content": content, **message}, "finish_reason": finish}
        ],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5},
    }


CANARY = "CANARY-7f3a"


@pytest.fixture
def ask(monkeypatch):
    monkeypatch.setattr(
        knowledge_model.request_settings, "for_model", lambda model: {}
    )
    servers = []

    def run(answers, max_tokens=800, ceiling=None):
        if ceiling is not None:
            monkeypatch.setattr(
                knowledge_model.request_settings,
                "for_model",
                lambda model: {"max_tokens": ceiling},
            )
        server, seen = serve(answers)
        servers.append(server)
        client = knowledge_model.Gateway(
            "http://127.0.0.1:%d/v1" % server.server_port, "p", "t", "m"
        )
        client.pauses = []
        client.sleep = client.pauses.append
        try:
            return client, seen, client.complete("s", "u", max_tokens)
        except ConnectionError as error:
            return client, seen, error

    yield run
    for server in servers:
        server.shutdown()
        server.server_close()


def refused(error):
    assert isinstance(error, ConnectionError)
    assert CANARY not in str(error)
    return str(error)


def test_kb_20_a_reasoning_field_is_never_the_answer(ask):
    client, seen, text = ask([reply("=== overview ===\nx", reasoning="thinking")])
    assert text == "=== overview ===\nx" and len(seen) == 1
    _, seen, error = ask(
        [reply(None, reasoning=CANARY)] * 2
    )
    assert "reasoning=yes" in refused(error) and len(seen) == 2


def test_kb_20_parts_of_text_are_joined(ask):
    parts = [{"type": "text", "text": "a"}, {"type": "text", "text": "b"}]
    assert ask([reply(parts)])[2] == "ab"


def test_kb_20_empty_on_the_limit_is_retried_once_with_more_and_a_reminder(ask):
    client, seen, text = ask([reply("", finish="length"), reply("ok")], max_tokens=1500)
    assert text == "ok" and len(seen) == 2
    assert seen[0]["max_tokens"] == 1500 and seen[1]["max_tokens"] == 6000
    assert seen[1]["messages"][1]["content"] != "u"
    assert client.counts["m"]["requests"] == 2


@pytest.mark.parametrize(
    "first,ceiling,retry",
    [(1500, None, 6000), (8000, None, 32000), (20000, None, 32000), (4000, 4000, 4000),
     (1500, 3000, 3000)],
)
def test_kb_20_the_retry_budget(ask, first, ceiling, retry):
    _, seen, text = ask(
        [reply("", finish="length"), reply("ok")], max_tokens=first, ceiling=ceiling
    )
    assert text == "ok" and len(seen) == 2
    assert seen[1]["max_tokens"] == retry
    assert seen[1]["messages"][1]["content"].endswith(
        knowledge_model.FORMAT_REMINDER
    )


def test_kb_20_never_a_third_request_and_the_cause_is_a_code(ask):
    client, seen, error = ask([reply(None, finish="length", reasoning=CANARY)] * 3)
    message = refused(error)
    assert len(seen) == 2 and client.counts["m"]["requests"] == 2
    assert message.endswith(
        "(reason: no_text_limit, finish=length, reasoning=yes, less_reasoning=sent)"
    )


@pytest.mark.parametrize("finish", ["stop", None, "content_filter"])
def test_kb_20_no_text_for_another_reason_is_retried_with_the_reminder(ask, finish):
    client, seen, text = ask([reply("", finish=finish), reply("ok")], max_tokens=900)
    assert text == "ok" and len(seen) == 2
    assert seen[1]["max_tokens"] == 900
    assert seen[1]["messages"][1]["content"].endswith(knowledge_model.FORMAT_REMINDER)
    _, seen, error = ask([reply("", finish=finish)] * 3)
    assert len(seen) == 2
    assert "reason: no_text" in refused(error)
    if finish:
        assert "finish=" + finish in str(error)


def test_kb_20_a_finish_reason_is_shown_only_when_it_is_a_plain_word(ask):
    _, _, error = ask([reply("", finish="Bad Finish " + CANARY)] * 2)
    assert "finish=other" in refused(error)


def test_kb_20_no_message_is_a_code(ask):
    for answer in ({"choices": []}, {"choices": [{"finish_reason": "stop"}]}, {"x": 1}):
        _, seen, error = ask([answer] * 2)
        assert "reason: no_message" in refused(error) and len(seen) == 2


@pytest.mark.parametrize(
    "bad",
    [
        {"error": {"message": CANARY, "code": 502}},
        {"choices": [{"error": {"message": CANARY}, "message": {"content": ""}}]},
        {"choices": [{"finish_reason": "error", "message": {"content": None}}]},
    ],
)
def test_kb_20_an_error_in_a_200_answer_is_asked_again_after_a_pause(ask, bad):
    client, seen, text = ask([bad, reply("ok")])
    assert text == "ok" and len(seen) == 2 and client.pauses == [2.0]
    assert seen[1]["max_tokens"] == seen[0]["max_tokens"]
    client, seen, error = ask([bad, bad, reply("never")])
    message = refused(error)
    assert len(seen) == 2 and client.pauses == [2.0]
    assert "unavailable right now" in message and "expected shape" not in message


def test_kb_20_the_error_then_no_text_is_a_shape_error(ask):
    bad = {"error": {"message": CANARY}}
    _, seen, error = ask([bad, reply("", finish="stop")])
    assert "reason: no_text" in refused(error) and len(seen) == 2


def test_kb_20_complete_once_never_asks_a_second_time(ask, monkeypatch):
    client, seen, _ = ask([reply("ok")])
    for answers, reason in (
        ([reply("", finish="length"), reply("ok")], "no_text_limit"),
        ([{"error": {"message": CANARY}}, reply("ok")], None),
    ):
        server, seen = serve(answers)
        once = knowledge_model.Gateway(
            "http://127.0.0.1:%d/v1" % server.server_port, "p", "t", "m"
        )
        once.sleep = lambda seconds: None
        try:
            with pytest.raises(ConnectionError) as error:
                once.complete_once("s", "u", 800)
            assert len(seen) == 1 and CANARY not in str(error.value)
            assert reason is None or reason in str(error.value)
        finally:
            server.shutdown()
            server.server_close()


# KB-20 A model that reasons first: the repeats, the allowance and the cause.
class Journal:
    """Stands in for the build's journal: every request is written once as sent and once as answered."""

    def __init__(self):
        self.events, self.waiting = [], set()
        import threading

        self.lock = threading.Lock()

    def sent(self, model):
        number = len([e for e in self.events if e[0] == "sent"]) + 1
        self.events.append(("sent", number))
        return number

    def answered(self, number, counted, found, reported, charge, status):
        self.events.append(("answered", number, counted))


@pytest.fixture
def budgeted(monkeypatch):
    monkeypatch.setattr(knowledge_model.request_settings, "for_model", lambda model: {})
    servers = []

    def run(answers, budget=16800, max_tokens=800, once=False):
        server, seen = serve(answers)
        servers.append(server)
        client = knowledge_model.Gateway(
            "http://127.0.0.1:%d/v1" % server.server_port, "p", "t", "m"
        )
        client.journal, client.reports = Journal(), []
        client.reporter = lambda rows, numbers: (
            client.reports.append(numbers) or ("", True)
        )
        client.output_budget = budget
        client.sleep = lambda seconds: None
        try:
            call = client.complete_once if once else client.complete
            return client, seen, call("s", "u", max_tokens)
        except ConnectionError as error:
            return client, seen, error

    yield run
    for server in servers:
        server.shutdown()
        server.server_close()


def test_kb_20_all_reasoning_at_the_first_limit_and_text_at_the_larger_one(budgeted):
    client, seen, text = budgeted(
        [reply(None, finish="length", reasoning="t"), reply("ok")]
    )
    assert text == "ok" and [s["max_tokens"] for s in seen] == [800, 3200]
    assert "reasoning_effort" not in seen[0] and seen[1]["reasoning_effort"] == "low"
    assert client.output_asked == 4000


def test_kb_26_the_repeats_grow_four_times_each_time(budgeted):
    client, seen, text = budgeted(
        [reply(None, finish="length", reasoning="t")] * 2 + [reply("ok")]
    )
    assert text == "ok" and [s["max_tokens"] for s in seen] == [800, 3200, 12800]
    assert client.output_asked == 16800
    assert [s.get("reasoning_effort") for s in seen] == [None, "low", "low"]


def test_kb_26_the_ladder_stays_under_the_developers_own_limit(budgeted, monkeypatch):
    monkeypatch.setattr(
        knowledge_model.request_settings, "for_model", lambda model: {"max_tokens": 5000}
    )
    client, seen, text = budgeted(
        [reply(None, finish="length", reasoning="t")] * 2 + [reply("ok")]
    )
    assert text == "ok" and [s["max_tokens"] for s in seen] == [800, 3200, 5000]


def test_kb_20_never_text_names_the_limit_and_stops_at_three_requests(budgeted):
    client, seen, error = budgeted([reply(None, finish="length", reasoning=CANARY)] * 5)
    message = refused(error)
    assert len(seen) == 3 and client.counts["m"]["requests"] == 3
    assert "used its whole output limit of 12800 tokens on reasoning" in message
    assert message.endswith(
        "(reason: no_text_limit, finish=length, reasoning=yes, less_reasoning=sent)"
    )
    assert isinstance(error, knowledge_model.NoText) and error.code == "no_text_limit"


def test_kb_20_the_allowance_stops_a_request_that_would_pass_it(budgeted):
    client, seen, error = budgeted(
        [reply(None, finish="length", reasoning="t")] * 3, budget=5000
    )
    message = refused(error)
    assert len(seen) == 2 and "would pass the 5000" in message
    assert "800 already" not in message and "4000 already asked" in message
    assert isinstance(error, knowledge_model.NoText) and error.code == "allowance"


def test_kb_20_without_an_allowance_there_is_one_repeat_only(budgeted):
    _, seen, error = budgeted([reply(None, finish="length", reasoning="t")] * 3, budget=None)
    assert len(seen) == 2 and "output limit of 3200 tokens" in refused(error)


def test_kb_26_the_facts_say_whether_the_lower_effort_was_sent_dropped_or_own(
    budgeted, monkeypatch
):
    _, _, error = budgeted([reply(None, finish="length", reasoning="t")] * 3)
    assert "less_reasoning=sent" in refused(error)
    monkeypatch.setattr(
        knowledge_model.request_settings,
        "for_model",
        lambda model: {"reasoning_effort": "high"},
    )
    _, seen, error = budgeted([reply(None, finish="length", reasoning="t")] * 3)
    assert "less_reasoning=own" in refused(error)
    assert {s["reasoning_effort"] for s in seen} == {"high"}
    monkeypatch.undo()
    monkeypatch.setattr(knowledge_model.request_settings, "for_model", lambda model: {})
    monkeypatch.setattr(knowledge_model.usage_relay, "was_refused", lambda key, name: True)
    _, seen, error = budgeted([reply(None, finish="length", reasoning="t")] * 3)
    assert "less_reasoning=dropped" in refused(error)
    assert all("reasoning_effort" not in s for s in seen)
    # The first request never asked for less, so its facts name nothing.
    assert "less_reasoning" not in knowledge_model.shape_facts("no_text", "stop", False)


def test_kb_26_a_gateway_that_is_down_or_an_error_answer_is_not_no_text(budgeted):
    _, _, error = budgeted([{"error": {"message": CANARY}}] * 2)
    assert not isinstance(error, knowledge_model.NoText)
    _, _, error = budgeted([{"choices": []}] * 2)
    assert not isinstance(error, knowledge_model.NoText)


def test_kb_20_every_request_is_journaled_and_reported_once(budgeted):
    client, seen, _ = budgeted(
        [reply(None, finish="length", reasoning="t")] * 2 + [reply("ok")]
    )
    sent = [e[1] for e in client.journal.events if e[0] == "sent"]
    answered = [e[1] for e in client.journal.events if e[0] == "answered"]
    assert sent == answered == [1, 2, 3] and len(seen) == 3
    assert [list(n.values())[0] for n in client.reports] == [[1], [2], [3]]


def test_kb_20_a_server_that_refuses_the_lower_effort_is_asked_again_without_it(monkeypatch):
    monkeypatch.setattr(knowledge_model.request_settings, "for_model", lambda model: {})
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append(body)
            if "reasoning_effort" in body:
                raw, code = b'{"error":"unknown field reasoning_effort"}', 400
            else:
                code = 200
                raw = json.dumps(
                    reply(None, finish="length", reasoning="t") if len(seen) == 1 else reply("ok")
                ).encode()
            self.send_response(code)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    try:
        client = knowledge_model.Gateway(
            "http://127.0.0.1:%d/v1" % server.server_port, "p", "t", "refuses-effort"
        )
        assert client.complete("s", "u", 800) == "ok"
        assert ["reasoning_effort" in s for s in seen] == [False, True, False]
        # Remembered: a later repeat does not ask for it again.
        assert knowledge_model.usage_relay.was_refused(
            (client.url, client.model), "reasoning_effort"
        )
    finally:
        server.shutdown()
        server.server_close()


def test_kb_26_a_refusal_after_a_400_retry_says_dropped(monkeypatch):
    monkeypatch.setattr(knowledge_model.request_settings, "for_model", lambda model: {})
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append(body)
            if "reasoning_effort" in body:
                raw, code = b'{"error":"unknown field reasoning_effort"}', 400
            else:
                raw, code = json.dumps(reply(None, finish="length", reasoning="t")).encode(), 200
            self.send_response(code)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    try:
        client = knowledge_model.Gateway(
            "http://127.0.0.1:%d/v1" % server.server_port, "p", "t", "refuses-effort-2"
        )
        with pytest.raises(ConnectionError) as error:
            client.complete("s", "u", 800)
        assert "less_reasoning=dropped" in str(error.value)
        assert error.value.facts.endswith("less_reasoning=dropped)")
    finally:
        server.shutdown()
        server.server_close()


def test_kb_20_the_developers_own_reasoning_effort_is_kept(monkeypatch, budgeted):
    monkeypatch.setattr(
        knowledge_model.request_settings, "for_model", lambda model: {"reasoning_effort": "high"}
    )
    _, seen, _ = budgeted([reply(None, finish="length", reasoning="t"), reply("ok")])
    assert [s["reasoning_effort"] for s in seen] == ["high", "high"]


def _refusing_server(code_for, text):
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append(body)
            if code_for(body):
                raw, code = json.dumps({"error": text}).encode(), 400
            else:
                raw, code = json.dumps(reply("ok")).encode(), 200
            self.send_response(code)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    return server, seen


def test_kb_20_a_400_for_another_cause_is_not_the_reasoning_field_and_is_not_sent_twice(
    monkeypatch,
):
    monkeypatch.setattr(knowledge_model.request_settings, "for_model", lambda model: {})
    server, seen = _refusing_server(lambda body: True, "bad request: nothing to do with it")
    try:
        client = knowledge_model.Gateway(
            "http://127.0.0.1:%d/v1" % server.server_port, "p", "t", "other-cause"
        )
        with pytest.raises(ConnectionError):
            client.ask("s", "u", 800, lessen=True)
        assert len(seen) == 1 and "reasoning_effort" in seen[0]
        assert not knowledge_model.usage_relay.was_refused(
            (client.url, client.model), "reasoning_effort"
        )
    finally:
        server.shutdown()
        server.server_close()


def test_kb_20_a_usage_refusal_does_not_mark_the_reasoning_field_refused(monkeypatch):
    monkeypatch.setattr(knowledge_model.request_settings, "for_model", lambda model: {})
    server, seen = _refusing_server(lambda body: "usage" in body, "unknown field usage")
    try:
        client = knowledge_model.Gateway(
            "http://127.0.0.1:%d/v1" % server.server_port, "p", "t", "usage-only",
            provider_kind="openai_compatible",
        )
        assert client.ask("s", "u", 800, lessen=True).text == "ok"
        assert ["usage" in s for s in seen] == [True, False]
        assert "reasoning_effort" in seen[1]
        key = (client.url, client.model)
        assert knowledge_model.usage_relay.was_refused(key, "usage")
        assert not knowledge_model.usage_relay.was_refused(key, "reasoning_effort")
    finally:
        server.shutdown()
        server.server_close()
