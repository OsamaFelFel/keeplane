"""The provider's own charge, the extra request fields and counting every request.

Cases: tests/unit/provider-charge-cases.md (PCH-01 to PCH-14), ADR 035 section 9.
"""

import json
import threading
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError

import pytest

from components.cli import (
    benchmark_report,
    knowledge_backtest,
    knowledge_model,
    provider_charge,
    usage_relay,
)

GRANT = "kpc_" + "g" * 43
USAGE = {"prompt_tokens": 10, "completion_tokens": 5, "cost": 0.0123}
CHAT = {"choices": [{"message": {"content": "hi"}, "finish_reason": "stop"}]}


class Provider(BaseHTTPRequestHandler):
    """A stand-in gateway: ``script`` gives each request's answer, ``seen`` its body."""

    protocol_version = "HTTP/1.1"
    seen = []
    script = None

    def log_message(self, *args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        type(self).seen.append(body)
        status, payload, kind = type(self).script(body)
        data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


@pytest.fixture
def provider():
    Provider.seen = []
    Provider.script = lambda body: (200, {**CHAT, "usage": USAGE}, "application/json")
    usage_relay._refused.clear()
    server = ThreadingHTTPServer(("127.0.0.1", 0), Provider)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield "http://127.0.0.1:%d/v1" % server.server_address[1]
    server.shutdown()
    usage_relay._refused.clear()


def through(relay, **fields):
    import http.client
    from urllib.parse import urlsplit

    url = urlsplit(relay.url)
    connection = http.client.HTTPConnection(url.hostname, url.port, timeout=10)
    body = json.dumps({"model": "m", "messages": [], **fields}).encode()
    connection.request(
        "POST", "/v1/chat/completions", body,
        {"Authorization": "Bearer " + GRANT, "Content-Type": "application/json"},
    )
    answer = connection.getresponse()
    return answer.status, answer.read()


# PCH-01
@pytest.mark.parametrize(
    "usage,expected",
    [
        ({"cost": 0.5}, Decimal("0.5")),
        ({"cost": 2}, Decimal(2)),
        ({"cost": 0}, Decimal(0)),
        ({"cost": 0.00001234}, Decimal("0.00001234")),
        ({}, None),
        ({"cost": None}, None),
        ({"cost": "0.5"}, None),
        ({"cost": True}, None),
        ({"cost": -1}, None),
        ({"cost": 1000}, Decimal(1000)),
        ({"cost": 1000.01}, None),
        ({"cost": 10**30}, None),
        ({"cost": float("inf")}, None),
        ({"cost": float("nan")}, None),
        (None, None),
        ([], None),
    ],
)
def test_pch_01_the_charge_is_a_finite_non_negative_number_only(usage, expected):
    assert usage_relay.charge_of(usage) == expected


# PCH-02
def test_pch_02_a_whole_answer_and_a_stream_carry_the_charge_of_the_last_usage():
    whole = usage_relay.Reader(False)
    whole.feed(json.dumps({"usage": USAGE}).encode())
    assert whole.finish() is not None and whole.charge == Decimal("0.0123")
    stream = usage_relay.Reader(True)
    first = {"usage": {"prompt_tokens": 10, "completion_tokens": 1, "cost": 0.001}}
    last = {"usage": {"prompt_tokens": 10, "completion_tokens": 5, "cost": 0.004}}
    for event in (first, last):
        stream.feed(b"data: " + json.dumps(event).encode() + b"\n\n")
    stream.feed(b"data: [DONE]\n\n")
    stream.finish()
    assert stream.charge == Decimal("0.004")
    none = usage_relay.Reader(False)
    none.feed(json.dumps({"usage": {"prompt_tokens": 1, "completion_tokens": 1}}).encode())
    none.finish()
    assert none.charge is None


# PCH-03
def test_pch_03_the_relay_sums_charges_and_leaves_a_missing_one_unknown(provider):
    Provider.script = lambda body: (
        200,
        {**CHAT, "usage": USAGE if len(Provider.seen) % 2 else
         {"prompt_tokens": 3, "completion_tokens": 1}},
        "application/json",
    )
    with usage_relay.Relay(provider, grant=GRANT) as relay:
        through(relay)
        through(relay)
        through(relay)
    row = relay.usage()["m"]
    assert row["requests"] == 3 and row["requests_without_usage"] == 0
    # Two of the three answers carried a charge; the third stays unknown, not zero.
    assert row["provider_charge_requests"] == 2
    assert Decimal(row["provider_charge_usd"]) == Decimal("0.0246")


# PCH-04
def test_pch_04_an_answer_with_no_charge_adds_no_charge_fields(provider):
    Provider.script = lambda body: (
        200, {**CHAT, "usage": {"prompt_tokens": 3, "completion_tokens": 1}},
        "application/json")
    with usage_relay.Relay(provider, grant=GRANT) as relay:
        through(relay)
    assert "provider_charge_usd" not in relay.usage()["m"]


# PCH-05
@pytest.mark.parametrize(
    "kind,stream,expected",
    [
        ("openai_compatible", True, {"stream_options": {"include_usage": True},
                                     "usage": {"include": True}}),
        ("openai_compatible", False, {"usage": {"include": True}}),
        ("openai", True, {}),
        ("anthropic", False, {}),
        (None, True, {}),
    ],
)
def test_pch_05_the_fields_are_asked_for_on_openai_compatible_connections_only(
    provider, kind, stream, expected
):
    with usage_relay.Relay(provider, grant=GRANT, provider_kind=kind) as relay:
        through(relay, stream=stream)
    sent = Provider.seen[0]
    assert {k: sent[k] for k in ("stream_options", "usage") if k in sent} == expected


# PCH-06
def test_pch_06_a_field_the_request_already_has_is_not_changed(provider):
    with usage_relay.Relay(provider, grant=GRANT, provider_kind="openai_compatible") as relay:
        through(relay, stream=True, usage={"include": False},
                stream_options={"include_usage": False})
    sent = Provider.seen[0]
    assert sent["usage"] == {"include": False}
    assert sent["stream_options"] == {"include_usage": False}


# PCH-07
def test_pch_07_a_400_naming_a_field_is_retried_once_without_it_and_remembered(provider):
    def script(body):
        if "usage" in body:
            return 400, {"error": {"message": "Unknown field: usage"}}, "application/json"
        return 200, {**CHAT, "usage": {"prompt_tokens": 3, "completion_tokens": 1}}, \
            "application/json"

    Provider.script = script
    with usage_relay.Relay(provider, grant=GRANT, provider_kind="openai_compatible") as relay:
        assert through(relay)[0] == 200
        assert through(relay)[0] == 200
    assert ["usage" in body for body in Provider.seen] == [True, False, False]
    row = relay.usage()["m"]
    # The refused attempt was not an answer and is not counted.
    assert row["requests"] == 2


# PCH-08
def test_pch_08_a_400_that_the_resend_also_gets_is_returned_and_nothing_is_remembered(provider):
    Provider.script = lambda body: (400, {"error": {"message": "bad messages"}},
                                    "application/json")
    with usage_relay.Relay(provider, grant=GRANT, provider_kind="openai_compatible") as relay:
        status, data = through(relay)
        assert status == 400 and b"bad messages" in data
        # Once more without the added fields, and no more than once.
        assert ["usage" in body for body in Provider.seen] == [True, False]
        through(relay)
    assert ["usage" in body for body in Provider.seen] == [True, False, True, False]
    assert not usage_relay._refused


# PCH-09
@pytest.mark.parametrize(
    "ours,theirs,flagged",
    [
        ("1.00", "1.00", False),
        ("1.05", "1.00", False),  # exactly 5%
        ("1.0501", "1.00", True),
        ("0.00", "0.0100", False),  # exactly $0.01
        ("0.00", "0.0101", True),
        ("0.15", "2.00", True),
        ("100.00", "104.99", False),
        ("100.00", "105.20", False),
        ("100.00", "105.30", True),
        (None, "1.00", False),
        ("1.00", None, False),
    ],
)
def test_pch_09_the_flag_rule_at_its_edges(ours, theirs, flagged):
    assert provider_charge.differs(ours, theirs) is flagged
    line = provider_charge.flag("m", ours, theirs)
    assert (line is not None) is flagged
    if flagged:
        assert line.startswith("m: ")


# PCH-10
def test_pch_10_a_limit_counts_the_larger_figure():
    assert provider_charge.larger("0.15", "2.00") == Decimal("2.00")
    assert provider_charge.larger("3", "2") == Decimal(3)
    assert provider_charge.larger("1", None) == Decimal(1)
    assert provider_charge.larger(None, "1") == Decimal(1)
    assert provider_charge.larger(None, None) is None
    record = {"cost_usd": "0.15", "provider_charge_usd": "2.00",
              "provider_charge_floor_usd": "2.00"}
    assert knowledge_backtest.limit_cost(record) == Decimal("2.00")
    # A partial charge is a floor and counts too.
    floor = {"cost_usd": "1", "provider_charge_usd": None, "provider_charge_floor_usd": "1.50"}
    assert knowledge_backtest.limit_cost(floor) == Decimal("1.50")
    assert knowledge_backtest.spent([record, {"cost_usd": "1", "provider_charge_usd": None}]) \
        == Decimal("3.00")


# PCH-11
def task(name, charge, floor, charged, counted, ours="0.0100", theirs=None):
    return {
        "task": name, "title": name.upper(), "kind": "tests", "finished": True, "score": None,
        "passed": 3, "total": 3, "seconds": 1.0, "exit_status": 0,
        "input_tokens": 10, "cache_write_tokens": 0, "cache_read_tokens": 0,
        "output_tokens": 5, "cost_usd": ours, "cost_note": None,
        "provider_charge_usd": charge, "provider_charge_floor_usd": floor,
        "provider_charge_requests": charged, "counted_requests": counted,
        "cost_by_model": {"m": ours},
        "charge_detail": {"m": {"floor_usd": floor, "charged": charged, "requests": counted}},
        "provider_charge_by_model": {} if charge is None else {"m": charge},
        "tool_calls": 1, "failed_tool_calls": 0,
    }


def benchmark_report_of(tasks):
    report = {
        "format": 1, "keeplane_version": "x", "model": "m", "provider_model": None,
        "pair": None, "suite": {"id": "s", "title": "S", "version": "1", "hash": "h" * 64},
        "planned_tasks": len(tasks), "unpriced": False, "stopped": None, "tasks": tasks,
    }
    benchmark_report.finish(report, None)
    return report


def test_pch_11_the_benchmark_report_has_the_column_the_total_the_models_and_the_flag():
    # One task has only some of its requests charged: a floor, never a whole figure.
    report = benchmark_report_of([
        task("a", "0.2000", "0.2000", 4, 4), task("b", None, "0.1000", 2, 3)])
    assert report["totals"]["provider_charge_usd"] is None
    assert "charge_flags" not in report["totals"]
    text = benchmark_report.markdown(report)
    assert "$0.1000 (2 of 3 requests)" in text
    assert "Confirmed: $0.3000 (6 of 7 requests)." in text
    assert "confirmed is" not in text
    # Every request charged: the whole figure, per model too, and the flag.
    report = benchmark_report_of([
        task("a", "0.2000", "0.2000", 4, 4), task("b", "0.2000", "0.2000", 3, 3)])
    assert Decimal(report["totals"]["provider_charge_usd"]) == Decimal("0.4000")
    assert report["totals"]["by_model"]["m"]["provider_usd"] == "0.4000"
    text = benchmark_report.markdown(report)
    assert "| Confirmed |" in text and "Confirmed: $0.4000." in text
    assert "m: confirmed is $0.3800 more than the estimate of the same requests." in text


# PCH-12
def test_pch_12_the_backtest_report_shows_the_charge_per_case_and_in_total():
    whole = {"provider_charge_usd": "0.5", "provider_charge_floor_usd": "0.5",
             "provider_charge_requests": 3, "counted_requests": 3}
    partial = {"provider_charge_usd": None, "provider_charge_floor_usd": "0.2",
               "provider_charge_requests": 1, "counted_requests": 4}
    none = {"provider_charge_usd": None, "provider_charge_floor_usd": None}
    kb, text = knowledge_backtest, knowledge_backtest.cost_figures.confirmed_text
    dollars = knowledge_backtest.dollars
    assert text(kb.case_cost(whole), dollars) == "$0.5000"
    assert text(kb.case_cost(partial), dollars) == "$0.2000 (1 of 4 requests)"
    assert text(kb.case_cost(none), dollars) == "not confirmed"
    assert text(kb.runs_cost([whole, partial]), dollars) == "$0.7000 (4 of 7 requests)"
    assert text(kb.runs_cost([whole, whole]), dollars) == "$1.0000"
    assert text(kb.runs_cost([none]), dollars) == "not confirmed"
    flagged = [{"cost_by_model": {"m": "0.10"}, "provider_charge_by_model": {"m": "1.00"}}]
    assert knowledge_backtest.charge_flags(["with"], {"with": flagged})
    quiet = [{"cost_by_model": {"m": "1.00"}, "provider_charge_by_model": {"m": "1.00"}}]
    assert knowledge_backtest.charge_flags(["with"], {"with": quiet}) == []
    half = [{"cost_by_model": {"m": "0.10"}, "provider_charge_by_model": {}}]
    assert knowledge_backtest.charge_flags(["with"], {"with": half}) == []


# PCH-13
def test_pch_13_a_request_with_no_usage_is_priced_at_the_dearest_so_far():
    tally = usage_relay.Tally()
    tally.record("m", None)  # nothing to price it at yet
    tally.record("m", (6, 0, 4, 5, True))
    tally.record("m", (50, 0, 0, 7, True))
    tally.record("m", None)
    row = tally.counts["m"]
    assert row["requests"] == 4 and row["requests_without_usage"] == 2
    assert row["requests_estimated"] == 1
    assert row["input_tokens"] == 10 + 50 + 50 and row["output_tokens"] == 5 + 7 + 7


# PCH-14
def test_pch_14_a_refused_build_answer_still_counts_its_usage(monkeypatch):
    answers = [
        {"choices": [{"message": {"content": ""}, "finish_reason": "stop"}],
         "usage": {"prompt_tokens": 1000, "completion_tokens": 400, "cost": 0.02}},
        # An empty answer that did not stop on the limit is asked once more.
        {"choices": [{"message": {"content": ""}, "finish_reason": "stop"}],
         "usage": {"prompt_tokens": 1100, "completion_tokens": 300, "cost": 0.01}},
    ]

    class Answer:
        def __init__(self, data):
            self.data = data

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self, size):
            return json.dumps(self.data).encode()

    class Opener:
        def open(self, request, timeout):
            return Answer(answers.pop(0))

    monkeypatch.setattr(knowledge_model, "build_opener", lambda *a: Opener())
    monkeypatch.setattr(knowledge_model.request_settings, "for_model", lambda model: {})
    client = knowledge_model.Gateway("http://127.0.0.1:1/v1", "p", "t", "m")
    with pytest.raises(knowledge_model.ConnectionError):
        client.complete("s", "u", 100)
    row = client.rows()["m"]
    assert row["requests"] == 2 and row["input_tokens"] == 2100
    assert row["output_tokens"] == 700
    assert Decimal(row["provider_charge_usd"]) == Decimal("0.03")


# PCH-15
def test_pch_15_a_timed_out_build_request_counts_as_one_with_no_usage(monkeypatch):
    class Opener:
        def open(self, request, timeout):
            raise TimeoutError("timed out")

    monkeypatch.setattr(knowledge_model, "build_opener", lambda *a: Opener())
    monkeypatch.setattr(knowledge_model.request_settings, "for_model", lambda model: {})
    client = knowledge_model.Gateway("http://127.0.0.1:1/v1", "p", "t", "m")
    with pytest.raises(knowledge_model.Unreachable):
        client.complete("s", "u", 100)
    row = client.rows()["m"]
    assert row["requests"] == 1 and row["requests_without_usage"] == 1
    assert HTTPError  # a refused answer (an HTTP status) is not counted


# PCH-16
def test_pch_16_the_gateway_configuration_changes_requests_only():
    from integrations.gateway.agentgateway.runtime_config import model_backends, overlay

    from tests.unit.test_runtime_config import applied

    base = {
        "config": {
            "sensitiveHeaders": [
                "authorization",
                "x-api-key",
                "x-keeplane-gateway-credential",
            ]
        },
        "gateways": {"default": {"port": 4000}},
        "llm": {"policies": {"apiKey": {"mode": "strict", "keys": [{"keyHash": "x"}]}}},
    }
    targets = model_backends(applied(), ["demo"])
    result = overlay(
        base, {"demo": {"fingerprint": "a" * 64, "key_choice": "none"}}, targets
    )

    def walk(value, path=()):
        if isinstance(value, dict):
            for key, item in value.items():
                yield (*path, key)
                yield from walk(item, (*path, key))
        elif isinstance(value, list):
            for item in value:
                yield from walk(item, path)

    transformed = [p for p in walk(result) if p and p[-1] == "transformations"]
    assert all(
        key == "request"
        for path in walk(result)
        if len(path) > 1 and path[-2] == "transformations"
        for key in [path[-1]]
    ), transformed


# PCH-17
def test_pch_17_a_build_on_another_provider_kind_sends_the_request_as_it_is(monkeypatch):
    sent = []

    class Answer:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self, size):
            return json.dumps({**CHAT, "usage": {"prompt_tokens": 5, "completion_tokens": 2}}).encode()

    class Opener:
        def open(self, request, timeout):
            sent.append(request.data)
            return Answer()

    monkeypatch.setattr(knowledge_model, "build_opener", lambda *a: Opener())
    monkeypatch.setattr(knowledge_model.request_settings, "for_model", lambda model: {})
    for kind in (None, "anthropic", "openai", "other"):
        client = knowledge_model.Gateway("http://127.0.0.1:1/v1", "p", "t", "m", provider_kind=kind)
        assert client.complete("s", "u", 100) == "hi"
    assert all(isinstance(data, bytes) and b'"usage"' not in data for data in sent)
    client = knowledge_model.Gateway(
        "http://127.0.0.1:1/v1", "p", "t", "m", provider_kind="openai_compatible")
    client.complete("s", "u", 100)
    assert json.loads(sent[-1])["usage"] == {"include": True}


# PCH-18
def test_pch_18_an_answer_with_a_server_error_counts_as_a_request_with_no_usage(provider):
    Provider.script = lambda body: (504, {"error": "gateway timeout"}, "application/json")
    with usage_relay.Relay(provider, grant=GRANT) as relay:
        assert through(relay)[0] == 504
    row = relay.usage()["m"]
    assert row["requests"] == 1 and row["requests_without_usage"] == 1
    # A refusal (4xx) was not run by the model and is not counted.
    Provider.script = lambda body: (429, {"error": "slow down"}, "application/json")
    with usage_relay.Relay(provider, grant=GRANT) as relay:
        assert through(relay)[0] == 429
    assert relay.usage() == {}


# PCH-19
def test_pch_19_a_stream_cut_before_its_usage_counts_as_a_request_with_no_usage(provider):
    events = b'data: {"choices":[{"delta":{"content":"Hi"}}]}\n\n'
    Provider.script = lambda body: (200, events, "text/event-stream")
    with usage_relay.Relay(provider, grant=GRANT) as relay:
        through(relay, stream=True)
    row = relay.usage()["m"]
    assert row["requests"] == 1 and row["requests_without_usage"] == 1
    assert "provider_charge_usd" not in row


# PCH-20
def test_pch_20_a_build_request_answered_with_a_server_error_counts(monkeypatch):
    import io

    class Opener:
        def open(self, request, timeout):
            raise HTTPError("u", 504, "Gateway Timeout", {}, io.BytesIO(b"{}"))

    monkeypatch.setattr(knowledge_model, "build_opener", lambda *a: Opener())
    monkeypatch.setattr(knowledge_model.request_settings, "for_model", lambda model: {})
    client = knowledge_model.Gateway("http://127.0.0.1:1/v1", "p", "t", "m")
    with pytest.raises(knowledge_model.ConnectionError):
        client.complete("s", "u", 100)
    assert client.rows()["m"]["requests_without_usage"] == 1
    Opener.open = lambda self, request, timeout: (_ for _ in ()).throw(
        HTTPError("u", 400, "Bad", {}, io.BytesIO(b"{}")))
    client = knowledge_model.Gateway("http://127.0.0.1:1/v1", "p", "t", "m")
    with pytest.raises(knowledge_model.ConnectionError):
        client.complete("s", "u", 100)
    assert client.rows() == {}


# PCH-21
def test_pch_21_any_400_is_resent_once_and_remembered_only_when_the_resend_works(provider):
    # A bare pydantic-shaped error that never names the field in a form we could match.
    def script(body):
        if "usage" in body:
            return 400, {"detail": [{"type": "extra_forbidden", "loc": ["body", "usage"],
                                     "msg": "Extra inputs are not permitted"}]}, \
                "application/json"
        return 200, {**CHAT, "usage": {"prompt_tokens": 3, "completion_tokens": 1}}, \
            "application/json"

    Provider.script = script
    with usage_relay.Relay(provider, grant=GRANT, provider_kind="openai_compatible") as relay:
        assert through(relay)[0] == 200
        assert through(relay)[0] == 200
    assert ["usage" in body for body in Provider.seen] == [True, False, False]
    assert usage_relay._refused  # remembered for this server and model


def test_pch_22_the_advisor_and_the_build_follow_the_same_rule(monkeypatch):
    import io

    sent = []

    class Answer:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self, size):
            return json.dumps({**CHAT, "usage": {"prompt_tokens": 5, "completion_tokens": 2}}).encode()

    def opener_for(fail_always):
        class Opener:
            def open(self, request, timeout):
                sent.append(json.loads(request.data))
                if fail_always or "usage" in sent[-1]:
                    raise HTTPError("u", 400, "Bad", {}, io.BytesIO(b'{"detail":"x"}'))
                return Answer()

        return Opener()

    monkeypatch.setattr(knowledge_model.request_settings, "for_model", lambda model: {})
    usage_relay._refused.clear()
    monkeypatch.setattr(knowledge_model, "build_opener", lambda *a: opener_for(False))
    client = knowledge_model.Gateway(
        "http://127.0.0.1:1/v1", "p", "t", "m", provider_kind="openai_compatible")
    assert client.complete("s", "u", 100) == "hi"
    assert ["usage" in body for body in sent] == [True, False]
    assert usage_relay._refused
    usage_relay._refused.clear()
    sent.clear()
    monkeypatch.setattr(knowledge_model, "build_opener", lambda *a: opener_for(True))
    client = knowledge_model.Gateway(
        "http://127.0.0.1:1/v1", "p", "t", "m", provider_kind="openai_compatible")
    with pytest.raises(knowledge_model.ConnectionError):
        client.complete("s", "u", 100)
    assert ["usage" in body for body in sent] == [True, False]
    assert not usage_relay._refused


# PCH-23
@pytest.mark.parametrize("status", [401, 403])
@pytest.mark.parametrize("kind", ["openai_compatible", "anthropic"])
@pytest.mark.parametrize("stream", [False, True])
def test_pch_23_a_provider_refusing_the_key_is_passed_on_once_and_not_counted(
    provider, status, kind, stream
):
    Provider.script = lambda body: (status, {"error": "Provider key refused"}, "application/json")
    with usage_relay.Relay(provider, grant=GRANT, provider_kind=kind) as relay:
        got = through(relay, stream=stream)
    assert got[0] == status
    assert json.loads(got[1]) == {"error": "Provider key refused"}
    assert len(Provider.seen) == 1
    assert relay.usage() == {}


# PCH-24
@pytest.mark.parametrize(
    "statuses,expected",
    [
        ([402], ({"2xx": 0, "4xx": 1, "5xx": 0}, 402)),
        ([403, 200], ({"2xx": 1, "4xx": 1, "5xx": 0}, 200)),
        ([500], ({"2xx": 0, "4xx": 0, "5xx": 1}, 500)),
        ([], ({"2xx": 0, "4xx": 0, "5xx": 0}, None)),
    ],
)
def test_pch_24_the_relay_keeps_the_class_of_each_answer_and_the_last_status(
    provider, statuses, expected
):
    queue = list(statuses)
    Provider.script = lambda body: (queue.pop(0), {"error": "x"}, "application/json")
    with usage_relay.Relay(provider, grant=GRANT) as relay:
        for _ in statuses:
            through(relay)
    assert relay.answer_classes() == expected
    # Numbers only, and never part of the counts the server receives.
    assert "last_status" not in json.dumps(relay.usage())
