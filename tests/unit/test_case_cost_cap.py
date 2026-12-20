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
