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


# ---- the old rules (main at e68115f) -----------------------------------------------------


def old_limit_stop(spent, limit):
    if limit is not None and spent >= limit:
        return "Stopped: the limit of %s was reached (real cost %s)." % (
            benchmark_report.dollars(limit), benchmark_report.dollars(spent))
    return None


def old_hold_stop(case, total, held, rule, limit):
    if total + held > limit:
        return (
            f"Stopped before PR #{case['pr']}: the estimated cost "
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
    assert watch.summary(None)["start"][0] == {"key_id": A, "usd": "0.5", "taken_at": None}
    watch = key_movement.Watch({B: D(1)})
    watch.check({"m1": reading(A, 2)})
    watch.check({"m1": reading(A, 9)})
    assert watch.movement() is None and "replaced" in " ".join(watch.notes)
    assert len(watch.notes) == 1
    # Noted in the results too, though no key was counted.
    shown = watch.summary(None)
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
    block = {"movement_usd": moved}
    found = key_movement.unexplained_line(block, record, benchmark_report.dollars)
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
    assert key_movement.lines(None, "1", benchmark_report.dollars) == []
    assert key_movement.lines({"junk": 1}, "1", benchmark_report.dollars) == []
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
    lines = key_movement.lines(merged, "0.50", benchmark_report.dollars, whole_key=True)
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


@pytest.mark.parametrize("before_build,record,unexplained,outside", [
    (True, "0.70", "1.30", False), (False, "0.30", "1.70", True)])
def test_km_14c_the_build_is_subtracted_only_when_a_reading_came_before_it(
        tmp_path, before_build, record, unexplained, outside):
    usage = block(("1.00", T0), ("3.00", T1))
    if before_build:
        usage["before_build"] = True
    fresh = half(["with"], WITH, usage, build=build_row())
    text, stored = report_of(tmp_path, [fresh])
    assert stored["unexplained_usd"] == unexplained
    line = "outside the compared window and is not subtracted."
    assert (line in text) is outside
    assert ("more than this run's requests explain" in text)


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
    # With no reading before the build, the same halves leave the build out of the record.
    first.pop("before_build")
    text, stored = report_of(tmp_path, [one, two])
    assert stored["unexplained_usd"] == "1.80" and "outside the compared window" in text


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
    assert ("The key's usage was not compared with this run's requests: a half that sent "
            "requests has no key readings.") in text
    assert "more than this run's requests explain" not in text
    assert "The key's own usage moved $2.0000 during the run" in text
    # A start handed in before the build, with every later reading lost: no end.
    lost = block(("1.00", T0), ("1.00", T1))
    lost["end"], lost["movement_usd"], lost["before_build"] = [], None, True
    text, stored = report_of(tmp_path, [
        half(["with"], WITH, lost, build=build_row()),
        half(["without"], KEPT, block(("1.00", T0), ("4.00", T1)))])
    assert stored["unexplained_usd"] is None
    assert "no reading at its end for the key it started with" in text
    assert "outside the compared window" not in text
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
