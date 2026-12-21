"""The cost of record in `keeplane usage`, the benchmark report and the backtest report.

No network. Each figure is worked by hand in the test. The reports show the cost of record
and its basis beside what they showed before; nothing that was shown changes.
"""

import json
from decimal import Decimal
from types import SimpleNamespace

import pytest

from components.cli import benchmark_report, usage
from components.cli import knowledge_backtest as kb
from tests.unit.test_cli_usage import ANSWER, period
from tests.unit.test_knowledge_backtest import ReportTests, cohort

CHARGED = "charged by the provider"
ESTIMATE = "an estimate from the price list"


# ------------------------------------------------------------- keeplane usage


def answer(this_month, status="estimate"):
    month = {
        **period(1000, 100, this_month.pop("requests", 4), this_month.pop("without", 0),
                 cost=this_month.pop("cost", "1.000000")),
        **this_month,
    }
    return {**json.loads(json.dumps(ANSWER)),
            "models": [{"model": "m", "cost_status": status, "today": month,
                        "this_month": month}]}


def month_line(data):
    return next(l for l in usage.record_lines(data) if l.startswith("m, this month"))


# Hand-worked: (period fields, figure, basis text)
USAGE_CASES = [
    # Every request charged: the charges, $0.90, not the estimate $1.00.
    ({"provider_charge_usd": "0.90000000", "provider_charge_requests": 4,
      "provider_charge_complete": True}, "$0.90", CHARGED),
    # 3 of 5 charged ($0.60); the estimate $1.00 is larger, so it is the figure.
    ({"requests": 5, "provider_charge_usd": "0.60000000", "provider_charge_requests": 3},
     "$1.00", "partly charged by the provider (3 of 5 requests)"),
    # 3 of 5 charged ($1.20): never below what was charged.
    ({"requests": 5, "provider_charge_usd": "1.20000000", "provider_charge_requests": 3},
     "$1.20", "partly charged by the provider (3 of 5 requests)"),
    # No charge at all (an Anthropic connection): an estimate, never a bill.
    ({}, "$1.00", ESTIMATE),
]


@pytest.mark.parametrize("fields,figure,basis", USAGE_CASES)
def test_usage_the_cost_of_record_and_its_basis(fields, figure, basis):
    data = answer(dict(fields))
    assert month_line(data) == "m, this month: Cost of record: %s (%s)" % (figure, basis)
    kept = usage.with_kinds(data)["models"][0]["this_month"]
    assert kept["cost_basis"] == {CHARGED: "charged", ESTIMATE: "estimated"}.get(
        basis, "partly charged")
    assert usage.table(data).endswith("\n".join(usage.record_lines(data)))


def test_usage_an_estimate_never_reads_as_a_charge():
    line = month_line(answer({}))
    assert "charge" not in line and line.endswith("(%s)" % ESTIMATE)


def test_usage_unanswered_requests_count_as_not_charged():
    # 3 requests, all charged: charged. The same charge over 5 requests, 2 of them sent and
    # never answered: partly charged, 3 of 5.
    whole = answer({"requests": 3, "provider_charge_usd": "0.90000000",
                    "provider_charge_requests": 3, "provider_charge_complete": True})
    cut = answer({"requests": 5, "without": 2, "provider_charge_usd": "0.90000000",
                  "provider_charge_requests": 3})
    assert month_line(whole).endswith("(%s)" % CHARGED)
    assert month_line(cut).endswith("(partly charged by the provider (3 of 5 requests))")
    assert month_line(cut).startswith("m, this month: Cost of record: $1.00 ")


def test_usage_nothing_priced_is_not_known_and_null():
    data = answer({"cost": None}, status="local")
    assert month_line(data) == "m, this month: Cost of record: not known"
    shown = usage.with_kinds(data)
    assert shown["models"][0]["this_month"]["cost_of_record_usd"] is None
    assert shown["models"][0]["this_month"]["cost_basis"] is None
    assert shown["totals"]["this_month"] == {"cost_of_record_usd": None, "cost_basis": None}


def test_usage_a_charge_with_no_count_of_charged_requests_is_not_invented():
    data = answer({"provider_charge_usd": "0.90000000"})  # an older server, not complete
    assert month_line(data) == "m, this month: Cost of record: not known"


def test_usage_all_models_adds_the_records_and_mixed_bases_are_partly_charged():
    data = answer({"provider_charge_usd": "0.90000000", "provider_charge_requests": 4,
                   "provider_charge_complete": True})
    other = answer({})["models"][0]
    data["models"].append({**other, "model": "n"})
    total = next(l for l in usage.record_lines(data) if l.startswith("All models, this month"))
    # $0.90 charged (4 of 4) plus $1.00 estimated (0 of 4): $1.90, 4 of 8 requests.
    assert total == ("All models, this month: Cost of record: $1.90 "
                     "(partly charged by the provider (4 of 8 requests))")
    shown = usage.with_kinds(data)["totals"]["this_month"]
    assert Decimal(shown["cost_of_record_usd"]) == Decimal("1.90")
    assert shown["cost_basis"] == "partly charged"


def test_usage_an_older_answer_without_the_charge_fields_still_shows_the_record():
    data = answer({})
    for row in data["models"]:
        for name in ("today", "this_month"):
            for key in ("provider_charge_usd", "provider_charge_requests",
                        "provider_charge_complete", "requests_estimated"):
                row[name].pop(key, None)
    assert month_line(data).endswith("(%s)" % ESTIMATE)
    assert usage.with_kinds(data)["models"][0]["this_month"]["cost_of_record_usd"] == "1.000000"


# ----------------------------------------------------------------- benchmark


def bench_task(name, cost, charged=0, counted=2, charge="0", model="m"):
    whole = charged >= counted > 0
    return {
        "task": name, "kind": "tests", "score": None, "passed": 1, "total": 1,
        "finished": True, "seconds": 1.0, "input_tokens": 10, "cache_write_tokens": 0,
        "cache_read_tokens": 0, "output_tokens": 5, "cost_usd": cost, "cost_note": None,
        "cost_by_model": {model: cost} if cost is not None else {},
        "provider_charge_usd": charge if whole else None,
        "provider_charge_floor_usd": charge if charged else None,
        "provider_charge_requests": charged, "counted_requests": counted,
        "charge_detail": {model: {"floor_usd": charge if charged else None,
                                  "charged": charged, "requests": counted}},
        "tool_calls": 1, "failed_tool_calls": 0, "not_run": None, "cost_capped_usd": None,
    }


def bench_report(rows):
    suite = SimpleNamespace(id="s", title="S", version="1", hash="a" * 64)
    options = SimpleNamespace(model="m", pair=None, unpriced=False)
    report = benchmark_report.start(suite, options, len(rows))
    report["tasks"] = rows
    benchmark_report.finish(report, None)
    return report


BENCH_CASES = [
    # Two tasks of 2 requests, all charged $0.30 and $0.10: $0.40, charged.
    ([("a", "1.00", 2, 2, "0.30"), ("b", "1.00", 2, 2, "0.10")], "0.40", "charged"),
    # 3 of 4 charged ($0.40): the estimate $2.00 is larger.
    ([("a", "1.00", 2, 2, "0.30"), ("b", "1.00", 1, 2, "0.10")], "2.00", "partly charged"),
    # 3 of 4 charged ($4.40): never below the charges.
    ([("a", "1.00", 2, 2, "3.00"), ("b", "1.00", 1, 2, "1.40")], "4.40", "partly charged"),
    # No charge at all: an estimate, $2.00.
    ([("a", "1.00", 0, 2, "0"), ("b", "1.00", 0, 2, "0")], "2.00", "estimated"),
]


@pytest.mark.parametrize("rows,figure,basis", BENCH_CASES)
def test_benchmark_the_cost_of_record_in_totals_and_per_model(rows, figure, basis):
    report = bench_report([bench_task(*r) for r in rows])
    totals = report["totals"]
    assert Decimal(totals["cost_of_record_usd"]) == Decimal(figure)
    assert totals["cost_basis"] == basis
    assert totals["by_model"]["m"]["cost_basis"] == basis
    assert Decimal(totals["by_model"]["m"]["cost_of_record_usd"]) == Decimal(figure)
    assert Decimal(totals["cost_of_record_per_finished_usd"]) == Decimal(figure) / 2
    # Keeplane's own figures are as they were.
    assert totals["cost_usd"] == "2.00" and totals["cost_per_finished_usd"] == "1.00"
    text = benchmark_report.markdown(report)
    assert "Real cost: $2.00 in all, $1.00 per finished task." in text
    assert "Cost of record: " in text and "- m: cost of record $" in text


def test_benchmark_an_estimate_is_labelled_as_one_and_unanswered_requests_are_not_charged():
    text = benchmark_report.markdown(bench_report([bench_task("a", "1.00", 0, 2, "0")]))
    assert "Cost of record: $1.00 in all, $1.00 per finished task (%s)." % ESTIMATE in text
    # 2 requests carried a charge of the 3 sent; the third was never answered.
    cut = benchmark_report.markdown(bench_report([bench_task("a", "1.00", 2, 3, "0.50")]))
    assert ("(partly charged by the provider (2 of 3 requests))" in cut)


def test_benchmark_nothing_priced_is_not_known_and_null():
    report = bench_report([bench_task("a", None, 0, 2, "0")])
    assert report["totals"]["cost_of_record_usd"] is None
    assert report["totals"]["by_model"]["m"]["cost_of_record_usd"] is None
    assert "Cost of record: not known." in benchmark_report.markdown(report)


def test_benchmark_an_older_report_without_the_keys_still_reports():
    report = bench_report([bench_task("a", "1.00", 2, 2, "0.30")])
    for key in ("cost_of_record_usd", "cost_basis", "cost_of_record_per_finished_usd"):
        report["totals"].pop(key)
        report["totals"]["by_model"]["m"].pop(key, None)
    text = benchmark_report.markdown(report)
    assert "Cost of record: $0.3000 in all, $0.3000 per finished task (%s)." % CHARGED in text


# ------------------------------------------------------------------ backtest


def backtest(with_extra, without_extra, f1s=(1.0, 1.0)):
    """A with document and a without one; each extra gives ``counted_requests`` and charges."""
    documents = []
    for condition, extra in (("with", with_extra), ("without", without_extra)):
        document = ReportTests().document(condition, list(f1s))
        document["runs"] = [{**run, **extra} for run in cohort(condition, list(f1s))]
        documents.append(document)
    return documents


CHARGED_RUNS = {"counted_requests": 2, "provider_charge_requests": 2,
                "provider_charge_floor_usd": "0.50", "provider_charge_usd": "0.50"}
PARTLY_RUNS = {"counted_requests": 2, "provider_charge_requests": 1,
               "provider_charge_floor_usd": "0.10"}
ESTIMATED_RUNS = {"counted_requests": 2, "provider_charge_requests": 0,
                  "provider_charge_floor_usd": None}


def test_backtest_the_cost_of_record_per_condition_with_its_basis():
    # Each run costs $1 by Keeplane's estimate: two runs, $2. Charged $0.50 x 2 = $1.00.
    with_, without = backtest(CHARGED_RUNS, ESTIMATED_RUNS)
    text = kb.build_report([with_, without])
    assert f"Cost of record, with the knowledge base: $1.0000 ({CHARGED})." in text
    assert f"Cost of record, without: $2.0000 ({ESTIMATE})." in text
    # Partly: $0.20 charged of 4 requests (1 of 2 each run); the estimate $2 is larger.
    text = kb.build_report(backtest(PARTLY_RUNS, PARTLY_RUNS))
    assert ("Cost of record, with the knowledge base: $2.0000 "
            "(partly charged by the provider (2 of 4 requests)).") in text


def test_backtest_the_added_line_after_the_verdict_on_the_same_basis():
    # Same basis (estimated): $1 + $1 with, $2 + $2 without: the knowledge base cost 50.0% less.
    with_, without = backtest(ESTIMATED_RUNS, ESTIMATED_RUNS)
    for run in without["runs"]:
        run["cost_usd"] = "2"
    text = kb.build_report([with_, without])
    lines = text.splitlines()
    verdict = next(i for i, l in enumerate(lines) if l.startswith(("Pass", "Fail")))
    assert lines[verdict + 2] == "On the cost of record the knowledge base cost 50.0% less."
    # The verdict stays on Keeplane's figures.
    assert "cost 50.0% less (real cost $2.0000 with, $4.0000 without)" in lines[verdict]
    # More.
    for run in with_["runs"]:
        run["cost_usd"] = "3"
    text = kb.build_report([with_, without])
    assert "On the cost of record the knowledge base cost 50.0% more." in text


def test_backtest_halves_with_different_bases_are_not_compared():
    text = kb.build_report(backtest(CHARGED_RUNS, ESTIMATED_RUNS))
    assert ("The two halves have different cost bases (charged; estimated), so their costs "
            "of record are not compared.") in text
    assert "On the cost of record the knowledge base cost" not in text


def test_backtest_an_estimate_with_no_charge_is_never_a_charge():
    text = kb.build_report(backtest(ESTIMATED_RUNS, ESTIMATED_RUNS))
    for line in text.splitlines():
        if line.startswith("Cost of record, "):
            assert line.endswith("(%s)." % ESTIMATE)


def test_backtest_unanswered_requests_are_counted_as_not_charged():
    # 3 requests were counted per run, 2 charged: the third was never answered.
    runs = {"counted_requests": 3, "provider_charge_requests": 2,
            "provider_charge_floor_usd": "0.10"}
    text = kb.build_report(backtest(runs, runs))
    assert "(partly charged by the provider (4 of 6 requests))" in text


def test_backtest_nothing_priced_is_not_known_and_null(tmp_path):
    with_, without = backtest(ESTIMATED_RUNS, ESTIMATED_RUNS)
    for run in with_["runs"]:
        run["cost_usd"] = None
    text = kb.build_report([with_, without])
    assert "Cost of record, with the knowledge base: not known." in text
    assert "so their costs of record are not compared" in text
    kept = kb.with_cost_of_record(with_)
    assert kept["condition_costs"]["with"] == {"cost_of_record_usd": None, "cost_basis": None}
    assert kept["runs"][0]["cost_of_record_usd"] is None


def test_backtest_results_gain_the_keys_and_older_files_still_load():
    with_, without = backtest(CHARGED_RUNS, ESTIMATED_RUNS)
    with_["build"] = {"input_tokens": 10, "output_tokens": 5, "cost_usd": "0.5",
                      "provider_charge_floor_usd": "0.4", "provider_charge_requests": 1,
                      "counted_requests": 2}
    kept = kb.with_cost_of_record(with_)
    assert kept["runs"][0]["cost_of_record_usd"] == "0.50"
    assert kept["runs"][0]["cost_basis"] == "charged"
    assert kept["condition_costs"] == {
        "with": {"cost_of_record_usd": "1.00", "cost_basis": "charged"}}
    # 1 of 2 requests charged $0.40, the estimate $0.50 is larger.
    assert kept["build"]["cost_of_record_usd"] == "0.5" and kept["build"]["cost_basis"] == "partly charged"
    assert "cost_of_record_usd" not in with_["runs"][0]  # the document given is not changed
    # An older file has none of the keys and no sums: it reports, and says "not known".
    old = ReportTests().document("with", [1.0])
    text = kb.build_report([old])
    assert "Cost of record, with the knowledge base: not known." in text
    json.dumps(kept)
