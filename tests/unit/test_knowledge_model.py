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
    assert message.endswith("(reason: no_text_limit, finish=length, reasoning=yes)")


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
