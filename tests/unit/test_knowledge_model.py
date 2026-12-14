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
    Thread(target=server.serve_forever, daemon=True).start()
    return server, seen


def reply(content, finish="stop", **message):
    return {
        "choices": [
            {"message": {"content": content, **message}, "finish_reason": finish}
        ],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5},
    }


@pytest.fixture
def ask(monkeypatch):
    monkeypatch.setattr(
        knowledge_model.request_settings, "for_model", lambda model: {}
    )
    servers = []

    def run(answers, max_tokens=800):
        server, seen = serve(answers)
        servers.append(server)
        client = knowledge_model.Gateway(
            "http://127.0.0.1:%d/v1" % server.server_port, "p", "t", "m"
        )
        try:
            return client, seen, client.complete("s", "u", max_tokens)
        except ConnectionError as error:
            return client, seen, error

    yield run
    for server in servers:
        server.shutdown()
        server.server_close()


def test_kb_20_a_reasoning_field_is_never_the_answer(ask):
    client, seen, text = ask([reply("=== overview ===\nx", reasoning="thinking")])
    assert text == "=== overview ===\nx" and len(seen) == 1
    _, seen, error = ask([reply(None, reasoning="the whole answer is here")])
    assert isinstance(error, ConnectionError) and len(seen) == 1


def test_kb_20_parts_of_text_are_joined(ask):
    parts = [{"type": "text", "text": "a"}, {"type": "text", "text": "b"}]
    assert ask([reply(parts)])[2] == "ab"


def test_kb_20_empty_on_the_limit_is_retried_once_with_more_and_a_reminder(ask):
    client, seen, text = ask([reply("", finish="length"), reply("ok")])
    assert text == "ok" and len(seen) == 2
    assert seen[0]["max_tokens"] == 800 and seen[1]["max_tokens"] == 1600
    assert seen[1]["messages"][1]["content"].startswith("u")
    assert seen[1]["messages"][1]["content"] != "u"
    # Both requests are counted.
    assert client.counts["m"]["requests"] == 2


def test_kb_20_a_second_empty_answer_is_refused_after_one_retry(ask):
    client, seen, error = ask([reply(None, finish="length")] * 3)
    assert isinstance(error, ConnectionError) and len(seen) == 2


def test_kb_20_empty_without_the_limit_is_refused_with_no_retry(ask):
    _, seen, error = ask([reply("", finish="stop"), reply("ok")])
    assert isinstance(error, ConnectionError) and len(seen) == 1


def test_kb_20_the_retry_limit_is_never_lower_than_the_first(ask):
    # A first limit above the cap: no retry could ask for more, so none is made.
    _, seen, error = ask([reply("", finish="length")] * 2, max_tokens=9000)
    assert isinstance(error, ConnectionError) and len(seen) == 1
    # Near the cap: twice the limit is held to 8000, still above the first.
    _, seen, text = ask([reply("", finish="length"), reply("ok")], max_tokens=5000)
    assert text == "ok" and seen[1]["max_tokens"] == 8000
