"""ADR 034 sections 2 and 3: layout, an adapter per provider kind, counting.

Recorded answer shapes go through the relay, whole and streamed; the server's
provider kind is read by the CLI, an older server meaning ``other``.
"""

import hashlib
import json
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from components.cli import server_connection, usage_relay
from tests.unit import test_cli_usage as base

GRANT, call = base.GRANT, base.call
PROJECT = str(uuid.uuid4())
MARK = {"mode": "explicit"}

# Recorded shapes of one answer's usage object.
ANTHROPIC_GATEWAY = {  # the gateway's OpenAI shape of an Anthropic answer
    "prompt_tokens": 100,
    "completion_tokens": 7,
    "prompt_tokens_details": {"cached_tokens": 60, "cache_write_tokens": 10},
}
ANTHROPIC_NATIVE = {
    "input_tokens": 30,
    "output_tokens": 7,
    "cache_read_input_tokens": 60,
    "cache_creation_input_tokens": 10,
}
OPENAI_CACHED = {
    "prompt_tokens": 100,
    "completion_tokens": 7,
    "prompt_tokens_details": {"cached_tokens": 60},
}
OPENAI_ZERO = {
    "prompt_tokens": 100,
    "completion_tokens": 7,
    "prompt_tokens_details": {"cached_tokens": 0},
}
OPENAI_NO_CACHE_FIELDS = {"prompt_tokens": 100, "completion_tokens": 7}
OPENAI_NULL = {
    "prompt_tokens": 100,
    "completion_tokens": 7,
    "prompt_tokens_details": {"cached_tokens": None},
}
NO_USAGE = None

# usage, expected (input, write, read, requests_cache_unreported, without_usage)
SHAPES = {
    "anthropic-gateway": (ANTHROPIC_GATEWAY, (100, 10, 60, 0, 0)),
    "anthropic-native": (ANTHROPIC_NATIVE, (100, 10, 60, 0, 0)),
    "openai-cached": (OPENAI_CACHED, (100, 0, 60, 0, 0)),
    "openai-zero": (OPENAI_ZERO, (100, 0, 0, 0, 0)),
    "openai-no-cache-fields": (OPENAI_NO_CACHE_FIELDS, (100, 0, 0, 1, 0)),
    "openai-null": (OPENAI_NULL, (100, 0, 0, 1, 0)),
    "no-usage": (NO_USAGE, (0, 0, 0, 0, 1)),
}


class Answering(BaseHTTPRequestHandler):
    """A stand-in gateway that answers with the usage a test sets."""

    protocol_version = "HTTP/1.1"
    usage = None
    streamed = False
    seen = []

    def log_message(self, *args):
        pass

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        type(self).seen.append({"headers": dict(self.headers), "body": body})
        answer = {"choices": [{"message": {"content": "ok"}}]}
        if type(self).usage is not None:
            answer["usage"] = type(self).usage
        if type(self).streamed:
            events = [b'data: {"choices":[{"delta":{"content":"Hi"}}]}\n\n']
            events.append(
                b"data: "
                + json.dumps(
                    {"choices": [], **{k: v for k, v in answer.items() if k == "usage"}}
                ).encode()
                + b"\n\n"
            )
            events.append(b"data: [DONE]\n\n")
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            for event in events:
                self.wfile.write(b"%x\r\n%s\r\n" % (len(event), event))
            self.wfile.write(b"0\r\n\r\n")
            return
        raw = json.dumps(answer).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


@pytest.fixture
def answering():
    Answering.seen, Answering.usage, Answering.streamed = [], None, False
    server = ThreadingHTTPServer(("127.0.0.1", 0), Answering)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield SimpleNamespace(url=f"http://127.0.0.1:{server.server_port}/v1")
    server.shutdown()
    server.server_close()
    thread.join(timeout=5)


def counted(url, **options):
    with usage_relay.Relay(url, grant=GRANT, **options) as relay:
        assert call(relay.url)[0] == 200
        relay.close()
        return relay.usage()["coder"]


@pytest.mark.parametrize("streamed", [False, True], ids=["whole", "streamed"])
@pytest.mark.parametrize(
    "kind", ["anthropic", "openai", "openai_compatible", "other", None]
)
@pytest.mark.parametrize("shape", sorted(SHAPES))
def test_pa_01_each_answer_shape_is_counted_for_every_kind(
    answering, shape, kind, streamed
):
    usage, (total, write, read, unreported, without) = SHAPES[shape]
    Answering.usage, Answering.streamed = usage, streamed
    row = counted(answering.url, provider_kind=kind)
    assert row["requests"] == 1
    assert row["requests_without_usage"] == without
    assert row["requests_cache_unreported"] == unreported
    assert (
        row["input_tokens"],
        row["cache_write_tokens"],
        row["cache_read_tokens"],
    ) == (
        total,
        write,
        read,
    )
    # Not reported: all the input is new input; the existing count is unchanged.
    assert row["requests_without_kinds"] == 0


def test_pa_02_a_missing_cache_field_is_not_a_reported_zero_over_a_turn(answering):
    with usage_relay.Relay(answering.url, grant=GRANT, provider_kind="openai") as relay:
        for usage in (OPENAI_ZERO, OPENAI_NO_CACHE_FIELDS, NO_USAGE, OPENAI_CACHED):
            Answering.usage = usage
            assert call(relay.url)[0] == 200
        relay.close()
        row = relay.usage()["coder"]
    assert row["requests"] == 4
    assert row["requests_without_usage"] == 1
    assert row["requests_cache_unreported"] == 1  # only the one with usage, no field
    # The request with no usage is priced at the dearest request so far (ADR 035
    # section 9): 100 more input tokens, counted as estimated.
    assert row["requests_estimated"] == 1
    assert row["input_tokens"] == 400 and row["cache_read_tokens"] == 60


def test_pa_03_kinds_that_do_not_add_up_stay_without_kinds_not_unreported():
    relay = usage_relay.Relay("http://127.0.0.1:9/v1", grant=GRANT)
    try:
        usage = {
            "prompt_tokens": 5,
            "completion_tokens": 1,
            "prompt_tokens_details": {"cached_tokens": 50},
        }
        relay.record("m", usage_relay.kinds(usage), usage_relay.cache_reported(usage))
    finally:
        relay.close(wait=0)
    row = relay.usage()["m"]
    assert (row["requests_without_kinds"], row["requests_cache_unreported"]) == (1, 0)
    assert (row["input_tokens"], row["cache_read_tokens"]) == (5, 0)


# --- markers follow the kind ---------------------------------------------------

CHAT = {
    "model": "coder",
    "messages": [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}],
}


def sent(answering, **options):
    Answering.seen.clear()
    with usage_relay.Relay(answering.url, grant=GRANT, **options) as relay:
        assert call(relay.url, body=json.dumps(CHAT).encode())[0] == 200
    return Answering.seen[0]


@pytest.mark.parametrize(
    "kind,markers",
    [
        ("anthropic", True),
        ("openai", False),
        ("openai_compatible", False),
        ("other", False),
        ("surprising", False),
        (None, True),  # an older caller: the flag alone decides
    ],
)
def test_pa_04_markers_only_for_anthropic_when_allowed(answering, kind, markers):
    seen = sent(answering, prompt_cache=True, provider_kind=kind)
    assert ("prompt_cache_breakpoint" in seen["body"].decode()) is markers
    if not markers and kind is not None:
        # Byte for byte what the runtime sent, even though the class allows it.
        # (An openai_compatible connection is also asked for the provider's usage.)
        assert seen["body"] == sent_body(kind)


def sent_body(kind):
    """The bytes the provider gets: the runtime's own for every kind but ``openai_compatible``,
    which is also asked for usage (ADR 035 section 9)."""
    if kind != "openai_compatible":
        return json.dumps(CHAT).encode()
    return json.dumps({**CHAT, "usage": {"include": True}}, separators=(",", ":")).encode()


@pytest.mark.parametrize("kind", ["anthropic", "openai", "openai_compatible", "other"])
def test_pa_05_the_data_class_still_decides_for_anthropic(answering, kind):
    seen = sent(answering, prompt_cache=False, provider_kind=kind)
    assert seen["body"] == sent_body(kind)


# --- the session header (ADR 034 section 9) ------------------------------------


@pytest.mark.parametrize("kind", ["anthropic", "openai", "other", None])
def test_pa_06_no_session_header_except_for_openai_compatible(answering, kind):
    seen = sent(answering, provider_kind=kind)
    assert not any(name.lower() == "x-keeplane-session" for name in seen["headers"])


def test_pa_07_openai_compatible_gets_the_hashed_turn_in_a_header(answering):
    seen = sent(answering, provider_kind="openai_compatible", turn_id="turn-1")
    expected = hashlib.sha256(b"turn-1").hexdigest()[:32]
    assert seen["headers"]["x-keeplane-session"] == expected
    assert len(expected) == 32
    # A random id per turn when none is given: stable within the turn.
    with usage_relay.Relay(
        answering.url, grant=GRANT, provider_kind="openai_compatible"
    ) as relay:
        Answering.seen.clear()
        call(relay.url)
        call(relay.url)
    first, second = (row["headers"]["x-keeplane-session"] for row in Answering.seen)
    assert first == second and len(first) == 32
    with usage_relay.Relay(
        answering.url, grant=GRANT, provider_kind="openai_compatible"
    ) as other:
        Answering.seen.clear()
        call(other.url)
    assert Answering.seen[0]["headers"]["x-keeplane-session"] != first


def test_pa_08_the_runtime_cannot_set_the_session_header(answering):
    Answering.seen.clear()
    with usage_relay.Relay(answering.url, grant=GRANT, provider_kind="openai") as relay:
        call(relay.url, headers={"X-Keeplane-Session": "forged"})
    assert not any(
        n.lower() == "x-keeplane-session" for n in Answering.seen[0]["headers"]
    )


# --- the layout: a stable start (ADR 034 section 2) ----------------------------


def step(extra):
    """A request of one turn: system, tools, the first user message, then ``extra``."""
    return {
        "model": "coder",
        "tools": [{"type": "function", "function": {"name": "read", "parameters": {}}}],
        "messages": [
            {"role": "system", "content": "You help. Note: the knowledge base."},
            {"role": "user", "content": "Fix the bug."},
            *extra,
        ],
    }


CALL = {
    "role": "assistant",
    "content": None,
    "tool_calls": [
        {
            "id": "c1",
            "type": "function",
            "function": {"name": "read", "arguments": "{}"},
        }
    ],
}


def test_pa_09_two_steps_agree_up_to_the_end_of_the_first_user_message(answering):
    steps = [
        step([]),
        step([CALL, {"role": "tool", "tool_call_id": "c1", "content": "out 1"}]),
        step(
            [
                CALL,
                {"role": "tool", "tool_call_id": "c1", "content": "out 1"},
                {"role": "assistant", "content": "thinking"},
                {"role": "tool", "tool_call_id": "c2", "content": "out 2"},
            ]
        ),
    ]
    with usage_relay.Relay(
        answering.url, grant=GRANT, prompt_cache=True, provider_kind="anthropic"
    ) as relay:
        Answering.seen.clear()
        for body in steps:
            assert call(relay.url, body=json.dumps(body).encode())[0] == 200
    mark = b',"prompt_cache_breakpoint":{"mode":"explicit"}'
    end = b'Fix the bug."}'
    starts = []
    for row in Answering.seen:
        raw = row["body"]
        assert mark in raw
        plain = raw.replace(mark, b"")
        # Raw bytes from the start of the body to the end of the first user
        # message's text part (tools are first in this body).
        starts.append(plain[: plain.index(end) + len(end)])
    assert len(starts) == 3 and len(set(starts)) == 1
    assert b'"role":"user"' in starts[0] or b'"role": "user"' in starts[0]


# --- how the CLI learns the kind ---------------------------------------------


class Carrier(BaseHTTPRequestHandler):
    reply = None
    asked = []

    def log_message(self, *args):
        pass

    def do_GET(self):
        type(self).asked.append(dict(self.headers))
        status, value = type(self).reply
        raw = json.dumps(value).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


@pytest.fixture
def carrier():
    Carrier.asked = []
    http_server = ThreadingHTTPServer(("127.0.0.1", 0), Carrier)
    thread = threading.Thread(target=http_server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{http_server.server_port}"
    http_server.shutdown()
    http_server.server_close()
    thread.join(timeout=5)


def said(**changes):
    return {"project_id": PROJECT, "model_id": "m", "prompt_caching": True, **changes}


def ask(carrier):
    return server_connection.prompt_caching_answer(carrier, PROJECT, "m", GRANT)


@pytest.mark.parametrize(
    "answer,expected",
    [
        (said(provider_kind="anthropic"), (True, "anthropic")),
        (said(prompt_caching=False, provider_kind="openai"), (False, "openai")),
        (
            said(prompt_caching=False, provider_kind="openai_compatible"),
            (False, "openai_compatible"),
        ),
        (said(prompt_caching=False, provider_kind="other"), (False, "other")),
        # An older server leaves the kind out; an unknown value is "other".
        (said(), (True, "other")),
        (said(provider_kind="a-new-kind"), (True, "other")),
        (said(provider_kind=["anthropic"]), (True, "other")),
        # Anything else about the answer is not trusted.
        (said(provider_kind="anthropic", extra=1), (False, "other")),
        (said(provider_kind="anthropic", prompt_caching="yes"), (False, "other")),
        (said(provider_kind="anthropic", model_id="another"), (False, "other")),
        ({"models": []}, (False, "other")),
    ],
)
def test_pa_10_the_cli_reads_the_provider_kind(carrier, answer, expected):
    Carrier.reply = (200, answer)
    assert ask(carrier) == expected
    assert Carrier.asked[0].get("Keeplane-Provider-Kind") == "1"


# ADR 034 section 4: the answer may say the model's context window; the CLI asks with
# its own header, takes a positive whole number, and anything else is "unknown".
@pytest.mark.parametrize(
    "answer,window",
    [
        (said(provider_kind="openai", context_window=200000), 200000),
        (said(provider_kind="openai", context_window=None), None),
        (said(provider_kind="openai"), None),  # an older server: W = 128,000 in the relay
        (said(provider_kind="openai", context_window=0), None),
        (said(provider_kind="openai", context_window=-5), None),
        (said(provider_kind="openai", context_window="200000"), None),
        (said(provider_kind="openai", context_window=1.5), None),
        (said(provider_kind="openai", context_window=True), None),
    ],
)
def test_pa_12_the_cli_reads_the_context_window(carrier, answer, window):
    Carrier.reply = (200, answer)
    found = ask(carrier)
    assert tuple(found) == (True, "openai") and found.window == window
    assert Carrier.asked[0].get("Keeplane-Context-Window") == "1"
    assert Carrier.asked[0].get("Keeplane-Provider-Kind") == "1"


def test_pa_13_an_answer_with_other_unknown_fields_is_still_refused(carrier):
    Carrier.reply = (200, said(provider_kind="openai", context_window=5, extra=1))
    found = ask(carrier)
    assert tuple(found) == (False, "other") and found.window is None


@pytest.mark.parametrize("status", [403, 404, 503])
def test_pa_11_an_old_or_unavailable_server_means_no_markers_and_other(carrier, status):
    from components.cli import coding

    Carrier.reply = (status, {"error": "x"})
    assert coding.turn_cache_adapter(carrier, PROJECT, "m", GRANT) == (False, "other")
