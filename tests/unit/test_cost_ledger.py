"""The cost ledger: the cost of record and its basis.

Cases: tests/unit/cost-ledger-cases.md (LED-01 to LED-14). No network.
"""

import ast
import dataclasses
import decimal
import itertools
import random
import re
from decimal import Decimal
from pathlib import Path

import pytest
from common import cost_ledger as server_ledger

from components.cli import cost_ledger as ledger
from components.cli.cost_ledger import Request, cost, from_totals

ROOT = Path(__file__).resolve().parents[2]
D = Decimal


def req(task, estimate=None, charge=None, answered=True):
    return Request(
        task,
        None if estimate is None else D(estimate),
        None if charge is None else D(charge),
        answered,
    )


# LED-01 Every request has a charge.
def test_led_01_charged():
    got = cost([req("a", "0.5", "0.30"), req("b", "0.1", "0.20")])
    assert got.basis == "charged"
    assert got.record_usd == D("0.50")
    assert got.charged_usd == D("0.50")
    assert got.estimate_usd == D("0.6")
    assert (got.charged_requests, got.requests, got.unpriced_requests) == (2, 2, 0)
    assert got.unexplained_usd is None


# LED-02 Partly charged: the dearest charge of the same task, not of another task.
def test_led_02_dearest_charge_is_taken_per_task():
    got = cost(
        [
            req("a", "1", "0.10"),
            req("a", "1", "0.40"),
            req("a", None, None),  # takes 0.40
            req("b", "0.01", "0.05"),
            req("b", None, None),  # takes 0.05, not 0.40
        ]
    )
    assert got.basis == "partly charged"
    assert got.charged_usd == D("0.55")
    assert got.record_usd == D("0.55") + D("0.40") + D("0.05")
    assert (got.charged_requests, got.requests) == (3, 5)
    assert got.estimate_usd == D("2.01")


# LED-03 A request sent and never answered is priced at the dearest charge too.
def test_led_03_unanswered_request_takes_the_dearest_charge():
    got = cost([req(1, None, "0.02"), req(1, None, "0.07"), req(1, None, None, False)])
    assert got.basis == "partly charged"
    assert got.record_usd == D("0.16")
    assert got.unpriced_requests == 0


# LED-04 A task with no charge falls back to its estimates; none is priced at zero silently.
def test_led_04_task_without_charge_uses_estimates_then_counts_unpriced():
    got = cost(
        [
            req("a", None, "0.10"),
            req("b", "0.25", None),  # own estimate
            req("b", None, None, False),  # no estimate: unpriced
            req("c", None, None),  # unpriced
        ]
    )
    assert got.basis == "partly charged"
    assert got.record_usd == D("0.35")
    assert got.unpriced_requests == 2
    assert got.estimate_usd == D("0.25")


# LED-05 Estimated: no charge at all.
def test_led_05_estimated():
    got = cost([req("a", "0.25"), req("a", "0.50"), req("a", None, None, False)])
    assert got.basis == "estimated"
    assert got.record_usd == D("0.75")
    assert got.estimate_usd == D("0.75")
    assert got.unpriced_requests == 1
    assert got.charged_usd == 0 and got.charged_requests == 0
    none = cost([req("a"), req("b")])
    assert none.record_usd is None and none.estimate_usd is None
    assert none.unpriced_requests == 2 and none.basis == "estimated"


# LED-06 No requests at all.
def test_led_06_no_requests():
    got = cost([])
    assert got == ledger.Cost(D(0), "estimated", D(0), D(0), 0, 0, 0, None)
    assert cost([], 1, 3).unexplained_usd == D(3) - D(1)


# LED-07 Readings: the signed difference between the account and the record.
@pytest.mark.parametrize(
    "before, after, expected",
    [
        ("1.00", "1.75", "0.25"),  # account moved more than the record
        ("1.00", "1.20", "-0.30"),  # moved less
        ("1.00", "1.50", "0.00"),  # equal
    ],
)
def test_led_07_readings(before, after, expected):
    got = cost([req("a", None, "0.50")], D(before), D(after))
    assert got.unexplained_usd == D(expected)


def test_led_07_readings_missing_or_unknown():
    one = [req("a", None, "0.50")]
    assert cost(one, None, D(2)).unexplained_usd is None
    assert cost(one, D(1), None).unexplained_usd is None
    assert cost([req("a")], D(1), D(2)).unexplained_usd is None  # record unknown


def test_led_07_a_reading_does_not_go_down():
    with pytest.raises(ValueError):
        cost([req("a", None, "0.5")], D("2"), D("1.99"))


# LED-08 from_totals, every branch.
def test_led_08_from_totals():
    a = from_totals(D("1.0"), D("0.8"), 3, 3)
    assert (a.basis, a.record_usd, a.unpriced_requests) == ("charged", D("0.8"), 0)
    assert a.unexplained_usd is None
    b = from_totals(D("1.0"), None, None, 4)
    assert (b.basis, b.record_usd, b.charged_requests) == ("estimated", D("1.0"), 0)
    assert (b.charged_usd, b.unpriced_requests) == (0, 0)
    c = from_totals(D("1.0"), D(0), 0, 4)
    assert c.basis == "estimated"
    d = from_totals(D("1.0"), D("0.4"), 3, 4)
    assert (d.basis, d.record_usd, d.unpriced_requests) == ("partly charged", D("1.0"), 0)
    assert d.charged_requests == 3 and d.requests == 4
    e = from_totals(D("0.3"), D("0.4"), 1, 4)
    assert e.record_usd == D("0.4")
    f = from_totals(None, D("0.4"), 1, 4)
    assert (f.basis, f.record_usd, f.unpriced_requests) == ("partly charged", D("0.4"), 3)
    g = from_totals(None, None, None, 4)
    assert (g.basis, g.record_usd, g.unpriced_requests) == ("estimated", None, 4)
    assert from_totals(None, None, None, 0) == cost([])
    assert vars(from_totals(D(0), D(0), 0, 0)) == vars(cost([]))


def test_led_08_from_totals_refusals():
    for args, error in [
        ((D(1), D(1), 5, 4), ValueError),
        ((D(1), None, 2, 4), ValueError),
        ((D(1), D(1), -1, 4), ValueError),
        ((D(1), D(1), True, 4), TypeError),
        ((D(1), D(1), 1.0, 4), TypeError),
        ((D(1), D(1), 1, "4"), TypeError),
        ((D(1), D("0.1"), 0, 4), ValueError),  # a charge with no charged request
        ((D(1), D("0.1"), None, 4), ValueError),
        ((D(1), None, None, 0), ValueError),  # an amount with no request
    ]:
        with pytest.raises(error):
            from_totals(*args)


# LED-13 Sums are exact, whatever the caller's decimal context.
def test_led_13_sums_are_exact_and_order_free():
    rows = [req("a", None, c) for c in ("1E27", "0.4", "0.4", "0.4")]
    forward = cost(rows).record_usd
    assert forward == D("1000000000000000000000000001.2")
    assert cost(rows[::-1]).record_usd == forward
    small = cost([req("a", None, "1E30"), req("a", None, "0.000001")])
    assert small.record_usd == D("1000000000000000000000000000000.000001")
    with decimal.localcontext() as context:
        context.prec = 6
        got = cost([req("a", None, "1234.5678"), req("a", None, "0.0004")], D(0), D("2000"))
        assert got.record_usd == D("1234.5682")
        assert got.unexplained_usd == D("765.4318")
        assert from_totals(D("1234.5678"), D("1234.5682"), 1, 2).record_usd == D("1234.5682")
        assert cost([], D("1234.5678"), D("1234.5682")).unexplained_usd == D("0.0004")


# LED-14 Mutants: zero charges, unknown basis, equal readings, a larger estimate.
def test_led_14_zero_charges_are_still_charged():
    got = cost([req("a", "1", "0"), req("a", "2", "0")])
    assert (got.basis, got.record_usd, got.charged_requests) == ("charged", D(0), 2)


def test_led_14_an_estimate_above_the_dearest_charge_counts():
    got = cost([req("a", None, "0"), req("a", "3", None)])
    assert (got.basis, got.record_usd) == ("partly charged", D(3))
    below = cost([req("a", None, "5"), req("a", "3", None)])
    assert below.record_usd == D(10)


def test_led_14_unknown_basis_is_refused():
    odd = dataclasses.replace(cost([]), basis="guessed")
    with pytest.raises(ValueError):
        ledger.basis_text(odd)


def test_led_14_equal_readings_are_accepted():
    got = cost([req("a", None, "0.5")], D(2), D(2))
    assert got.unexplained_usd == D("-0.5")


def test_led_14_money_given_as_an_int_is_kept_as_a_decimal():
    r = Request("a", 2, 3, True)
    assert r.estimate_usd == D(2) and isinstance(r.estimate_usd, Decimal)
    assert isinstance(r.charge_usd, Decimal)


def test_led_14_count_types():
    with pytest.raises(TypeError):
        from_totals(D(1), D(1), "1", 1)
    with pytest.raises(ValueError):
        from_totals(D(1), D(1), 0, -1)


# LED-09 The label a report will print.
def test_led_09_basis_text():
    assert ledger.basis_text(cost([req("a", None, "1")])) == "charged by the provider"
    assert (
        ledger.basis_text(cost([req("a", None, "1"), req("a")]))
        == "partly charged by the provider (1 of 2 requests)"
    )
    assert ledger.basis_text(cost([req("a", "1")])) == "an estimate from the price list"
    assert ledger.basis_text(cost([])) == "an estimate from the price list"


# LED-10 Bad values are refused.
@pytest.mark.parametrize(
    "bad", [D("NaN"), D("Infinity"), D("-0.01"), -1, True, 0.5, "1", [1]]
)
def test_led_10_bad_money_is_refused(bad):
    with pytest.raises((ValueError, TypeError)):
        Request("a", bad, None, True)
    with pytest.raises((ValueError, TypeError)):
        Request("a", None, bad, True)
    with pytest.raises((ValueError, TypeError)):
        from_totals(bad, D(1), 1, 1)
    with pytest.raises((ValueError, TypeError)):
        cost([], bad, D(1))


def test_led_10_other_bad_input():
    with pytest.raises(TypeError):
        Request("a", None, None, 1)
    with pytest.raises(TypeError):
        Request([], None, None, True)  # a task must be hashable
    with pytest.raises(TypeError):
        cost([("a", None, None, True)])
    assert Request(None, D(0), D(0), True).task is None


# LED-11 The record is never below the charges and does not depend on order.
def test_led_11_properties():
    rng = random.Random(33)
    for _ in range(300):
        rows = [
            req(
                rng.choice("abc"),
                rng.choice([None, "0.01", "0.5", "2"]),
                rng.choice([None, None, "0", "0.03", "0.9"]),
                rng.choice([True, False]),
            )
            for _ in range(rng.randint(0, 7))
        ]
        got = cost(rows, D(0), D(100))
        if got.record_usd is not None:
            assert got.record_usd >= got.charged_usd
        shuffled = rows[:]
        rng.shuffle(shuffled)
        assert cost(shuffled, D(0), D(100)) == got
    rows = [req("a", "1", "0.2"), req("a", None, None), req("b", "3")]
    assert len({cost(list(p)) for p in itertools.permutations(rows)}) == 1


# LED-12 One file, carried twice; only the three reports use it.
def test_led_12_the_two_copies_are_the_same_file():
    cli = ROOT / "components/cli/cost_ledger.py"
    server = ROOT / "components/control-plane/common/cost_ledger.py"
    assert cli.read_bytes() == server.read_bytes()
    assert vars(server_ledger.cost([])) == vars(ledger.cost([]))


REPORTS_THAT_MAY_IMPORT = [
    "components/cli/benchmark_report.py",
    "components/cli/key_movement.py",  # the key's movement against the cost of record
    "components/cli/knowledge_backtest.py",
    "components/cli/usage.py",
]


def test_led_12_only_the_reports_and_the_key_watch_import_the_ledger():
    pattern = re.compile(r"^\s*(?:from|import)\s+[^\n#]*\bcost_ledger\b", re.M)
    found = [
        str(path.relative_to(ROOT))
        for path in (ROOT / "components").rglob("*.py")
        if path.name != "cost_ledger.py" and pattern.search(path.read_text())
    ]
    assert sorted(found) == REPORTS_THAT_MAY_IMPORT


def test_led_12_uses_only_the_standard_library():
    text = (ROOT / "components/cli/cost_ledger.py").read_text()
    imports = re.findall(r"^\s*(?:from|import)\s+(\S+)", text, re.M)
    assert set(imports) <= {"__future__", "decimal", "dataclasses", "typing"}
    tree = ast.parse(text)
    floats = [n for n in ast.walk(tree) if isinstance(n, ast.Constant) and type(n.value) is float]
    calls = [
        n
        for n in ast.walk(tree)
        if isinstance(n, ast.Name) and n.id == "float" and isinstance(n.ctx, ast.Load)
    ]
    assert floats == [] and calls == []
