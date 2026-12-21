"""A run's total limit also counts what the key behind its models spent (KM-01 to KM-14).

Cases: tests/unit/key-movement-cases.md. No provider is contacted: readings are made up.
The old rules are kept below as ``old_*`` (copied from main at e68115f) and are the oracle
for "a run may stop earlier than before, never later".
"""

import json
import random
import sys
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest

from components.cli import (
    benchmark_report,
    benchmark_run,
    cost_reading,
    key_movement,
    keeplane,
    knowledge_backtest,
    provider_charge,
)
from tests.real_tasks import live_setup

ROOT = Path(__file__).resolve().parents[2]
FAKE = ROOT / "tests/real_tasks/fake_keeplane.py"
A, B = "a" * 16, "b" * 16
D = Decimal


def reading(key=A, usd="1", at="2026-12-21T01:00:00+00:00"):
    return cost_reading.parse(json.dumps(
        {"key_id": key, "usage_usd": str(usd), "limit_usd": None, "taken_at": at}))


@pytest.fixture(autouse=True)
def comparison_built(request, monkeypatch):
    """The comparison is shipped switched off; its rule is tested with the switch on, and
    the shipped setting by the tests with ``shipped`` in their name."""
    monkeypatch.setattr(key_movement, "COMPARISON_BUILT", "shipped" not in request.node.name)


# ---- the old rules (main at e68115f) -----------------------------------------------------


def old_limit_stop(spent, limit):
    if limit is not None and spent >= limit:
        return "Stopped: the limit of %s was reached (the cost counted for the limit %s)." % (
            benchmark_report.dollars(limit), benchmark_report.dollars(spent))
    return None


def old_hold_stop(case, total, held, rule, limit):
    if total + held > limit:
        return (
            f"Stopped before PR #{case['pr']}: the cost counted for the limit "
            f"{knowledge_backtest.dollars(total)} plus {knowledge_backtest.dollars(held)} "
            f"held back for the next case ({rule}) would pass the spending limit "
            f"{knowledge_backtest.dollars(limit)}."
        )
    return None


def old_projection_stop(spent, case, case_count, done, limit):
    left = case_count - done
    if left <= 0 or done <= 0:
        return None
    mean_cost = spent / done
    projected = spent + mean_cost * left
    if projected <= limit:
        return None
    dollars = knowledge_backtest.dollars
    return (
        f"Stopped after PR #{case['pr']}: can't finish inside the limit. "
        f"{dollars(spent)} spent over {done} cases is {dollars(mean_cost)} a case, "
        f"so the {left} cases left would bring it to {dollars(projected)}, over "
        f"the spending limit {dollars(limit)}."
    )


# ---- generated sequences ----------------------------------------------------------------

KINDS = ("zero", "lagging", "failing", "decreasing", "others", "two_keys", "replaced", "none")


def sequence(rng, kind):
    """``(own costs, per-check readings)``: a start check, then one after each case. Each
    check is ``{model: RunReading or None}`` for models ``m1`` and ``m2``."""
    steps = rng.randint(2, 9)
    costs = [D(rng.randint(0, 400)) / D(1000) for _ in range(steps)]
    key_usd = D(rng.randint(0, 5))
    checks = []

    def both(usd, key=A, other=None):
        return {"m1": reading(key, usd), "m2": reading(other or key, usd)}

    checks.append({"none": {"m1": None, "m2": None}}.get(kind, both(key_usd)))
    other_key = D(rng.randint(0, 5))
    for i in range(steps):
        own = costs[i]
        if kind == "zero":
            usd = key_usd
        elif kind == "lagging":
            usd = key_usd + sum(costs[: max(i - 1, 0)], D(0))
        elif kind == "decreasing":
            usd = max(key_usd - D(i), D(0))
        elif kind == "others":
            usd = key_usd + sum(costs[: i + 1], D(0)) + D(rng.randint(0, 300)) / D(100)
        else:
            usd = key_usd + sum(costs[: i + 1], D(0))
        check = both(usd)
        if kind == "failing" and rng.random() < 0.5:
            check = {"m1": None, "m2": None}
        if kind == "two_keys":
            check = {"m1": reading(A, usd), "m2": reading(B, other_key + own * (i + 1))}
        if kind == "replaced" and i >= steps // 2:
            check = both(usd, key="c" * 16)
        checks.append(check)
    if kind == "two_keys":
        checks[0] = {"m1": reading(A, key_usd), "m2": reading(B, other_key)}
    return costs, checks


@pytest.mark.parametrize("kind", KINDS)
def test_km_01_the_benchmark_total_stops_at_the_same_case_or_earlier(kind):
    rng = random.Random(kind)
    earlier = 0
    for _ in range(300):
        costs, checks = sequence(rng, kind)
        limit = D(rng.randint(1, 800)) / D(100)
        watch = key_movement.Watch()
        watch.check(checks[0])
        spent, old_at, new_at = D(0), None, None
        old_text = new_text = None
        for i, cost in enumerate(costs):
            spent += cost
            watch.check(checks[i + 1])
            if old_at is None and old_limit_stop(spent, limit):
                old_at, old_text = i, old_limit_stop(spent, limit)
            text = benchmark_run.limit_stop(spent, limit, watch)
            if new_at is None and text:
                new_at, new_text = i, text
            if old_at is not None and new_at is not None:
                break
        inf = 10 ** 6
        assert (new_at if new_at is not None else inf) <= (old_at if old_at is not None else inf)
        if old_at is not None and new_at == old_at:
            assert new_text == old_text  # today's line, byte for byte
        if new_at is not None and (old_at is None or new_at < old_at):
            earlier += 1
            assert "key's own usage" in new_text and new_text != old_text
        if kind in ("zero", "none"):
            assert new_at == old_at
    if kind == "others":
        assert earlier > 0


@pytest.mark.parametrize("kind", KINDS)
def test_km_02_the_backtest_holds_and_projection_stop_at_the_same_case_or_earlier(kind):
    rng = random.Random("bt" + kind)
    case_of = lambda n: {"pr": n}
    for _ in range(300):
        costs, checks = sequence(rng, kind)
        limit = D(rng.randint(1, 800)) / D(100)
        held = D(rng.randint(0, 100)) / D(100)
        watch = key_movement.Watch()
        watch.check(checks[0])
        spent, old_at, new_at = D(0), None, None
        total_cases = len(costs) + 2
        for i, cost in enumerate(costs):
            # Before case i: the hold check; after it: the projection check.
            old = old_hold_stop(case_of(i), spent, held, "rule", limit)
            new = knowledge_backtest.hold_stop(
                case_of(i), spent, held, "rule", limit, watch.movement())
            if old is not None:
                assert new == old
            if old is None and new is not None:
                assert "key's own usage" in new
            if (old or new) and old_at is None and new_at is None:
                old_at = i if old else None
                new_at = i if new else None
                break
            spent += cost
            watch.check(checks[i + 1])
            runs = [{"pr": j, "cost_usd": str(spent / (i + 1))} for j in range(i + 1)]
            old = old_projection_stop(
                knowledge_backtest.spent(runs), case_of(i), total_cases, i + 1, limit)
            new = knowledge_backtest.projection_stop(
                runs, case_of(i), total_cases, i + 1, limit, watch.movement())
            if old is not None:
                assert new == old
            if (old or new) and old_at is None and new_at is None:
                old_at = i if old else None
                new_at = i if new else None
                break
        inf = 10 ** 6
        assert (new_at if new_at is not None else inf) <= (old_at if old_at is not None else inf)


def test_km_03_with_no_reading_every_output_is_todays():
    for readings in ({"m1": None}, {}):
        watch = key_movement.Watch()
        watch.check(readings)
        watch.check(readings)
        assert watch.movement() is None and watch.summary() is None
        assert benchmark_run.limit_stop(D("1.5"), D("1"), watch) == old_limit_stop(
            D("1.5"), D("1"))
        assert benchmark_run.limit_stop(D("0.5"), D("1"), watch) is None
    assert provider_charge.counted_total(D("2"), None) == D("2")
    assert provider_charge.counted_total(None, D("5")) is None
    assert provider_charge.counted_total(D("2"), "not a number") == D("2")
    assert provider_charge.counted_total(D("2"), D("3")) == D("3")
    assert provider_charge.counted_total(D("2"), D("1")) == D("2")
    assert provider_charge.larger("1", "2") == D("2")  # larger itself is unchanged


# ---- the readings ---------------------------------------------------------------------------


def test_km_04_two_models_on_one_key_count_once_and_two_keys_add():
    watch = key_movement.Watch()
    watch.check({"m1": reading(A, 1), "m2": reading(A, 1)})
    watch.check({"m1": reading(A, "1.5"), "m2": reading(A, "1.5")})
    assert watch.movement() == D("0.5")
    watch = key_movement.Watch()
    watch.check({"m1": reading(A, 1), "m2": reading(B, 10)})
    watch.check({"m1": reading(A, "1.5"), "m2": reading(B, "10.25")})
    assert watch.movement() == D("0.75")


def test_km_05_a_key_never_counts_below_zero():
    watch = key_movement.Watch()
    watch.check({"m1": reading(A, 5), "m2": reading(B, 5)})
    watch.check({"m1": reading(A, 4), "m2": reading(B, 7)})
    assert watch.movement() == D("2")


def test_km_06_a_failed_reading_is_noted_once_and_never_stops_the_run():
    watch = key_movement.Watch()
    watch.check({"m1": reading(A, 1)})
    for _ in range(3):
        watch.check({"m1": None})
    assert watch.movement() is None and len(watch.notes) == 1
    watch.check({"m1": reading(A, 3)})
    assert watch.movement() == D("2")


def test_km_07_a_changed_key_gives_no_reading_from_then_on_and_a_start_that_fails_too():
    watch = key_movement.Watch()
    watch.check({"m1": reading(A, 1)})
    watch.check({"m1": reading("c" * 16, 100)})
    watch.check({"m1": reading(A, 100)})
    assert watch.movement() is None and "changed during the run" in " ".join(watch.notes)
    watch = key_movement.Watch()
    watch.check({"m1": None})
    watch.check({"m1": reading(A, 100)})
    assert watch.movement() is None and "start" in " ".join(watch.notes)


def test_km_08_a_handed_in_start_is_used_and_a_replaced_key_is_not_counted():
    watch = key_movement.Watch({A: D("0.5")})
    watch.check({"m1": reading(A, 2)})
    assert watch.movement() == D("1.5")
    watch.check({"m1": reading(A, "2.25")})
    assert watch.movement() == D("1.75")
    assert watch.summary()["start"][0] == {"key_id": A, "usd": "0.5", "taken_at": None}
    watch = key_movement.Watch({B: D(1)})
    watch.check({"m1": reading(A, 2)})
    watch.check({"m1": reading(A, 9)})
    assert watch.movement() is None and "replaced" in " ".join(watch.notes)
    assert len(watch.notes) == 1
    # Noted in the results too, though no key was counted.
    shown = watch.summary()
    assert shown["start"] == [] and shown["movement_usd"] is None and shown["notes"] == watch.notes


def test_km_09_a_repeated_taken_at_is_used_as_it_is():
    same = "2026-12-21T01:00:00+00:00"
    watch = key_movement.Watch()
    watch.check({"m1": cost_reading.parse(json.dumps(
        {"key_id": A, "usage_usd": "1", "limit_usd": None, "taken_at": same}))})
    watch.check({"m1": cost_reading.parse(json.dumps(
        {"key_id": A, "usage_usd": "1.25", "limit_usd": None, "taken_at": same}))})
    assert watch.movement() == D("0.25")


@pytest.mark.parametrize("text,ok", [
    (A + "=1.25", True), (A + "=0", True), (B + "=12", True),
    ("=1", False), (A, False), (A + "=", False), (A + "=-1", False), (A + "=NaN", False),
    (A + "=1e3", False), ("short=1", False), ("A" * 16 + "=1", False), (A + "=1,5", False),
])
def test_km_10_the_start_option_is_parsed_and_bad_values_are_refused_plainly(text, ok):
    if ok:
        key_movement.parse_start(text)
    else:
        with pytest.raises(ValueError, match="--key-start takes"):
            key_movement.parse_start(text)
    assert key_movement.parse_starts(None) is None
    with pytest.raises(ValueError, match="twice"):
        key_movement.parse_starts([A + "=1", A + "=2"])


def test_km_10b_the_command_refuses_a_bad_key_start_with_status_two(capsys):
    argv = ["keeplane", "benchmark", "run", "--model", "m", "--key-start", "nonsense"]
    with mock.patch.object(sys, "argv", argv), pytest.raises(SystemExit) as stop:
        keeplane.main()
    assert stop.value.code == 2
    assert "--key-start takes" in capsys.readouterr().err
    argv = ["keeplane", "benchmark", "run", "--model", "m",
            "--key-start", A + "=1", "--key-start", A + "=2"]
    with mock.patch.object(sys, "argv", argv):
        assert keeplane.main() == 2
    assert "twice" in capsys.readouterr().err


def reading_command(monkeypatch, found, off=False, project=None):
    """Runs the `benchmark reading` command with the network replaced; returns the calls."""
    calls = []

    class Profile:
        def load(self):
            return SimpleNamespace(issuer="https://x.example.test", access_token="kpc_secret-1")

    class Opened:
        def __enter__(self):
            return Profile()

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(keeplane, "opened", lambda profile: Opened())
    monkeypatch.setattr(keeplane, "register", lambda *args: calls.append("POST project"))
    monkeypatch.setattr(keeplane, "repo_project", lambda *a, **k: (PROJECT, "name"))
    monkeypatch.setattr(
        keeplane.cost_reading, "lookup",
        lambda s, m, p: calls.append(("GET reading", m, p)) or (found, off))
    return calls


PROJECT = "11111111-1111-4111-8111-111111111111"


def test_km_10c_the_reading_command_prints_only_the_routes_fields(capsys, monkeypatch):
    calls = reading_command(monkeypatch, reading(A, "1.5"))
    args = SimpleNamespace(profile=None, model="m1", project=None)
    assert keeplane.benchmark_reading(args) == 0
    out = capsys.readouterr().out
    assert out.splitlines()[0] == "project_id=" + PROJECT
    assert json.loads(out.splitlines()[1]) == {
        "key_id": A, "usage_usd": "1.5", "limit_usd": None,
        "taken_at": "2026-12-21T01:00:00+00:00"}
    assert "kpc_secret" not in out
    assert key_movement.read_from_text(out).reading.usage_usd == D("1.5")
    assert calls == ["POST project", ("GET reading", "m1", PROJECT)]
    for junk in ("", "nope", "{}", "\n\n"):
        assert key_movement.read_from_text(junk) is None


def test_km_10d_with_the_project_named_the_command_makes_one_request_the_reading(
        capsys, monkeypatch):
    calls = reading_command(monkeypatch, reading(A, "1.5"))
    args = SimpleNamespace(profile=None, model="m1", project=PROJECT)
    assert keeplane.benchmark_reading(args) == 0
    assert calls == [("GET reading", "m1", PROJECT)]  # no POST of the project
    assert "project_id=" not in capsys.readouterr().out


def test_km_10e_the_exit_says_whether_the_server_has_no_reading_for_the_model(
        capsys, monkeypatch):
    args = SimpleNamespace(profile=None, model="m1", project=PROJECT)
    calls = reading_command(monkeypatch, None, off=True)
    assert keeplane.benchmark_reading(args) == 3
    assert calls == [("GET reading", "m1", PROJECT)]
    # A process's first ask with the setting off: one registration and one reading GET.
    first = SimpleNamespace(profile=None, model="m1", project=None)
    calls = reading_command(monkeypatch, None, off=True)
    assert keeplane.benchmark_reading(first) == 3
    assert calls == ["POST project", ("GET reading", "m1", PROJECT)]
    capsys.readouterr()
    reading_command(monkeypatch, None, off=False)
    assert keeplane.benchmark_reading(args) == 1
    assert capsys.readouterr().out == ""


def test_km_10f_lookup_tells_a_404_from_any_other_failure():
    for status, off in ((404, True), (503, False), (None, False), (400, False)):
        def refuse(*a, **k):
            raise cost_reading.server_connection.ConnectionError("x", status)

        with mock.patch.object(cost_reading.server_connection, "request", refuse):
            assert cost_reading.lookup(SimpleNamespace(issuer="i", access_token="t"), "m", PROJECT) == (None, off)
            assert cost_reading.read(SimpleNamespace(issuer="i", access_token="t"), "m", PROJECT) is None


# ---- the report -----------------------------------------------------------------------------


@pytest.mark.parametrize("record,moved,line", [
    ("1.00", "1.00", False), ("1.00", "1.05", False), ("1.00", "1.0526", False),
    ("1.00", "1.06", True), ("1.00", "0.50", False), ("0.00", "0.01", False),
    ("0.00", "0.0101", True), ("10", "10.50", False), ("10", "10.60", True),
    (None, "5", False),
])
def test_km_11_the_unexplained_line_only_above_the_threshold(record, moved, line):
    if record is None:
        comparison = key_movement.not_compared("a cost is not known")
    else:
        comparison = key_movement.Comparison(D(moved) - D(record), None, D(moved), D(record))
    found = key_movement.unexplained_line(comparison, benchmark_report.dollars)
    assert (found is not None) is line
    if line:
        assert found.startswith("The key's own usage moved $")
        assert found.endswith("more than this run's requests explain.")


def test_km_12_the_benchmark_run_stops_on_the_key_and_reports_it(tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_KEEPLANE_STATE", str(tmp_path / "state.json"))
    monkeypatch.delenv("FAKE_KEEPLANE_MODE", raising=False)
    tasks = ["fix-chunk-bug", "leaderboard-top", "roman-numerals"]

    def drive(readings=None, **given):
        if readings is not None:
            monkeypatch.setenv("FAKE_KEEPLANE_READINGS", readings)
        else:
            monkeypatch.delenv("FAKE_KEEPLANE_READINGS", raising=False)
        (tmp_path / "state.json.readings").unlink(missing_ok=True)
        (tmp_path / "state.json").unlink(missing_ok=True)
        return benchmark_run.run(benchmark_run.Options(
            model="claude-sonnet-5-5", turn_command=[sys.executable, str(FAKE)],
            keep_privileges=True, timeout=60, **{"tasks": tasks, "max_usd": D("0.05"), **given}))

    plain, plain_status = drive(None)
    assert [t["task"] for t in plain["tasks"]] == tasks and plain_status == 0
    assert "key_usage" not in plain  # no reading: the report is as it was
    # The key moves $0.06 while the run's own figure is $0.004 a task.
    report, status = drive(f"{A}=1.00,{A}=1.00,{A}=1.06,{A}=1.07")
    assert status == 2 and len(report["tasks"]) == 2
    assert report["stopped"].startswith("Stopped: The key's own usage since the run began")
    assert report["stopped"] != plain["stopped"]
    block = report["key_usage"]
    assert block["movement_usd"] == "0.06"
    assert block["start"][0]["usd"] == "1.00" and block["end"][0]["usd"] == "1.06"
    assert set(block["start"][0]) == {"key_id", "usd", "taken_at"}
    assert "The key's own usage moved $0.0600 during the run." in benchmark_report.markdown(report)
    json.dumps(report)
    # One task, whose cost of record is known: the unexplained part is kept and shown.
    one, _ = drive(f"{A}=1.00,{A}=1.20", tasks=["fix-chunk-bug"], max_usd=D("5"))
    assert one["key_usage"]["unexplained_usd"] == "0.196"
    assert ("The key's own usage moved $0.1960 more than this run's requests explain."
            in benchmark_report.markdown(one))
    # The same figures, but the key never moves: the run is the plain run, task for task.
    quiet, _ = drive(",".join(f"{A}=1.00" for _ in range(5)))
    assert [t["task"] for t in quiet["tasks"]] == tasks and quiet["stopped"] is None
    # A start handed in lowers the bar: the run began when the key was at $0.95.
    handed, status = drive(f"{A}=1.00,{A}=1.00,{A}=1.00", key_start={A: D("0.95")})
    assert status == 2 and len(handed["tasks"]) == 1
    assert handed["key_usage"]["start"][0] == {"key_id": A, "usd": "0.95", "taken_at": None}
    # A reading that fails after the start is noted once and the run is the plain run.
    failing, _ = drive(f"{A}=1.00,fail,fail,fail")
    assert [t["task"] for t in failing["tasks"]] == tasks
    assert sum("failed" in n for n in failing["key_usage"]["notes"]) == 1


def test_km_13_an_older_report_and_older_results_load_as_before():
    old = {"format": 1, "keeplane_version": "0", "model": "m", "provider_model": None, "pair": None,
           "suite": {"id": "s", "title": "S", "version": "1", "hash": "0" * 64},
           "planned_tasks": 0, "unpriced": False, "limit_usd": "2", "token_limit": None,
           "expected_cost_usd": None, "stopped": None, "tasks": [], "totals": {}}
    benchmark_report.finish(old, stopped=None)
    assert "key_usage" not in old
    assert not any("key's own usage" in line for line in benchmark_report.markdown(old).splitlines())
    none = key_movement.not_compared("x")
    assert key_movement.lines(None, none, benchmark_report.dollars) == []
    assert key_movement.lines({"junk": 1}, none, benchmark_report.dollars) == []
    assert key_movement.combine([None, {}, "x"]) is None
    document = {"model": "m", "base_commit": "c", "cases_sha256": "s", "timeout": 1,
                "max_case_usd": None, "runs": [], "conditions": [], "stopped": None}
    merged = knowledge_backtest.merge_documents([document, dict(document)])
    assert "key_usage" not in merged


def block(start, end, key=A, moved=None):
    if moved is None:
        moved = format(max(D(end[0]) - D(start[0]), D(0)), "f")
    return {"start": [{"key_id": key, "usd": start[0], "taken_at": start[1]}],
            "end": [{"key_id": key, "usd": end[0], "taken_at": end[1]}],
            "movement_usd": moved, "unexplained_usd": None, "notes": []}


def test_km_14_two_halves_show_the_whole_key_from_the_earliest_start_to_the_latest_end():
    first = block(("1.00", "2026-12-21T01:00:00+00:00"), ("1.40", "2026-12-21T01:30:00+00:00"))
    second = block(("1.10", "2026-12-21T01:01:00+00:00"), ("1.90", "2026-12-21T02:00:00+00:00"))
    merged = key_movement.combine([first, second])
    assert merged["movement_usd"] == "0.90"
    figure = key_movement.Comparison(D("0.40"), None, D("0.90"), D("0.50"))
    lines = key_movement.lines(merged, figure, benchmark_report.dollars, whole_key=True)
    assert lines[0] == ("The key's own usage moved $0.9000 during the run "
                        "(the whole key, including other runs on it).")
    assert lines[1].startswith("The key's own usage moved $0.4000 more than")
    assert lines[1].endswith("including other runs on it.")
    # Two keys are added; a malformed block is left out.
    other = block(("5", "2026-12-21T01:00:00+00:00"), ("6", "2026-12-21T02:00:00+00:00"), key=B)
    assert key_movement.combine([first, second, other, {"start": 1}])["movement_usd"] == "1.90"


def case_run(pr, condition, cost):
    return {"pr": pr, "condition": condition, "cost_usd": cost, "new_tokens": 1000,
            "input_tokens": 1000, "output_tokens": 0, "cache_write_tokens": 0,
            "cache_read_tokens": 0, "provider_charge_usd": None, "requests": 1,
            "counted_requests": 1, "provider_charge_requests": 0, "files": [], "f1": 0.0,
            "recall": 0.0, "precision": 0.0, "exit_status": 0, "questions": {}, "parsed": False,
            "seconds": 1.0, "knowledge_calls": 0, "models": ["m"], "cost_parts": None,
            "cost_note": None, "trimmed_results": 0, "trimmed_chars": 0}


def half(conditions, runs, key_usage=None, **extra):
    base = {"model": "m", "base_commit": "c", "cases_sha256": "s", "timeout": 1,
            "max_case_usd": None, "case_count": 1, "stopped": None, "cases": [],
            "price_list_date": "2026-11-09", "rates": {}}
    return {**base, "conditions": conditions, "runs": runs,
            **({"key_usage": key_usage} if key_usage else {}), **extra}


def report_of(tmp_path, documents, baseline_run=None):
    import argparse

    files = []
    for number, doc in enumerate(documents):
        (tmp_path / f"{number}.json").write_text(json.dumps(doc))
        files.append(str(tmp_path / f"{number}.json"))
    options = knowledge_backtest.with_defaults(argparse.Namespace(
        report=files, out=str(tmp_path / "out"), baseline_run=baseline_run))
    text = knowledge_backtest.run_report(options)
    kept = json.loads((tmp_path / "out/results.json").read_text()).get("key_usage")
    return text, kept


WITH = [case_run(n, "with", "0.10") for n in (7, 6, 3)]  # $0.30
KEPT = [case_run(n, "without", "0.30") for n in (7, 6, 3)]  # $0.90, from an earlier run
T0, T1 = "2026-12-21T01:00:00+00:00", "2026-12-21T01:03:00+00:00"


@pytest.mark.parametrize("end,unexplained,shown", [
    ("3.00", "1.70", "$1.7000"), ("2.10", "0.80", "$0.8000")])
def test_km_14b_a_kept_half_adds_neither_readings_nor_cost(tmp_path, end, unexplained, shown):
    kept = half(["without"], KEPT, block(("0.10", T0), ("1.00", T1)))
    fresh = half(["with"], WITH, block(("1.00", T0), (end, T1)))
    text, stored = report_of(tmp_path, [fresh, kept], baseline_run="123")
    assert stored["unexplained_usd"] == unexplained
    assert stored["movement_usd"] == format(D(end) - D("1.00"), ".2f")
    assert f"The key's own usage moved {shown} more than this run's requests explain" in text
    assert "(the whole key, including other runs on it)" in text
    # The order of the files does not matter.
    text, stored = report_of(tmp_path, [kept, fresh], baseline_run="123")
    assert stored["unexplained_usd"] == unexplained


def build_row():
    return case_run(0, "with", "0.40")


@pytest.mark.parametrize("before_build,unexplained", [(True, "1.30"), (False, None)])
def test_km_14c_the_build_is_compared_only_when_a_reading_came_before_it(
        tmp_path, before_build, unexplained):
    usage = block(("1.00", T0), ("3.00", T1))
    if before_build:
        usage["before_build"] = True
    fresh = half(["with"], WITH, usage, build=build_row())
    text, stored = report_of(tmp_path, [fresh])
    assert stored["unexplained_usd"] == unexplained
    assert ("more than this run's requests explain" in text) is before_build
    assert ("the knowledge base build has no reading at its start" in text) is not before_build
    assert (stored["not_compared_reason"] is None) is before_build


def test_km_14d_two_fresh_halves_on_one_key_are_compared_with_both_halves_and_the_build(tmp_path):
    first = block(("1.00", T0), ("2.50", T1))
    first["before_build"] = True
    one = half(["with"], WITH, first, build=build_row())
    two = half(["without"], KEPT, block(("1.20", "2026-12-21T01:01:00+00:00"),
                                        ("4.00", "2026-12-21T02:00:00+00:00")))
    text, stored = report_of(tmp_path, [one, two])
    # Window: earliest start $1.00 to latest end $4.00. Record: $0.30 + $0.90 + the $0.40 build.
    assert stored["movement_usd"] == "3.00" and stored["unexplained_usd"] == "1.40"
    assert "$1.4000 more than this run's requests explain" in text
    assert stored["before_build"] is True
    # With no reading before the build, the build has no start: not compared.
    first.pop("before_build")
    text, stored = report_of(tmp_path, [one, two])
    assert stored["unexplained_usd"] is None
    assert "has no reading at its start" in text and "more than this run" not in text


def test_km_14e_a_negative_figure_is_kept_as_it_is_and_never_shown_as_moved_more(tmp_path):
    fresh = half(["with"], WITH, block(("1.00", T0), ("1.10", T1)))
    text, stored = report_of(tmp_path, [fresh])
    assert stored["unexplained_usd"] == "-0.20"
    assert "more than this run's requests explain" not in text
    assert "The key's own usage moved $0.1000 during the run" in text


def test_km_15_two_halves_on_one_key_keep_their_own_holds_and_only_the_total_can_stop():
    rows = [{"pr": 1, "cost_usd": "0.10", "condition": "with"},
            {"pr": 2, "cost_usd": "0.20", "condition": "with"}]
    holds = knowledge_backtest.room_for_next(rows, D("0.5"), 1)
    # The other half spends on the same key: this half's movement is far above its own figure.
    watch = key_movement.Watch()
    watch.check({"m": reading(A, 1)})
    watch.check({"m": reading(A, 9)})
    assert knowledge_backtest.room_for_next(rows, D("0.5"), 1) == holds  # no movement in it
    assert "movement" not in knowledge_backtest.room_for_next.__code__.co_varnames
    stop = knowledge_backtest.hold_stop({"pr": 3}, D("0.30"), holds[0], holds[1], D("5"),
                                        watch.movement())
    assert stop and "the key's own usage" in stop and "though this run's own requests came to $0.3000" in stop
    assert knowledge_backtest.hold_stop({"pr": 3}, D("0.30"), holds[0], holds[1], D("5"), D(0)) is None


def test_km_15b_the_key_branch_of_the_hold_keeps_the_held_back_money():
    held = D("2")
    case = {"pr": 3}
    # Counted $3.50 plus $2 held back passes $5; $2.90 plus $2 does not.
    stop = knowledge_backtest.hold_stop(case, D("0.30"), held, "rule", D("5"), D("3.50"))
    assert stop and "($3.5000) plus $2.0000 held back" in stop
    assert knowledge_backtest.hold_stop(case, D("0.30"), held, "rule", D("5"), D("2.90")) is None
    # Exactly the limit is not a pass (the old rule is "more than").
    assert knowledge_backtest.hold_stop(case, D("0.30"), held, "rule", D("5"), D("3")) is None


def test_km_15c_the_benchmark_stop_sentence_shows_the_keys_figure_and_the_runs_own():
    watch = key_movement.Watch()
    watch.check({"m1": reading(A, "1.00")})
    watch.check({"m1": reading(A, "1.06")})
    text = benchmark_run.limit_stop(D("0.008"), D("0.05"), watch)
    assert text == (
        "Stopped: The key's own usage since the run began ($0.0600) reached the limit of "
        "$0.0500, though the run's own requests came to $0.0080.")


def test_km_15d_a_start_that_failed_is_still_a_start_check_and_the_model_is_not_asked_again():
    watch = key_movement.Watch()
    watch.check({"m1": None})
    assert watch.started is True and "m1" in watch.lost
    asked = []
    asker = SimpleNamespace(off=set(), ask=lambda m, cwd: asked.append(m))
    watch.take(["m1"], asker, "/x")
    assert asked == []



# ---- the workflow's setting request ---------------------------------------------------------


def test_km_16_the_setup_turns_the_reading_on_in_a_request_of_its_own(tmp_path):
    sent = []

    class Admin:
        def fetch(self, path, payload=None, method=None):
            sent.append((path, payload, method))
            return (201, {"id": "c-1"}, None) if path == "/api/connections" else (200, {}, None)

    key = tmp_path / "key"
    key.write_text("sk-test-0123456789\n")
    options = SimpleNamespace(connection_key_file=key, connection_url="https://openrouter.ai/api/v1",
                              state=tmp_path / "state.json")
    state = {"models": [], "users": [], "pairs": [], "connection_names": []}
    live_setup.add_connection(Admin(), options, state, [
        {"name": "ergo", "model": "amazon/ergo-1.0", "rates": {"input": "1", "output": "2"}}])
    assert sent[-1] == ("/api/connections/c-1", {"usage_reading": {
        "path": "/api/v1/key", "usage_field": "data.usage", "limit_field": "data.limit",
        "shown_to": "runs"}}, "PATCH")
    assert [p for p, _, _ in sent].count("/api/connections/c-1") == 1  # one request, alone
    assert set(sent[-1][1]) == {"usage_reading"}


@pytest.mark.parametrize("answer", ["400", "503", "error"])
def test_km_17_a_reading_that_cannot_be_turned_on_never_fails_the_setup(answer, capsys):
    class Admin:
        def fetch(self, path, payload=None, method=None):
            if answer == "error":
                raise RuntimeError("secret sk-test-0123456789")
            return int(answer), {"error": "secret sk-test-0123456789"}, None

    options = SimpleNamespace(connection_url="https://openrouter.ai/api/v1")
    assert live_setup.turn_reading_on(Admin(), options, "c-1") is False
    shown = capsys.readouterr()
    assert "sk-test" not in shown.out + shown.err and "without it" in shown.err


def test_km_18_the_workflows_hand_in_a_start_only_from_a_reading_taken_before_the_build():
    text = (ROOT / ".github/workflows/benchmark.yml").read_text()
    assert "--key-start" not in text and "usage_reading" not in text
    text = (ROOT / ".github/workflows/knowledge-backtest.yml").read_text()
    assert "usage_reading" not in text  # the setting is sent by the setup, not by a step
    assert text.count("--key-start") == 1 and text.count("--key-reading") == 1
    assert text.index("--key-reading") < text.index("knowledge build --commit")
    # The start file: its first line only, a whole-line match, passed as one quoted word.
    assert 'first="$(head -n 1 /root/inputs/key-start.txt)"' in text
    assert 'grep -Exq "[0-9a-f]{16}=[0-9]+(\\.[0-9]+)?"' in text
    assert 'set -- --key-start "$first" --start-before-build' in text and '"$@"' in text
    assert "$start" not in text
    assert text.index("knowledge build --commit") < text.index("--key-start")
    assert live_setup.reading_setting("https://openrouter.ai/api/v1/")["path"] == "/api/v1/key"
    assert live_setup.reading_setting("https://example.test")["path"] == "/key"


def reading_requests(log):
    """The `benchmark reading` calls a run made, as ``(has the project named)`` flags."""
    if not Path(log).is_file():
        return []
    return ["--project" in json.loads(line) for line in Path(log).read_text().splitlines()]


@pytest.mark.parametrize("readings,asked", [
    # The setting off: one request per watched model, at the start, and no more.
    # (the one call without the project is one registration and one reading GET)
    ("off", [False]),
    # Reading on: the start works out the project once; every later check is the one GET.
    (f"{A}=1.00,{A}=1.00,{A}=1.00,{A}=1.00", [False, True, True, True]),
    # The key changes after the first task: asked once more, then never again.
    (f"{A}=1.00,{B}=1.00,{B}=1.00,{B}=1.00", [False, True]),
    # The start failed: the model is lost, no further request.
    ("fail,fail,fail,fail", [False]),
    # A failed check later on is asked again (it may have been an outage).
    (f"{A}=1.00,fail,{A}=1.00,{A}=1.00", [False, True, True, True]),
])
def test_km_19_a_benchmark_run_makes_exactly_the_requests_it_needs(
        tmp_path, monkeypatch, readings, asked):
    monkeypatch.setenv("FAKE_KEEPLANE_STATE", str(tmp_path / "state.json"))
    monkeypatch.setenv("FAKE_KEEPLANE_READINGS", readings)
    monkeypatch.setenv("FAKE_KEEPLANE_READING_LOG", str(tmp_path / "reading.log"))
    monkeypatch.delenv("FAKE_KEEPLANE_MODE", raising=False)
    report, _ = benchmark_run.run(benchmark_run.Options(
        model="claude-sonnet-5-5", turn_command=[sys.executable, str(FAKE)],
        keep_privileges=True, timeout=60, max_usd=D("5"),
        tasks=["fix-chunk-bug", "leaderboard-top", "roman-numerals"]))
    assert len(report["tasks"]) == 3
    assert reading_requests(tmp_path / "reading.log") == asked
    if readings == "off":
        assert "key_usage" not in report  # nothing is added to any output


def test_km_20_the_key_reading_mode_writes_a_start_in_the_form_of_the_option(tmp_path, monkeypatch):
    import argparse

    monkeypatch.setenv("FAKE_KEEPLANE_STATE", str(tmp_path / "state.json"))
    monkeypatch.setenv("FAKE_KEEPLANE_READINGS", f"{A}=1.25")
    out = tmp_path / "start.txt"
    options = knowledge_backtest.with_defaults(argparse.Namespace(
        key_reading=out, model="m", keeplane=f"{sys.executable} {FAKE}"))
    knowledge_backtest.run_key_reading(options)
    assert out.read_text() == f"{A}=1.25\n"
    key_movement.parse_start(out.read_text().strip())  # it is what --key-start takes
    out.unlink()
    knowledge_backtest.run_key_reading(options)  # no more readings: nothing written, no failure
    assert not out.exists()


def test_km_21_a_comparison_is_shown_only_when_every_half_that_sent_requests_was_read(tmp_path):
    read = block(("1.00", T0), ("3.00", T1))
    # A fresh pair where the half without has no readings at all: no figure, one plain line.
    text, stored = report_of(tmp_path, [
        half(["with"], WITH, read), half(["without"], KEPT)])
    assert stored["unexplained_usd"] is None
    assert ("The key's usage was not compared with this run's requests: the without half "
            "has no reading at its start.") in text
    assert "more than this run's requests explain" not in text
    assert "The key's own usage moved $2.0000 during the run" in text
    # A start handed in before the build, with every later reading lost: no end.
    lost = block(("1.00", T0), ("1.00", T1))
    lost["end"], lost["movement_usd"], lost["before_build"] = [], None, True
    text, stored = report_of(tmp_path, [
        half(["with"], WITH, lost, build=build_row()),
        half(["without"], KEPT, block(("1.00", T0), ("4.00", T1)))])
    assert stored["unexplained_usd"] is None
    assert "has no reading at its end" in text
    # The key changed in one half: it started on one key and ended on none of it.
    changed = block(("1.00", T0), ("2.00", T1))
    changed["end"][0]["key_id"] = B
    text, stored = report_of(tmp_path, [
        half(["with"], WITH, changed), half(["without"], KEPT, block(("1.00", T0), ("4.00", T1)))])
    assert stored["unexplained_usd"] is None and "was not compared" in text
    # With every half read, the figure is back; with no reading anywhere nothing is added.
    text, stored = report_of(tmp_path, [
        half(["with"], WITH, read), half(["without"], KEPT, block(("1.00", T0), ("2.00", T1)))])
    assert stored["unexplained_usd"] is not None and "was not compared" not in text
    text, stored = report_of(tmp_path, [half(["with"], WITH), half(["without"], KEPT)])
    assert stored is None and "not compared" not in text and "key's own usage" not in text


# ---- the comparison as one allow-list (KM-22 to KM-30) ----------------------------------

ROWS_BENCH = {"executor": "ex-model", "advisor": "ad-model"}


def row(key, usd, at):
    return {"key_id": key, "usd": usd, "taken_at": at}


def span(key, start, end, t0=T0, t1=T1):
    return {"start": [row(key, start, t0)], "end": [row(key, end, t1)]}


def sender(name="s", cost="0.50", requests=1, start=(), end=()):
    """A sender; no readings by default, ``None`` for readings that cannot be read."""
    return key_movement.Sender(
        name, None if cost is None else D(cost), requests,
        {} if start == () else start, {} if end == () else end)


def read(key, usd, at=T0):
    return key_movement.readings_of([row(key, usd, at)])


GOOD = dict(start=read(A, "1.00", T0), end=read(A, "2.00", T1))


def figures(found):
    return None if found.unexplained_usd is None else (
        found.unexplained_usd, found.movement_usd, found.sent_usd)


def test_km_22_compare_is_an_allow_list_in_one_place():
    # The shape: a figure, or no figure and one reason, never both.
    found = key_movement.compare([sender(cost="0.30", **GOOD)])
    assert figures(found) == (D("0.70"), D("1.00"), D("0.30")) and found.reason is None
    none = key_movement.compare([])
    assert none.unexplained_usd is None and none.reason and none.movement_usd is None
    with pytest.raises(ValueError):
        key_movement.Comparison(D(1), "a reason", D(2), D(1))
    with pytest.raises(ValueError):
        key_movement.Comparison(D(5), None, D(2), D(1))
    with pytest.raises(ValueError):
        key_movement.Comparison(None, None, None, None)
    # Something that is not a sender, or cannot be read, is never a figure.
    assert key_movement.compare([object()]).unexplained_usd is None
    assert key_movement.compare(None).unexplained_usd is None


def test_km_23_a_sender_that_sent_nothing_is_left_out_whole():
    nothing = sender("idle", cost="0", requests=0)  # no readings at all
    found = key_movement.compare([sender(cost="0.30", **GOOD), nothing])
    assert figures(found) == (D("0.70"), D("1.00"), D("0.30"))
    assert key_movement.compare([nothing]).unexplained_usd is None  # nobody sent anything
    # Any one of the three marks makes it a sender that needs readings.
    for odd in (sender(cost="0", requests=1), sender(cost="0.01", requests=0),
                sender(cost=None, requests=0), sender(cost="0", requests=None)):
        assert key_movement.compare([sender(cost="0.30", **GOOD), odd]).unexplained_usd is None


def test_km_24_the_checks_one_by_one():
    base = dict(cost="0.30", **GOOD)
    cases = {
        "empty start": (dict(base, start={}), "has no reading at its start"),
        "empty end": (dict(base, end={}), "has no reading at its end"),
        "unreadable start": (dict(base, start=None), "could not be read"),
        "unreadable end": (dict(base, end=None), "could not be read"),
        "other key at the end": (dict(base, end=read(B, "2.00", T1)), "for the key it started with"),
        "more keys at the end": (dict(base, end={**read(A, "2.00", T1), **read(B, "2", T1)}),
                                 "for the key it started with"),
        "end before start in time": (
            dict(base, end=read(A, "2.00", "2026-12-21T00:00:00+00:00")), "before its start"),
        "end below start": (dict(base, end=read(A, "0.50", T1)), "before its start"),
        "cost unknown": (dict(base, cost=None), "is not known"),
    }
    for label, (given, why) in cases.items():
        found = key_movement.compare([sender(**given)])
        assert found.unexplained_usd is None and why in found.reason, label
    # A start handed in has no time: it comes first, and is not above the end.
    handed = dict(base, start=key_movement.readings_of([row(A, "1.00", None)]))
    assert key_movement.compare([sender(**handed)]).unexplained_usd == D("0.70")
    dropped = dict(base, start=key_movement.readings_of([row(A, "2.50", None)]))
    assert key_movement.compare([sender(**dropped)]).unexplained_usd is None
    # A repeated reading (same time, same amount) is a movement of nothing, not a failure.
    same = dict(base, end=read(A, "1.00", T0))
    assert key_movement.compare([sender(**same)]).movement_usd == D("0")


def test_km_25_the_movement_is_over_exactly_the_keys_the_senders_used_once_each():
    one = sender("one", cost="0.30", start=read(A, "1.00", T0), end=read(A, "2.00", T1))
    two = sender("two", cost="0.20", start=read(A, "1.20", "2026-12-21T01:01:00+00:00"),
                 end=read(A, "3.00", "2026-12-21T02:00:00+00:00"))
    # One key once, from the earliest start to the latest end: 1.00 to 3.00.
    assert figures(key_movement.compare([one, two])) == (D("1.50"), D("2.00"), D("0.50"))
    # Two keys add.
    other = sender("other", cost="0.40", start=read(B, "5.00", T0), end=read(B, "5.60", T1))
    assert figures(key_movement.compare([one, other])) == (D("0.90"), D("1.60"), D("0.70"))
    # A key no sender used does not count, though a sender that sent nothing is on it.
    idle = sender("idle", cost="0", requests=0, start=read(C, "0", T0), end=read(C, "50", T1))
    assert figures(key_movement.compare([one, idle])) == (D("0.70"), D("1.00"), D("0.30"))


C = "c" * 16


def doc_half(condition, cost, key_usage=None, requests=1, **extra):
    rows = [dict(case_run(7, condition, cost), counted_requests=requests)] if cost else []
    return half([condition], rows, key_usage, **extra)


def bench_rows(models):
    """One task of a benchmark run: ``{model: cost}``."""
    total = sum((D(c) for c in models.values()), D(0))
    return [{
        "task": "t", "kind": "tests", "score": None, "passed": 1, "total": 1,
        "finished": True, "seconds": 1.0, "input_tokens": 10, "cache_write_tokens": 0,
        "cache_read_tokens": 0, "output_tokens": 5, "cost_usd": str(total), "cost_note": None,
        "cost_by_model": dict(models), "provider_charge_usd": None,
        "provider_charge_floor_usd": None, "provider_charge_requests": 0,
        "counted_requests": len(models),
        "charge_detail": {m: {"floor_usd": None, "charged": 0, "requests": 1} for m in models},
        "tool_calls": 1, "failed_tool_calls": 0, "not_run": None, "cost_capped_usd": None,
    }]


def bench_of(models, readings):
    """A benchmark report: ``readings`` is ``{model: (start rows, end rows)}``."""
    block = {"start": [], "end": [], "movement_usd": "0", "unexplained_usd": None,
             "not_compared_reason": None, "notes": [],
             "by_model": {m: {"start": a, "end": b} for m, (a, b) in readings.items()}}
    return {"tasks": bench_rows(models), "key_usage": block, "totals": {}}


# Each kind of sender has one scenario builder: the companion is a good sender on key A
# ($0.30 spent, key at $1.00 to $2.00); the target is the one under test ($0.50).
def scenario(kind, state):
    mine = span(B if state == "other key" else A, "5.00" if state == "other key" else "1.00",
                "5.60" if state == "other key" else "3.00")
    usage = {"no block": None, "empty start": {**mine, "start": []},
             "start without end": {**mine, "end": []},
             "key change": {**mine, "end": [row(B, "9.00", T1)]}}.get(state, mine)
    cost = "0.50"
    sent = state != "nothing sent"
    if kind == "half":
        target = doc_half("with", cost if sent else None, usage if sent else None)
        if state == "cost unknown" and sent:
            target["runs"][0].pop("cost_usd")
        companion = doc_half("without", "0.30", span(A, "1.00", "2.00"))
        return key_movement_of_documents([target, companion])
    if kind == "build":
        build = case_run(0, "with", "0.50" if sent else "0")
        if not sent:
            build["counted_requests"] = 0
        if state == "cost unknown":
            build.pop("cost_usd")
        usage = None if usage is None else {**usage, "before_build": True}
        target = doc_half("with", "0.20", usage, build=build)
        companion = doc_half("without", "0.30", span(A, "1.00", "2.00"))
        return key_movement_of_documents([target, companion])
    other = {"executor": "advisor", "advisor": "executor"}[kind]
    names = ROWS_BENCH
    reading = {names[other]: (span(A, "1.00", "2.00")["start"], span(A, "1.00", "2.00")["end"])}
    costs = {names[other]: "0.30"}
    if sent:
        costs[names[kind]] = cost
        if usage is not None:
            reading[names[kind]] = (usage["start"], usage["end"])
    report = bench_of(costs, reading)
    if state == "cost unknown":
        report["tasks"][0]["cost_by_model"].pop(names[kind])
        report["tasks"][0]["cost_usd"] = None
    return benchmark_report.key_comparison(report)


def key_movement_of_documents(documents):
    return knowledge_backtest.key_comparison(documents)


KINDS = ["half", "build", "executor", "advisor"]
STATES = {
    "ok": (D("1.20"), D("2.00"), D("0.80")),
    "other key": (D("0.80"), D("1.60"), D("0.80")),
    "nothing sent": (D("0.70"), D("1.00"), D("0.30")),
    "no block": None, "empty start": None, "start without end": None,
    "key change": None, "cost unknown": None,
}


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("state", list(STATES))
def test_km_26_every_kind_of_sender_in_every_state(kind, state):
    found = scenario(kind, state)
    expected = STATES[state]
    if kind == "build":
        # The half's $0.20 and the build's $0.50 are both sent on the target's key.
        expected = {"ok": (D("1.00"), D("2.00"), D("1.00")),
                    "other key": (D("0.60"), D("1.60"), D("1.00")),
                    "nothing sent": (D("1.50"), D("2.00"), D("0.50"))}.get(state, expected)
    assert figures(found) == expected, (kind, state, found.reason)
    if expected is None:
        assert found.reason and not found.reason.endswith(".")


def test_km_27_the_reviewers_benchmark_numbers_are_not_compared_when_a_model_is_unread():
    # Key A moved $0.06. The read model cost $0.032; the unread one cost $0.0088, or $0.05.
    span_a = span(A, "1.00", "1.06")
    for unread_cost in ("0.0088", "0.05"):
        for unread in ({}, {"ad-model": (span_a["start"], [])}):
            report = bench_of({"ex-model": "0.032", "ad-model": unread_cost},
                              {"ex-model": (span_a["start"], span_a["end"]), **unread})
            found = benchmark_report.key_comparison(report)
            assert found.unexplained_usd is None and "ad-model" in found.reason
            report["key_usage"]["movement_usd"] = "0.06"
            shown = dict(_bench_shell(), **report)
            benchmark_report.finish(shown, None)
            text = benchmark_report.markdown(shown)
            assert "The key's usage was not compared with this run's requests" in text
            assert "more than this run's requests explain" not in text
    # Both read: the figure is the movement less the two models' costs.
    both = bench_of({"ex-model": "0.032", "ad-model": "0.0088"},
                    {"ex-model": (span_a["start"], span_a["end"]),
                     "ad-model": (span_a["start"], span_a["end"])})
    assert figures(benchmark_report.key_comparison(both)) == (D("0.0192"), D("0.06"), D("0.0408"))
    # A task with no cost at all (usage unreadable) is never compared, whatever was read.
    broken = bench_of({"ex-model": "0.032"}, {"ex-model": (span_a["start"], span_a["end"])})
    broken["tasks"].append({"task": "u", "cost_usd": None, "cost_note": "tokens unavailable"})
    assert benchmark_report.key_comparison(broken).unexplained_usd is None
    # No task at all: nothing was sent.
    assert benchmark_report.key_comparison({"tasks": [], "key_usage": both["key_usage"]}
                                           ).unexplained_usd is None


def _bench_shell():
    return {"format": 1, "keeplane_version": "0", "model": "m", "provider_model": None,
            "pair": None, "suite": {"id": "s", "title": "S", "version": "1", "hash": "0" * 64},
            "planned_tasks": 0, "unpriced": False, "limit_usd": "2", "token_limit": None,
            "expected_cost_usd": None, "stopped": None, "tasks": [], "totals": {}}


SHAPES = {
    # halves5: the half with has a start before the build and no end; a kept-style half is read.
    "start only before the build": (
        [doc_half("with", "0.50", {**span(A, "0.50", "0.50", None, None), "end": [],
                                   "before_build": True}, build=build_row()),
         doc_half("without", "0.30", span(A, "1.00", "2.40"))]),
    # halves7: the half with sent nothing but its build did; the build has a start, no end.
    "build alone with a start": (
        [half(["with"], [], {"start": [row(C, "0.00", None)], "end": [], "before_build": True},
              build=build_row()),
         doc_half("without", "0.30", span(A, "1.00", "2.40"))]),
    # halves8: the build alone and the half with has no readings.
    "build alone with no readings": (
        [half(["with"], [], None, build=build_row()),
         doc_half("without", "0.30", span(A, "1.00", "2.40"))]),
    # halves9: every case of the half with is not run (it still sent requests), no readings.
    "rows marked not run": (
        [half(["with"], [dict(case_run(n, "with", "0.10"), not_run="refused")
                         for n in (7, 6, 3)], None),
         doc_half("without", "0.30", span(A, "0.10", "1.00"))]),
    # halves10: the half with has empty start and end lists.
    "empty readings": (
        [doc_half("with", "0.30", {"start": [], "end": []}),
         doc_half("without", "0.30", span(A, "1.00", "2.40"))]),
    # the build's half has no readings block, though a build was flagged elsewhere
    "a flagged build that is not recorded": (
        [doc_half("with", "0.30", {**span(A, "1.00", "2.00"), "before_build": True}),
         doc_half("without", "0.30", span(A, "1.00", "2.40"))]),
}


@pytest.mark.parametrize("name", list(SHAPES))
def test_km_28_the_halves_the_reviewer_built_are_not_compared(tmp_path, name):
    text, stored = report_of(tmp_path, SHAPES[name])
    assert stored is None or stored["unexplained_usd"] is None, name
    assert "more than this run's requests explain" not in text, name
    if stored is not None and stored.get("movement_usd") is not None:
        assert "was not compared with this run's requests" in text, name
        assert stored["not_compared_reason"], name


def test_km_29_a_kept_baseline_and_fresh_halves_on_two_keys(tmp_path):
    # The kept baseline still adds no readings and no cost (as in km_14b).
    for end, unexplained in (("3.00", "1.70"), ("2.10", "0.80")):
        kept = half(["without"], KEPT, block(("0.10", T0), ("1.00", T1)))
        fresh = half(["with"], WITH, block(("1.00", T0), (end, T1)))
        _, stored = report_of(tmp_path, [fresh, kept], baseline_run="123")
        assert stored["unexplained_usd"] == unexplained
    # Two fresh halves on two keys: $0.30 + $0.90 spent, $0.30 + $0.90 moved: no line.
    one = half(["with"], WITH, block(("1.00", T0), ("1.30", T1)))
    two = half(["without"], KEPT, block(("5.00", T0), ("5.90", T1), key=B))
    text, stored = report_of(tmp_path, [one, two])
    assert stored["movement_usd"] == "1.20" and stored["unexplained_usd"] == "0.00"
    assert "more than this run's requests explain" not in text
    assert "was not compared" not in text
    # A kept baseline that carries a build the run did not make is never compared.
    kept = half(["without"], KEPT, block(("0.10", T0), ("1.00", T1)), build=build_row())
    text, stored = report_of(tmp_path, [half(["with"], WITH, block(("1.00", T0), ("3.00", T1))),
                                        kept], baseline_run="123")
    assert stored["unexplained_usd"] is None
    # The order of the files never matters, and the build is placed with the half with.
    first = block(("1.00", T0), ("3.00", T1))
    first["before_build"] = True
    with_half = half(["with"], WITH, first, build=build_row())
    without = half(["without"], KEPT, block(("1.00", T0), ("3.00", T1)))
    a = report_of(tmp_path, [with_half, without])[1]["unexplained_usd"]
    moved = dict(without, build=with_half.pop("build"))
    with_half = half(["with"], WITH, first)
    assert a == report_of(tmp_path, [with_half, moved])[1]["unexplained_usd"]
    assert a is not None


def test_km_30_nothing_outside_compare_works_out_the_figure():
    import ast

    cli = ROOT / "components/cli"
    for name in ("key_movement", "benchmark_report", "benchmark_run", "knowledge_backtest"):
        source = (cli / f"{name}.py").read_text()
        tree = ast.parse(source)
        # The old routes are gone, and every place that names the figure goes through a
        # Comparison: it is never assigned from anything but ``stamp`` / ``compare``.
        defined = {n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}
        assert not defined & {"unexplained", "window_record", "not_compared_reason"}, name
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and any(
                    isinstance(t, ast.Subscript) and ast.unparse(t.slice) == "'unexplained_usd'"
                    for t in node.targets):
                inside = [f.name for f in ast.walk(tree) if isinstance(f, ast.FunctionDef)
                          and node in ast.walk(f)]
                assert name == "key_movement" and ("stamp" in inside or "summary" in inside), (
                    name, node.lineno)
    # In key_movement a subtraction of Decimals feeds the figure only inside compare.
    tree = ast.parse((cli / "key_movement.py").read_text())
    for func in (n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)):
        subs = [x for x in ast.walk(func) if isinstance(x, ast.BinOp) and isinstance(x.op, ast.Sub)]
        if func.name not in ("_compare", "movement", "combine", "__post_init__", "_before"):
            assert not subs, func.name
    # `lines`, `unexplained_line` and the stored figure refuse anything but a Comparison.
    for bare in ("1.00", D("1.00"), None, ("1", "2"), {"unexplained_usd": "1"}):
        with pytest.raises(TypeError):
            key_movement.lines({"movement_usd": "1"}, bare, benchmark_report.dollars)
        with pytest.raises(TypeError):
            key_movement.unexplained_line(bare, benchmark_report.dollars)
        with pytest.raises(TypeError):
            key_movement.stamp({}, bare)
    block_ = {}
    key_movement.stamp(block_, key_movement.compare([sender(cost="0.30", **GOOD)]))
    assert block_ == {"unexplained_usd": "0.70", "not_compared_reason": None}
    key_movement.stamp(block_, key_movement.compare([]))
    assert block_["unexplained_usd"] is None and block_["not_compared_reason"]
    # The report line for no figure.
    lines = key_movement.lines({"start": [], "movement_usd": "1.00"},
                               key_movement.not_compared("a cost is "
                               "not known"), benchmark_report.dollars)
    assert lines == ["The key's own usage moved $1.00 during the run.",
                     "The key's usage was not compared with this run's requests: "
                     "a cost is not known."]


def test_km_31_a_pair_run_stores_a_figure_with_both_models_read_and_none_with_one_unread(
        tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_KEEPLANE_STATE", str(tmp_path / "state.json"))
    monkeypatch.delenv("FAKE_KEEPLANE_MODE", raising=False)

    def drive(readings, **given):
        monkeypatch.setenv("FAKE_KEEPLANE_READINGS", readings)
        (tmp_path / "state.json.readings").unlink(missing_ok=True)
        (tmp_path / "state.json").unlink(missing_ok=True)
        return benchmark_run.run(benchmark_run.Options(
            model=None, pair="duo", turn_command=[sys.executable, str(FAKE)],
            keep_privileges=True, timeout=60,
            **{"tasks": ["fix-chunk-bug"], "max_usd": D("5"), **given}))[0]

    # Asked in order: the executor and the advisor at the start, and again after the task.
    both = drive(f"{A}=1.00,{A}=1.00,{A}=1.20,{A}=1.20")
    block = both["key_usage"]
    assert set(block["by_model"]) == {"claude-sonnet-5-5", "claude-opus-5"}
    # The key moved $0.20; the two models cost $0.004 and $0.0011 between them.
    assert block["movement_usd"] == "0.20" and block["unexplained_usd"] == "0.1949"
    assert block["not_compared_reason"] is None
    assert "moved $0.1949 more than this run's requests explain" in benchmark_report.markdown(both)
    # The advisor could not be read at the start: nothing is compared, and the reason says so.
    unread = drive(f"{A}=1.00,fail,{A}=1.20")
    block = unread["key_usage"]
    assert block["movement_usd"] == "0.20" and block["unexplained_usd"] is None
    assert block["not_compared_reason"] == "the model claude-opus-5 has no reading at its start"
    text = benchmark_report.markdown(unread)
    assert ("The key's usage was not compared with this run's requests: the model "
            "claude-opus-5 has no reading at its start.") in text
    assert "more than this run's requests explain" not in text
    # The key behind the advisor changes mid-run: its end is lost, so not compared.
    changed = drive(f"{A}=1.00,{A}=1.00,{A}=1.20,{B}=7.00")
    assert changed["key_usage"]["unexplained_usd"] is None
    assert "claude-opus-5" in changed["key_usage"]["not_compared_reason"]


HALVES11 = [
    # A start handed in (no time) of $0.50 in one half, $0.10 at T0 in the other: the key's
    # usage never goes down, so the lowest start and the highest end are the window.
    block(("0.50", None), ("1.00", T0)),
    block(("0.10", T0), ("2.10", T1)),
]


def test_km_32_a_key_never_goes_down_so_the_window_is_lowest_start_to_highest_end():
    merged = key_movement.combine(HALVES11)
    assert merged["movement_usd"] == "2.00"
    assert key_movement.combine(HALVES11[::-1])["movement_usd"] == "2.00"
    a = sender("a", cost="0.30", start=key_movement.readings_of(HALVES11[0]["start"]),
               end=key_movement.readings_of(HALVES11[0]["end"]))
    b = sender("b", cost="0.30", start=key_movement.readings_of(HALVES11[1]["start"]),
               end=key_movement.readings_of(HALVES11[1]["end"]))
    assert key_movement.compare([a, b]).movement_usd == D("2.00")
    # One reading on a key (a start, no end) gives no movement line.
    watch = key_movement.Watch()
    watch.check({"m": reading(A, 1)})
    assert watch.summary()["movement_usd"] is None
    lone = {"start": [row(A, "1.00", T0)], "end": [], "movement_usd": None, "notes": []}
    shown = key_movement.lines(lone, key_movement.not_compared("x"), benchmark_report.dollars)
    assert not any("moved" in line for line in shown)


def test_km_33_shipped_switched_off_no_output_carries_a_figure_or_the_comparison_lines(
        tmp_path, monkeypatch):
    assert key_movement.COMPARISON_BUILT is False
    found = key_movement.compare([sender(cost="0.30", **GOOD)])
    assert found.unexplained_usd is None and found.reason == key_movement.SWITCHED_OFF
    # A backtest report of halves that would be compared shows the movement and no more.
    for documents in ([half(["with"], WITH, block(("1.00", T0), ("3.00", T1)))],
                      [half(["with"], WITH, block(("1.00", T0), ("3.00", T1))),
                       half(["without"], KEPT, block(("1.00", T0), ("2.00", T1)))],
                      [half(["with"], WITH)], SHAPES["empty readings"]):
        text, stored = report_of(tmp_path, documents)
        assert "more than this run's requests explain" not in text
        assert "not compared" not in text
        if stored is not None:
            assert stored["unexplained_usd"] is None
            assert stored["not_compared_reason"] == key_movement.SWITCHED_OFF
    text, _ = report_of(tmp_path, [half(["with"], WITH, block(("1.00", T0), ("3.00", T1)))])
    assert "The key's own usage moved $2.0000 during the run" in text
    # A benchmark report with every model read.
    both = bench_of({"ex-model": "0.032", "ad-model": "0.0088"},
                    {m: (span(A, "1.00", "1.06")["start"], span(A, "1.00", "1.06")["end"])
                     for m in ("ex-model", "ad-model")})
    both["key_usage"]["movement_usd"] = "0.06"
    key_movement.stamp(both["key_usage"], benchmark_report.key_comparison(both))
    assert both["key_usage"]["unexplained_usd"] is None
    shown = dict(_bench_shell(), **both)
    benchmark_report.finish(shown, None)
    text = benchmark_report.markdown(shown)
    assert "moved $0.0600 during the run" in text
    assert "explain" not in text and "not compared" not in text
    # A pair run on the stand-in command stores no figure either.
    monkeypatch.setenv("FAKE_KEEPLANE_STATE", str(tmp_path / "state.json"))
    monkeypatch.setenv("FAKE_KEEPLANE_READINGS", f"{A}=1.00,{A}=1.00,{A}=1.20,{A}=1.20")
    report = benchmark_run.run(benchmark_run.Options(
        model=None, pair="duo", turn_command=[sys.executable, str(FAKE)], keep_privileges=True,
        timeout=60, tasks=["fix-chunk-bug"], max_usd=D("5")))[0]
    assert report["key_usage"]["unexplained_usd"] is None
    assert report["key_usage"]["not_compared_reason"] == key_movement.SWITCHED_OFF
    text = benchmark_report.markdown(report)
    assert "explain" not in text and "not compared" not in text
