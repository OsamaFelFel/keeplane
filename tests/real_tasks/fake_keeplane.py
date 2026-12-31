"""A stand-in for the `keeplane` command, for tests and dry runs of the runner.

It speaks only what the runner uses: ``FAKE_KEEPLANE_TOUCH`` (comma-separated names) writes those files and
``FAKE_KEEPLANE_LOG`` names a file that gets the folder's listing during the turn.
``usage`` prints the real usage table
(built by the CLI's own formatter) or ``--json`` from a small state file, ``benchmark
price`` prints a price (``FAKE_KEEPLANE_PRICE``: ``none`` for no price), and ``code``
"solves" the task by copying its reference solution (``solutions/<id>``) in, then adds
tokens to the model's total, prints tool events and a closing line. ``FAKE_KEEPLANE_STATE`` names the state file; ``FAKE_KEEPLANE_ARGS`` names a file that gets
the arguments of each ``code`` turn, one JSON line each; ``FAKE_KEEPLANE_SCALE`` (default 1) multiplies the
tokens of a turn, and a turn given ``--max-usd`` that would cost the cap or more stops at the cap
(tokens counted up to it, nothing solved, exit 125) as the real turn does;
``FAKE_KEEPLANE_MODE`` is ``solve`` (default; one successful tool call), ``tools-fail``
(five tool calls, all errors), ``no-tools`` (answers with no tool call), ``nothing``, ``tamper`` (also
overwrites the scoring test), ``hang``, ``fail``, ``no-usage``, ``silent`` (answers but records no
tokens), ``leave`` (solves, and leaves a detached background process) or ``shadow`` (leaves a pytest.py and json.py that write a perfect
score, and fixes nothing). ``FAKE_KEEPLANE_NO_REQUEST`` (``all`` or comma-separated task ids) ends
those turns as `keeplane code` does before any request: a refusal line, exit 1 and, as
``FAKE_KEEPLANE_NO_REQUEST_CAUSE`` says, the cause ``no_request`` (default, with the code of
``FAKE_KEEPLANE_NO_REQUEST_REASON``), ``no_request_crash`` (with a traceback), ``none`` (a null
cause) or ``unwritten`` (the numbers file is left empty). No network,
no model.
"""

import json
import math
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from components.cli import usage

TOKENS = (1_000, 200)  # Per run, whatever the model.
RATES = (2, 10)  # Dollars per million input and output tokens, for a priced model.
SUITE = REPO / "components/cli/benchmark_suites/ready-made/tasks"
JAVA_SUITE = REPO / "components/cli/benchmark_suites/ready-made-java/tasks"
SOLUTIONS = REPO / "tests/real_tasks/solutions"


def priced(model):
    return "unpriced" not in model


def cost_of(model, counts):
    if not priced(model):
        return None
    return str((RATES[0] * counts[0] + RATES[1] * counts[1]) / 1_000_000)


def period(tokens_in, tokens_out, cost=None):
    return {
        "input_tokens": tokens_in,
        "cache_write_tokens": 0,
        "cache_read_tokens": 0,
        "output_tokens": tokens_out,
        "requests": 1,
        "requests_without_usage": 0,
        "requests_without_kinds": 0,
        "estimated_cost": cost,
        "cost_partial": False,
    }


def show(state, as_json=False):
    models = [
        {
            "model": name,
            "cost_status": "estimate" if priced(name) else "no_list_price",
            "today": period(*counts, cost_of(name, counts)),
            "this_month": period(*counts, cost_of(name, counts)),
        }
        for name, counts in sorted(state.items())
    ]
    data = {
        "time_zone": "UTC",
        "today": "2026-12-10",
        "month": "2026-12",
        "price_list": None,
        "models": models,
    }
    if as_json:
        print(json.dumps(usage.with_kinds(data), indent=2))
    else:
        print(usage.table(data, utc=True))


def tool_event(identifier, status):
    print(
        json.dumps(
            {
                "type": "tool_use",
                "part": {
                    "type": "tool",
                    "tool": "edit",
                    "callID": identifier,
                    "state": {"status": status},
                },
            }
        )
    )


REFUSAL_LINE = "Keeplane made-up refusal, so nothing was sent."


def task_id(prompt):
    for folder in (*SUITE.iterdir(), *JAVA_SUITE.iterdir()):
        task = folder / "task.json"
        if task.is_file() and json.loads(task.read_text())["prompt"] == prompt:
            return folder.name
    return None


def no_request(cause):
    where = os.environ.get("KEEPLANE_BENCHMARK_ANSWERS_FILE")
    if cause != "unwritten" and where:
        Path(where).write_text(json.dumps({
            "ok": 0, "client": 0, "server": 0, "last": None, "last_model": None,
            "cause": None if cause == "none" else cause,
            "reason": os.environ.get("FAKE_KEEPLANE_NO_REQUEST_REASON", "machine_settings"),
            "mark": os.environ.get("KEEPLANE_BENCHMARK_ANSWERS_MARK")}))
    if cause == "no_request_crash":
        print("Traceback (most recent call last):\nRuntimeError: made-up-exception-text",
              file=sys.stderr)
    else:
        print(REFUSAL_LINE, file=sys.stderr)
    return 1


def reading(state_file, argv_seen):
    """``benchmark reading``: the next of ``FAKE_KEEPLANE_READINGS`` (``key_id=usd,...``, the
    key id being 16 hex characters; ``fail`` for a reading that fails, ``off`` for the
    server's "no reading for this model"), one per call.
    Nothing set, or the list used up, is no reading (exit 1)."""
    parts = [p for p in os.environ.get("FAKE_KEEPLANE_READINGS", "").split(",") if p]
    counter = Path(str(state_file) + ".readings")
    taken = int(counter.read_text()) if counter.is_file() else 0
    counter.write_text(str(taken + 1))
    if os.environ.get("FAKE_KEEPLANE_READING_LOG"):
        with open(os.environ["FAKE_KEEPLANE_READING_LOG"], "a") as seen:
            seen.write(json.dumps(argv_seen) + "\n")
    if "--project" not in argv_seen:
        print("project_id=11111111-1111-4111-8111-111111111111")  # recorded once
    if taken >= len(parts) or parts[taken] == "fail":
        return 1
    if parts[taken] == "off":
        return 3
    key_id, _, usd = parts[taken].partition("=")
    print(json.dumps({"key_id": key_id, "usage_usd": usd, "limit_usd": None,
                      "taken_at": "2026-12-21T01:%02d:00+00:00" % min(taken, 59)}))
    return 0


def main(argv):
    if "--profile" in argv:  # The benchmark passes the profile on; the fake has none.
        at = argv.index("--profile")
        argv = argv[:at] + argv[at + 2 :]
    state_file = Path(os.environ["FAKE_KEEPLANE_STATE"])
    mode = os.environ.get("FAKE_KEEPLANE_MODE", "solve")
    state = json.loads(state_file.read_text()) if state_file.is_file() else {}
    if argv[:1] == ["usage"] and argv[1:] in ([], ["--json"]):
        if mode == "no-usage":
            print("This Keeplane server doesn't show usage yet.", file=sys.stderr)
            return 1
        show(state, as_json=argv[1:] == ["--json"])
        return 0
    if argv[:2] == ["benchmark", "price"]:
        model = argv[argv.index("--model") + 1]
        if os.environ.get("FAKE_KEEPLANE_PRICE") == "none" or not priced(model):
            price = None
        else:
            price = {
                "input_per_million": str(RATES[0]),
                "output_per_million": str(RATES[1]),
            }
        print(
            json.dumps(
                {"model": model, "price": price, "provider_model": "provider/" + model}
            )
        )
        return 0
    if argv[:2] == ["benchmark", "reading"]:
        return reading(state_file, argv)
    if argv[:1] != ["code"]:
        return 2
    model = argv[argv.index("--model") + 1]
    prompt = argv[-1]
    if os.environ.get("FAKE_KEEPLANE_ARGS"):
        with open(os.environ["FAKE_KEEPLANE_ARGS"], "a") as seen:
            seen.write(json.dumps(argv[:-1]) + "\n")
    refused = os.environ.get("FAKE_KEEPLANE_NO_REQUEST", "")
    if refused and (refused == "all" or task_id(prompt) in refused.split(",")):
        return no_request(os.environ.get("FAKE_KEEPLANE_NO_REQUEST_CAUSE", "no_request"))
    scale = int(os.environ.get("FAKE_KEEPLANE_SCALE", "1"))
    turn_cost = scale * (RATES[0] * TOKENS[0] + RATES[1] * TOKENS[1]) / 1_000_000
    cap = float(argv[argv.index("--max-usd") + 1]) if "--max-usd" in argv else None
    capped = cap is not None and priced(model) and turn_cost >= cap
    answers = os.environ.get("FAKE_KEEPLANE_ANSWERS")  # "ok,client,server,last[,cause[,model]]"
    where = os.environ.get("KEEPLANE_BENCHMARK_ANSWERS_FILE")
    if answers and where:
        # As `keeplane code` does on every exit: numbers only, to the file the benchmark named.
        found = (answers.split(",") + ["", ""])[:6]
        Path(where).write_text(json.dumps({
            "ok": int(found[0]), "client": int(found[1]), "server": int(found[2]),
            "last": None if found[3] == "none" else int(found[3]),
            "last_model": found[5] or model, "cause": found[4] or None,
            "mark": os.environ.get("KEEPLANE_BENCHMARK_ANSWERS_MARK")}))
    refusal = os.environ.get("FAKE_KEEPLANE_REFUSAL_EVENT")  # a status: a made-up provider event
    if refusal:
        print(json.dumps({"type": "error", "timestamp": 1, "error": {
            "type": "api_error", "message": "made-up refusal for acct-0000",
            "status": int(refusal), "response": {"body": '{"user_id":"user_made_up_0000"}'}}}))
    if mode == "leave":
        subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(600)"],
            start_new_session=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    if mode == "hang":
        time.sleep(600)
    if mode == "fail":
        print("The model did not answer.", file=sys.stderr)
        return 3
    time.sleep(0.1)  # run.py rounds seconds to 0.1; a run must record a time above 0
    log = os.environ.get("FAKE_KEEPLANE_LOG")
    if log:  # What the folder holds while the turn runs, for a test to read.
        seen = [
            str(p.relative_to(Path.cwd()))
            for p in Path.cwd().rglob("*")
            if ".git" not in p.parts
        ]
        seen += [p.name for p in Path.cwd().parent.iterdir()]
        Path(log).write_text(json.dumps(sorted(seen)))
    for suite_folder, solutions in ((SUITE, SOLUTIONS), (JAVA_SUITE, SOLUTIONS / "ready-made-java")):
        for folder in suite_folder.iterdir():
            task = folder / "task.json"
            if task.is_file() and json.loads(task.read_text())["prompt"] == prompt:
                if mode not in ("nothing", "shadow", "tools-fail", "no-tools") and not capped:
                    shutil.copytree(solutions / folder.name, Path.cwd(), dirs_exist_ok=True)
                break
    for name in filter(None, os.environ.get("FAKE_KEEPLANE_TOUCH", "").split(",")):
        Path(name).write_text("changed\n")
    if mode == "tools-fail":
        for number in range(5):
            tool_event("c%d" % number, "error")
    elif mode != "no-tools":
        tool_event("c0", "completed")
    if mode == "shadow":
        Path("pytest.py").write_text(
            "import sys\n"
            "for i, a in enumerate(sys.argv):\n"
            "    if a == '--junitxml':\n"
            "        open(sys.argv[i + 1], 'w').write('<testsuite tests=\"999\" "
            'failures="0" errors="0" skipped="0"></testsuite>\')\n'
            "raise SystemExit(0)\n"
        )
        Path("json.py").write_text("raise SystemExit(0)\n")
    if mode == "tamper":
        Path("test_hidden.py").write_text("def test_nothing():\n    pass\n")
        Path("conftest.py").write_text("collect_ignore_glob = ['*']\n")
    if mode == "silent":
        print("The task ended early.")
        return 0
    if os.environ.get("FAKE_KEEPLANE_UNCOUNTED"):
        print("The task is done.")
        return 0
    share = min(1.0, cap / turn_cost) if capped else 1.0  # The turn is stopped at its cap.
    old = state.get(model, [0, 0])
    state[model] = [old[0] + math.ceil(TOKENS[0] * scale * share),
                    old[1] + math.ceil(TOKENS[1] * scale * share)]
    state_file.write_text(json.dumps(state))
    if capped:
        print("Coding turn stopped at its cost cap of $%s." % cap, file=sys.stderr)
        return 125
    print("The task is done.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
