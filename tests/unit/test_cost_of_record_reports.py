"""The cost of record in `keeplane usage`, the benchmark report and the backtest report.

No network. Each figure is worked by hand in the test. The reports show the cost of record
and its basis beside what they showed before; nothing that was shown changes.
"""

import argparse
import json
import sys
from pathlib import Path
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
    # No verdict, so no comparison line either.
    assert "costs of record are not compared" not in text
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


# ------------------------------------------------- the "not known" rule, all surfaces


def test_benchmark_a_task_whose_usage_was_unavailable_is_not_known():
    task = bench_task("a", None, 0, 0, "0")
    task["cost_note"] = "tokens unavailable"
    report = bench_report([task])
    assert report["totals"]["cost_of_record_usd"] is None
    assert report["totals"]["cost_basis"] is None
    assert report["totals"]["cost_of_record_per_finished_usd"] is None
    text = benchmark_report.markdown(report)
    assert "Real cost: cost not known." in text and "Cost of record: not known." in text


def test_benchmark_no_task_is_not_known():
    report = bench_report([])
    assert report["totals"]["cost_of_record_usd"] is None
    assert "Cost of record: not known." in benchmark_report.markdown(report)


def test_benchmark_one_charged_task_and_one_unknown_task_is_not_known():
    unknown = bench_task("b", None, 0, 0, "0")
    report = bench_report([bench_task("a", "0.15", 3, 3, "0.20"), unknown])
    assert report["totals"]["cost_of_record_usd"] is None
    assert report["totals"]["cost_basis"] is None
    assert report["totals"]["by_model"]["m"]["cost_of_record_usd"] is None
    assert report["totals"]["by_model"]["m"]["cost_basis"] is None


def test_benchmark_the_per_model_basis_and_per_finished_divisor():
    done = bench_task("a", "1.00", 2, 2, "0.30")
    cut = dict(bench_task("b", "1.00", 1, 2, "0.10"), finished=False)
    report = bench_report([done, cut])
    model = report["totals"]["by_model"]["m"]
    assert (model["cost_basis"], Decimal(model["cost_of_record_usd"])) == (
        "partly charged", Decimal("2.00"))
    # $2.00 over the one finished task of two, not over both.
    assert Decimal(report["totals"]["cost_of_record_per_finished_usd"]) == Decimal("2.00")
    assert "$2.00 per finished task" in benchmark_report.markdown(report)
    whole = bench_report([done])
    assert whole["totals"]["by_model"]["m"]["cost_basis"] == "charged"


def test_benchmark_a_priced_task_with_no_estimate_and_partial_charge_is_not_known():
    report = bench_report([bench_task("a", None, 1, 2, "0.10")])
    assert report["totals"]["cost_of_record_usd"] is None
    assert report["totals"]["cost_basis"] is None


BAD_VALUES = [float("inf"), float("nan"), "3", -2, True, [1], None, {"a": 1}, 1e300, "1e999"]


@pytest.mark.parametrize("bad", BAD_VALUES, ids=repr)
@pytest.mark.parametrize("field", ["counted_requests", "provider_charge_requests",
                                   "cost_usd", "provider_charge_floor_usd"])
def test_benchmark_a_malformed_value_gives_no_figure_and_no_crash(field, bad):
    task = bench_task("a", "1.00", 2, 2, "0.30")
    report = bench_report([task])
    report["tasks"][0][field] = bad
    # The new lines never raise, whatever is stored (the older lines format cost_usd as
    # they always did).
    lines = benchmark_report.record_lines(report)
    assert lines[0].startswith("Cost of record: ")
    assert benchmark_report.records_by_model(report["tasks"]) is not None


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
    kept = kb.with_cost_of_record(merged)  # never raises, whatever is stored
    assert "cost_of_record_usd" in kept["runs"][2]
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


def test_backtest_a_stand_in_cost_with_no_counts_makes_the_condition_not_known():
    with_, without = backtest(CHARGED_RUNS, CHARGED_RUNS)
    standin = with_["runs"][1]
    for key in ("counted_requests", "provider_charge_requests", "provider_charge_floor_usd",
                "provider_charge_usd"):
        standin.pop(key)
    standin.update(cost_usd="0.3", charged=True, priced_as=kb.PRICED_DEAREST)
    text = kb.build_report([with_, without])
    assert "Cost of record, with the knowledge base: not known." in text
    assert f"Cost of record, without: $1.0000 ({CHARGED})." in text
    assert ("The cost of record is not known for one half, so the costs of record are "
            "not compared.") in text


def test_backtest_every_case_with_tokens_unavailable_is_not_known():
    with_, without = backtest({}, {})
    for doc in (with_, without):
        for run in doc["runs"]:
            run.update(cost_usd=None, cost_note="tokens unavailable")
    text = kb.build_report([with_, without])
    assert "Cost of record, with the knowledge base: not known." in text
    assert "Cost of record, without: not known." in text
    assert "On the cost of record" not in text


def test_backtest_both_halves_not_known_under_a_verdict_has_its_own_wording():
    with_, without = backtest({}, {})  # costs known, counts missing
    text = kb.build_report([with_, without])
    assert ("The cost of record is not known for both halves, so the costs of record are "
            "not compared.") in text
    one, _ = backtest(CHARGED_RUNS, {})
    text = kb.build_report([one, without])
    assert ("The cost of record is not known for one half, so the costs of record are "
            "not compared.") in text


def test_backtest_the_same_cost_of_record_has_its_own_wording():
    with_, without = backtest(ESTIMATED_RUNS, ESTIMATED_RUNS)
    for doc in (with_, without):
        for run in doc["runs"]:
            run["cost_usd"] = "2"
    # Keeplane's figures tie too, so the verdict is a "did not cost less" one.
    text = kb.build_report([with_, without])
    assert "On the cost of record the knowledge base cost the same." in text


def test_backtest_no_comparison_leaves_the_text_without_an_extra_blank_line():
    with_, without = backtest(CHARGED_RUNS, CHARGED_RUNS)
    without["runs"] = without["runs"][:1]  # fewer cases in both: no verdict
    text = kb.build_report([with_, without])
    assert "no verdict" in text and "On the cost of record" not in text
    assert "\n\n\n" not in text


def test_backtest_the_report_lines_and_condition_costs_cover_the_paired_cases():
    with_, without = backtest(CHARGED_RUNS, CHARGED_RUNS, f1s=(1.0, 1.0))
    without["runs"] = without["runs"][:1]  # PR 1 ran only with the knowledge base
    text = kb.build_report([with_, without])
    # Only the one paired case: $0.50 in each half.
    assert f"Cost of record, with the knowledge base: $0.5000 ({CHARGED})." in text
    assert f"Cost of record, without: $0.5000 ({CHARGED})." in text
    kept = kb.with_cost_of_record(kb.merge_documents([with_, without]))
    assert kept["condition_costs"]["with"]["cost_of_record_usd"] == "0.50"
    assert kept["condition_costs"]["without"]["cost_of_record_usd"] == "0.50"


def test_backtest_condition_costs_do_not_count_refused_cases():
    with_, without = backtest(CHARGED_RUNS, CHARGED_RUNS)
    with_["runs"][1]["not_run"] = "refused"
    without["runs"][1]["not_run"] = "refused"
    kept = kb.with_cost_of_record(kb.merge_documents([with_, without]))
    assert kept["condition_costs"]["with"]["cost_of_record_usd"] == "0.50"
    # The refused case still has its own record.
    assert kept["runs"][1]["cost_of_record_usd"] == "0.50"


def test_backtest_results_on_disk_and_the_build_line(tmp_path):
    with_, without = backtest(CHARGED_RUNS, ESTIMATED_RUNS)
    with_["build"] = {"input_tokens": 10, "output_tokens": 5, "cost_usd": "0.5",
                      "provider_charge_floor_usd": "0.4", "provider_charge_requests": 2,
                      "counted_requests": 2, "provider_charge_usd": "0.4"}
    out = tmp_path / "w"
    out.mkdir()
    kb.write_results(out, with_)
    disk = json.loads((out / "results.json").read_text())
    assert disk["runs"][0]["cost_of_record_usd"] == "0.50"
    assert disk["condition_costs"]["with"]["cost_basis"] == "charged"
    assert disk["build"]["cost_of_record_usd"] == "0.4" and disk["build"]["cost_basis"] == "charged"
    assert f"Cost of record of the build: $0.4000 ({CHARGED})." in (
        out / "report.md").read_text()
    # The build with no counts is not known.
    with_["build"] = {"input_tokens": 10, "output_tokens": 5, "cost_usd": "0.5"}
    assert "Cost of record of the build: not known." in kb.build_report([with_])


def test_usage_a_period_with_no_requests_has_no_record_line():
    data = answer({"requests": 0, "cost": "0.000000"})
    assert usage.record_lines(data) == []
    shown = usage.with_kinds(data)
    assert shown["models"][0]["this_month"]["cost_of_record_usd"] is None
    assert shown["totals"]["this_month"]["cost_basis"] is None
    assert not usage.table(data).endswith("\n\n")


def test_usage_complete_with_no_count_reads_every_request_as_charged():
    data = answer({"requests": 4, "provider_charge_usd": "0.90000000",
                   "provider_charge_complete": True})
    assert month_line(data) == "m, this month: Cost of record: $0.90 (%s)" % CHARGED


def test_usage_a_partial_charge_with_no_estimate_is_not_known():
    data = answer({"cost": None, "provider_charge_usd": "0.50000000",
                   "provider_charge_requests": 1, "requests": 3}, status="local")
    assert month_line(data) == "m, this month: Cost of record: not known"


# ------------------------------------------------------------ second review


@pytest.mark.parametrize("label", [kb.PRICED_DEAREST, kb.PRICED_EXPECTED, kb.PRICED_PARTLY,
                                   "a label added later"])
def test_backtest_any_pricing_but_the_plain_ones_is_not_known_unless_all_charged(label):
    with_, without = backtest(ESTIMATED_RUNS, ESTIMATED_RUNS)
    with_["runs"][0].update(priced_as=label, charged=True)  # counts are present
    assert kb.runs_record([with_["runs"][0]]) is None
    # The same case with every request charged is known.
    with_["runs"][0].update(CHARGED_RUNS)
    assert kb.runs_record([with_["runs"][0]]).basis == "charged"
    plain = dict(ESTIMATED_RUNS, cost_usd="1", priced_as=kb.PRICED_USAGE)
    assert kb.runs_record([plain]).basis == "estimated"
    assert kb.runs_record([dict(plain, priced_as=None)]).basis == "estimated"


def test_backtest_a_dearest_case_stand__in_with_counts_present_is_not_known():
    with_, without = backtest(ESTIMATED_RUNS, ESTIMATED_RUNS)
    with_["runs"][1].update(priced_as=kb.PRICED_DEAREST, charged=True)
    text = kb.build_report([with_, without])
    assert "Cost of record, with the knowledge base: not known." in text


def one_task_report(*tasks):
    return bench_report(list(tasks))


def test_benchmark_requests_sent_to_a_model_with_no_tokens_make_the_task_not_known():
    # Model a: 2 requests, both charged $0.12. Model b: 1 request, no tokens, so it is not in
    # the counts. 3 requests were sent.
    task = bench_task("t", "0.15", 2, 2, "0.12", model="a")
    task["sent_requests"] = 3
    report = bench_report([task])
    assert report["totals"]["cost_of_record_usd"] is None
    assert report["totals"]["cost_basis"] is None
    assert report["totals"]["by_model"]["a"]["cost_of_record_usd"] is None
    assert "Cost of record: not known." in benchmark_report.markdown(report)
    # b alone: its only request went unanswered, so nothing was counted.
    alone = bench_task("t", None, 0, 0, "0", model="b")
    alone["sent_requests"] = 1
    assert bench_report([alone])["totals"]["cost_of_record_usd"] is None
    # Equal counts, or a row without the key (an older file), are as before.
    task["sent_requests"] = 2
    assert bench_report([task])["totals"]["cost_basis"] == "charged"
    del task["sent_requests"]
    assert bench_report([task])["totals"]["cost_basis"] == "charged"
    task["sent_requests"] = "2"
    assert bench_report([task])["totals"]["cost_of_record_usd"] is None


def test_benchmark_a_model_is_not_known_when_one_of_its_tasks_is_not():
    good = bench_task("a", "1.00", 2, 2, "0.30")
    bad = dict(bench_task("b", "1.00", 2, 2, "0.30"), sent_requests=5)
    report = bench_report([good, bad])
    assert report["totals"]["by_model"]["m"]["cost_of_record_usd"] is None
    assert report["totals"]["by_model"]["m"]["cost_basis"] is None
    only = bench_report([good])
    assert only["totals"]["by_model"]["m"]["cost_of_record_usd"] == "0.30"


def test_benchmark_the_per_model_basis_label_for_each_basis():
    for task, basis in ((bench_task("a", "1.00", 2, 2, "0.30"), "charged"),
                        (bench_task("a", "1.00", 1, 2, "0.30"), "partly charged"),
                        (bench_task("a", "1.00", 0, 2, "0"), "estimated")):
        report = bench_report([task])
        assert report["totals"]["by_model"]["m"]["cost_basis"] == basis
        assert benchmark_report.records_by_model(report["tasks"])["m"].basis == basis


def test_benchmark_the_text_line_divides_by_finished_tasks_only():
    done = bench_task("a", "1.00", 2, 2, "0.30")
    cut = dict(bench_task("b", "1.00", 2, 2, "0.30"), finished=False)
    text = benchmark_report.markdown(bench_report([done, cut]))
    # $0.60 charged over the one finished task.
    assert "Cost of record: $0.6000 in all, $0.6000 per finished task (%s)." % CHARGED in text


def test_charged_more_than_requests_or_a_charge_with_no_floor_is_not_known():
    assert benchmark_report.record_of_tasks([bench_task("a", "1.00", 3, 2, "0.30")]) is None
    no_floor = bench_task("a", "1.00", 2, 2, "0.30")
    no_floor["provider_charge_floor_usd"] = None
    assert benchmark_report.record_of_tasks([no_floor]) is None
    case = dict(CHARGED_RUNS, cost_usd="1", provider_charge_requests=3)
    assert kb.runs_record([case]) is None
    assert kb.runs_record([dict(CHARGED_RUNS, cost_usd="1", provider_charge_floor_usd=None)]) is None


def test_usage_json_totals_cover_only_models_with_requests_and_match_the_line():
    data = answer({"provider_charge_usd": "0.90000000", "provider_charge_requests": 4,
                   "provider_charge_complete": True})
    idle = answer({"requests": 0, "cost": "0.000000"})["models"][0]
    data["models"].append({**idle, "model": "idle"})
    total = usage.with_kinds(data)["totals"]["this_month"]
    assert Decimal(total["cost_of_record_usd"]) == Decimal("0.90")
    assert total["cost_basis"] == "charged"
    lines = usage.record_lines(data)
    assert "All models, this month: Cost of record: $0.90 (%s)" % CHARGED in lines
    assert not any(l.startswith("idle") for l in lines)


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


def test_backtest_run_report_writes_results_with_the_new_keys(tmp_path):
    with_, without = backtest(CHARGED_RUNS, ESTIMATED_RUNS)
    kb.run_report(report_options(tmp_path, with_, without))
    written = json.loads((tmp_path / "out" / "results.json").read_text())
    assert written["runs"][0]["cost_of_record_usd"] == "0.50"
    assert written["condition_costs"]["with"] == {
        "cost_of_record_usd": "1.00", "cost_basis": "charged"}
    assert written["condition_costs"]["without"]["cost_basis"] == "estimated"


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
        "time_zone": "UTC", "today": "2026-12-10", "month": "2026-12", "price_list": None,
        "models": [{"model": n, "cost_status": "estimate", "today": p, "this_month": p}
                   for n, p in rows]})


def driven_task(tmp_path, *readings):
    """The record and report of the real ``benchmark_run.run_task`` over scripted readings."""
    from components.cli import benchmark_run as brun

    class Cli:
        def __init__(self):
            self.left = [reading_text(r) for r in readings]

        def usage(self, work):
            return brun.parse_usage(self.left.pop(0))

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


def test_benchmark_run_task_records_every_request_sent_and_reads_not_known(tmp_path):
    # Model a: 2 requests charged $0.12. Model b: 1 request with no tokens (its tokens do
    # not change, so the usage change leaves it out). 3 requests were sent.
    record, report = driven_task(
        tmp_path,
        [("a", month_reading(1000, 100, "0.10", "1.00", 10, 10)),
         ("b", month_reading(500, 50, "0.05", None, 0, 5))],
        [("a", month_reading(2000, 200, "0.22", "1.12", 12, 12)),
         ("b", month_reading(500, 50, "0.05", None, 0, 6, nousage=1))])
    assert record["counted_requests"] == 2 and record["sent_requests"] == 3
    assert report["totals"]["cost_of_record_usd"] is None
    assert report["totals"]["cost_basis"] is None
    assert "Cost of record: not known." in benchmark_report.markdown(report)


def test_benchmark_run_task_sent_requests_cover_every_model_in_the_reading(tmp_path):
    record, report = driven_task(
        tmp_path,
        [("a", month_reading(1000, 100, "0.10", "1.00", 10, 10)),
         ("z", month_reading(9000, 900, "4.00", "4.10", 90, 90))],
        [("a", month_reading(2000, 200, "0.22", "1.12", 12, 12)),
         ("z", month_reading(9000, 900, "4.00", "4.10", 90, 90))])
    # z made no request in the task and a made 2.
    assert record["sent_requests"] == record["counted_requests"] == 2
    assert report["totals"]["cost_basis"] == "charged"
    # A model first seen in the task counts from zero.
    record, _ = driven_task(
        tmp_path / "second",
        [],
        [("a", month_reading(2000, 200, "0.22", "0.20", 2, 2))])
    assert record["sent_requests"] == 2


def test_benchmark_sent_requests_against_counted():
    for sent, known in ((2, True), (1, False), (3, False), (2.0, False)):
        task = dict(bench_task("a", "1.00", 2, 2, "0.30"), sent_requests=sent)
        found = benchmark_report.record_of_tasks([task]) is not None
        assert found is known, sent


def test_benchmark_the_per_model_line_of_an_estimate_only_model():
    text = benchmark_report.markdown(bench_report([bench_task("a", "1.00", 0, 2, "0")]))
    assert "- m: cost of record $1.00 (%s)." % ESTIMATE in text


def test_backtest_a_stand_in_or_partly_estimated_case_with_no_requests_is_not_known():
    nothing = {"counted_requests": 0, "provider_charge_requests": 0,
               "provider_charge_floor_usd": None}
    for cost in ("0", "0.3"):
        row = dict(nothing, cost_usd=cost, priced_as=kb.PRICED_DEAREST, charged=True)
        assert kb.runs_record([row]) is None
    ten_of_thirteen = {"cost_usd": "1", "counted_requests": 13, "provider_charge_requests": 10,
                       "provider_charge_floor_usd": "0.5", "priced_as": kb.PRICED_PARTLY}
    assert kb.runs_record([ten_of_thirteen]) is None
    assert kb.runs_record([dict(ten_of_thirteen, priced_as=None)]).basis == "partly charged"


def test_charged_more_than_requests_beside_an_uncharged_row_is_not_known():
    over = bench_task("a", "1.00", 3, 2, "0.30")
    plain = bench_task("b", "1.00", 0, 2, "0")
    assert benchmark_report.record_of_tasks([over, plain]) is None
    assert benchmark_report.record_of_tasks([plain]) is not None
    case_over = dict(CHARGED_RUNS, cost_usd="1", provider_charge_requests=3)
    case_plain = dict(ESTIMATED_RUNS, cost_usd="1")
    assert kb.runs_record([case_over, case_plain]) is None
    assert kb.runs_record([case_plain]) is not None


def test_an_estimate_with_no_request_is_not_known_alone_or_in_a_sum():
    nothing = bench_task("a", "1.00", 0, 0, "0")
    good = bench_task("b", "1.00", 2, 2, "0.30")
    assert benchmark_report.record_of_tasks([nothing]) is None
    assert benchmark_report.record_of_tasks([good, nothing]) is None
    free = bench_task("c", "0", 0, 0, "0")  # zero cost, zero requests: as before
    assert benchmark_report.record_of_tasks([free]) is not None
    assert benchmark_report.record_of_tasks([good, free]).basis == "charged"
    row = dict(ESTIMATED_RUNS, cost_usd="1", counted_requests=0)
    assert kb.runs_record([row]) is None
    assert kb.runs_record([dict(CHARGED_RUNS, cost_usd="1"), row]) is None
    assert kb.runs_record([dict(ESTIMATED_RUNS, cost_usd="0", counted_requests=0)]) is not None


def test_backtest_write_results_falls_back_to_the_unchanged_document(tmp_path, monkeypatch):
    document, _ = backtest(CHARGED_RUNS, CHARGED_RUNS)
    monkeypatch.setattr(kb, "with_cost_of_record", lambda d: 1 / 0)
    kb.write_results(tmp_path, document)
    assert json.loads((tmp_path / "results.json").read_text()) == document
    assert (tmp_path / "report.md").exists()


def test_backtest_a_job_stopped_before_its_first_case_has_no_extra_blank_line():
    document, _ = backtest(CHARGED_RUNS, CHARGED_RUNS)
    document["runs"] = []
    text = kb.build_report([document])
    assert "\n\n\n" not in text
    assert "\n\n## Cost by kind" in text and "Cost of record, " not in text
