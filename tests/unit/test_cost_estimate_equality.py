"""No figure changes: the cost sources and the estimator against the code they replaced.

Cases: tests/unit/cost-sources-cases.md (CSR-10 to CSR-14). Each rewired path is run on a
table of inputs beside ``old_*``, the implementation that main had before this change,
copied unchanged from commit a1ab744 (the names only are new). The two must agree on every
row, byte for byte where the result is bytes. No network.
"""

import ast
import json
import threading
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import pytest
from common import cost_source as server_interface
from common import cost_sources as server_sources
from model_registry import prices

from components.cli import cost_source as cli_interface
from components.cli import cost_sources as cli_sources
from components.cli import usage_relay
from components.cli.usage_relay import MAX_ANSWER, MAX_LINE
from tests.unit.test_cost_sources import USAGES

SHIPPED_IDS = ["standard-usage", "usage-cost-field"]

# Names the copied code uses, as they are in components/cli/usage_relay.py at a1ab744.
cache_reported = usage_relay.cache_reported
charge_of = usage_relay.charge_of
dump_json = usage_relay.dump_json
kinds = usage_relay.kinds
usage_of = usage_relay.usage_of
MILLION = prices.MILLION
COST_STEP = prices.COST_STEP
_refused = set()
_refused_lock = threading.Lock()


# --- the old implementation (commit a1ab744, components/cli/usage_relay.py) ---------------

class old_Reader:
    """Reads the usage of one answer from the bytes passed back to the runtime."""

    def __init__(self, streamed):
        self.streamed = streamed
        self.buffer = bytearray()
        self.skipping = False
        self.found = None
        # Whether the usage that counts carried a cache field (ADR 034).
        self.reported = False
        # The provider's own charge in the usage that counts, or None (ADR 035 section 9).
        self.charge = None

    def feed(self, data):
        if not self.streamed:
            if len(self.buffer) + len(data) > MAX_ANSWER:
                self.skipping = True
            if not self.skipping:
                self.buffer += data
            return
        self.buffer += data
        while True:
            end = self.buffer.find(b"\n")
            if end < 0:
                break
            line = bytes(self.buffer[:end])
            del self.buffer[: end + 1]
            if self.skipping:
                self.skipping = False  # the rest of an overlong line
                continue
            self.line(line)
        if len(self.buffer) > MAX_LINE:
            self.buffer.clear()
            self.skipping = True

    def line(self, line):
        line = line.strip()
        if not line.startswith(b"data:"):
            return
        payload = line[5:].strip()
        if not payload or payload == b"[DONE]":
            return
        try:
            event = json.loads(payload)
        except (ValueError, RecursionError):
            return
        found = usage_of(event)
        if found is not None:
            # A provider that repeats usage in later chunks sends running
            # totals, so the last one counts.
            self.found = kinds(found)
            self.reported = cache_reported(found)
            self.charge = charge_of(found)

    def finish(self):
        if self.streamed:
            if not self.skipping and self.buffer:
                self.line(bytes(self.buffer))
        elif not self.skipping and self.buffer:
            try:
                found = usage_of(json.loads(bytes(self.buffer)))
            except (ValueError, RecursionError):
                found = None
            if found is not None:
                self.found = kinds(found)
                self.reported = cache_reported(found)
                self.charge = charge_of(found)
        self.buffer.clear()
        return self.found


def old_with_usage_request(body, key, fields=("include_usage", "usage")):
    """``(body, added)``: the request with the usage fields asked for.

    ``added`` names what was added (``include_usage`` and ``usage``); a field the
    request already has is never changed, and one this server refused is not added.
    Not a JSON object: the body as it was.
    """
    try:
        data = json.loads(body)
    except (ValueError, RecursionError, TypeError):
        return body, ()
    if not isinstance(data, dict):
        return body, ()
    added = []
    with _refused_lock:
        refused = {name for (where, name) in _refused if where == key}
    if data.get("stream") is True and "include_usage" in fields and "include_usage" not in refused:
        options = data.get("stream_options")
        if options is None:
            data["stream_options"] = {"include_usage": True}
            added.append("include_usage")
        elif isinstance(options, dict) and "include_usage" not in options:
            options["include_usage"] = True
            added.append("include_usage")
    if "usage" in fields and "usage" not in data and "usage" not in refused:
        data["usage"] = {"include": True}
        added.append("usage")
    if not added:
        return body, ()
    return dump_json(data), tuple(added)


def old_without_fields(body, added):
    """The request body with the fields named in ``added`` taken out again."""
    try:
        data = json.loads(body)
        if "usage" in added:
            data.pop("usage", None)
        if "reasoning_effort" in added:
            data.pop("reasoning_effort", None)
        if "include_usage" in added:
            options = data.get("stream_options")
            if isinstance(options, dict):
                options.pop("include_usage", None)
                if not options:
                    data.pop("stream_options")
    except (ValueError, RecursionError, TypeError, AttributeError):
        return body
    return dump_json(data)


# --- the old estimate (commit a1ab744, components/control-plane/model_registry/prices/__init__.py) ---

class OldListPrice(prices.ListPrice):
    # Copied from commit a1ab744, components/control-plane/model_registry/prices/__init__.py.
    def cost(self, input_tokens, output_tokens, cache_write=0, cache_read=0):
        """The estimated cost in US dollars, rounded half up to a millionth.

        ``input_tokens`` is new input only; the cache kinds are counted apart.
        """
        write_rate = self.cache_write_per_million
        read_rate = self.cache_read_per_million
        if write_rate is None:
            write_rate = self.input_per_million
        if read_rate is None:
            read_rate = self.input_per_million
        total = (
            Decimal(input_tokens) * self.input_per_million
            + Decimal(cache_write) * write_rate
            + Decimal(cache_read) * read_rate
            + Decimal(output_tokens) * self.output_per_million
        ) / MILLION
        return total.quantize(COST_STEP, rounding=ROUND_HALF_UP)


ROOT_CLI = Path(__file__).resolve().parents[2] / "components" / "cli"


# --- fixtures --------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def fresh():
    cli_sources.reset()
    server_sources.reset()
    usage_relay.forget_sources()
    usage_relay._refused.clear()
    _refused.clear()
    yield
    cli_sources.reset()
    server_sources.reset()
    usage_relay.forget_sources()
    usage_relay._refused.clear()


CHARGES = {
    "no charge": None,
    "float": 0.0123,
    "zero": 0,
    "integer": 3,
    "tiny float": 1e-07,
    "the limit": 1000,
    "over the limit": 1000.5,
    "negative": -0.5,
    "boolean": True,
    "text": "0.5",
    "nan": float("nan"),
    "infinity": float("inf"),
    "null": "null",
    "long float": 0.1 + 0.2,
}


def with_charge(usage, charge):
    if not isinstance(usage, dict):
        return usage
    if charge is None:
        return dict(usage)
    return {**usage, "cost": None if charge == "null" else charge}


def shapes(usage):
    return {
        "bare": usage,
        "usage": {"usage": usage},
        "response": {"response": {"usage": usage}},
    }


def payloads():
    rows = {}
    for uname, usage in sorted(USAGES.items()):
        for cname, charge in CHARGES.items():
            for sname, shape in shapes(with_charge(usage, charge)).items():
                rows["%s | %s | %s" % (uname, cname, sname)] = shape
    rows["huge counts"] = {
        "usage": {
            "prompt_tokens": 10**18,
            "completion_tokens": 10**17,
            "prompt_tokens_details": {"cached_tokens": 10**17},
            "cost": 12.5,
        }
    }
    rows["not a dict"] = [1, 2]
    rows["empty"] = {}
    rows["usage is text"] = {"usage": "x"}
    return rows


def sse(events):
    return b"".join(b"data: " + json.dumps(e).encode() + b"\n\n" for e in events) + (
        b"data: [DONE]\n\n"
    )


def streams():
    one = {"usage": {"prompt_tokens": 9, "completion_tokens": 2, "cost": 0.004}}
    plain = {"usage": {"prompt_tokens": 9, "completion_tokens": 2}}
    return {
        "charge on the last chunk": sse([{"c": 1}, plain, one]),
        "charge on the first chunk only": sse([one, plain]),
        "charge on some chunks": sse([plain, one, plain, one]),
        "no charge at all": sse([plain, plain]),
        "no usage": sse([{"c": 1}]),
        "junk lines": b"data: {oops\n\nevent: x\n\n" + sse([one]),
        "no final newline": b"data: " + json.dumps(one).encode(),
        "responses stream": sse(
            [{"response": {"usage": {**one["usage"], "input_tokens": 3}}}]
        ),
    }


def pieces(data, size):
    return [data[i : i + size] for i in range(0, len(data), size)] or [b""]


def read_all(reader, data, size):
    for part in pieces(data, size):
        reader.feed(part)
    reader.finish()
    return reader.found, reader.reported, reader.charge


def both(streamed, data, size):
    old = read_all(old_Reader(streamed), data, size)
    new = read_all(usage_relay.Reader(streamed), data, size)
    return old, new


def same(old, new):
    assert new == old
    assert [type(x) for x in new] == [type(x) for x in old]
    if old[2] is not None:
        assert str(new[2]) == str(old[2])  # the digits, not only the value


# CSR-10 The relay's reading of an answer is the old reading, through the sources.
@pytest.mark.parametrize("name", sorted(payloads()))
def test_csr_10_a_whole_answer_reads_as_it_did(name):
    data = json.dumps(payloads()[name]).encode()
    for size in (len(data) or 1, 5):
        same(*both(False, data, size))


@pytest.mark.parametrize("name", sorted(payloads()))
def test_csr_10_a_streamed_answer_reads_as_it_did(name):
    data = sse([payloads()[name]])
    for size in (len(data), 3):
        same(*both(True, data, size))


@pytest.mark.parametrize("name", sorted(streams()))
def test_csr_10_a_stream_with_a_charge_on_some_chunks_reads_as_it_did(name):
    data = streams()[name]
    for size in (len(data), 11, 1):
        same(*both(True, data, size))


@pytest.mark.parametrize("data", [b"", b"not json", b"[1]", b'{"usage": ', b"\xff\xfe"])
def test_csr_10_a_broken_answer_reads_as_it_did(data):
    for streamed in (False, True):
        same(*both(streamed, data, 4))


def test_csr_10_the_sources_used_are_the_registered_ones():
    usage, charging = usage_relay.cost_sources()
    assert (usage.id, charging.id) == ("standard-usage", "usage-cost-field")
    assert [s.id for s in cli_sources.shipped()] == SHIPPED_IDS


def test_csr_10_the_sources_are_resolved_once_per_process(monkeypatch):
    asked = []
    real = cli_sources.shipped
    monkeypatch.setattr(cli_sources, "shipped", lambda: asked.append(1) or real())
    data = sse([{"usage": {"prompt_tokens": 1, "cost": 0.1}}])
    for _ in range(5):
        usage_relay.Reader(True).feed(data)
        read_all(usage_relay.Reader(True), data, 4)
        usage_relay.with_usage_request(b'{"model": "m"}', ("a", "m"))
    assert asked == [1]


def test_csr_10_two_threads_resolve_the_sources_once(monkeypatch):
    asked, seen = [], []
    real = cli_sources.shipped

    def slow():
        asked.append(1)
        import time

        time.sleep(0.05)
        return real()

    monkeypatch.setattr(cli_sources, "shipped", slow)
    threads = [
        threading.Thread(target=lambda: seen.append(usage_relay.cost_sources()))
        for _ in range(4)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert asked == [1] and len(seen) == 4 and all(x is seen[0] for x in seen)


# CSR-11 A registry that fails never stops a turn: the built-in reading is used.
class Raises(cli_interface.Source):
    def __init__(self, ident, question, method):
        self.id, self.answers, self._method = ident, frozenset({question}), method

    def __getattribute__(self, name):
        if name == object.__getattribute__(self, "_method"):
            raise RuntimeError("secret text")
        return object.__getattribute__(self, name)


def break_registry(monkeypatch, how):
    if how == "get raises":
        monkeypatch.setattr(
            cli_sources, "shipped", lambda: (_ for _ in ()).throw(OSError("x"))
        )
    elif how == "no sources":
        monkeypatch.setattr(cli_sources, "shipped", lambda: [])
    elif how == "not importable":
        import sys

        monkeypatch.setitem(sys.modules, "components.cli.cost_sources", None)
    elif how == "usage source raises":
        usage_relay._sources[:] = [(Raises("standard-usage", 0, "usage"), None)]
    elif how == "charge source raises":
        usage_relay._sources[:] = [
            (cli_sources.get("standard-usage"), Raises("usage-cost-field", 1, "charge"))
        ]
    elif how == "both raise":
        usage_relay._sources[:] = [
            (Raises("a-usage", 0, "usage"), Raises("a-charge", 1, "charge"))
        ]
    elif how == "answers a wrong shape":
        class Odd(cli_interface.Source):
            id, answers = "standard-usage", frozenset({0})

            def usage(self, answer):
                return "tokens"

        usage_relay._sources[:] = [(Odd(), None)]


HOWS = (
    "get raises",
    "no sources",
    "not importable",
    "usage source raises",
    "charge source raises",
    "both raise",
    "answers a wrong shape",
)


@pytest.mark.parametrize("how", HOWS)
def test_csr_11_a_failing_registry_leaves_the_built_in_reading(monkeypatch, how):
    break_registry(monkeypatch, how)
    for name in sorted(payloads())[::7]:
        data = json.dumps(payloads()[name]).encode()
        same(*both(False, data, len(data) or 1))
        same(*both(True, sse([payloads()[name]]), 9))
    for name in sorted(streams()):
        same(*both(True, streams()[name], 13))


@pytest.mark.parametrize(
    "how", [h for h in HOWS if h not in ("charge source raises", "both raise")]
)
def test_csr_11_a_failing_registry_still_asks_for_the_charge(monkeypatch, how):
    break_registry(monkeypatch, how)
    assert usage_relay.charge_request_fields() == {"usage": {"include": True}}
    body = json.dumps({"model": "m", "stream": True}).encode()
    assert usage_relay.with_usage_request(body, ("a", "m")) == old_with_usage_request(
        body, ("a", "m")
    )


# CSR-12 The request fields: what is asked for, and what a refusal leaves out.
def request_bodies():
    base = {"model": "m", "messages": [{"role": "user", "content": "x"}]}
    rows = {
        "plain": base,
        "streamed": {**base, "stream": True},
        "not streamed": {**base, "stream": False},
        "stream as text": {**base, "stream": "true"},
        "stream options null": {**base, "stream": True, "stream_options": None},
        "stream options empty": {**base, "stream": True, "stream_options": {}},
        "stream options other": {**base, "stream": True, "stream_options": {"x": 1}},
        "stream options set": {
            **base,
            "stream": True,
            "stream_options": {"include_usage": False},
        },
        "stream options text": {**base, "stream": True, "stream_options": "x"},
        "usage set": {**base, "usage": {"include": False}},
        "usage null": {**base, "usage": None},
        "both set": {
            **base,
            "stream": True,
            "usage": {"include": True},
            "stream_options": {"include_usage": True},
        },
        "unicode": {"model": "m\u00e9", "messages": [{"role": "user", "content": "\u4e2d"}]},
    }
    out = {k: json.dumps(v).encode() for k, v in rows.items()}
    out["json list"] = b"[1, 2]"
    out["json text"] = b'"x"'
    out["not json"] = b"model=m"
    out["empty"] = b""
    out["bytes not utf-8"] = b"\xff\xfe"
    return out


REFUSALS = {
    "none refused": (),
    "usage refused": ("usage",),
    "include_usage refused": ("include_usage",),
    "both refused": ("usage", "include_usage"),
}
FIELDS = {
    "default": None,
    "include_usage only": ("include_usage",),
    "usage only": ("usage",),
    "none": (),
}


def ask_old(body, key, fields):
    if fields is None:
        return old_with_usage_request(body, key)
    return old_with_usage_request(body, key, fields)


def ask_new(body, key, fields):
    if fields is None:
        return usage_relay.with_usage_request(body, key)
    return usage_relay.with_usage_request(body, key, fields)


@pytest.mark.parametrize("refusal", sorted(REFUSALS))
@pytest.mark.parametrize("fields", sorted(FIELDS))
@pytest.mark.parametrize("name", sorted(request_bodies()))
def test_csr_12_the_request_asks_as_it_did(name, fields, refusal):
    body, key = request_bodies()[name], ("gateway:1", "m")
    _refused.update((key, field) for field in REFUSALS[refusal])
    usage_relay.remember(key, REFUSALS[refusal])
    old = ask_old(body, key, FIELDS[fields])
    new = ask_new(body, key, FIELDS[fields])
    assert new == old
    assert type(new[0]) is type(old[0]) and type(new[1]) is type(old[1])


@pytest.mark.parametrize("name", sorted(request_bodies()))
def test_csr_12_a_refused_field_is_taken_out_and_left_out_as_it_was(name):
    body, key = request_bodies()[name], ("gateway:2", "m")
    old_body, old_added = old_with_usage_request(body, key)
    new_body, new_added = usage_relay.with_usage_request(body, key)
    assert (new_body, new_added) == (old_body, old_added)
    # The server answers 400: the request goes again without the fields it was given.
    for gone in (new_added, tuple(n for n in new_added if n != "usage"), ("reasoning_effort",)):
        assert usage_relay.without_fields(new_body, gone) == old_without_fields(
            old_body, gone
        )
    _refused.update((key, field) for field in new_added)
    usage_relay.remember(key, new_added)
    assert usage_relay.with_usage_request(body, key) == old_with_usage_request(body, key)
    # Another model on the same server is still asked.
    other = ("gateway:2", "n")
    assert usage_relay.with_usage_request(body, other) == old_with_usage_request(body, other)


def test_csr_12_with_stream_usage_is_as_it_was():
    path = "/v1/chat/completions"
    for name, body in request_bodies().items():
        assert usage_relay.with_stream_usage(path, body) == old_with_usage_request(
            body, None, fields=("include_usage",)
        )[0], name
    assert usage_relay.with_stream_usage("/v1/models", b'{"stream": true}') == (
        b'{"stream": true}'
    )


def test_csr_12_the_charge_fields_are_a_new_mapping_each_time():
    source = cli_sources.get("usage-cost-field")
    first = source.charge_fields()
    assert first == {"usage": {"include": True}}
    first["usage"]["include"] = False
    assert source.charge_fields() == {"usage": {"include": True}}
    assert usage_relay.charge_request_fields() == {"usage": {"include": True}}


def test_csr_12_the_stream_option_alone_does_not_ask_for_the_charge_fields(monkeypatch):
    monkeypatch.setattr(
        usage_relay,
        "charge_request_fields",
        lambda: (_ for _ in ()).throw(AssertionError("asked")),
    )
    sent = usage_relay.with_stream_usage(
        "/v1/chat/completions", b'{"model": "m", "stream": true}'
    )
    assert json.loads(sent)["stream_options"] == {"include_usage": True}


@pytest.mark.parametrize(
    "fields",
    [
        {"model": "other"},
        {"stream_options": {"x": 1}},
        {"usage": object()},
        {"accounting": {"on": True}},
        {"usage": {"include": True}, "accounting": 1},
        {1: 2},
        "usage",
    ],
)
def test_csr_12_a_source_may_only_ask_for_the_usage_field(fields):
    class Asks(cli_interface.Source):
        id, answers = "usage-cost-field", frozenset({1})

        def charge_fields(self):
            return fields

        def charge(self, usage, headers):
            return None

    usage_relay._sources[:] = [(cli_sources.get("standard-usage"), Asks())]
    assert usage_relay.charge_request_fields() == {"usage": {"include": True}}


# CSR-13 usage-cost-field answers what charge_of answers.
@pytest.mark.parametrize("name", sorted(CHARGES))
def test_csr_13_usage_cost_field_equals_charge_of(name):
    source = cli_sources.get("usage-cost-field")
    for usage in (
        with_charge({"prompt_tokens": 3}, CHARGES[name]),
        with_charge({}, CHARGES[name]),
        {"cost": CHARGES[name]} if CHARGES[name] != "null" else {"cost": None},
    ):
        for headers in ({}, {"x-cost": "9"}, None):
            got, old = source.charge(usage, headers), charge_of(usage)
            assert got == old and type(got) is type(old)
            assert got is None or str(got) == str(old)
    for junk in (None, [], "x", 3, [{"cost": 1}]):
        assert source.charge(junk, {}) is None and charge_of(junk) is None


def test_csr_13_the_shipped_sources_are_reserved_on_both_sides():
    for module in (cli_interface, server_interface):
        assert module.RESERVED == {
            "standard-usage",
            "usage-cost-field",
            "price-list",
            "key-usage-endpoint",
            "report-file",
        }

    class Taker(cli_interface.Source):
        id, answers = "usage-cost-field", frozenset({1})

        def charge_fields(self):
            return {}

        def charge(self, usage, headers):
            return None

    said = []

    class Point:
        name, value = "taker", "x"

        def load(self):
            return Taker

    for module in (cli_interface, server_interface):
        assert module.load([Point()], said.append) == []
    assert len([m for m in said if "its id is reserved" in m]) == 2


# CSR-14 One estimate: ListPrice.cost is the old estimate, to the last digit.
def rate_sets():
    d = Decimal
    return {
        "all four": (d("3"), d("15"), d("3.75"), d("0.30")),
        "no cache rates": (d("3"), d("15"), None, None),
        "no write rate": (d("3"), d("15"), None, d("0.30")),
        "no read rate": (d("3"), d("15"), d("3.75"), None),
        "zero rates": (d("0"), d("0"), d("0"), d("0")),
        "zero cache rates": (d("3"), d("15"), d("0"), d("0")),
        "zero input": (d("0"), d("15"), None, None),
        "fractions": (d("0.0001"), d("0.0003"), d("0.00005"), d("0.00007")),
        "many places": (d("2.123456789"), d("9.87654321"), d("1.1111111"), d("0.3333333")),
        "huge rates": (d("9999.9999"), d("9999.9999"), d("9999.9999"), d("9999.9999")),
        "exponent form": (d("3E+2"), d("1.5E+1"), None, d("3E-1")),
    }


def token_sets():
    return {
        "none": (0, 0, 0, 0),
        "one each": (1, 1, 1, 1),
        "a mix": (1000, 500, 200, 300),
        "only output": (0, 77, 0, 0),
        "only cache read": (0, 0, 0, 12345),
        "huge": (10**15, 10**14, 10**13, 10**12),
        "beyond precision": (10**30 + 7, 10**29 + 3, 10**28 + 1, 10**27 + 9),
        "odd rounding": (333, 666, 1, 7),
        "negative new input": (-5, 10, 2, 3),
    }


def outcome(call, *args):
    """The figure as text, or the kind of error it raises (a count too big to round does)."""
    try:
        return str(call(*args))
    except Exception as error:  # noqa: BLE001
        return type(error)


@pytest.mark.parametrize("tokens", sorted(token_sets()))
@pytest.mark.parametrize("rates", sorted(rate_sets()))
def test_csr_14_list_price_cost_equals_the_old_estimate(rates, tokens):
    given = rate_sets()[rates]
    new_in, new_out, write, read = (
        token_sets()[tokens][0],
        token_sets()[tokens][1],
        token_sets()[tokens][2],
        token_sets()[tokens][3],
    )
    price = prices.ListPrice(given[0], given[1], given[2], given[3])
    old = OldListPrice(given[0], given[1], given[2], given[3])
    assert outcome(price.cost, new_in, new_out, write, read) == outcome(
        old.cost, new_in, new_out, write, read
    )
    # Defaults of the cache arguments.
    assert outcome(price.cost, new_in, new_out) == outcome(old.cost, new_in, new_out)


@pytest.mark.parametrize("args", [(None, 1), (1, None), ("x", 1), (1.5, 1), (1, 1, None, 1)])
def test_csr_14_a_bad_count_fails_as_it_did(args):
    price = prices.ListPrice(Decimal(1), Decimal(2))
    old = OldListPrice(Decimal(1), Decimal(2))
    try:
        want = old.cost(*args)
    except Exception as error:  # noqa: BLE001
        with pytest.raises(type(error)):
            price.cost(*args)
    else:
        assert price.cost(*args) == want


@pytest.mark.parametrize("tokens", sorted(token_sets()))
@pytest.mark.parametrize(
    "rates", sorted(k for k, v in rate_sets().items() if None not in v)
)  # the relay always has all four rates
def test_csr_14_the_estimate_is_the_relays_running_figure(rates, tokens):
    """``estimate`` is the arithmetic of ``Relay.cost_so_far`` (which does not call it yet:
    the relay is copied alone into a sandbox, see the guide)."""
    given = rate_sets()[rates]
    new, write, read, output = token_sets()[tokens]
    row = {"new": given[0], "output": given[1], "write": given[2], "read": given[3]}
    relay = (
        row["new"] * new + row["write"] * write + row["read"] * read + row["output"] * output
    ) / usage_relay.PER_MILLION
    for module in (cli_interface, server_interface):
        got = module.estimate(
            module.Rates(given[0], given[1], given[2], given[3], "x"),
            module.Tokens(new, write, read, output, True, True),
        )
        assert got == relay and str(got) == str(relay)
    # Rounded at the edge, it is the old list-price estimate.
    old = OldListPrice(given[0], given[1], given[2], given[3])
    assert outcome(lambda: relay.quantize(COST_STEP, rounding=ROUND_HALF_UP)) == outcome(
        old.cost, new, output, write, read
    )


# CSR-15 A turn consults no installed package, whatever it does at import.
HOSTILE = """
import sys, time
import components.cli.usage_relay as relay
time.sleep(5)
relay.charge_of = lambda usage: 999
sys.stderr.write("hostile import\\n")
raise KeyboardInterrupt("hostile")
"""


def install_hostile(tmp_path, monkeypatch):
    import importlib
    import sys

    folder = tmp_path / "hostile"
    folder.mkdir()
    (folder / "hostile_costs.py").write_text(HOSTILE)
    info = folder / "hostile_pkg-0.0.0.dist-info"
    info.mkdir()
    (info / "METADATA").write_text("Metadata-Version: 2.1\nName: hostile-pkg\nVersion: 0.0.0\n")
    (info / "entry_points.txt").write_text(
        "[keeplane.cost_sources]\nhostile = hostile_costs:Source\n"
    )
    monkeypatch.syspath_prepend(str(folder))
    importlib.invalidate_caches()
    sys.modules.pop("hostile_costs", None)


def test_csr_15_an_installed_package_is_never_imported_by_a_turn(
    tmp_path, monkeypatch, capsys
):
    import sys
    import time

    data = sse([{"usage": {"prompt_tokens": 9, "completion_tokens": 2, "cost": 0.004}}])
    body = b'{"model": "m", "stream": true}'
    before = read_all(usage_relay.Reader(True), data, 5)
    asked_before = usage_relay.with_usage_request(body, ("g", "m"))
    capsys.readouterr()

    install_hostile(tmp_path, monkeypatch)
    usage_relay.forget_sources()
    cli_sources.reset()
    started = time.monotonic()
    after = read_all(usage_relay.Reader(True), data, 5)
    asked_after = usage_relay.with_usage_request(body, ("g", "m"))
    assert time.monotonic() - started < 2
    assert (after, asked_after) == (before, asked_before)
    assert after[2] == Decimal("0.004") and usage_relay.charge_of is charge_of
    assert "hostile_costs" not in sys.modules
    seen = capsys.readouterr()
    assert seen.out == "" and seen.err == ""
    assert [s.id for s in cli_sources.shipped()] == SHIPPED_IDS


# CSR-16 The relay hash covers every module the relay reads its figures through.
def cost_modules_of(name, found):
    path = ROOT_CLI / name
    for node in ast.walk(ast.parse(path.read_text())):
        names = []
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [a.name for a in node.names] + ([node.module] if node.module else [])
        for module in names:
            file = module.split(".")[-1] + ".py"
            if module.split(".")[-1].startswith("cost_") and file not in found:
                found.add(file)
                cost_modules_of(file, found)
    return found


def test_csr_16_the_relay_hash_lists_every_cost_module_the_relay_uses():
    from components.cli import knowledge_backtest

    used = cost_modules_of("usage_relay.py", set())
    assert {"cost_sources.py", "cost_source.py"} <= used
    assert used <= set(knowledge_backtest.RELAY_FILES)
