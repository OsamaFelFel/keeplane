"""D108: `keeplane code` asks the server, and the relay adds cache breakpoints.

Cases: tests/unit/prompt-caching-cases.md.
"""

import json
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from components.cli import keeplane, server_connection, usage_relay
from components.cli.usage_relay import with_breakpoints
from tests.unit import test_cli_usage as base

GRANT, Gateway, call = base.GRANT, base.Gateway, base.call
# The stand-in gateway, server and `keeplane code` runtime of the usage tests.
gateway, server, coding = base.gateway, base.server, base.coding

MARK = {"mode": "explicit"}
PATH = "/v1/chat/completions"
PROJECT = str(uuid.uuid4())


def run(messages, path=PATH, **extra):
    body = json.dumps({"model": "m", "messages": messages, **extra}).encode()
    changed = with_breakpoints(path, body)
    return body, changed, (json.loads(changed) if changed != body else None)


def marked(data):
    """(message index, part index) of every breakpoint."""
    found = []
    for i, message in enumerate(data["messages"]):
        content = message.get("content")
        if isinstance(content, list):
            for j, part in enumerate(content):
                if "prompt_cache_breakpoint" in part:
                    assert part["prompt_cache_breakpoint"] == MARK
                    found.append((i, j))
    return found


# --- the carrier: the server's per-project answer ---------------------------


class Carrier(BaseHTTPRequestHandler):
    reply = None

    def log_message(self, *args):
        pass

    def do_GET(self):
        status, value = type(self).reply
        raw = json.dumps(value).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


@pytest.fixture
def carrier():
    http_server = ThreadingHTTPServer(("127.0.0.1", 0), Carrier)
    thread = threading.Thread(target=http_server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{http_server.server_port}"
    http_server.shutdown()
    http_server.server_close()
    thread.join(timeout=5)


def ask(carrier, model="claude"):
    return server_connection.prompt_caching(carrier, PROJECT, model, GRANT)


def said(**changes):
    return {
        "project_id": PROJECT,
        "model_id": "claude",
        "prompt_caching": True,
        **changes,
    }


@pytest.mark.parametrize(
    "answer,expected",
    [
        (said(), True),
        (said(prompt_caching=False), False),
        # An older server's answers for this path, or ones the CLI can't trust: off.
        ({"project_id": PROJECT, "models": []}, False),
        ({"project_id": PROJECT, "prompt_caching": True}, False),
        ({"project_id": PROJECT, "model_id": "claude"}, False),
        (said(prompt_caching="yes"), False),
        (said(prompt_caching=1), False),
        (said(project_id=str(uuid.uuid4())), False),
        (said(model_id="another"), False),
        (said(extra=1), False),
        ([True], False),
    ],
)
def test_pc_30_only_an_exact_yes_for_this_model_turns_caching_on(
    carrier, answer, expected
):
    Carrier.reply = (200, answer)
    assert ask(carrier) is expected


def test_pc_30b_the_question_names_the_model(carrier):
    seen = []
    original = server_connection.request

    def spy(server, path, credential, **options):
        seen.append((path, options.get("query")))
        return original(server, path, credential, **options)

    Carrier.reply = (200, said(model_id="a b"))
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(server_connection, "request", spy)
        assert ask(carrier, "a b") is True
    assert seen == [
        (f"/api/runtime/projects/{PROJECT}/prompt-caching", {"model_id": "a b"})
    ]


@pytest.mark.parametrize("status", [403, 404, 503])
def test_pc_31_an_old_or_unavailable_server_means_off_for_a_turn(
    carrier, status, monkeypatch
):
    Carrier.reply = (status, {"error": "x"})
    assert (
        keeplane.coding.turn_prompt_caching(carrier, PROJECT, "claude", GRANT) is False
    )


def test_pc_32_a_sign_in_that_expired_still_stops_the_turn(carrier):
    Carrier.reply = (401, {"error": "x"})
    with pytest.raises(server_connection.SignInExpired):
        keeplane.coding.turn_prompt_caching(carrier, PROJECT, "claude", GRANT)


# --- the breakpoints --------------------------------------------------------


def test_pc_33_system_and_the_last_two_messages_get_one_breakpoint_each():
    _, _, data = run(
        [
            {"role": "system", "content": "You help."},
            {"role": "user", "content": "one"},
            {"role": "assistant", "content": "two"},
            {"role": "user", "content": "three"},
        ]
    )
    assert marked(data) == [(0, 0), (2, 0), (3, 0)]
    assert data["messages"][0]["content"] == [
        {"type": "text", "text": "You help.", "prompt_cache_breakpoint": MARK}
    ]
    # Unmarked is a one-part list too, so a message looks the same in every step.
    assert data["messages"][1]["content"] == [{"type": "text", "text": "one"}]
    assert data["model"] == "m"


def test_pc_34_never_more_than_three_and_parts_keep_their_order():
    _, _, data = run(
        [
            {
                "role": "system",
                "content": [
                    {"type": "text", "text": "a"},
                    {"type": "text", "text": "b"},
                ],
            },
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "x"},
                    {"type": "text", "text": "y"},
                ],
            },
            {"role": "assistant", "content": [{"type": "text", "text": "z"}]},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "q"},
                    {"type": "image_url", "image_url": {"url": "u"}},
                ],
            },
        ]
    )
    assert marked(data) == [(0, 1), (2, 0), (3, 0)]
    assert data["messages"][1]["content"] == [
        {"type": "text", "text": "x"},
        {"type": "text", "text": "y"},
    ]
    assert data["messages"][3]["content"][1] == {
        "type": "image_url",
        "image_url": {"url": "u"},
    }


def test_pc_35_a_blank_part_or_message_is_never_marked():
    _, _, data = run(
        [
            {"role": "system", "content": "   "},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "real"},
                    {"type": "text", "text": ""},
                ],
            },
            {"role": "user", "content": ""},
        ]
    )
    assert marked(data) == [(1, 0)]
    assert data["messages"][0]["content"] == "   "
    assert data["messages"][2]["content"] == ""


def test_pc_36_a_tool_loop_keeps_the_third_marker_on_the_conversation():
    call_row = {
        "id": "c1",
        "type": "function",
        "function": {"name": "f", "arguments": "{}"},
    }
    messages = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "fix it"},
        {"role": "assistant", "content": None, "tool_calls": [call_row]},
        {"role": "tool", "tool_call_id": "c1", "content": "out 1"},
        {"role": "assistant", "content": None, "tool_calls": [dict(call_row, id="c2")]},
        {"role": "tool", "tool_call_id": "c2", "content": "out 2"},
    ]
    _, _, data = run(messages)
    # System, the last tool result, and the user's text: not the two tool results.
    assert marked(data) == [(0, 0), (1, 0), (5, 0)]
    assert data["messages"][5]["content"] == [
        {"type": "text", "text": "out 2", "prompt_cache_breakpoint": MARK}
    ]
    assert data["messages"][2] == messages[2] and data["messages"][4] == messages[4]
    # Next round: the assistant's own text takes the third marker.
    messages += [
        {
            "role": "assistant",
            "content": "Looking.",
            "tool_calls": [dict(call_row, id="c3")],
        },
        {"role": "tool", "tool_call_id": "c3", "content": "out 3"},
    ]
    assert marked(run(messages)[2]) == [(0, 0), (6, 0), (7, 0)]


def test_pc_37_a_lone_or_missing_system_message_is_fine():
    assert marked(run([{"role": "system", "content": "only"}])[2]) == [(0, 0)]
    assert marked(run([{"role": "user", "content": "hi"}])[2]) == [(0, 0)]


@pytest.mark.parametrize(
    "path",
    [
        "/v1/embeddings",
        "/v1/responses",
        "/v1/models",
        "/v1/chat",
        "/v1/chat/completions/x",
    ],
)
def test_pc_38_other_requests_are_left_byte_for_byte(path):
    body, changed, _ = run([{"role": "user", "content": "hi"}], path)
    assert changed == body


@pytest.mark.parametrize(
    "body",
    [
        b"",
        b"not json",
        b"[1]",
        b'{"messages": "x"}',
        b'{"messages": []}',
        b'{"messages": [1, null]}',
        b'{"messages": [{"role": "user", "content": null}]}',
    ],
)
def test_pc_39_a_body_that_is_not_a_markable_chat_request_is_untouched(body):
    assert with_breakpoints(PATH, body) == body


@pytest.mark.parametrize(
    "key", ["prompt_cache_breakpoint", "prompt_cache_breakpoin\\u0074"]
)
def test_pc_40_a_request_with_its_own_breakpoint_is_left_alone(key):
    body = (
        '{"messages":[{"role":"user","content":[{"type":"text","text":"x","'
        + key
        + '":{"mode":"explicit"}}]}]}'
    ).encode()
    assert with_breakpoints(PATH, body) == body


def test_pc_41_a_query_string_does_not_hide_the_path():
    body = json.dumps({"messages": [{"role": "user", "content": "x"}]}).encode()
    assert with_breakpoints(PATH + "?a=b", body) != body


# --- through the relay ------------------------------------------------------


def posted(gateway, *, prompt_cache, path="/chat/completions", body=None):
    Gateway.seen.clear()
    with usage_relay.Relay(
        gateway.url, grant=GRANT, prompt_cache=prompt_cache
    ) as relay:
        assert call(relay.url, path=path, body=body)[0] == 200
    return Gateway.seen[0]


def test_pc_42_on_the_relay_adds_breakpoints_and_the_right_length(gateway):
    seen = posted(gateway, prompt_cache=True)
    data = json.loads(seen["body"])
    assert data["messages"][0]["content"] == [
        {"type": "text", "text": "x", "prompt_cache_breakpoint": MARK}
    ]
    assert int(seen["headers"]["Content-Length"]) == len(seen["body"])


@pytest.mark.parametrize("flag", [False, None, "yes", 1])
def test_pc_43_off_the_relay_forwards_the_exact_bytes(gateway, flag):
    sent = json.dumps(
        {
            "model": "coder",
            "stream": True,
            "messages": [{"role": "user", "content": "x"}],
        }
    ).encode()
    kwargs = {} if flag is None else {"prompt_cache": flag}
    Gateway.seen.clear()
    with usage_relay.Relay(gateway.url, grant=GRANT, **kwargs) as relay:
        assert call(relay.url, body=sent)[0] == 200
    assert Gateway.seen[0]["body"] == sent


def test_pc_44_on_the_relay_leaves_a_non_chat_request_alone(gateway):
    sent = b'{"model":"m","input":"x"}'
    assert (
        posted(gateway, prompt_cache=True, path="/embeddings", body=sent)["body"]
        == sent
    )


# --- `keeplane code` --------------------------------------------------------


@pytest.mark.parametrize(
    "answer,breakpoints",
    [(True, True), (False, False), (None, False)],
    ids=["allowed", "class-off", "old-server"],
)
def test_pc_45_keeplane_code_asks_the_server_and_the_relay_follows(
    server, coding, monkeypatch, answer, breakpoints
):
    asked = []

    def ask_server(issuer, project_id, model, credential):
        asked.append((project_id, model))
        return answer, "anthropic" if answer else "other"

    if answer is not None:  # None: the stand-in server has no such route
        monkeypatch.setattr(keeplane.coding, "prompt_caching_answer", ask_server)
    Gateway.seen.clear()
    assert coding.code() == 0
    bodies = [json.loads(row["body"]) for row in Gateway.seen]
    assert len(bodies) == 2
    if answer is not None:  # the turn asks about the model it uses
        assert asked == [(coding.project, "coder")]
    assert all(
        ("prompt_cache_breakpoint" in json.dumps(body)) is breakpoints
        for body in bodies
    )
