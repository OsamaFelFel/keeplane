"""Trimming by provider (ADR 034 section 4, task 015-17).

A recorded long conversation (tests/unit/trim_fixture.py) is sent as a growing
request. On a provider whose cache is in use, requests below the model's limit
are forwarded exactly as with trimming off; after the pass, consecutive requests
share the same trimmed start. Where no cache is in use, the bodies are those of
the rule of K, T and B, as before.
"""

import hashlib
import json
import math
import random
from decimal import Decimal
from pathlib import Path

import pytest

from components.cli import result_cache, result_trim, usage_relay
from tests.unit import test_cli_usage as usage_base
from tests.unit import trim_fixture as fixture

PATH = "/v1/chat/completions"
GRANT, Gateway, call = usage_base.GRANT, usage_base.Gateway, usage_base.call
gateway = usage_base.gateway

WINDOW = 40000  # a small W, so that the conversation passes 0.75 * W
LIMIT_CHARS = 0.75 * WINDOW * result_trim.CHARS_PER_TOKEN
COUNT = 70
PRICE_LIST = (
    Path(__file__).resolve().parents[2]
    / "components/control-plane/model_registry/prices/list-prices.json"
)

CACHE_KINDS = [("anthropic", True), ("openai", False)]
TRIM_KINDS = [("other", False), ("openai_compatible", False), ("anthropic", False), (None, False)]


@pytest.fixture
def settings(tmp_path):
    cache = result_cache.Cache(tmp_path / "cache" / "results" / "p1")
    return result_trim.Settings(cache, str(tmp_path))


def mode_of(kind, prompt_cache):
    return result_trim.mode_for(kind, prompt_cache)


def forwarded(settings, kind, prompt_cache, count, allowed=True):
    """The request body the relay would send on, with trimming allowed or not."""
    body = fixture.body(count)
    trimmed_to = None
    if allowed:
        done = settings.apply(PATH, body, mode=mode_of(kind, prompt_cache), window=WINDOW)
        body, trimmed_to = done.body, done.last
    if prompt_cache and kind in (None, "anthropic"):
        body = usage_relay.with_breakpoints(PATH, body, trimmed_to)
    return body


def test_the_fixture_is_long_enough():
    messages = fixture.messages(COUNT)
    sizes = [len(m["content"]) for m in messages if m["role"] == "tool"]
    assert len(sizes) == COUNT and 2000 <= min(sizes) and max(sizes) <= 20000
    assert sum(sizes) > 24000 and len(fixture.body(COUNT)) > LIMIT_CHARS


# The mode is one small function of the provider kind and whether markers are in use.
@pytest.mark.parametrize(
    "kind,cache,expected",
    [
        ("anthropic", True, "cache"),
        ("anthropic", False, "trim"),
        ("openai", False, "cache"),
        ("openai", True, "cache"),
        ("openai_compatible", False, "trim"),
        ("openai_compatible", True, "trim"),
        ("other", False, "trim"),
        ("other", True, "trim"),
        (None, True, "cache"),
        (None, False, "trim"),
    ],
)
def test_the_mode_follows_the_provider_kind_and_the_markers(kind, cache, expected):
    assert result_trim.mode_for(kind, cache) == expected


def test_the_relay_fixes_its_mode_from_the_kind_and_the_server_answer():
    for kind, cache, expected in [("anthropic", True, "cache"), ("anthropic", False, "trim"),
                                  ("openai", False, "cache"), ("other", True, "trim"),
                                  ("openai_compatible", False, "trim"), (None, False, "trim")]:
        relay = usage_relay.Relay("http://127.0.0.1:9", grant=GRANT, prompt_cache=cache,
                                  provider_kind=kind)
        relay.server.server_close()
        assert relay.trim_mode == expected
        assert relay.window == result_trim.DEFAULT_WINDOW
    relay = usage_relay.Relay("http://127.0.0.1:9", grant=GRANT, context_window=200000)
    relay.server.server_close()
    assert relay.window == 200000
    for bad in (0, -1, "9", 1.5, True):
        relay = usage_relay.Relay("http://127.0.0.1:9", grant=GRANT, context_window=bad)
        relay.server.server_close()
        assert relay.window == result_trim.DEFAULT_WINDOW


def sent_through_the_relay(gateway, settings, kind, cache, window, counts=range(1, COUNT + 1)):
    """The bodies the gateway gets for the growing conversation, through a real relay."""
    Gateway.seen.clear()
    with usage_relay.Relay(gateway.url, grant=GRANT, prompt_cache=cache, provider_kind=kind,
                           trimming=settings, context_window=window) as relay:
        for count in counts:
            assert call(relay.url, body=fixture.body(count))[0] == 200
    return [row["body"] for row in Gateway.seen], relay


@pytest.mark.parametrize("kind,cache", CACHE_KINDS)
def test_below_the_limit_every_request_is_forwarded_as_with_trimming_off(gateway, tmp_path, kind, cache):
    # A window that keeps all 70 requests below 0.75 * W, long past K + 8 results and T.
    wide = 400000
    assert len(fixture.body(COUNT)) / 3 <= 0.75 * wide
    def settings(name):
        return result_trim.Settings(result_cache.Cache(tmp_path / name / "results" / "p1"), str(tmp_path))
    allowed, relay = sent_through_the_relay(gateway, settings("a"), kind, cache, wide)
    off, _ = sent_through_the_relay(gateway, None, kind, cache, wide)
    assert len(allowed) == len(off) == COUNT
    assert allowed == off
    assert "trimmed_results" not in relay.usage()["m"] and relay.usage()["m"]["trim_mode"] == "cache"
    # The test can tell: the rule of trim mode would have changed these same requests.
    trimmed = [n for n in range(1, COUNT + 1)
               if settings("t").apply(PATH, fixture.body(n), mode="trim").body != fixture.body(n)]
    assert len(trimmed) > 30
    # And past the limit the pass happens.
    over, relay = sent_through_the_relay(gateway, settings("b"), kind, cache, WINDOW)
    assert over != off and relay.usage()["m"]["trimmed_results"] > 0


@pytest.mark.parametrize("kind,cache", CACHE_KINDS)
def test_after_the_pass_the_boundary_moves_in_steps_and_the_start_is_shared(settings, kind, cache):
    keep = settings.keep
    previous = None
    moves = []
    for count in range(1, COUNT + 1):
        if len(fixture.body(count)) <= LIMIT_CHARS:
            continue
        done = settings.apply(PATH, fixture.body(count), mode=mode_of(kind, cache), window=WINDOW)
        data = json.loads(done.body)
        tools = [m for m in data["messages"] if m["role"] == "tool"]
        boundary = sum(1 for m in tools if m["content"].startswith("[Keeplane trimmed"))
        before = count - keep
        step = 32 if before >= 32 else 8
        assert boundary == (before // step) * step
        assert not any(m["content"].startswith("[Keeplane trimmed") for m in tools[-keep:])
        start = b""
        if done.last is not None:
            head = json.dumps(data["messages"][: done.last + 1], separators=(",", ":"),
                              ensure_ascii=False).encode()[:-1]  # without the closing bracket
            start = b'{"model":"m","messages":' + head
            assert done.body.startswith(start)
        if previous is not None:
            assert boundary >= previous[0]
            if boundary == previous[0]:
                assert done.body.startswith(previous[1]), "the trimmed start changed between moves"
            else:
                moves.append(boundary)
        previous = (boundary, start)
    # Steps of 8 while fewer than 32 results can be trimmed (K + 32 results), then 32.
    assert set(moves) <= {8, 16, 24, 32, 64} and {32, 64} <= set(moves)


@pytest.mark.parametrize("kind,cache", CACHE_KINDS)
def test_the_marker_goes_on_the_last_trimmed_result_in_cache_mode(settings, kind, cache):
    body = forwarded(settings, kind, cache, COUNT)
    data = json.loads(body)
    marked = [i for i, m in enumerate(data["messages"])
              if isinstance(m.get("content"), list)
              and any("prompt_cache_breakpoint" in part for part in m["content"])]
    if cache:
        done = settings.apply(PATH, fixture.body(COUNT), mode="cache", window=WINDOW)
        assert done.last in marked and len(marked) == 3
    else:
        assert marked == []



# What the rule of K, T and B gave before trimming followed the provider: the first 16
# hex characters of the SHA-256 of the body, for this fixture, taken from that code.
GOLDEN = {
    1: '49d6b2fa029c5b9c',
    4: '59a37a6f3aca059b',
    7: '7f410ed94cd3cece',
    10: 'de79cf5bbe6cac64',
    13: 'aede739818cc0bea',
    16: '70eae6d094684b36',
    19: '812ed354b47fa923',
    22: '5d66c6e4432d4d93',
    25: '22560696b7153df1',
    28: '42d02b9a0ade360d',
    31: 'c2a7797cebb52b61',
    34: 'dab66eb2c719c3e8',
    37: 'e8b1934d79d74d67',
    40: '4d3a6d79b47b322d',
    43: 'dee298fcfd8dbc1b',
    46: 'e037562d93da600d',
    49: 'b78e5016ee898ae8',
    52: '314c3ce433a24bdb',
    55: '6f303d314606995a',
    58: 'c815a0e93dc7bd30',
    61: '28ed717601bc4c7f',
    64: '004734bc62853dd4',
    67: '2a46cd12c02364a2',
    70: 'a9500ef1ec732043',
}


@pytest.mark.parametrize("kind,cache", TRIM_KINDS)
def test_trim_mode_gives_the_bodies_of_the_rule_as_it_was(settings, kind, cache):
    assert mode_of(kind, cache) == "trim"
    for count, digest in GOLDEN.items():
        done = settings.apply(PATH, fixture.body(count), mode=mode_of(kind, cache), window=WINDOW)
        assert hashlib.sha256(done.body).hexdigest()[:16] == digest, count
        # The default call (no mode given) is trim mode.
        assert settings.apply(PATH, fixture.body(count)).body == done.body


def test_trim_mode_trims_in_steps_of_eight_as_before(settings):
    done = settings.apply(PATH, fixture.body(40), mode="trim", window=WINDOW)
    assert done.results == (40 - settings.keep) // 8 * 8


def cache_rates():
    """Anthropic's relative rates for the test model, from the repo's price list."""
    rows = json.loads(PRICE_LIST.read_text())["prices"]
    row = next(r for r in rows if r["provider"] == "anthropic" and r["model"] == "claude-haiku-4-5")
    new = Decimal(row["input_per_million"])
    return (new / new, Decimal(row["cache_write_per_million"]) / new,
            Decimal(row["cache_read_per_million"]) / new)


def conversation_cost(bodies):
    """The input cost, in units of the input price per token, of a run of requests.

    The provider reads from its cache the longest start the previous request left
    there and writes the rest; the first request writes everything. A token is
    three characters, as in the size rule.
    """
    _, write_rate, read_rate = cache_rates()
    cost, cached = Decimal(0), b""
    for body in bodies:
        shared = 0
        for a, b in zip(cached, body):
            if a != b:
                break
            shared += 1
        read, write = shared / 3, (len(body) - shared) / 3
        cost += Decimal(read) * read_rate + Decimal(write) * write_rate
        cached = body
    return cost


def test_the_cache_rates_are_those_of_the_price_list():
    new, write, read = cache_rates()
    assert (new, write, read) == (Decimal(1), Decimal("1.25"), Decimal("0.1"))


@pytest.mark.parametrize("kind,cache", CACHE_KINDS)
def test_allowing_trimming_never_makes_a_task_on_a_caching_provider_cost_more(
    gateway, tmp_path, kind, cache
):
    wide = 400000  # the whole task stays below the limit
    folder = result_cache.Cache(tmp_path / "cache" / "results" / "p1")
    allowed, _ = sent_through_the_relay(
        gateway, result_trim.Settings(folder, str(tmp_path)), kind, cache, wide)
    off, _ = sent_through_the_relay(gateway, None, kind, cache, wide)
    on_cost, off_cost = conversation_cost(allowed), conversation_cost(off)
    assert on_cost <= off_cost
    # The check can fail: the rule of trim mode, applied to the same task, does change
    # the requests (and so moves the start of the conversation).
    trim_mode = [result_trim.Settings(folder, str(tmp_path)).apply(
        PATH, fixture.body(n), mode="trim").body for n in range(1, COUNT + 1)]
    assert trim_mode != [fixture.body(n) for n in range(1, COUNT + 1)]


@pytest.mark.parametrize("kind,cache,mode", [("anthropic", True, "cache"), ("openai", False, "cache"),
                                             ("other", False, "trim")])
def test_the_relay_sends_the_same_bytes_below_the_limit_and_records_the_mode(
    gateway, settings, kind, cache, mode
):
    body = fixture.body(5)
    for trimming in (None, settings):
        Gateway.seen.clear()
        with usage_relay.Relay(gateway.url, grant=GRANT, prompt_cache=cache, provider_kind=kind,
                               trimming=trimming, context_window=WINDOW) as relay:
            assert call(relay.url, body=body)[0] == 200
        sent = Gateway.seen[0]["body"]
        if trimming is None:
            expected = sent
            assert "trim_mode" not in relay.usage()["m"]
        else:
            assert relay.usage()["m"]["trim_mode"] == mode
            if mode == "cache":
                assert sent == expected  # the same bytes as with trimming off
    # Past the limit the pass happens and is counted.
    Gateway.seen.clear()
    with usage_relay.Relay(gateway.url, grant=GRANT, prompt_cache=cache, provider_kind=kind,
                           trimming=settings, context_window=WINDOW) as relay:
        assert call(relay.url, body=fixture.body(COUNT))[0] == 200
    assert relay.usage()["m"]["trimmed_results"] > 0


def test_the_size_is_measured_on_the_request_as_sent_over_three(settings):
    n = 20
    size = len(fixture.body(n).decode())
    assert result_trim.cache_boundary(n, 6, size, size / 3 / 0.75 - 1) > 0
    assert result_trim.cache_boundary(n, 6, size, size / 3 / 0.75 + 1) == 0
    assert result_trim.cache_boundary(6, 6, 10**9, 1) == 0  # nothing before the last K


@pytest.mark.parametrize(
    "batch,before,expected",
    [(8, 7, 0), (8, 8, 8), (8, 31, 24), (8, 32, 32), (8, 63, 32), (8, 64, 64),
     (16, 15, 0), (16, 16, 16), (16, 31, 16), (16, 32, 32),
     (64, 31, 0), (64, 32, 32), (64, 96, 96)],
)
def test_the_cache_mode_boundary_for_other_batches(batch, before, expected):
    assert result_trim.cache_boundary(before + 6, 6, 10**9, 1, batch) == expected


def test_the_limit_is_exactly_three_characters_a_token_and_three_quarters_of_the_window(settings):
    body = fixture.body(20)  # 20 results: 14 before the last K, at least K + 8 in all
    size = len(body.decode())
    just_over = math.floor(size / 3 / 0.75) - 1  # size / 3 is just above 0.75 * W
    just_under = math.ceil(size / 3 / 0.75) + 1  # size / 3 is just below 0.75 * W
    assert size / 3 > 0.75 * just_over and size / 3 < 0.75 * just_under
    trimmed = settings.apply(PATH, body, mode="cache", window=just_over)
    assert trimmed.results > 0 and trimmed.body != body
    left = settings.apply(PATH, body, mode="cache", window=just_under)
    assert left.results == 0 and left.body == body


def test_the_default_window_is_128000_and_an_answer_without_one_uses_it():
    assert result_trim.DEFAULT_WINDOW == 128000
    relay = usage_relay.Relay("http://127.0.0.1:9", grant=GRANT, provider_kind="openai")
    relay.server.server_close()
    assert relay.window == 128000


def test_the_window_reaches_the_relay_the_adapter_builds(tmp_path, monkeypatch):
    from components.cli import opencode_adapter
    from tests.unit.test_cli_trim_and_recall import launched

    built = []

    class Spy(usage_relay.Relay):
        def __init__(self, *args, **more):
            super().__init__(*args, **more)
            built.append(self)

    monkeypatch.setattr(opencode_adapter.usage_relay, "Relay", Spy)
    launched(tmp_path, monkeypatch, provider_kind="openai", context_window=200000)
    assert built[-1].window == 200000 and built[-1].trim_mode == "cache"
    launched(tmp_path, monkeypatch, provider_kind="openai")
    assert built[-1].window == 128000
