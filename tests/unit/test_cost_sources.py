"""Cost sources: the interface, the registry, the kit and the two shipped sources.

Cases: tests/unit/cost-sources-cases.md (CSR-01 to CSR-09). The test-only source is
tests/support/sample_cost_ext/; tests register it in a `.dist-info` folder of their own.
"""

import importlib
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


@pytest.fixture
def register(tmp_path, monkeypatch):
    def add(points, distribution=SAMPLE):
        monkeypatch.syspath_prepend(str(EXT))
        site = tmp_path / ("site-" + distribution)
        info = site / (distribution.replace("-", "_") + "-0.0.0.dist-info")
        info.mkdir(parents=True)
        (info / "METADATA").write_text(
            "Metadata-Version: 2.1\nName: %s\nVersion: 0.0.0\n" % distribution
        )
        rows = "".join("%s = sample_costs:%s\n" % pair for pair in points.items())
        (info / "entry_points.txt").write_text("[keeplane.cost_sources]\n" + rows)
        monkeypatch.syspath_prepend(str(site))
        importlib.invalidate_caches()
        sys.modules.pop("sample_costs", None)

    yield add
    sys.modules.pop("sample_costs", None)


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
    "text": "usage",
    "none": None,
    "negative": {"prompt_tokens": -1, "completion_tokens": 1},
    "boolean count": {"prompt_tokens": True, "completion_tokens": 1},
}


def old_tokens(payload):
    """What the relay reads today, as one tuple, or None."""
    found = usage_relay.usage_of(payload)
    if found is None:
        found = payload
    counts = usage_relay.kinds(found)
    if counts is None:
        return None
    return (*counts, usage_relay.cache_reported(found))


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
    assert [s.id for s in cli_sources.installed()] == ["standard-usage"]
    assert [s.id for s in server_sources.installed()] == ["price-list"]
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
    kit.check(source, {0: [(OPENAI,), ({"usage": OPENAI},), ({"input_tokens": 3},)]})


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
@pytest.mark.parametrize(
    "sources,interface",
    [(cli_sources, cli_interface), (server_sources, server_interface)],
)
def test_csr_05_an_added_source_needs_no_change_to_components(
    register, sources, interface
):
    register({"flat": "FlatRates"})
    found = sources.installed()
    assert [s.id for s in found] == [*(s.id for s in found[:1]), "flat-rates"]
    flat = sources.get("flat-rates")
    assert Path(sys.modules["sample_costs"].__file__).is_relative_to(ROOT / "tests")
    tokens = flat.usage({"in": 3, "out": 4})
    assert (tokens.new_input, tokens.output) == (3, 4)
    kit.check(
        flat,
        {
            0: [({"in": 1, "out": 2},)],
            4: [(None, "flat-model", DAY)],
        },
    )
    kit.unique(found)
    # Nothing under components/ names the source, its module or its test package.
    names = ("flat-rates", "sample_costs", "sample_cost_ext", "FlatRates")
    for path in (ROOT / "components").rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert not any(name in text for name in names), path


# CSR-06 A broken source is left out and named; nothing is raised and no error text shows.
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
        }
    )
    said, warn = sink()
    found = cli_sources.installed(warn)
    assert [s.id for s in found] == ["standard-usage", "flat-rates"]
    assert len(said) == 6
    for name in (
        "b-same",
        "c-bad-id",
        "d-no-method",
        "e-raises",
        "f-nothing",
        "g-missing",
    ):
        assert len([m for m in said if "cost source %s was left out" % name in m]) == 1
    assert not any("secret text" in m for m in said)
    assert any("its id is taken" in m for m in said)
    assert any("(RuntimeError)" in m for m in said)
    assert any("(AttributeError)" in m for m in said)


def test_csr_06_unreadable_entry_points_leave_only_the_built_in(monkeypatch):
    def broken():
        raise OSError("disk text")

    monkeypatch.setattr(cli_interface, "entry_points", broken)
    monkeypatch.setattr(server_interface, "entry_points", broken)
    said, warn = sink()
    assert [s.id for s in cli_sources.installed(warn)] == ["standard-usage"]
    assert [s.id for s in server_sources.installed(warn)] == ["price-list"]
    assert len(said) == 2 and not any("disk text" in m for m in said)


# CSR-07 The number of sources is limited.
def test_csr_07_at_most_eight_sources_are_used():
    class Make(cli_interface.Source):
        answers = frozenset({0})

    points = [
        cli_interface.Builtin(
            "s%02d" % n, type("S%d" % n, (Make,), {"id": "source-%02d" % n})
        )
        for n in range(10)
    ]
    said, warn = sink()
    assert len(cli_interface.load(points, warn)) == cli_interface.MAX_SOURCES
    assert len(said) == 2


# CSR-08 standard-usage answers exactly what the relay reads today.
@pytest.mark.parametrize("name", sorted(USAGES))
def test_csr_08_standard_usage_equals_the_relay(name):
    source = cli_sources.get("standard-usage")
    for payload in (
        USAGES[name],
        {"usage": USAGES[name]},
        {"response": {"usage": USAGES[name]}},
    ):
        assert answered(source.usage(payload)) == old_tokens(payload)
    expected = usage_relay.kinds(USAGES[name])
    got = source.usage(USAGES[name])
    assert (None if got is None else answered(got)[:5]) == expected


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
