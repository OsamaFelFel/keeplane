"""A turn stops at its own cost cap (CC-01 to CC-09).

Cases: tests/unit/case-cost-cap-cases.md. A stand-in gateway on loopback; no model.
"""

import http.client
import json
import subprocess
import sys
import threading
import time
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from components.cli import keeplane, opencode_adapter, usage_relay

GRANT = "kpc_" + "g" * 43
RATES = {"claude-test": {"new": 1, "write": 1, "read": 1, "output": 1}}


class Gateway(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    usage = None
    seen = None

    def log_message(self, *args):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        type(self).seen.append(self.path)
        body = {
            "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
            "usage": dict(type(self).usage),
        }
        data = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


@pytest.fixture
def gateway():
    Gateway.seen = []
    Gateway.usage = {"prompt_tokens": 100_000, "completion_tokens": 0}  # $0.10 at $1/M
    http_server = ThreadingHTTPServer(("127.0.0.1", 0), Gateway)
    threading.Thread(
        target=http_server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
    ).start()
    Gateway.url = "http://127.0.0.1:%d/v1" % http_server.server_port
    yield Gateway
    http_server.shutdown()
    http_server.server_close()


def ask(relay, token=None):
    """One chat request through the relay: its status."""
    connection = http.client.HTTPConnection("127.0.0.1", relay.server.server_address[1])
    body = json.dumps({"model": "claude-test", "messages": []})
    connection.request(
        "POST",
        "/v1/chat/completions",
        body,
        {"Authorization": "Bearer " + (token or GRANT), "Content-Type": "application/json"},
    )
    answer = connection.getresponse()
    answer.read()
    connection.close()
    if answer.status == 200:
        # The relay counts a request just after it has sent the answer on.
        wanted = ask.sent.get(id(relay), 0) + 1
        ask.sent[id(relay)] = wanted
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if sum(r["requests"] for r in relay.usage().values()) >= wanted:
                break
            time.sleep(0.005)
    return answer.status


ask.sent = {}


def ten(relay):
    return [ask(relay) for _ in range(10)]


def test_ten_requests_stop_after_the_one_that_crosses_the_cap(gateway):
    # CC-01: $0.10 a request, cap $0.25: the third crosses it and is finished and counted.
    with usage_relay.Relay(gateway.url, grant=GRANT, max_usd="0.25", rates=RATES) as relay:
        statuses = ten(relay)
        assert statuses == [200, 200, 200] + [403] * 7
        assert relay.capped.is_set()
        row = relay.usage()["claude-test"]
    assert row["requests"] == 3
    assert row["input_tokens"] == 300_000
    assert len(gateway.seen) == 3  # nothing more was sent to the model


def test_the_request_in_flight_is_counted_so_the_cap_can_be_passed_by_one(gateway):
    # CC-02: the cap is $0.15; the second request takes the cost to $0.20.
    with usage_relay.Relay(gateway.url, grant=GRANT, max_usd="0.15", rates=RATES) as relay:
        assert ask(relay) == 200 and not relay.capped.is_set()
        assert ask(relay) == 200 and relay.capped.is_set()
        assert relay.cost_so_far() == Decimal("0.2")
        assert ask(relay) == 403
    assert relay.usage()["claude-test"]["requests"] == 2


def test_the_cost_is_the_larger_of_the_estimate_and_the_providers_charge(gateway):
    # CC-03: a charge above the estimate decides; a lower one does not lower it.
    gateway.usage = {"prompt_tokens": 100_000, "completion_tokens": 0, "cost": 0.3}
    with usage_relay.Relay(gateway.url, grant=GRANT, max_usd="0.5", rates=RATES) as relay:
        assert [ask(relay), ask(relay), ask(relay)] == [200, 200, 403]
        assert relay.cost_so_far() == Decimal("0.6")
    gateway.usage = {"prompt_tokens": 100_000, "completion_tokens": 0, "cost": 0.01}
    with usage_relay.Relay(gateway.url, grant=GRANT, max_usd="0.25", rates=RATES) as relay:
        assert [ask(relay) for _ in range(4)] == [200, 200, 200, 403]
        assert relay.cost_so_far() == Decimal("0.3")
    # With no rates for the model, only the provider's charges count.
    gateway.usage = {"prompt_tokens": 100_000, "completion_tokens": 0, "cost": 0.2}
    with usage_relay.Relay(gateway.url, grant=GRANT, max_usd="0.3") as relay:
        assert [ask(relay), ask(relay), ask(relay)] == [200, 200, 403]
        assert relay.cost_so_far() == Decimal("0.4")


def test_each_kind_is_priced_at_its_own_rate(gateway):
    # CC-04: 10,000 written at $4, 80,000 read at $0.5, 10,000 new at $2, 5,000 out at $10.
    gateway.usage = {
        "prompt_tokens": 100_000,
        "completion_tokens": 5_000,
        "prompt_tokens_details": {"cached_tokens": 80_000, "cache_write_tokens": 10_000},
    }
    rates = {"claude-test": {"new": 2, "write": 4, "read": "0.5", "output": 10}}
    with usage_relay.Relay(gateway.url, grant=GRANT, max_usd="100", rates=rates) as relay:
        ask(relay)
        row = relay.usage()["claude-test"]
        assert (row["cache_write_tokens"], row["cache_read_tokens"]) == (10_000, 80_000)
        assert relay.cost_so_far() == Decimal("0.04") + Decimal("0.04") + Decimal("0.02") + Decimal("0.05")


def test_no_cap_changes_nothing(gateway):
    # CC-05
    with usage_relay.Relay(gateway.url, grant=GRANT) as relay:
        assert ten(relay) == [200] * 10
        assert not relay.capped.is_set()
        assert relay.usage()["claude-test"]["requests"] == 10
    assert len(gateway.seen) == 10


@pytest.mark.parametrize("bad", [0, "0", -1, "-0.5", "abc", "NaN", "Infinity", True, 1.5])
def test_a_cap_must_be_a_number_above_zero(bad):
    # CC-06: a float is not accepted either (text or a Decimal keeps the figure exact).
    with pytest.raises(usage_relay.RelayError):
        usage_relay.Relay("http://127.0.0.1:9/v1", grant=GRANT, max_usd=bad)


def test_rates_need_four_prices():
    with pytest.raises(usage_relay.RelayError):
        usage_relay.Relay(
            "http://127.0.0.1:9/v1", grant=GRANT, max_usd=1, rates={"m": {"new": 1}}
        )


def sleeper():
    return [sys.executable, "-c", "import time; time.sleep(60)"]


def test_a_turn_waiting_on_its_runtime_stops_when_the_cap_is_reached():
    # CC-07: stopped like a time limit, quickly, with what it had printed kept.
    stop = threading.Event()
    threading.Timer(0.3, stop.set).start()
    command = [sys.executable, "-c", "import time; print('partial', flush=True); time.sleep(60)"]
    started = time.monotonic()
    with pytest.raises(opencode_adapter.CostCapped) as stopped:
        opencode_adapter.coding_turn(
            command, input="", env=None, cwd=None, timeout=60, stop=stop
        )
    assert time.monotonic() - started < 15
    assert isinstance(stopped.value, subprocess.TimeoutExpired)
    assert isinstance(stopped.value, opencode_adapter.TimedOut)
    assert "partial" in (stopped.value.output or "")


def test_the_time_limit_and_a_finished_turn_are_unchanged_with_a_stop_event():
    # CC-08
    stop = threading.Event()
    with pytest.raises(subprocess.TimeoutExpired) as stopped:
        opencode_adapter.coding_turn(
            sleeper(), input="", env=None, cwd=None, timeout=0.6, stop=stop
        )
    assert not isinstance(stopped.value, opencode_adapter.CostCapped)
    done = opencode_adapter.coding_turn(
        [sys.executable, "-c", "import sys; print(sys.stdin.read().upper())"],
        input="hello",
        env=None,
        cwd=None,
        timeout=20,
        stop=stop,
    )
    assert done.returncode == 0 and done.stdout.strip() == "HELLO"


def test_the_command_reads_the_cap_and_ends_with_its_own_status(monkeypatch, capsys):
    # CC-09: `keeplane code --max-usd` passes the cap on; a stopped turn exits 125.
    seen = {}

    def run(*args, **kwargs):
        seen.update(kwargs)
        stopped = opencode_adapter.CostCapped(["opencode"], 300)
        stopped.cap = kwargs["max_usd"]
        stopped.output = "partial output\n"
        raise stopped

    monkeypatch.setattr(keeplane.coding, "run", run)
    monkeypatch.setattr(keeplane.sign_in_again, "signed_in", lambda profile: True)
    monkeypatch.setattr(
        sys, "argv",
        ["keeplane", "code", "--max-usd", "0.75", "--cost-rates", "1,1.25,0.1,5", "do it"],
    )
    assert keeplane.main() == 125
    assert seen["max_usd"] == Decimal("0.75")
    assert seen["cost_rates"] == {
        "new": Decimal(1), "write": Decimal("1.25"), "read": Decimal("0.1"), "output": Decimal(5)
    }
    shown = capsys.readouterr()
    assert "partial output" in shown.out
    assert "stopped at its cost cap of $0.75" in shown.err
    # Without the option nothing about a cap is passed.
    seen.clear()
    monkeypatch.setattr(keeplane.coding, "run", lambda *a, **k: seen.update(k) or (_ for _ in ()).throw(SystemExit(0)))
    monkeypatch.setattr(sys, "argv", ["keeplane", "code", "do it"])
    with pytest.raises(SystemExit):
        keeplane.main()
    assert "max_usd" not in seen


@pytest.mark.parametrize("bad", ["0", "-1", "abc", "NaN", "Infinity"])
def test_the_option_refuses_what_is_not_a_cost(bad, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["keeplane", "code", "--max-usd", bad, "do it"])
    with pytest.raises(SystemExit) as refused:
        keeplane.main()
    assert refused.value.code == 2
    assert "--max-usd" in capsys.readouterr().err


def test_the_rates_option_needs_four_numbers():
    with pytest.raises(Exception):
        keeplane.cost_rates("1,2,3")
    with pytest.raises(Exception):
        keeplane.cost_rates("1,2,3,-4")
    assert keeplane.cost_rates("1,2,3,4")["output"] == Decimal(4)


def test_the_cap_rates_are_the_given_ones_or_the_servers_list_rates(monkeypatch):
    from components.cli import coding

    asked = []

    def price(issuer, model, token):
        asked.append(model)
        rate = None if model == "unpriced" else {
            "input_per_million": "3", "output_per_million": "15"}
        return {"model": model, "price": rate, "provider_model": None}

    monkeypatch.setattr(coding, "model_price", price)
    given = {"new": 1, "write": 2, "read": 3, "output": 4}
    assert coding.cap_rates("i", "t", ["a"], given) == {"a": given}
    assert asked == []
    rates = coding.cap_rates("i", "t", ["a", "unpriced"])
    # No cache discount: every input kind at the input rate, so never too low.
    assert rates == {"a": {"new": "3", "write": "3", "read": "3", "output": "15"}}
    assert asked == ["a", "unpriced"]


# ------------------------------------------------------- the race at the stop


class FlipsOnce(threading.Event):
    """An event that reads unset once, then set: the cap is reached as the runtime ends."""

    def __init__(self):
        super().__init__()
        self.reads = 0

    def is_set(self):
        self.reads += 1
        return self.reads > 1


def test_a_runtime_that_ends_by_itself_as_the_cap_is_reached_is_still_capped():
    # CC-10: refused after the cap, the runtime exits 1 within the same poll step. The
    # turn is a capped one (exit 125), never a failed one.
    process = subprocess.Popen(
        [sys.executable, "-c", "import sys; print('{\"type\":\"error\"}'); sys.exit(1)"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    with pytest.raises(opencode_adapter.CostCapped):
        opencode_adapter._wait_or_stop(process, "", 30, FlipsOnce(), ["runtime"], step=5)
    # Never set: a runtime that ends is just returned.
    process = subprocess.Popen(
        [sys.executable, "-c", "print('done')"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    assert opencode_adapter._wait_or_stop(process, "", 30, threading.Event(), ["r"])[0] == "done\n"


# ----------------------------------------------------- a cap never goes blind


def test_a_first_request_with_no_readable_usage_stops_the_turn(gateway):
    # CC-11: it must not count as zero; with nothing to price it by the turn is stopped.
    gateway.usage = {}
    with usage_relay.Relay(gateway.url, grant=GRANT, max_usd="0.01", rates=RATES) as relay:
        assert ask(relay) == 200
        assert relay.capped.is_set()
        assert relay.cap_reason == usage_relay.CAP_BLIND
        assert ask(relay) == 403


def test_a_later_request_with_no_usage_is_priced_at_the_dearest_so_far(gateway):
    # CC-12
    with usage_relay.Relay(gateway.url, grant=GRANT, max_usd="0.25", rates=RATES) as relay:
        assert ask(relay) == 200
        gateway.usage = {}
        assert ask(relay) == 200
        assert relay.cost_so_far() == Decimal("0.2")
        assert not relay.capped.is_set()
        assert ask(relay) == 200
        assert relay.capped.is_set() and relay.cap_reason is None
        assert relay.cost_so_far() == Decimal("0.3")


def test_a_model_with_no_rates_needs_a_charge(gateway):
    # CC-13
    with usage_relay.Relay(gateway.url, grant=GRANT, max_usd="5") as relay:
        assert ask(relay) == 200
        assert relay.capped.is_set() and relay.cap_reason == usage_relay.CAP_BLIND
    gateway.usage = {"prompt_tokens": 10, "completion_tokens": 1, "cost": 0.4}
    with usage_relay.Relay(gateway.url, grant=GRANT, max_usd="5") as relay:
        assert [ask(relay) for _ in range(3)] == [200] * 3
        assert not relay.capped.is_set() and relay.cost_so_far() == Decimal("1.2")


def test_a_free_model_is_never_blind_and_counts_charges_only(gateway):
    # CC-14
    free = {"claude-test": dict.fromkeys(("new", "write", "read", "output"), 0)}
    gateway.usage = {}
    with usage_relay.Relay(gateway.url, grant=GRANT, max_usd="0.01", rates=free) as relay:
        assert [ask(relay) for _ in range(3)] == [200] * 3
        assert not relay.capped.is_set()
    gateway.usage = {"prompt_tokens": 10, "completion_tokens": 1, "cost": 0.02}
    with usage_relay.Relay(gateway.url, grant=GRANT, max_usd="0.01", rates=free) as relay:
        assert [ask(relay), ask(relay)] == [200, 403]


def test_a_capped_relay_does_not_ask_the_advisor(gateway):
    # CC-15
    with usage_relay.Relay(gateway.url, grant=GRANT, max_usd="0.05", rates=RATES) as relay:
        ask(relay)
        assert relay.capped.is_set()
        sent = len(gateway.seen)
        with pytest.raises(OSError):
            relay.post_gateway("/chat/completions", b"{}", {}, 5)
        assert len(gateway.seen) == sent


# ------------------------------------------------ the wiring, option to relay

from tests.unit.test_cli_project_profile import (  # noqa: E402,F401
    code,
    connected,
    runtime,
)


@pytest.fixture
def adapter(monkeypatch):
    seen = []

    def run(*args, **kwargs):
        seen.append(kwargs)
        return subprocess.CompletedProcess(args, 0, "Done.\n", "")

    monkeypatch.setattr(opencode_adapter, "run", run)
    return seen


def test_the_option_reaches_the_adapter(connected, runtime, adapter, monkeypatch, tmp_path):  # noqa: F811
    # CC-16
    import uuid

    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path,
                "--max-usd", "0.5", "--cost-rates", "1,2,3,4") == 0
    assert adapter[0]["max_usd"] == Decimal("0.5")
    assert adapter[0]["rates"] == {
        "coder": {"new": Decimal(1), "write": Decimal(2), "read": Decimal(3), "output": Decimal(4)}}
    adapter.clear()
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path) == 0
    assert "max_usd" not in adapter[0]


def test_a_cap_with_no_price_and_no_rates_is_refused_before_any_request(  # noqa: F811
    connected, runtime, adapter, monkeypatch, tmp_path, capsys  # noqa: F811
):
    # CC-17
    import uuid
    from components.cli import coding

    monkeypatch.setattr(
        coding, "model_price", lambda *a: {"model": "coder", "price": None, "provider_model": None})
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path,
                "--max-usd", "0.5") == 1
    assert "needs rates or a provider that reports its charge" in capsys.readouterr().err
    assert adapter == []


def test_free_rates_are_allowed_with_a_notice(connected, runtime, adapter, monkeypatch, tmp_path, capsys):  # noqa: F811
    # CC-18
    import uuid

    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path,
                "--max-usd", "0.5", "--cost-rates", "0,0,0,0") == 0
    assert "only the provider's own charges count" in capsys.readouterr().err


def stand_in_runtime(tmp_path, requests=10):
    """A runtime that posts `requests` chat requests through the relay it is configured
    with, and ends with exit 1 when one is refused (as the real one does)."""
    binary = tmp_path / "opencode"
    binary.write_text(
        "#!%s\n" % sys.executable
        + '''
import json, os, sys, urllib.request, urllib.error
if "--version" in sys.argv:
    print("2.0.27"); raise SystemExit(0)
sys.stdin.read()
def find(value):
    if isinstance(value, dict):
        if "baseURL" in value:
            return value["baseURL"]
        for item in value.values():
            found = find(item)
            if found:
                return found
    return None
base = find(json.loads(os.environ["OPENCODE_CONFIG_CONTENT"]))
for number in range(%d):
    request = urllib.request.Request(
        base + "/chat/completions", json.dumps({"model": "claude-test", "messages": []}).encode(),
        {"Authorization": "Bearer " + os.environ["KEEPLANE_RUNTIME_GRANT"],
         "Content-Type": "application/json"})
    try:
        urllib.request.urlopen(request).read()
    except urllib.error.HTTPError:
        print(json.dumps({"type": "error"}))
        raise SystemExit(1)
print(json.dumps({"type": "text"}))
''' % requests
    )
    binary.chmod(0o755)
    return binary


def test_a_real_turn_through_the_adapter_stops_at_its_cap(gateway, tmp_path):
    # CC-19: the option reaches the relay and the stop reaches the runtime's wait. Dropping
    # max_usd or rates from the relay's call, or the stop event from the turn, fails this.
    binary = stand_in_runtime(tmp_path)
    with pytest.raises(opencode_adapter.CostCapped) as stopped:
        opencode_adapter.run(
            binary, tmp_path, gateway.url, "claude-test", "go", GRANT, 60,
            max_usd=Decimal("0.25"), rates=RATES,
        )
    assert stopped.value.cap == Decimal("0.25")
    assert stopped.value.usage["claude-test"]["requests"] == 3
    assert len(gateway.seen) == 3
    # With no cap the same runtime finishes all ten.
    gateway.seen.clear()
    done = opencode_adapter.run(binary, tmp_path, gateway.url, "claude-test", "go", GRANT, 60)
    assert done.returncode == 0 and len(gateway.seen) == 10
