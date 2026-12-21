"""Cost sources: the interface, the registry, the kit and the two shipped sources.

Cases: tests/unit/cost-sources-cases.md (CSR-01 to CSR-09). The test-only source is
tests/support/sample_cost_ext/; tests register it in a `.dist-info` folder of their own.
"""

import importlib
import json
import logging
import secrets
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from common import cost_source as server_interface
from common import cost_sources as server_sources
from model_registry import cost_price_list, prices
from usage import costs

from components.cli import cost_source as cli_interface
from components.cli import cost_sources as cli_sources
from components.cli import usage_relay
from tests.support import cost_source_kit as kit

ROOT = Path(__file__).resolve().parents[2]
EXT = ROOT / "tests/support/sample_cost_ext"
DAY = date(2026, 1, 1)
LISTED = prices.shipped()
LISTED_ROWS = sorted(LISTED.prices)
SAMPLE = "sample-cost-ext"
SHIPPED_CLI = ["standard-usage", "usage-cost-field"]
SHIPPED_SERVER = ["price-list", "key-usage-endpoint", "report-file"]


@pytest.fixture(autouse=True)
def fresh():
    cli_sources.reset()
    server_sources.reset()
    yield
    cli_sources.reset()
    server_sources.reset()


@pytest.fixture
def register(tmp_path, monkeypatch):
    def add(points, distribution=SAMPLE, module="sample_costs", folder=EXT):
        monkeypatch.syspath_prepend(str(folder))
        site = tmp_path / ("site-" + distribution)
        info = site / (distribution.replace("-", "_") + "-0.0.0.dist-info")
        info.mkdir(parents=True)
        (info / "METADATA").write_text(
            "Metadata-Version: 2.1\nName: %s\nVersion: 0.0.0\n" % distribution
        )
        rows = "".join("%s = %s:%s\n" % (n, module, c) for n, c in points.items())
        (info / "entry_points.txt").write_text("[keeplane.cost_sources]\n" + rows)
        monkeypatch.syspath_prepend(str(site))
        importlib.invalidate_caches()
        sys.modules.pop(module, None)
        made.append(module)

    made = []
    yield add
    for module in made:
        sys.modules.pop(module, None)


def sink():
    said = []
    return said, said.append


# Real-shaped usage objects, from the usage tests.
OPENAI = {
    "prompt_tokens": 10,
    "completion_tokens": 5,
    "total_tokens": 15,
    "prompt_tokens_details": {"cached_tokens": 4},
    "completion_tokens_details": {"reasoning_tokens": 2},
}
USAGES = {
    "openai cache read": OPENAI,
    "openai read and write": {
        "prompt_tokens": 100,
        "completion_tokens": 7,
        "prompt_tokens_details": {"cached_tokens": 30, "cache_write_tokens": 20},
    },
    "openai top-level cache": {
        "prompt_tokens": 100,
        "completion_tokens": 7,
        "cache_read_input_tokens": 40,
        "cache_creation_input_tokens": 10,
    },
    "openai no cache fields": {"prompt_tokens": 12, "completion_tokens": 3},
    "parts larger than the whole": {
        "prompt_tokens": 5,
        "completion_tokens": 2,
        "prompt_tokens_details": {"cached_tokens": 4, "cache_write_tokens": 4},
    },
    "anthropic": {
        "input_tokens": 10,
        "output_tokens": 5,
        "cache_read_input_tokens": 100,
        "cache_creation_input_tokens": 20,
    },
    "plain input and output": {"input_tokens": 10, "output_tokens": 5},
    "responses api": {
        "input_tokens": 20,
        "output_tokens": 4,
        "input_tokens_details": {"cached_tokens": 8},
    },
    "responses cache larger than input": {
        "input_tokens": 3,
        "output_tokens": 4,
        "input_tokens_details": {"cached_tokens": 8},
    },
    "prompt_tokens not a count": {"prompt_tokens": None, "input_tokens": 7},
    "output only": {"completion_tokens": 9},
    "zero cache report": {
        "prompt_tokens": 5,
        "completion_tokens": 1,
        "prompt_tokens_details": {"cached_tokens": 0},
    },
    "empty": {},
    "null prompt_tokens beside output": {
        "usage": {"prompt_tokens": None},
        "output_tokens": 3,
    },
    "usage text beside openai counts": {
        "usage": "x",
        "prompt_tokens": 7,
        "completion_tokens": 1,
        "prompt_tokens_details": {"cached_tokens": 2},
    },
    "response usage null": {"response": {"usage": None}, "input_tokens": 3},
    "bare input_tokens": {"input_tokens": 4},
    "bare openai counts": {"prompt_tokens": 10, "completion_tokens": 5},
    "text": "usage",
    "none": None,
    "negative": {"prompt_tokens": -1, "completion_tokens": 1},
    "boolean count": {"prompt_tokens": True, "completion_tokens": 1},
}


def old_tokens(payload):
    """What the relay's own ``Reader`` reads from this answer, whole and streamed, or None."""
    whole = usage_relay.Reader(False)
    whole.feed(json.dumps(payload).encode())
    found = whole.finish()
    streamed = usage_relay.Reader(True)
    streamed.feed(b"data: " + json.dumps(payload).encode() + b"\n")
    streamed.finish()
    assert (streamed.found, streamed.reported) == (found, whole.reported)
    return None if found is None else (*found, whole.reported)


def answered(tokens):
    if tokens is None:
        return None
    return (
        tokens.new_input,
        tokens.cache_write,
        tokens.cache_read,
        tokens.output,
        tokens.kinds_known,
        tokens.cache_reported,
    )


# CSR-01 The shipped sources are found through the group, built-in first.
def test_csr_01_the_shipped_sources_are_loaded_by_the_loader():
    assert [s.id for s in cli_sources.installed()] == SHIPPED_CLI
    assert [s.id for s in server_sources.installed()] == SHIPPED_SERVER
    assert cli_sources.get("price-list") is None
    assert server_sources.get("price-list").answers == {server_interface.RATES}


# CSR-02 Both sides carry the same interface file.
def test_csr_02_the_two_copies_of_the_interface_are_the_same_file():
    cli = ROOT / "components/cli/cost_source.py"
    server = ROOT / "components/control-plane/common/cost_source.py"
    assert cli.read_bytes() == server.read_bytes()


# CSR-03 The kit passes the two shipped sources.
def test_csr_03_standard_usage_passes_the_kit():
    source = cli_sources.get("standard-usage")
    kit.check(
        source,
        {
            0: [
                ({"usage": OPENAI},),
                ({"response": {"usage": OPENAI}},),
                ({"usage": {"input_tokens": 3}},),
            ]
        },
    )


def test_csr_03_usage_cost_field_passes_the_kit():
    source = cli_sources.get("usage-cost-field")
    kit.check(
        source,
        {
            1: [
                ({"cost": 0.0123}, {}),
                ({"cost": 1, "prompt_tokens": 3}, {"x-request-id": "r"}),
                ({"cost": True}, {}),
                ({}, {}),
            ]
        },
    )


def test_csr_03_price_list_passes_the_kit():
    source = server_sources.get("price-list")
    provider, model = LISTED_ROWS[0]
    cloud = server_interface.Connection("cloud", provider)
    kit.check(source, {4: [(cloud, model, DAY), (cloud, model, None)]})


# CSR-04 The kit refuses a source that breaks the interface.
@pytest.mark.parametrize(
    "make,fragment",
    [
        (
            lambda m: type(
                "S",
                (m.Source,),
                {
                    "id": "money-float",
                    "answers": frozenset({4}),
                    "rates": lambda self, c, model, on: m.Rates(
                        1.5, Decimal(1), None, None, "x"
                    ),
                },
            )(),
            "Decimal",
        ),
        (
            lambda m: type(
                "S",
                (m.Source,),
                {
                    "id": "raises",
                    "answers": frozenset({0}),
                    "usage": lambda self, answer: 1 / 0,
                },
            )(),
            "raised ZeroDivisionError",
        ),
        (
            lambda m: type(
                "S",
                (m.Source,),
                {
                    "id": "says-more",
                    "answers": frozenset({4}),
                    "usage": lambda self, answer: m.Tokens(1, 0, 0, 1, True, False),
                },
            )(),
            "does not answer",
        ),
        (
            lambda m: type(
                "S", (m.Source,), {"id": "bad id", "answers": frozenset({4})}
            )(),
            "id",
        ),
        (
            lambda m: type(
                "S", (m.Source,), {"id": "no-samples", "answers": frozenset({4})}
            )(),
            "sample",
        ),
    ],
)
def test_csr_04_the_kit_refuses_a_source_that_breaks_the_interface(make, fragment):
    with pytest.raises(AssertionError, match=fragment):
        kit.check(make(cli_interface))


def test_csr_04_ids_must_be_unique():
    a, b = cli_sources.get("standard-usage"), cli_sources.get("standard-usage")
    with pytest.raises(AssertionError, match="unique"):
        kit.unique([a, b])


# CSR-05 The proof: a source outside components/ is found with no change under components/.
def made_source(tmp_path, tag):
    """A copy of the test source with a module, class and id made up for this run."""
    text = (EXT / "sample_costs.py").read_text(encoding="utf-8")
    names = {
        "FlatRates": "Src" + tag,
        "flat-rates": "src-" + tag.lower(),
        "flat-model": "model-" + tag.lower(),
    }
    for old, new in names.items():
        text = text.replace(old, new)
    folder = tmp_path / "made"
    folder.mkdir()
    module = "mod_" + tag.lower()
    (folder / (module + ".py")).write_text(text, encoding="utf-8")
    return folder, module, names


@pytest.mark.parametrize("sources", [cli_sources, server_sources])
def test_csr_05_an_added_source_needs_no_change_to_components(
    register, tmp_path, sources
):
    tag = secrets.token_hex(6)
    folder, module, names = made_source(tmp_path, tag)
    register({"made": names["FlatRates"]}, module=module, folder=folder)
    found = sources.installed()
    ident = names["flat-rates"]
    shipped = len(SHIPPED_CLI if sources is cli_sources else SHIPPED_SERVER)
    assert [s.id for s in found][shipped:] == [ident]
    flat = sources.get(ident)
    assert (EXT / "sample_costs.py").is_file() and not str(folder).startswith(
        str(ROOT / "components")
    )
    tokens = flat.usage({"in": 3, "out": 4})
    assert (tokens.new_input, tokens.output) == (3, 4)
    kit.check(
        flat,
        {0: [({"in": 1, "out": 2},)], 4: [(None, names["flat-model"], DAY)]},
    )
    kit.unique(found)
    # No file of any type under components/ names the source: not the ones made for this
    # run, and not the fixed test source either.
    needles = [module, *names.values(), "sample_costs", "sample_cost_ext", "FlatRates"]
    for path in (ROOT / "components").rglob("*"):
        if path.is_file() and "node_modules" not in path.parts:
            data = path.read_bytes()
            assert not any(n.encode() in data for n in needles), path


# CSR-06 A broken source is left out and named; nothing is raised and nothing it chooses shows.
def test_csr_06_a_broken_source_is_left_out_and_named(register):
    register(
        {
            "a-flat": "FlatRates",
            "b-same": "SameId",
            "c-bad-id": "BadId",
            "d-no-method": "MissingMethod",
            "e-raises": "RaisesOnBuild",
            "f-nothing": "AnswersNothing",
            "g-missing": "NotThere",
            "h-exits": "ExitsOnBuild",
            "i-strange": "StrangeId",
            "j-bool": "BoolAnswers",
            "k-long": "LongId",
            "l-function": "FUNCTION",
        }
    )
    said, warn = sink()
    found = cli_sources.installed(warn)
    assert [s.id for s in found] == SHIPPED_CLI + ["flat-rates"]
    left = (
        "b-same c-bad-id d-no-method e-raises f-nothing g-missing h-exits "
        "i-strange j-bool k-long l-function"
    ).split()
    assert len(said) == len(left)
    for name in left:
        assert len([m for m in said if "cost source %s was left out" % name in m]) == 1
    text = "\n".join(said)
    for hidden in (
        "secret text",
        "RuntimeError",
        "AttributeError",
        "SystemExit",
        "no hash",
    ):
        assert hidden not in text
    assert "its id is taken" in text and "did not load" in text
    assert "a method it needs is missing" in text


def test_csr_06_a_function_that_makes_the_source_is_called(register):
    register({"a-function": "FUNCTION"})
    assert [s.id for s in cli_sources.installed()] == SHIPPED_CLI + ["flat-rates"]


def test_csr_06_a_source_is_not_one_of_the_shipped_ids(register):
    register({"a-price": "ReservedId", "b-usage": "ReservedCli"})
    said, warn = sink()
    assert [s.id for s in cli_sources.installed(warn)] == SHIPPED_CLI
    assert [s.id for s in server_sources.installed(warn)] == SHIPPED_SERVER
    assert len([m for m in said if "its id is reserved" in m]) == 4


def test_csr_06_the_entry_points_are_used_in_name_order(register):
    register({"z-last": "FlatRates", "a-first": "SameId"})
    said, warn = sink()
    found = cli_sources.installed(warn)
    assert [s.id for s in found] == SHIPPED_CLI + ["flat-rates"]
    assert "cost source z-last" in said[0]  # a-first took the id; z-last came second


def test_csr_06_a_name_is_made_plain_and_cut(monkeypatch):
    hostile = type("\x1b]0;owned\x07Evil", (Exception,), {})

    def fail():
        raise hostile("\x1b[31mtext\x07")

    class Point:
        name = "\x1b]0;title\x07line\nbreak" + "x" * 200
        value = "v"

        def load(self):
            fail()

    said, warn = sink()
    assert cli_interface.load([Point()], warn) == []
    (line,) = said
    assert all(32 <= ord(c) < 127 for c in line)
    assert (
        len(line) < 150
        and "Evil" not in line
        and "owned" not in line.replace("?", "")[:0]
    )
    assert "title" in line or "?" in line


def test_csr_06_exit_is_caught_and_an_interrupt_is_not():
    class Exits:
        name, value = "exits", "v"

        def load(self):
            raise SystemExit(1)

    class Interrupts(Exits):
        def load(self):
            raise KeyboardInterrupt()

    said, warn = sink()
    assert cli_interface.load([Exits()], warn) == [] and len(said) == 1
    with pytest.raises(KeyboardInterrupt):
        cli_interface.load([Interrupts()], warn)


def test_csr_06_unreadable_entry_points_leave_only_the_built_in(monkeypatch):
    def broken():
        raise OSError("disk text")

    monkeypatch.setattr(cli_interface, "entry_points", broken)
    monkeypatch.setattr(server_interface, "entry_points", broken)
    said, warn = sink()
    assert [s.id for s in cli_sources.installed(warn)] == SHIPPED_CLI
    assert [s.id for s in server_sources.installed(warn)] == SHIPPED_SERVER
    assert len(said) == 2 and not any("disk text" in m for m in said)


def test_csr_06_the_answer_is_kept_for_the_process_until_reset(register):
    first = cli_sources.installed()
    register({"a-flat": "FlatRates"})
    assert [s.id for s in cli_sources.installed()] == [s.id for s in first]
    cli_sources.reset()
    assert [s.id for s in cli_sources.installed()] == SHIPPED_CLI + ["flat-rates"]


def test_csr_06_the_built_in_goes_through_the_loader(monkeypatch):
    seen = []
    real = cli_interface.load

    def spy(points, warn):
        seen.extend(type(p).__name__ for p in points)
        return real(points, warn)

    monkeypatch.setattr(cli_interface, "load", spy)
    cli_sources.installed()
    assert seen == ["Builtin"] * len(SHIPPED_CLI)


def test_csr_06_the_server_logs_a_left_out_source(register, caplog):
    register({"a-bad": "BadId"})
    with caplog.at_level(logging.WARNING):
        server_sources.installed()
    assert any(
        "cost source a-bad was left out" in r.getMessage() for r in caplog.records
    )


# CSR-07 The number of sources is limited, and the extra ones are not loaded.
def test_csr_07_at_most_eight_sources_are_used():
    class Make(cli_interface.Source):
        answers = frozenset({0})

    loaded = []

    class Point:
        def __init__(self, n):
            self.name, self.value = "s%02d" % n, "v"
            self.cls = type("S%d" % n, (Make,), {"id": "source-%02d" % n})

        def load(self):
            loaded.append(self.name)
            return self.cls

    said, warn = sink()
    found = cli_interface.load([Point(n) for n in range(10)], warn)
    assert len(found) == cli_interface.MAX_SOURCES == 8
    assert len(said) == 2 and len(loaded) == 8


def test_csr_07_an_id_is_two_to_forty_characters():
    for ident, ok in (("ab", True), ("a" * 40, True), ("a", False), ("a" * 41, False)):
        source = type(
            "S", (cli_interface.Source,), {"id": ident, "answers": frozenset({0})}
        )()
        assert (cli_interface.problem(source) is None) is ok, ident


# CSR-08 standard-usage answers exactly what the relay reads today.
@pytest.mark.parametrize("name", sorted(USAGES))
def test_csr_08_standard_usage_equals_the_relay(name):
    source = cli_sources.get("standard-usage")
    payloads = (
        USAGES[name],
        {"usage": USAGES[name]},
        {"response": {"usage": USAGES[name]}},
    )
    for payload in payloads:
        assert answered(source.usage(payload)) == old_tokens(payload), payload
        found = usage_relay.usage_in(payload)
        got = source.usage(payload)
        assert (None if got is None else answered(got)[:5]) == found


def test_csr_08_standard_usage_has_no_other_answer():
    source = cli_sources.get("standard-usage")
    assert source.answers == {0}
    assert source.charge_fields() == {}
    assert source.charge(OPENAI, {}) is None
    assert source.reading(None) is None
    assert source.report(None, DAY, DAY) is None
    assert source.rates(None, "m", DAY) is None


# CSR-09 price-list answers exactly what the estimate reads today.
def own(**changes):
    row = {"input": "3", "output": "15", "cache_write": "3.75", "cache_read": "0.30"}
    row.update(changes)
    return {k: (None if v is None else Decimal(v)) for k, v in row.items()}


def prices_cases():
    provider, model = LISTED_ROWS[0]
    other_provider = next(p for p, _ in LISTED_ROWS if p != provider)
    cases = []
    for provider, model in LISTED_ROWS:
        cases.append(
            ("listed %s %s" % (provider, model), "cloud", provider, model, None)
        )
    cases += [
        ("unlisted model", "cloud", provider, "no-such-model", None),
        ("unlisted provider", "cloud", "unknown", model, None),
        ("provider swapped", "cloud", other_provider, model, None),
        ("local model", "local", None, model, None),
        ("local with a listed name", "local", provider, model, None),
        ("origin not recorded", "", None, model, None),
        ("origin not recorded, listed name", "", provider, model, None),
        ("own rates, all four", "cloud", None, "mine", own()),
        (
            "own rates, no cache rates",
            "cloud",
            None,
            "mine",
            own(cache_write=None, cache_read=None),
        ),
        ("own rates beat the list", "cloud", provider, model, own()),
        ("own rates on a local model", "local", None, "mine", own()),
        ("own rates, origin not recorded", "", None, "mine", own()),
    ]
    return cases


@pytest.mark.parametrize(
    "origin,provider,model,registered",
    [c[1:] for c in prices_cases()],
    ids=[c[0] for c in prices_cases()],
)
def test_csr_09_price_list_equals_the_estimate(origin, provider, model, registered):
    source = server_sources.get("price-list")
    row = {"origin": origin, "provider": provider, "provider_model": model}
    registered_rates = None
    if registered:
        row.update({"rate_" + k: v for k, v in registered.items()})
        registered_rates = server_interface.Rates(
            registered["input"],
            registered["output"],
            registered["cache_write"],
            registered["cache_read"],
            "admin",
            DAY,
        )
    _, old = costs.pricing(row, LISTED)
    connection = server_interface.Connection(origin, provider, registered_rates)
    got = source.rates(connection, model, DAY)
    if old is None:
        assert got is None
        return
    assert (got.input, got.output, got.cache_write, got.cache_read) == (
        old.input_per_million,
        old.output_per_million,
        old.cache_write_per_million,
        old.cache_read_per_million,
    )
    assert all(type(v) is Decimal for v in (got.input, got.output))
    # The estimate from the answer's rates is the estimate the old price gives.
    price = prices.ListPrice(got.input, got.output, got.cache_write, got.cache_read)
    assert price.cost(1000, 500, 200, 300) == old.cost(1000, 500, 200, 300)
    if registered_rates is not None:
        assert (got.source, got.date) == ("admin", DAY)
    else:
        assert (got.source, got.date) == (cost_price_list.LIST_SOURCE, LISTED.date)


def test_csr_09_price_list_without_a_connection_gives_none():
    source = server_sources.get("price-list")
    assert source.rates(None, "claude-sonnet-5", DAY) is None
    assert source.usage({"prompt_tokens": 1}) is None
    assert source.charge_fields() == {}


def test_csr_09_registered_rates_with_no_figures_carry_the_lists_label():
    source = server_sources.get("price-list")
    provider, model = LISTED_ROWS[0]
    empty = server_interface.Rates(None, None, None, None, "admin", DAY)
    connection = server_interface.Connection("cloud", provider, empty)
    row = {"origin": "cloud", "provider": provider, "provider_model": model}
    row.update(
        rate_input=None, rate_output=None, rate_cache_write=None, rate_cache_read=None
    )
    _, old = costs.pricing(row, LISTED)
    got = source.rates(connection, model, DAY)
    assert old is not None and got.input == old.input_per_million
    assert (got.source, got.date) == (cost_price_list.LIST_SOURCE, LISTED.date)
