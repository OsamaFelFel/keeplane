"""A stand-in for the `keeplane` command, for tests and dry runs of the runner.

It speaks only what the runner uses: ``usage`` prints the real usage table
(built by the CLI's own formatter) from a small state file, and ``code``
"solves" the task by copying its reference solution in, then adds tokens to
the model's total. ``FAKE_KEEPLANE_STATE`` names the state file;
``FAKE_KEEPLANE_MODE`` is ``solve`` (default), ``nothing``, ``tamper`` (also
overwrites the scoring test), ``hang``, ``fail``, ``no-usage``, ``silent`` (answers but records no
tokens), ``leave`` (solves, and leaves a detached background process) or ``shadow`` (leaves a pytest.py and json.py that write a perfect
score, and fixes nothing). No network,
no model.
"""

import json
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


def period(tokens_in, tokens_out):
    return {
        "input_tokens": tokens_in,
        "cache_write_tokens": 0,
        "cache_read_tokens": 0,
        "output_tokens": tokens_out,
        "requests": 1,
        "requests_without_usage": 0,
        "requests_without_kinds": 0,
        "estimated_cost": None,
        "cost_partial": False,
    }


def show(state, as_json=False):
    models = [
        {
            "model": name,
            "cost_status": "local",
            "today": period(*counts),
            "this_month": period(*counts),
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


def main(argv):
    state_file = Path(os.environ["FAKE_KEEPLANE_STATE"])
    mode = os.environ.get("FAKE_KEEPLANE_MODE", "solve")
    state = json.loads(state_file.read_text()) if state_file.is_file() else {}
    if argv[:1] == ["usage"] and argv[1:] in ([], ["--json"]):
        if mode == "no-usage":
            print("This Keeplane server doesn't show usage yet.", file=sys.stderr)
            return 1
        show(state, as_json=argv[1:] == ["--json"])
        return 0
    if argv[:1] != ["code"]:
        return 2
    model = argv[argv.index("--model") + 1]
    prompt = argv[-1]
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
    for folder in (REPO / "tests/real_tasks/tasks").iterdir():
        task = folder / "task.json"
        if task.is_file() and json.loads(task.read_text())["prompt"] == prompt:
            if mode not in ("nothing", "shadow"):
                shutil.copytree(folder / "solution", Path.cwd(), dirs_exist_ok=True)
            break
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
    old = state.get(model, [0, 0])
    state[model] = [old[0] + TOKENS[0], old[1] + TOKENS[1]]
    state_file.write_text(json.dumps(state))
    print("The task is done.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
