"""Estimate and Confirmed in `keeplane usage`, the benchmark report and the backtest report.

No network. Each figure is worked by hand in the test. Every cost is shown as an Estimate
with the Confirmed figure beside it (Spec 020, A1 and A2); the same two figures are in the
data of all three, under one object, ``cost``. Nothing that was an estimate or a charge
changes number: only names and layout.
"""

import argparse
import json
import sys
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

from components.cli import benchmark_report, cost_figures, usage
from components.cli import knowledge_backtest as kb
from tests.unit.test_cli_usage import ANSWER, period
from tests.unit.test_knowledge_backtest import ReportTests, cohort

# Words and keys that are shown or written nowhere any more.
GONE = (
    "Estimated cost", "Provider charge", "Cost of record", "cost of record", "Real cost",
    "partly charged", "charged by the provider", "an estimate from the price list",
    "cost_of_record", "cost_basis", "charge_flags",
)


def nothing_gone_is_shown(*texts):
    for text in texts:
        for word in GONE:
            assert word not in text, word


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


def month_cells(data):
    """The cells of the This month row of model ``m``: ..., Estimate, Confirmed."""
    import re
    row = next(l for l in usage.table(data).splitlines() if l.strip().startswith("This month"))
    return re.split(r"\s{2,}", row.strip())


def month_cost(data):
    return usage.with_kinds(data)["models"][0]["this_month"]["cost"]


# Hand-worked: (period fields, Confirmed cell, confirmed_usd, confirmed requests)
USAGE_CASES = [
    # Every request charged: Confirmed $0.90 beside the estimate $1.00. Never one of them.
    ({"provider_charge_usd": "0.90000000", "provider_charge_requests": 4,
      "provider_charge_complete": True}, "$0.90", "0.90000000", 4),
    # 3 of 5 charged ($0.60): $0.60 for those 3; the estimate $1.00 covers all 5.
    ({"requests": 5, "provider_charge_usd": "0.60000000", "provider_charge_requests": 3},
     "$0.60 (3 of 5 requests)", "0.60000000", 3),
    # 3 of 5 charged ($1.20): Confirmed is above the estimate, and stays $1.20.
    ({"requests": 5, "provider_charge_usd": "1.20000000", "provider_charge_requests": 3},
     "$1.20 (3 of 5 requests)", "1.20000000", 3),
    # No charge at all (an Anthropic connection): not confirmed.
    ({}, "not confirmed", None, 0),
]


@pytest.mark.parametrize("fields,cell,amount,count", USAGE_CASES)
def test_usage_the_two_figures_side_by_side(fields, cell, amount, count):
    data = answer(dict(fields))
    cells = month_cells(data)
    assert cells[-2:] == ["$1.00", cell]
    cost = month_cost(data)
    assert cost["estimate_usd"] == "1.000000"
    assert (cost["confirmed_usd"], cost["confirmed_requests"]) == (amount, count)
    assert cost["confirmed_by"] == ("provider_answer" if amount else None)
    assert cost["requests"] == data["models"][0]["this_month"]["requests"]
    nothing_gone_is_shown(usage.table(data), json.dumps(usage.with_kinds(data)))


def test_usage_an_estimate_never_reads_as_a_charge():
    cells = month_cells(answer({}))
    assert cells[-1] == "not confirmed" and "$" not in cells[-1]


def test_usage_unanswered_requests_are_in_the_estimate_and_not_confirmed():
    # 3 requests, all charged: whole. The same charge over 5 requests, 2 of them sent and
    # never answered: 3 of 5, the estimate still the whole $1.00.
    whole = answer({"requests": 3, "provider_charge_usd": "0.90000000",
                    "provider_charge_requests": 3, "provider_charge_complete": True})
    cut = answer({"requests": 5, "without": 2, "provider_charge_usd": "0.90000000",
                  "provider_charge_requests": 3})
    assert month_cells(whole)[-1] == "$0.90"
    assert month_cells(cut)[-2:] == ["$1.00", "$0.90 (3 of 5 requests)"]


def test_usage_nothing_priced_has_no_estimate_and_never_confirms():
    data = answer({"cost": None}, status="local")
    assert month_cells(data)[-2:] == ["—", "—"]
    cost = month_cost(data)
    assert cost["estimate_usd"] is None and cost["confirmed_usd"] is None
    assert "totals" not in usage.with_kinds(data)


def test_usage_a_charge_with_no_count_of_charged_requests_is_not_confirmed():
    data = answer({"provider_charge_usd": "0.90000000"})  # an older server, not complete
    assert month_cells(data)[-1] == "not confirmed"
    cost = month_cost(data)
    assert cost["confirmed_usd"] is None and cost["confirmed_requests"] is None


def test_usage_two_models_each_have_their_own_two_figures_and_no_total():
    data = answer({"provider_charge_usd": "0.90000000", "provider_charge_requests": 4,
                   "provider_charge_complete": True})
    other = answer({})["models"][0]
    data["models"].append({**other, "model": "n"})
    shown = usage.with_kinds(data)
    assert shown["models"][0]["this_month"]["cost"]["confirmed_usd"] == "0.90000000"
    assert shown["models"][1]["this_month"]["cost"]["confirmed_usd"] is None
    assert "totals" not in shown


def test_usage_an_older_answer_without_the_charge_fields_still_shows_both_columns():
    data = answer({})
    for row in data["models"]:
        for name in ("today", "this_month"):
            for key in ("provider_charge_usd", "provider_charge_requests",
                        "provider_charge_complete", "requests_estimated"):
                row[name].pop(key, None)
    assert month_cells(data)[-2:] == ["$1.00", "not confirmed"]
    assert month_cost(data)["estimate_usd"] == "1.000000"
    assert month_cost(data)["confirmed_requests"] == 0


def test_usage_a_period_with_no_requests_has_an_estimate_of_nothing_and_no_confirmation():
    data = answer({"requests": 0, "cost": "0.000000"})
    cost = month_cost(data)
    assert cost["requests"] == 0 and cost["confirmed_usd"] is None
    assert not usage.table(data).endswith("\n\n")


def test_usage_complete_with_no_count_reads_every_request_as_confirmed():
    data = answer({"requests": 4, "provider_charge_usd": "0.90000000",
                   "provider_charge_complete": True})
    assert month_cells(data)[-1] == "$0.90"
    assert month_cost(data)["confirmed_requests"] == 4


def test_usage_a_partial_charge_with_no_price_is_still_a_confirmed_charge():
    data = answer({"cost": None, "provider_charge_usd": "0.50000000",
                   "provider_charge_requests": 1, "requests": 3}, status="local")
    # Nothing is priced, but a charge the answers stated is a confirmed figure all the same.
    assert month_cells(data)[-2:] == ["—", "$0.50 (1 of 3 requests)"]
    assert month_cost(data)["confirmed_usd"] == "0.50000000"


def test_usage_the_difference_line_names_the_model_and_the_direction():
    more = answer({"requests": 4, "provider_charge_usd": "1.50000000",
                   "provider_charge_requests": 4, "provider_charge_complete": True})
    assert ("m: confirmed is $0.50 more than the estimate of the same requests."
            in usage.table(more))
    less = answer({"requests": 4, "provider_charge_usd": "0.50000000",
                   "provider_charge_requests": 4, "provider_charge_complete": True})
    assert ("m: confirmed is $0.50 less than the estimate of the same requests."
            in usage.table(less))
    # Within a cent and 5%: no line. Only part confirmed: no estimate of the same requests.
    near = answer({"provider_charge_usd": "1.02000000", "provider_charge_requests": 4,
                   "provider_charge_complete": True})
    part = answer({"requests": 5, "provider_charge_usd": "0.10000000",
                   "provider_charge_requests": 3})
    for data in (near, part):
        assert "confirmed is" not in usage.table(data)


def test_usage_the_price_list_line_says_its_date_or_that_none_was_given():
    text = usage.table(answer({}))
    assert ("Estimate: your tokens at the price list of 3 November 2026. "
            "Confirmed: the provider's own charge, where it gives one.") in text
    undated = answer({})
    undated["price_list"] = None
    shown = usage.table(undated)
    assert "its date is not recorded here" in shown
    assert usage.with_kinds(undated)["models"][0]["this_month"]["cost"]["price_list_date"] is None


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
    # Two tasks of 2 requests, all charged $0.30 and $0.10: Confirmed $0.40, 4 of 4.
    ([("a", "1.00", 2, 2, "0.30"), ("b", "1.00", 2, 2, "0.10")], "0.40", 4,
     "Confirmed: $0.4000."),
    # 3 of 4 charged ($0.40); the estimate $2.00 covers all 4.
    ([("a", "1.00", 2, 2, "0.30"), ("b", "1.00", 1, 2, "0.10")], "0.40", 3,
     "Confirmed: $0.4000 (3 of 4 requests)."),
    # 3 of 4 charged ($4.40): above the estimate, still separate.
    ([("a", "1.00", 2, 2, "3.00"), ("b", "1.00", 1, 2, "1.40")], "4.40", 3,
     "Confirmed: $4.40 (3 of 4 requests)."),
    # No charge at all: not confirmed.
    ([("a", "1.00", 0, 2, "0"), ("b", "1.00", 0, 2, "0")], None, 0,
     "Confirmed: not confirmed."),
]


@pytest.mark.parametrize("rows,amount,count,line", BENCH_CASES)
def test_benchmark_the_two_figures_in_totals_and_per_model(rows, amount, count, line):
    report = bench_report([bench_task(*r) for r in rows])
    totals = report["totals"]
    for cost in (totals["cost"], totals["by_model"]["m"]["cost"]):
        assert cost["estimate_usd"] == "2.00" and cost["requests"] == 4
        assert (None if cost["confirmed_usd"] is None else Decimal(cost["confirmed_usd"])) == (
            None if amount is None else Decimal(amount))
        assert cost["confirmed_requests"] == count
        assert cost["confirmed_by"] == ("provider_answer" if amount else None)
    # The numbers under the names are as they were.
    assert totals["cost_usd"] == "2.00" and totals["cost_per_finished_usd"] == "1.00"
    text = benchmark_report.markdown(report)
    assert "Estimate: $2.00 in all, $1.00 per finished task." in text
    assert line in text
    assert "cost_of_record_usd" not in totals and "cost_basis" not in totals
    nothing_gone_is_shown(text, json.dumps(report))


def test_benchmark_unanswered_requests_are_in_the_estimate_and_not_confirmed():
    # 2 requests carried a charge of the 3 sent; the third was never answered.
    task = dict(bench_task("a", "1.00", 2, 3, "0.50"), sent_requests=3)
    text = benchmark_report.markdown(bench_report([task]))
    assert "Confirmed: $0.5000 (2 of 3 requests)." in text
    # A model whose requests all went unanswered is not in the counts: 2 of the 3 sent.
    task = dict(bench_task("a", "1.00", 2, 2, "0.50"), sent_requests=3)
    report = bench_report([task])
    assert report["totals"]["cost"]["requests"] == 3
    assert "Confirmed: $0.5000 (2 of 3 requests)." in benchmark_report.markdown(report)


def test_benchmark_nothing_priced_has_no_estimate():
    report = bench_report([bench_task("a", None, 0, 2, "0")])
    assert report["totals"]["cost"]["estimate_usd"] is None
    assert report["totals"]["by_model"]["m"]["cost"]["estimate_usd"] is None
    assert "Confirmed: not confirmed." in benchmark_report.markdown(report)


def test_benchmark_an_older_report_with_the_removed_keys_still_reports():
    report = bench_report([bench_task("a", "1.00", 2, 2, "0.30")])
    # What a report written before this change held: the cost of record, its basis, the
    # flag lines and no price list date.
    report["totals"].update(cost_of_record_usd="0.30", cost_basis="charged",
                            cost_of_record_per_finished_usd="0.30", charge_flags=["x"])
    report["totals"]["by_model"]["m"].update(cost_of_record_usd="0.30", cost_basis="charged")
    for key in ("cost", "price_list_date"):
        report["totals"].pop(key, None)
        report.pop(key, None)
        report["tasks"][0].pop(key, None)
    text = benchmark_report.markdown(report)
    assert "Confirmed: $0.3000." in text and "Estimate: $1.00 in all" in text
    assert "its date is not recorded here" in text
    nothing_gone_is_shown(text)
    # Rebuilt from its tasks, the removed keys are gone and the numbers are the same.
    benchmark_report.finish(report, None)
    assert "cost_of_record_usd" not in report["totals"]
    assert "cost_of_record_usd" not in report["totals"]["by_model"]["m"]
    assert report["totals"]["cost"]["confirmed_usd"] == "0.30"
    nothing_gone_is_shown(json.dumps(report))


def test_benchmark_the_price_list_date_of_the_tasks_is_the_estimates():
    rows = [dict(bench_task("a", "1.00", 0, 2, "0"), price_list_date="2026-12-01"),
            dict(bench_task("b", "1.00", 0, 2, "0"), price_list_date="2026-12-01")]
    report = bench_report(rows)
    assert report["price_list_date"] == "2026-12-01"
    assert report["totals"]["cost"]["price_list_date"] == "2026-12-01"
    assert ("Estimate: your tokens at the price list of 2026-12-01. Confirmed: the provider's "
            "own charge, where it gives one.") in benchmark_report.markdown(report)
    rows[1]["price_list_date"] = "2026-12-05"
    several = bench_report(rows)
    assert several["price_list_date"] is None
    assert "price lists of 2026-12-01, 2026-12-05" in benchmark_report.markdown(several)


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


def totals_row(text, label):
    return next(l for l in text.splitlines() if l.startswith(f"| {label} | 2 |"))


def test_backtest_the_two_figures_per_condition():
    # Each run costs $1 by Keeplane's estimate: two runs, $2. Charged $0.50 x 2 = $1.00.
    with_, without = backtest(CHARGED_RUNS, ESTIMATED_RUNS)
    text = kb.build_report([with_, without])
    assert totals_row(text, "With knowledge base").endswith("| $2.0000 | $1.0000 |")
    assert totals_row(text, "Without").endswith("| $2.0000 | not confirmed |")
    kept = kb.with_costs(kb.merge_documents([with_, without]))
    assert kept["condition_costs"]["with"]["confirmed_usd"] == "1.00"
    assert kept["condition_costs"]["without"]["confirmed_usd"] is None
    # Partly: $0.20 charged of 4 requests (1 of 2 each run); the estimate $2 covers all 4.
    text = kb.build_report(backtest(PARTLY_RUNS, PARTLY_RUNS))
    assert totals_row(text, "With knowledge base").endswith("| $2.0000 | $0.2000 (2 of 4 requests) |")
    nothing_gone_is_shown(text)


def verdict_index(text):
    lines = text.splitlines()
    return lines, next(i for i, l in enumerate(lines) if l.startswith(("Pass", "Fail")))


def test_backtest_the_ranking_says_which_figure_it_used_and_the_verdict_stays_on_the_estimate():
    # Not every request confirmed: ranked by Estimate. $1 + $1 with, $2 + $2 without.
    with_, without = backtest(ESTIMATED_RUNS, ESTIMATED_RUNS)
    for run in without["runs"]:
        run["cost_usd"] = "2"
    lines, at = verdict_index(kb.build_report([with_, without]))
    assert lines[at + 2] == (
        "Ranked by Estimate (not every request of both halves is confirmed): "
        "the knowledge base cost 50.0% less.")
    # The verdict is on the estimates, as it always was.
    assert "cost 50.0% less (estimate $2.0000 with, $4.0000 without)" in lines[at]
    # More.
    for run in with_["runs"]:
        run["cost_usd"] = "3"
    assert ("Ranked by Estimate (not every request of both halves is confirmed): "
            "the knowledge base cost 50.0% more.") in kb.build_report([with_, without])


def test_backtest_every_request_of_both_halves_confirmed_ranks_by_confirmed():
    with_, without = backtest(CHARGED_RUNS, CHARGED_RUNS)
    for run in without["runs"]:
        run["provider_charge_floor_usd"] = run["provider_charge_usd"] = "1.00"
        run["cost_usd"] = "1"
    for run in with_["runs"]:
        run["cost_usd"] = "3"  # by the estimate the knowledge base cost more
    text = kb.build_report([with_, without])
    # By Confirmed ($1.00 against $2.00) it cost 50.0% less; the verdict (estimates) says more.
    assert ("Ranked by Confirmed (every request of both halves is confirmed): "
            "the knowledge base cost 50.0% less.") in text
    assert "estimate $6.0000 with, $2.0000 without" in text


def test_backtest_one_half_not_confirmed_ranks_by_estimate_and_says_so():
    text = kb.build_report(backtest(CHARGED_RUNS, ESTIMATED_RUNS))
    assert "Ranked by Estimate (not every request of both halves is confirmed)" in text
    assert "Ranked by Confirmed" not in text


def test_backtest_a_figure_not_known_for_a_half_is_not_compared():
    with_, without = backtest(ESTIMATED_RUNS, ESTIMATED_RUNS)
    for run in with_["runs"]:
        run["cost_usd"] = None
    assert kb.cost_comparison(with_["runs"], without["runs"]) == [
        "Ranked by Estimate (not every request of both halves is confirmed): the Estimate "
        "is not known for both halves, so they are not compared."]
    assert kb.cost_comparison([], without["runs"]) == []


def test_backtest_the_same_figure_has_its_own_wording():
    with_, without = backtest(ESTIMATED_RUNS, ESTIMATED_RUNS)
    for doc in (with_, without):
        for run in doc["runs"]:
            run["cost_usd"] = "2"
    text = kb.build_report([with_, without])
    assert ("Ranked by Estimate (not every request of both halves is confirmed): "
            "the knowledge base cost the same.") in text


def test_backtest_unanswered_requests_are_counted_in_the_estimate_and_not_confirmed():
    # 3 requests were counted per run, 2 charged: the third was never answered.
    runs = {"counted_requests": 3, "provider_charge_requests": 2,
            "provider_charge_floor_usd": "0.10"}
    text = kb.build_report(backtest(runs, runs))
    assert totals_row(text, "With knowledge base").endswith("| $2.0000 | $0.2000 (4 of 6 requests) |")


def test_backtest_nothing_priced_has_no_estimate_and_the_file_says_so():
    with_, without = backtest(ESTIMATED_RUNS, ESTIMATED_RUNS)
    for run in with_["runs"]:
        run["cost_usd"] = None
    text = kb.build_report([with_, without])
    # No verdict, so no ranking line either.
    assert "Ranked by" not in text
    kept = kb.with_costs(with_)
    assert kept["condition_costs"]["with"]["estimate_usd"] is None
    assert kept["runs"][0]["cost"]["estimate_usd"] is None
    assert kept["runs"][0]["cost"]["confirmed_usd"] is None


def test_backtest_results_gain_the_object_and_older_files_still_load():
    with_, without = backtest(CHARGED_RUNS, ESTIMATED_RUNS)
    with_["build"] = {"input_tokens": 10, "output_tokens": 5, "cost_usd": "0.5",
                      "provider_charge_floor_usd": "0.4", "provider_charge_requests": 1,
                      "counted_requests": 2}
    kept = kb.with_costs(with_)
    assert kept["runs"][0]["cost"] == {
        "estimate_usd": "1", "price_list_date": "2026-11-09", "confirmed_usd": "0.50",
        "confirmed_by": "provider_answer", "confirmed_requests": 2, "requests": 2}
    assert kept["condition_costs"]["with"]["confirmed_usd"] == "1.00"
    assert kept["condition_costs"]["with"]["confirmed_requests"] == 4
    # 1 of 2 requests confirmed $0.40; the estimate $0.50 covers both.
    assert kept["build"]["cost"]["estimate_usd"] == "0.5"
    assert (kept["build"]["cost"]["confirmed_usd"], kept["build"]["cost"]["requests"]) == ("0.4", 2)
    assert "cost" not in with_["runs"][0]  # the document given is not changed
    # An older file has none of the keys and no sums: it reports, and nothing is confirmed.
    old = ReportTests().document("with", [1.0])
    text = kb.build_report([old])
    assert "not confirmed" in text
    json.dumps(kept)


def test_backtest_an_older_results_file_with_the_removed_keys_is_rewritten_without_them():
    with_, without = backtest(CHARGED_RUNS, CHARGED_RUNS)
    for run in with_["runs"]:
        run.update(cost_of_record_usd="0.50", cost_basis="charged")
    with_["build"] = {"cost_usd": "0.5", "cost_of_record_usd": "0.5", "cost_basis": "estimated"}
    kept = kb.with_costs(with_)
    for run in kept["runs"]:
        assert "cost_of_record_usd" not in run and "cost_basis" not in run
    assert "cost_of_record_usd" not in kept["build"]
    nothing_gone_is_shown(json.dumps(kept), kb.build_report([with_, without]))
    # A kept run that has the old keys, or the new object, is still a readable record.
    for record in with_["runs"]:
        assert kb.valid_kept_record(record)
        assert kb.valid_kept_record(kept["runs"][0])


# ------------------------------------------------- the "not known" rule, all surfaces


def test_benchmark_a_task_whose_usage_was_unavailable_has_no_figures():
    task = bench_task("a", None, 0, 0, "0")
    task["cost_note"] = "tokens unavailable"
    report = bench_report([task])
    cost = report["totals"]["cost"]
    assert cost["estimate_usd"] is None and cost["confirmed_usd"] is None
    text = benchmark_report.markdown(report)
    assert "Estimate: cost not known." in text and "Confirmed: not confirmed." in text


def test_benchmark_no_task_has_no_figures():
    report = bench_report([])
    assert report["totals"]["cost"] == {
        "estimate_usd": None, "price_list_date": None, "confirmed_usd": None,
        "confirmed_by": None, "confirmed_requests": None, "requests": None}
    assert "Confirmed: not confirmed." in benchmark_report.markdown(report)


def test_benchmark_one_confirmed_task_and_one_unknown_task():
    unknown = bench_task("b", None, 0, 0, "0")
    report = bench_report([bench_task("a", "0.15", 3, 3, "0.20"), unknown])
    cost = report["totals"]["cost"]
    # The estimate is not known for the whole run, and the second task's requests are none:
    # the confirmed figure is the first task's, and says 3 of 3.
    assert cost["estimate_usd"] is None
    assert (cost["confirmed_usd"], cost["confirmed_requests"], cost["requests"]) == ("0.20", 3, 3)


def test_benchmark_the_per_model_figures_and_per_finished_divisor():
    done = bench_task("a", "1.00", 2, 2, "0.30")
    cut = dict(bench_task("b", "1.00", 1, 2, "0.10"), finished=False)
    report = bench_report([done, cut])
    model = report["totals"]["by_model"]["m"]["cost"]
    assert (model["estimate_usd"], model["confirmed_usd"], model["confirmed_requests"],
            model["requests"]) == ("2.00", "0.40", 3, 4)
    # $2.00 of estimate over the one finished task of two, not over both.
    assert "$2.00 in all, $2.00 per finished task" in benchmark_report.markdown(report)
    whole = bench_report([done])
    assert whole["totals"]["by_model"]["m"]["cost"]["confirmed_requests"] == 2


def test_benchmark_several_models_each_have_their_two_figures_in_the_text():
    task = bench_task("a", "1.00", 2, 2, "0.30", model="a")
    task["cost_by_model"]["b"] = "0.50"
    task["charge_detail"]["b"] = {"floor_usd": None, "charged": 0, "requests": 1}
    text = benchmark_report.markdown(bench_report([task]))
    assert "- a: Estimate $1.00, Confirmed $0.3000." in text
    assert "- b: Estimate $0.5000, Confirmed not confirmed." in text


BAD_VALUES = [float("inf"), float("nan"), "3", -2, True, [1], None, {"a": 1}, 1e300, "1e999"]


@pytest.mark.parametrize("bad", BAD_VALUES, ids=repr)
@pytest.mark.parametrize("field", ["counted_requests", "provider_charge_requests",
                                   "cost_usd", "provider_charge_floor_usd"])
def test_benchmark_a_malformed_value_is_never_a_figure_and_never_a_crash(field, bad):
    report = bench_report([bench_task("a", "1.00", 2, 2, "0.30")])
    report["tasks"][0][field] = bad
    cost = benchmark_report.task_cost(report["tasks"][0])
    assert set(cost) == set(cost_figures.KEYS)
    # A confirmed amount only ever comes with its counts; a bad one is no amount at all.
    if cost["confirmed_usd"] is not None:
        assert cost["confirmed_by"] == "provider_answer"
        assert 1 <= cost["confirmed_requests"] <= cost["requests"]
        assert Decimal(cost["confirmed_usd"]).is_finite()
    if field == "counted_requests" and bad != 2:
        assert cost["confirmed_usd"] is None
    assert benchmark_report.confirmed_lines(report)[0].startswith("Confirmed: ")
    assert benchmark_report.lines_under_table(report)[0].startswith("Estimate: ")
    benchmark_report.model_costs(report["tasks"], benchmark_report.charge_totals(
        report["tasks"])[1])


# (where in a stored task row, the indexes of BAD_VALUES) the report before this change
# printed without failing: it still must.
STORED_SUMS_THE_REPORT_SURVIVED = [
    (("cost_by_model", "m"), (5, 6, 7, 8, 9)),
    (("charge_detail", "m", "charged"), (2, 5, 6, 7, 9)),
    (("charge_detail", "m", "floor_usd"), (5, 7, 8, 9)),
    (("charge_detail", "m", "requests"), (2, 5, 6, 7, 9)),
    (("charge_detail",), (0, 1, 2, 3, 4, 7, 8, 9)),
    (("cost_by_model",), (0, 1, 2, 3, 4, 8, 9)),
]


@pytest.mark.parametrize("path,indexes", STORED_SUMS_THE_REPORT_SURVIVED, ids=str)
def test_benchmark_a_malformed_per_model_sum_never_stops_the_markdown(path, indexes):
    for i in indexes:
        report = bench_report([bench_task("a", "1.00", 2, 2, "0.30")])
        target = report["tasks"][0]
        for step in path[:-1]:
            target = target[step]
        target[path[-1]] = BAD_VALUES[i]
        text = benchmark_report.markdown(report)
        assert "Confirmed" in text
        nothing_gone_is_shown(text)


@pytest.mark.parametrize("bad", BAD_VALUES, ids=repr)
@pytest.mark.parametrize("field", ["counted_requests", "provider_charge_requests",
                                   "cost_usd", "provider_charge_floor_usd"])
def test_backtest_a_malformed_value_in_any_case_never_stops_the_report(tmp_path, field, bad):
    with_, without = backtest(CHARGED_RUNS, CHARGED_RUNS, f1s=(1.0, 1.0, 0.5))
    # A case that is in no sum of the report: refused, and another that is unpaired.
    refused = {**with_["runs"][2], "not_run": "refused", "condition": "with", "pr": 2}
    refused[field] = bad
    with_["runs"] = with_["runs"][:2] + [refused]
    without["runs"] = without["runs"][:2]
    merged = kb.merge_documents([with_, without])
    kept = kb.with_costs(merged)  # never raises, whatever is stored
    assert "cost" in kept["runs"][2]
    if kept["runs"][2]["cost"]["confirmed_usd"] is not None:
        assert kept["runs"][2]["cost"]["confirmed_by"] == "provider_answer"
    try:
        kb.build_report([with_, without])
    except Exception:  # noqa: BLE001 - a value the report already formats fails as it did
        return
    for i, doc in enumerate((with_, without)):
        (tmp_path / f"{i}.json").write_text(json.dumps(doc))
    parser = argparse.ArgumentParser()
    kb.add_arguments(parser)
    out = tmp_path / "out"
    options = parser.parse_args(["--report", str(tmp_path / "0.json"),
                                 str(tmp_path / "1.json"), "--out", str(out)])
    assert kb.run_report(options).startswith("# Knowledge base backtest")
    assert (out / "report.md").exists() and (out / "results.json").exists()


def stand_in_documents(stand_in_cost="0.3", priced_as=None):
    with_, without = backtest(CHARGED_RUNS, CHARGED_RUNS)
    standin = with_["runs"][1]
    for key in ("counted_requests", "provider_charge_requests", "provider_charge_floor_usd",
                "provider_charge_usd"):
        standin.pop(key)
    standin.update(cost_usd=stand_in_cost, charged=True, timed_out=True,
                   priced_as=priced_as or kb.PRICED_DEAREST)
    return with_, without


def test_backtest_a_stand_in_case_has_no_estimate_only_the_limit_price():
    with_, without = stand_in_documents()
    kept = kb.with_costs(kb.merge_documents([with_, without]))
    cost = kept["runs"][1]["cost"]
    assert cost["estimate_usd"] is None and cost["price_list_date"] is None
    assert cost["limit_stand_in_usd"] == "0.3"
    assert cost["confirmed_usd"] is None and cost["confirmed_requests"] is None
    # The old number the limit and the verdict use is not changed.
    assert kept["runs"][1]["cost_usd"] == "0.3"
    # A case priced from its own tokens has no such field.
    assert "limit_stand_in_usd" not in kept["runs"][0]["cost"]
    held = kept["condition_costs"]["with"]
    assert held["estimate_usd"] == "1" and held["confirmed_usd"] is None
    assert (held["cases"], held["estimate_cases"], held["stand_in_cases"]) == (2, 1, 1)
    assert held["limit_stand_in_usd"] == "0.3"
    assert "limit_stand_in_usd" not in kept["condition_costs"]["without"]


def test_backtest_a_stand_in_case_is_shown_apart_and_the_totals_say_what_they_cover():
    with_, without = stand_in_documents()
    text = kb.build_report([with_, without])
    assert totals_row(text, "With knowledge base").endswith("| $1.0000+ | not confirmed |")
    assert totals_row(text, "Without").endswith("| $2.0000 | $1.0000 |")
    assert ("With knowledge base: the Estimate covers 1 of 2 cases; 1 case with no usage is "
            "counted at a stand-in price of $0.3000 for the limit and the verdict.") in text
    assert "no estimate: $0.3000 (stand-in price)" in text
    assert "Ranked by Confirmed" not in text and "Ranked by Estimate" not in text
    assert "Not ranked by Estimate or Confirmed: 1 case with no usage is counted at a stand-in" in text
    nothing_gone_is_shown(text)


def test_backtest_a_stand_in_never_lets_the_ranking_claim_confirmed():
    # The reviewer's case: one case charged $0.90 against an estimate of $0.10, then a
    # timed-out case with no usage. Every other case is fully confirmed.
    with_, without = stand_in_documents("0.9")
    for run in with_["runs"]:
        run["cost_usd"] = "0.10" if not run.get("charged") else run["cost_usd"]
    text = kb.build_report([with_, without])
    assert "Ranked by Confirmed" not in text


def test_backtest_a_stand_in_leaves_the_verdict_arithmetic_alone():
    with_, without = stand_in_documents("0.3")
    plain_with, plain_without = stand_in_documents("0.3")
    before = kb.pass_mark(with_["runs"], without["runs"], 2)
    assert before == kb.pass_mark(plain_with["runs"], plain_without["runs"], 2)
    assert kb.spent(with_["runs"]) == Decimal("1.3")


def test_backtest_a_partly_estimated_case_is_also_shown_apart():
    with_, without = stand_in_documents("0.4", kb.PRICED_PARTLY)
    text = kb.build_report([with_, without])
    assert "no estimate: $0.4000 (partly estimated, stand-in price)" in text
    assert totals_row(text, "With knowledge base").endswith("| $1.0000+ | not confirmed |")


def test_backtest_more_requests_sent_than_counted_are_not_all_confirmed():
    with_, without = backtest(CHARGED_RUNS, CHARGED_RUNS)
    for run in with_["runs"]:
        run["requests"] = 3  # three sent, two counted and charged
    kept = kb.with_costs(kb.merge_documents([with_, without]))
    cost = kept["runs"][0]["cost"]
    assert (cost["confirmed_requests"], cost["requests"]) == (2, 3)
    assert cost["confirmed_usd"] == "0.50"
    text = kb.build_report([with_, without])
    assert totals_row(text, "With knowledge base").endswith("| $2.0000 | $1.0000 (4 of 6 requests) |")
    assert "Ranked by Confirmed" not in text


def test_backtest_a_missing_counted_requests_gives_requests_null_not_zero():
    with_, _ = backtest(CHARGED_RUNS, CHARGED_RUNS)
    run = with_["runs"][0]
    run.pop("counted_requests")
    cost = kb.case_cost(run)
    assert cost["requests"] is None and cost["confirmed_requests"] is None
    assert cost["confirmed_usd"] is None


def test_backtest_every_case_with_tokens_unavailable_has_no_figures():
    with_, without = backtest({}, {})
    for doc in (with_, without):
        for run in doc["runs"]:
            run.update(cost_usd=None, cost_note="tokens unavailable")
    text = kb.build_report([with_, without])
    assert totals_row(text, "With knowledge base").endswith("| not confirmed |")
    assert "Ranked by" not in text


def test_backtest_no_comparison_leaves_the_text_without_an_extra_blank_line():
    with_, without = backtest(CHARGED_RUNS, CHARGED_RUNS)
    without["runs"] = without["runs"][:1]  # fewer cases in both: no verdict
    text = kb.build_report([with_, without])
    assert "no verdict" in text and "Ranked by" not in text
    assert "\n\n\n" not in text


def test_backtest_the_report_lines_and_condition_costs_cover_the_paired_cases():
    with_, without = backtest(CHARGED_RUNS, CHARGED_RUNS, f1s=(1.0, 1.0))
    without["runs"] = without["runs"][:1]  # PR 1 ran only with the knowledge base
    text = kb.build_report([with_, without])
    # Only the one paired case: $0.50 in each half.
    row = next(l for l in text.splitlines() if l.startswith("| With knowledge base | 1 |"))
    assert row.endswith("| $1.0000 | $0.5000 |")
    kept = kb.with_costs(kb.merge_documents([with_, without]))
    assert kept["condition_costs"]["with"]["confirmed_usd"] == "0.50"
    assert kept["condition_costs"]["without"]["confirmed_usd"] == "0.50"


def test_backtest_condition_costs_do_not_count_refused_cases():
    with_, without = backtest(CHARGED_RUNS, CHARGED_RUNS)
    with_["runs"][1]["not_run"] = "refused"
    without["runs"][1]["not_run"] = "refused"
    kept = kb.with_costs(kb.merge_documents([with_, without]))
    assert kept["condition_costs"]["with"]["confirmed_usd"] == "0.50"
    # The refused case still has its own figures.
    assert kept["runs"][1]["cost"]["confirmed_usd"] == "0.50"


def test_backtest_results_on_disk_and_the_build_paragraph(tmp_path):
    with_, without = backtest(CHARGED_RUNS, ESTIMATED_RUNS)
    with_["build"] = {"input_tokens": 10, "output_tokens": 5, "cost_usd": "0.5",
                      "provider_charge_floor_usd": "0.4", "provider_charge_requests": 2,
                      "counted_requests": 2, "provider_charge_usd": "0.4"}
    out = tmp_path / "w"
    out.mkdir()
    kb.write_results(out, with_)
    disk = json.loads((out / "results.json").read_text())
    assert disk["runs"][0]["cost"]["confirmed_usd"] == "0.50"
    assert disk["condition_costs"]["with"]["confirmed_by"] == "provider_answer"
    assert disk["build"]["cost"]["confirmed_usd"] == "0.4"
    assert "Estimate $0.5000, Confirmed $0.4000" in (out / "report.md").read_text()
    # The build with no counts is not confirmed.
    with_["build"] = {"input_tokens": 10, "output_tokens": 5, "cost_usd": "0.5"}
    assert "Estimate $0.5000, Confirmed not confirmed" in kb.build_report([with_])


def test_backtest_the_difference_line_names_the_model_and_condition():
    with_, without = backtest(CHARGED_RUNS, CHARGED_RUNS)
    for run in with_["runs"]:
        run.update(cost_by_model={"m": "1.00"}, provider_charge_by_model={"m": "0.50"})
    text = kb.build_report([with_, without])
    assert ("m (with): confirmed is $1.0000 less than the estimate of the same requests."
            in text)


# ------------------------------------------------------------ second review


@pytest.mark.parametrize("label", [kb.PRICED_DEAREST, kb.PRICED_EXPECTED, kb.PRICED_PARTLY,
                                   "a label added later"])
def test_backtest_a_stand_in_price_is_not_a_confirmed_figure_unless_charged(label):
    with_, without = backtest(ESTIMATED_RUNS, ESTIMATED_RUNS)
    with_["runs"][0].update(priced_as=label, charged=True)  # counts are present
    # The limit's own arithmetic over the sums is as it was.
    assert kb.runs_record([with_["runs"][0]]) is None
    assert kb.case_cost(with_["runs"][0])["confirmed_usd"] is None
    with_["runs"][0].update(CHARGED_RUNS)
    assert kb.case_cost(with_["runs"][0])["confirmed_usd"] == "0.50"


def test_backtest_a_stand_in_case_is_labelled_without_the_old_word():
    with_, without = backtest(ESTIMATED_RUNS, ESTIMATED_RUNS)
    with_["runs"][1].update(priced_as=kb.PRICED_DEAREST, charged=True)
    text = kb.build_report([with_, without])
    assert "$1.0000 (stand-in price)" in text
    nothing_gone_is_shown(text)


def test_benchmark_requests_sent_to_a_model_with_no_tokens_are_in_the_requests():
    # Model a: 2 requests, both charged $0.12. Model b: 1 request, no tokens, so it is not in
    # the counts. 3 requests were sent: Confirmed is 2 of 3.
    task = bench_task("t", "0.15", 2, 2, "0.12", model="a")
    task["sent_requests"] = 3
    cost = bench_report([task])["totals"]["cost"]
    assert (cost["confirmed_usd"], cost["confirmed_requests"], cost["requests"]) == (
        "0.12", 2, 3)
    # Fewer sent than counted cannot be: nothing is known.
    task["sent_requests"] = 1
    cost = bench_report([task])["totals"]["cost"]
    assert cost["confirmed_usd"] is None and cost["requests"] is None
    task["sent_requests"] = "2"
    assert bench_report([task])["totals"]["cost"]["confirmed_usd"] is None
    # Equal counts, or a row without the key (an older file), are as before.
    task["sent_requests"] = 2
    assert bench_report([task])["totals"]["cost"]["confirmed_requests"] == 2
    del task["sent_requests"]
    assert bench_report([task])["totals"]["cost"]["confirmed_requests"] == 2


def test_benchmark_a_model_is_not_known_when_one_of_its_tasks_is_not():
    good = bench_task("a", "1.00", 2, 2, "0.30")
    bad = dict(bench_task("b", "1.00", 2, 2, "0.30"), sent_requests=1)
    report = bench_report([good, bad])
    assert report["totals"]["by_model"]["m"]["cost"]["confirmed_usd"] is None
    only = bench_report([good])
    assert only["totals"]["by_model"]["m"]["cost"]["confirmed_usd"] == "0.30"


def test_the_ledger_arithmetic_the_limits_use_is_unchanged_by_the_reports():
    # The ledger stays for limits: its helpers over the same sums give what they gave.
    assert benchmark_report.record_of_tasks([bench_task("a", "1.00", 3, 2, "0.30")]) is None
    no_floor = bench_task("a", "1.00", 2, 2, "0.30")
    no_floor["provider_charge_floor_usd"] = None
    assert benchmark_report.record_of_tasks([no_floor]) is None
    assert benchmark_report.record_of_tasks([bench_task("a", "1.00", 2, 2, "0.30")]).record_usd \
        == Decimal("0.30")
    case = dict(CHARGED_RUNS, cost_usd="1", provider_charge_requests=3)
    assert kb.runs_record([case]) is None
    assert kb.runs_record([dict(CHARGED_RUNS, cost_usd="1")]).record_usd == Decimal("0.50")


SHAPES = {
    "run None": lambda d: d["runs"].append(None),
    "run str": lambda d: d["runs"].append("x"),
    "run no pr": lambda d: d["runs"][0].pop("pr"),
    "run no condition": lambda d: d["runs"][0].pop("condition"),
    "runs dict": lambda d: d.__setitem__("runs", {"a": 1}),
    "build list": lambda d: d.__setitem__("build", [1]),
    "unhashable pr": lambda d: d["runs"][0].__setitem__("pr", [1]),
}


def report_options(tmp_path, *docs):
    paths = []
    for i, doc in enumerate(docs):
        path = tmp_path / f"{i}.json"
        path.write_text(json.dumps(doc))
        paths.append(str(path))
    parser = argparse.ArgumentParser()
    kb.add_arguments(parser)
    return parser.parse_args(["--report", *paths, "--out", str(tmp_path / "out")])


@pytest.mark.parametrize("shape", sorted(SHAPES))
def test_backtest_a_malformed_results_file_is_still_written_as_before(tmp_path, shape):
    with_, _ = backtest(CHARGED_RUNS, CHARGED_RUNS)
    SHAPES[shape](with_)
    try:
        merged = kb.merge_documents([with_])
    except Exception:  # noqa: BLE001
        return
    options = report_options(tmp_path, with_)
    try:
        kb.run_report(options)
    except Exception:  # noqa: BLE001 - the report itself fails as it always did ...
        pass
    # ... but results.json is written before it, as it always was.
    written = json.loads((tmp_path / "out" / "results.json").read_text())
    assert written == merged or "condition_costs" in written


def test_backtest_a_structurally_odd_document_falls_back_to_the_document_itself():
    odd = {"runs": [None, "x"], "conditions": []}
    assert kb.kept_document(odd) is odd


def test_backtest_run_report_writes_results_with_the_new_object(tmp_path):
    with_, without = backtest(CHARGED_RUNS, ESTIMATED_RUNS)
    kb.run_report(report_options(tmp_path, with_, without))
    written = json.loads((tmp_path / "out" / "results.json").read_text())
    assert written["runs"][0]["cost"]["confirmed_usd"] == "0.50"
    assert written["condition_costs"]["with"]["confirmed_by"] == "provider_answer"
    assert written["condition_costs"]["without"]["confirmed_usd"] is None
    nothing_gone_is_shown(json.dumps(written), (tmp_path / "out" / "report.md").read_text())


# ----------------------------------------------------------- third review


def month_reading(tokens_in, tokens_out, cost, charge=None, charged=0, requests=0, nousage=0):
    period = {"input_tokens": tokens_in, "cache_write_tokens": 0, "cache_read_tokens": 0,
              "output_tokens": tokens_out, "requests": requests,
              "requests_without_usage": nousage, "requests_without_kinds": 0,
              "estimated_cost": cost, "cost_partial": False}
    if charge is not None:
        period["provider_charge_usd"] = charge
        period["provider_charge_requests"] = charged
    return period


def reading_text(rows):
    return json.dumps({
        "time_zone": "UTC", "today": "2026-12-10", "month": "2026-12",
        "price_list": {"date": "2026-12-02", "currency": "USD"},
        "models": [{"model": n, "cost_status": "estimate", "today": p, "this_month": p}
                   for n, p in rows]})


def driven_task(tmp_path, *readings):
    """The record and report of the real ``benchmark_run.run_task`` over scripted readings."""
    from components.cli import benchmark_run as brun

    class Cli:
        price_list_date = None

        def __init__(self):
            self.left = [reading_text(r) for r in readings]

        def usage(self, work):
            text = self.left.pop(0)
            self.price_list_date = brun.price_list_date(text)
            return brun.parse_usage(text)

        def run(self, args, work, limit, env):
            (Path(work) / "a.py").write_text("changed\n")
            return 0, "", False

    folder = tmp_path / "t"
    (folder / "repo").mkdir(parents=True)
    (folder / "repo" / "a.py").write_text("x\n")
    task = {"id": "t1", "title": "T", "kind": "change", "files": ["a.py"], "dir": folder,
            "prompt": "p", "time_limit_s": 60}
    suite = SimpleNamespace(id="s")
    options = brun.Options(model="a", pair=None, roles={}, timeout=60)
    record = brun.run_task(options, suite, task, Cli(), False, sys.executable)
    record.pop("_delta", None)
    report = bench_report([record])
    return record, report


def test_benchmark_run_task_records_every_request_sent_and_the_price_list_date(tmp_path):
    # Model a: 2 requests charged $0.12. Model b: 1 request with no tokens (its tokens do
    # not change, so the usage change leaves it out). 3 requests were sent.
    record, report = driven_task(
        tmp_path,
        [("a", month_reading(1000, 100, "0.10", "1.00", 10, 10)),
         ("b", month_reading(500, 50, "0.05", None, 0, 5))],
        [("a", month_reading(2000, 200, "0.22", "1.12", 12, 12)),
         ("b", month_reading(500, 50, "0.05", None, 0, 6, nousage=1))])
    assert record["counted_requests"] == 2 and record["sent_requests"] == 3
    assert record["price_list_date"] == "2026-12-02"
    cost = report["totals"]["cost"]
    assert (cost["confirmed_usd"], cost["confirmed_requests"], cost["requests"]) == (
        "0.12", 2, 3)
    assert cost["price_list_date"] == "2026-12-02"
    assert "Confirmed: $0.1200 (2 of 3 requests)." in benchmark_report.markdown(report)


def test_benchmark_run_task_sent_requests_cover_every_model_in_the_reading(tmp_path):
    record, report = driven_task(
        tmp_path,
        [("a", month_reading(1000, 100, "0.10", "1.00", 10, 10)),
         ("z", month_reading(9000, 900, "4.00", "4.10", 90, 90))],
        [("a", month_reading(2000, 200, "0.22", "1.12", 12, 12)),
         ("z", month_reading(9000, 900, "4.00", "4.10", 90, 90))])
    # z made no request in the task and a made 2.
    assert record["sent_requests"] == record["counted_requests"] == 2
    assert report["totals"]["cost"]["confirmed_requests"] == 2
    # A model first seen in the task counts from zero.
    record, _ = driven_task(
        tmp_path / "second",
        [],
        [("a", month_reading(2000, 200, "0.22", "0.20", 2, 2))])
    assert record["sent_requests"] == 2


def test_benchmark_a_reading_with_no_price_list_leaves_the_date_out(tmp_path):
    from components.cli import benchmark_run as brun
    assert brun.price_list_date('{"price_list": null}') is None
    assert brun.price_list_date("not json") is None
    assert brun.price_list_date('{"price_list": {"date": "2026-12-02"}}') == "2026-12-02"


def test_backtest_a_case_with_no_requests_has_no_confirmed_figure():
    nothing = {"counted_requests": 0, "provider_charge_requests": 0,
               "provider_charge_floor_usd": None}
    for cost in ("0", "0.3"):
        row = dict(nothing, cost_usd=cost, priced_as=kb.PRICED_DEAREST, charged=True)
        assert kb.runs_record([row]) is None
        assert kb.case_cost(row)["confirmed_usd"] is None
    ten_of_thirteen = {"cost_usd": "1", "counted_requests": 13, "provider_charge_requests": 10,
                       "provider_charge_floor_usd": "0.5", "priced_as": kb.PRICED_PARTLY}
    assert kb.runs_record([ten_of_thirteen]) is None
    cost = kb.case_cost(ten_of_thirteen)
    assert (cost["confirmed_usd"], cost["confirmed_requests"], cost["requests"]) == (
        "0.5", 10, 13)


def test_charged_more_than_requests_is_never_confirmed():
    over = bench_task("a", "1.00", 3, 2, "0.30")
    cost = benchmark_report.task_cost(over)
    assert cost["confirmed_usd"] is None and cost["confirmed_requests"] is None
    case_over = dict(CHARGED_RUNS, cost_usd="1", provider_charge_requests=3)
    assert kb.case_cost(case_over)["confirmed_usd"] is None
    # Beside a sound row, the sum is not known either.
    plain = bench_task("b", "1.00", 0, 2, "0")
    assert cost_figures.combine([cost, benchmark_report.task_cost(plain)])["confirmed_usd"] is None


def test_an_estimate_with_no_request_does_not_make_a_confirmed_figure_for_the_sum():
    nothing = benchmark_report.task_cost(bench_task("a", "1.00", 0, 0, "0"))
    good = benchmark_report.task_cost(bench_task("b", "1.00", 2, 2, "0.30"))
    assert nothing["requests"] == 0 and nothing["confirmed_usd"] is None
    both = cost_figures.combine([good, nothing])
    assert (both["confirmed_usd"], both["confirmed_requests"], both["requests"]) == (
        "0.30", 2, 2)
    assert both["estimate_usd"] == "2.00"


def test_backtest_write_results_falls_back_to_the_unchanged_document(tmp_path, monkeypatch):
    document, _ = backtest(CHARGED_RUNS, CHARGED_RUNS)
    monkeypatch.setattr(kb, "with_costs", lambda d: 1 / 0)
    kb.write_results(tmp_path, document)
    assert json.loads((tmp_path / "results.json").read_text()) == document
    assert (tmp_path / "report.md").exists()


def test_backtest_a_job_stopped_before_its_first_case_has_no_extra_blank_line():
    document, _ = backtest(CHARGED_RUNS, CHARGED_RUNS)
    document["runs"] = []
    text = kb.build_report([document])
    assert "\n\n\n" not in text
    assert "\n\n## Cost by kind" in text and "Ranked by" not in text


# --------------------------------------------- Spec 020, A1 and A2, in all three outputs

SURFACES = ["usage", "benchmark", "backtest"]


def render(surface, estimate="1.00", requests=5, confirmed=0, charge="0", unanswered=0):
    """``(text, data, cost, date)`` of one period, task or case set with ``requests``
    requests, of which ``confirmed`` carried a charge (``charge`` in all) and ``unanswered``
    were sent and never answered. ``date`` is the price list's date as the text writes it."""
    if surface == "usage":
        fields = {"requests": requests, "without": unanswered, "cost": estimate}
        if confirmed:
            fields.update(provider_charge_usd=charge, provider_charge_requests=confirmed,
                          provider_charge_complete=confirmed == requests)
        data = answer(fields)
        shown = usage.with_kinds(data)
        return (usage.table(data), json.dumps(shown),
                shown["models"][0]["this_month"]["cost"], "3 November 2026")
    if surface == "benchmark":
        task = dict(bench_task("a", estimate, confirmed, requests - unanswered, charge),
                    sent_requests=requests, price_list_date="2026-12-02")
        report = bench_report([task])
        return (benchmark_report.markdown(report), json.dumps(report),
                report["totals"]["cost"], "2026-12-02")
    run = {"counted_requests": requests, "provider_charge_requests": confirmed,
           "provider_charge_floor_usd": charge if confirmed else None,
           "provider_charge_usd": charge if confirmed == requests else None,
           "cost_usd": estimate}
    document = ReportTests().document("with", [1.0])
    document["runs"] = [{**r, **run} for r in cohort("with", [1.0])]
    kept = kb.with_costs(document)
    return (kb.build_report([document]), json.dumps(kept),
            kept["condition_costs"]["with"], "2026-11-09")


@pytest.mark.parametrize("surface", SURFACES)
def test_a1_a_cost_is_an_estimate(surface):
    text, data, cost, date = render(surface)
    assert "Estimate" in text
    assert f"Estimate: your tokens at the price list of {date}." in text
    assert cost["estimate_usd"] is not None and cost["price_list_date"] is not None
    nothing_gone_is_shown(text, data)


@pytest.mark.parametrize("surface", SURFACES)
def test_a1_confirmed_is_empty_by_default(surface):
    text, data, cost, _ = render(surface, confirmed=0)
    assert "not confirmed" in text
    assert cost["confirmed_usd"] is None and cost["confirmed_by"] is None
    assert cost["confirmed_requests"] == 0
    nothing_gone_is_shown(text, data)


@pytest.mark.parametrize("surface", SURFACES)
def test_a1_the_data_says_the_same(surface):
    _, _, none, _ = render(surface, confirmed=0)
    _, _, some, _ = render(surface, confirmed=5, charge="0.80")
    for cost in (none, some):
        assert tuple(cost) == cost_figures.KEYS
    # Apart: the estimate and the confirmed amount are two fields, each with its own number.
    assert some["estimate_usd"] in ("1.00", "1.000000", "1")
    assert Decimal(some["confirmed_usd"]) == Decimal("0.80")
    # Empty unless something confirmed it, and says what did.
    assert some["confirmed_by"] == "provider_answer"
    assert none["confirmed_usd"] is None and none["confirmed_by"] is None


@pytest.mark.parametrize("charge", ["0.60", "1.20"])
@pytest.mark.parametrize("surface", SURFACES)
def test_a1_one_figure_is_never_made_from_the_two(surface, charge):
    text, data, cost, _ = render(surface, requests=5, confirmed=3, charge=charge)
    # The estimate covers all 5 requests; Confirmed only the 3, whatever it is next to.
    assert Decimal(cost["estimate_usd"]) == Decimal("1.00")
    assert Decimal(cost["confirmed_usd"]) == Decimal(charge)
    assert (cost["confirmed_requests"], cost["requests"]) == (3, 5)
    assert "(3 of 5 requests)" in text
    # No third figure: the larger of the two, or their sum, appears nowhere as a total.
    assert "$1.60" not in text and "$1.2000" not in text.replace("$1.2000 (3 of", "")
    nothing_gone_is_shown(text, data)


def test_a1_comparing_models_ranks_by_confirmed_only_when_every_one_is_confirmed():
    every = [render("benchmark", confirmed=5, charge="0.80")[2],
             render("benchmark", confirmed=5, charge="0.50")[2]]
    some = [every[0], render("benchmark", confirmed=3, charge="0.30")[2]]
    none = [render("benchmark")[2], render("benchmark")[2]]
    assert cost_figures.ranking_basis(every) == "Confirmed"
    assert cost_figures.ranking_basis(some) == "Estimate"
    assert cost_figures.ranking_basis(none) == "Estimate"
    assert cost_figures.ranking_basis([]) == "Estimate"
    assert cost_figures.ranking_value(every[0], "Confirmed") == Decimal("0.80")
    assert cost_figures.ranking_value(every[0], "Estimate") == Decimal("1.00")
    # The one report that ranks two halves says which it used (see the backtest tests above).
    with_, without = backtest(CHARGED_RUNS, CHARGED_RUNS)
    assert "Ranked by Confirmed" in kb.cost_comparison(with_["runs"], without["runs"])[0]
    with_, without = backtest(CHARGED_RUNS, ESTIMATED_RUNS)
    assert "Ranked by Estimate" in kb.cost_comparison(with_["runs"], without["runs"])[0]


@pytest.mark.parametrize("surface", SURFACES)
def test_a2_the_answer_states_the_charge(surface):
    text, data, cost, _ = render(surface, requests=4, confirmed=4, charge="0.90")
    assert Decimal(cost["confirmed_usd"]) == Decimal("0.90")
    assert cost["confirmed_by"] == "provider_answer"
    assert (cost["confirmed_requests"], cost["requests"]) == (4, 4)
    assert "of 4 requests" not in text  # every request confirmed: the bare figure


@pytest.mark.parametrize("surface", SURFACES)
def test_a2_some_requests_have_no_charge(surface):
    text, data, cost, _ = render(surface, requests=5, confirmed=3, charge="0.60")
    assert Decimal(cost["confirmed_usd"]) == Decimal("0.60")
    assert "(3 of 5 requests)" in text


@pytest.mark.parametrize("surface", SURFACES)
def test_a2_a_request_that_never_got_an_answer(surface):
    # 5 requests were sent, 2 never answered; the 3 answered carried a charge.
    text, data, cost, _ = render(surface, requests=5, confirmed=3, charge="0.60", unanswered=2)
    assert cost["requests"] == 5 and cost["confirmed_requests"] == 3
    assert Decimal(cost["estimate_usd"]) == Decimal("1.00")
    assert "(3 of 5 requests)" in text
    # Nothing but a charge in an answer confirms a request.
    _, _, none, _ = render(surface, requests=2, confirmed=0, unanswered=2)
    assert none["confirmed_usd"] is None and none["confirmed_requests"] == 0


@pytest.mark.parametrize("surface", SURFACES)
def test_the_words_of_the_removed_line_appear_nowhere(surface):
    for confirmed, charge in ((0, "0"), (3, "0.60"), (5, "0.90"), (5, "3.00")):
        text, data, _, _ = render(surface, confirmed=confirmed, charge=charge)
        nothing_gone_is_shown(text, data)
        for basis in ("(charged)", "estimated)"):
            assert basis not in text.replace("(estimated)", "")


def test_the_figure_helpers_never_read_a_missing_value_as_zero():
    unknown = cost_figures.figures(None, None, None, None)
    assert unknown["confirmed_requests"] is None and unknown["requests"] is None
    assert cost_figures.confirmed_text(unknown, str) == "not confirmed"
    assert cost_figures.confirmed_text({}, str) == "not confirmed"
    assert cost_figures.confirmed_text(None, str) == "not confirmed"
    # An amount with no count of the requests that carried it is not shown as confirmed.
    assert cost_figures.figures("1", "0.5", None, 4)["confirmed_usd"] is None
    assert cost_figures.figures("1", "0.5", 0, 4)["confirmed_usd"] is None
    assert cost_figures.figures("1", "0.5", 5, 4)["confirmed_usd"] is None
    assert cost_figures.figures("1", "0.5", True, 4)["confirmed_usd"] is None
    assert cost_figures.figures("1", "0.5", 2, 4)["confirmed_usd"] == "0.5"
    assert cost_figures.combine([])["requests"] is None


def test_a_kept_run_from_before_this_change_is_refused_as_for_any_change_to_the_cli():
    # The check on files changed since a kept run is as it was: these files are not on its
    # list, so a comparison with a run kept before this change is refused and says retry.
    for path in ("components/cli/usage.py", "components/cli/benchmark_report.py",
                 "components/cli/benchmark_run.py", "components/cli/cost_figures.py"):
        assert kb.allowed_change(path, 0) is False
    for path in ("components/cli/knowledge_backtest.py", "docs/guide/cli-usage.md",
                 "tests/unit/test_estimate_confirmed_reports.py"):
        assert kb.allowed_change(path, 0) is True


def test_an_older_kept_results_file_with_or_without_the_new_object_is_a_readable_record():
    record = ReportTests().document("without", [1.0])["runs"][0]
    assert kb.valid_kept_record(record)
    assert kb.valid_kept_record(dict(record, cost_of_record_usd="1", cost_basis="estimated"))
    assert kb.valid_kept_record(dict(record, cost=cost_figures.figures("1", None, 0, 2)))


def test_benchmark_a_priced_task_with_no_estimate_keeps_the_charges_it_has():
    # 1 of 2 requests carried a charge; nothing is priced, so there is no estimate. The
    # charge is still a confirmed figure for its one request.
    report = bench_report([bench_task("a", None, 1, 2, "0.10")])
    cost = report["totals"]["cost"]
    assert cost["estimate_usd"] is None
    assert (cost["confirmed_usd"], cost["confirmed_requests"], cost["requests"]) == (
        "0.10", 1, 2)
    text = benchmark_report.markdown(report)
    assert "Confirmed: $0.1000 (1 of 2 requests)." in text
    assert benchmark_report.record_of_tasks(report["tasks"]) is None  # the ledger, as before


def test_benchmark_the_estimate_per_finished_task_divides_by_finished_tasks_only():
    done = bench_task("a", "1.00", 2, 2, "0.30")
    cut = dict(bench_task("b", "1.00", 2, 2, "0.30"), finished=False)
    text = benchmark_report.markdown(bench_report([done, cut]))
    assert "Estimate: $2.00 in all, $2.00 per finished task." in text
    assert "Confirmed: $0.6000." in text


# ------------------------------------------------------------ malformed dates, unmatched mutants
@pytest.mark.parametrize("bad", [["2026-12-01"], {"d": 1}, 5, True, "", "x" * 41, "a\nb"])
def test_benchmark_a_malformed_price_list_date_is_unknown_never_a_crash(bad):
    rows = [dict(bench_task("a", "1.00", 0, 2, "0"), price_list_date=bad),
            dict(bench_task("b", "1.00", 0, 2, "0"), price_list_date="2026-12-01")]
    assert benchmark_report.price_dates(rows) == ["2026-12-01"]
    report = bench_report(rows)
    assert report["price_list_date"] == "2026-12-01"
    assert benchmark_report.markdown(report).startswith("#")
    alone = bench_report(rows[:1])
    assert alone["price_list_date"] is None
    assert cost_figures.NO_DATE_PRICE_LINE in benchmark_report.markdown(alone)


@pytest.mark.parametrize("bad", [["x"], {"a": 1}, 5, None, "", "x" * 41])
def test_benchmark_run_reads_a_malformed_price_list_date_as_none(bad):
    from components.cli import benchmark_run as brun
    assert brun.price_list_date(json.dumps({"price_list": {"date": bad}})) is None


def test_benchmark_run_task_survives_a_reading_with_a_malformed_date(tmp_path):
    texts = []

    def reading(date):
        text = json.loads(reading_text([("a", month_reading(1000, 100, "0.10", None, 0, 4))]))
        text["price_list"]["date"] = date
        return json.dumps(text)

    from components.cli import benchmark_run as brun

    class Cli:
        price_list_date = None

        def __init__(self):
            self.left = [reading([1, 2]), reading({"x": 1})]

        def usage(self, work):
            text = self.left.pop(0)
            self.price_list_date = brun.price_list_date(text)
            return brun.parse_usage(text)

        def run(self, args, work, limit, env):
            (Path(work) / "a.py").write_text("changed\n")
            return 0, "", False

    folder = tmp_path / "t"
    (folder / "repo").mkdir(parents=True)
    (folder / "repo" / "a.py").write_text("x\n")
    task = {"id": "t1", "title": "T", "kind": "change", "files": ["a.py"], "dir": folder,
            "prompt": "p", "time_limit_s": 60}
    options = brun.Options(model="a", pair=None, roles={}, timeout=60)
    record = brun.run_task(options, SimpleNamespace(id="s"), task, Cli(), False, sys.executable)
    record.pop("_delta", None)
    assert record["price_list_date"] is None
    assert benchmark_report.markdown(bench_report([record])).startswith("#")
    del texts


def test_usage_the_difference_line_comes_from_this_month_never_from_today():
    full = {"requests": 4, "provider_charge_usd": "1.50000000",
            "provider_charge_requests": 4, "provider_charge_complete": True}
    # Today is fully confirmed and differs; this month is only partly confirmed: no line.
    data = answer({"requests": 5, "provider_charge_usd": "0.10000000",
                   "provider_charge_requests": 3})
    data["models"][0]["today"] = dict(data["models"][0]["today"], **full)
    assert "confirmed is" not in usage.table(data)
    # This month is fully confirmed and differs; today is not: the line is for this month.
    data = answer(dict(full))
    data["models"][0]["today"] = dict(
        data["models"][0]["today"], provider_charge_usd=None, provider_charge_requests=0,
        provider_charge_complete=False)
    assert "m: confirmed is $0.50 more than the estimate of the same requests." in usage.table(data)


def test_the_limit_lines_name_the_cost_counted_for_the_limit_and_never_a_real_cost():
    root = Path(__file__).resolve().parents[2]
    for name in ("benchmark_run.py", "knowledge_backtest.py", "keeplane.py"):
        source = (root / "components" / "cli" / name).read_text()
        for line in source.splitlines():
            if line.lstrip().startswith("#"):
                continue
            assert "(real cost" not in line and "its real cost is unknown" not in line, line
            assert "Stop when the real cost" not in line, line
    assert "the cost counted for the limit" in (
        root / "components" / "cli" / "benchmark_run.py").read_text()
    for name in ("benchmark.md", "knowledge-backtest.md"):
        text = (root / "docs" / "guide" / name).read_text()
        assert "real cost" not in text


def test_backtest_the_verdict_names_what_the_amounts_are_with_a_stand_in():
    with_, without = stand_in_documents("0.3")
    plain_with, plain_without = backtest(CHARGED_RUNS, CHARGED_RUNS)
    sw, sn = with_["runs"], without["runs"]
    passed, sentence = kb.pass_mark(sw, sn, 2)
    assert "the cost counted for the limit $1.3000 with, $2.0000 without" in sentence
    assert "estimate $" not in sentence
    # The decision and the numbers are those the arithmetic always gave.
    assert passed is True
    assert "$1.3000" in sentence and "$2.0000" in sentence
    passed, sentence = kb.pass_mark(plain_with["runs"], plain_without["runs"], 2)
    assert "the same estimate, $2.0000" in sentence


def test_a_charged_case_that_is_not_a_stand_in_has_no_charged_label():
    with_, without = backtest(CHARGED_RUNS, CHARGED_RUNS)
    for how in (None, kb.PRICED_USAGE):
        run = with_["runs"][0]
        run.update(charged=True, priced_as=how)
        text = kb.build_report([with_, without])
        assert "(charged)" not in text and "charged" not in " ".join(
            l for l in text.splitlines() if l.startswith("| #"))


def test_benchmark_task_requests_is_null_when_the_count_is_missing():
    assert benchmark_report.task_requests({}) is None
    assert benchmark_report.task_requests({"counted_requests": None, "sent_requests": 3}) is None
    assert benchmark_report.task_requests({"counted_requests": 2}) == 2


def test_backtest_a_stand_in_only_in_the_without_half_changes_the_verdict_words():
    with_, without = backtest(CHARGED_RUNS, CHARGED_RUNS)
    standin = without["runs"][1]
    standin.update(cost_usd="3", charged=True, timed_out=True, priced_as=kb.PRICED_DEAREST)
    passed, sentence = kb.pass_mark(with_["runs"], without["runs"], 2)
    assert "the cost counted for the limit $2.0000 with, $4.0000 without" in sentence
    assert "estimate $" not in sentence and passed is True


def test_backtest_the_equal_cost_sentence_with_a_stand_in_says_the_same_cost_counted_for_the_limit():
    with_, without = stand_in_documents("1")  # 1 + 1 = 2 with; 2 without
    passed, sentence = kb.pass_mark(with_["runs"], without["runs"], 2)
    assert "the same cost counted for the limit, $2.0000" in sentence
    assert "the same estimate" not in sentence and passed is False
