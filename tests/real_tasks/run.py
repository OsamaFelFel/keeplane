"""Run the ready-made benchmark through ``keeplane benchmark run`` for each model.

This is a thin caller of the command (ADR 035 section 4): it starts
``keeplane benchmark run`` once per model, keeps the secret-like names out of its
environment, and turns the reports into ``results.json`` and ``results.md``, the
files the real task set's workflow shows and uploads.

    python3 -m tests.real_tasks.run --models MODEL[,MODEL] --out DIR

Results (``results.json``, ``results.md`` and one log per run) go to ``DIR``,
which must be outside the repository. They are never committed. In the CI
container the command runs as root with ``--sandbox-users`` (the turn, and the
scoring, as unprivileged users) and the suite is read from the checkout, outside
the turn's reach; see docs/guide/real-task-set.md.
"""

import argparse
import json
import os
import re
import shlex
import subprocess
import sys
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
CLI = REPO / "components/cli/keeplane.py"
PRICE_LIST = REPO / "components/control-plane/model_registry/prices/list-prices.json"
SECRET_NAMES = re.compile(r"api[_-]?key|secret|password|token|^live_", re.IGNORECASE)
MODEL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]*")


def clean_environment(environ=None):
    """The environment for `keeplane`: the caller's, without anything secret-like."""
    environ = os.environ if environ is None else environ
    return {k: v for k, v in environ.items() if not SECRET_NAMES.search(k)}


class Prices:
    """Which models the shipped price list has a row for (used by live_setup)."""

    def __init__(self, path=PRICE_LIST):
        data = json.loads(Path(path).read_text())
        self.date = data.get("date")
        self.listed = {(row["provider"], row["model"]) for row in data["prices"]}
        self.rows = {row["model"] for row in data["prices"]}

    def has(self, model, provider=None):
        """True when the list has a row for the model (of that provider, if given)."""
        if provider is None:
            return model in self.rows
        return (provider, model) in self.listed


def outside_repo(path):
    resolved = Path(path).resolve()
    return resolved != REPO and REPO not in resolved.parents


def dollars(value):
    return "$" + format(Decimal(value).quantize(Decimal("0.0001")), "f")


def run_records(model, report):
    """One ``results.json`` row for each task of a benchmark report."""
    return [
        {
            "task": row["task"],
            "model": model,
            "tests_passed": row["passed"] or 0,
            "tests_total": row["total"] or 0,
            "finished": row["finished"],
            "not_run": row.get("not_run"),
            "input_tokens": row["input_tokens"],
            "output_tokens": row["output_tokens"],
            "cost_usd": row["cost_usd"],
            "cost_note": row["cost_note"],
            "seconds": row["seconds"],
            "exit_status": row["exit_status"],
            "tool_calls": row["tool_calls"],
            "failed_tool_calls": row["failed_tool_calls"],
        }
        for row in report["tasks"]
    ]


def table(records):
    """The markdown table of a results list."""
    head = (
        "| Task | Model | Tests passed | Input tokens | Output tokens "
        "| Estimated cost | Seconds | Exit status |"
    )
    lines = [head, "| --- | --- | ---: | ---: | ---: | ---: | ---: | --- |"]
    for r in records:
        tokens = [
            "n/a" if r[k] is None else format(r[k], ",")
            for k in ("input_tokens", "output_tokens")
        ]
        cost = dollars(r["cost_usd"]) if r["cost_usd"] is not None else (r["cost_note"] or "n/a")
        lines.append(
            f"| {r['task']} | {r['model']} "
            f"| {'not run' if r.get('not_run') else str(r['tests_passed']) + '/' + str(r['tests_total'])} "
            f"| {tokens[0]} | {tokens[1]} | {cost} | {r['seconds']} "
            f"| {r['exit_status']} |"
        )
    return "\n".join(lines) + "\n"


def write_results(out, records, models, stops):
    out = Path(out)
    document = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "models": models,
        "runs": records,
        "stopped": stops,
    }
    (out / "results.json").write_text(json.dumps(document, indent=2) + "\n")
    text = "# Real task set\n\n" + table(records)
    for model, why in stops.items():
        text += f"\n{model}: {why}\n"
    text += "\nCosts are the real cost `keeplane usage` shows for each task (an estimate from the list price, never a bill).\n"
    (out / "results.md").write_text(text)


def benchmark_command(options, model, report_file):
    command = [
        *options.benchmark,
        "benchmark",
        "run",
        "--model",
        model,
        "--turn-command",
        " ".join(shlex.quote(a) for a in options.keeplane),
        "--json",
        str(report_file),
        "--log-dir",
        str(Path(options.out) / "logs"),
        "--task-timeout",
        str(options.timeout),
        "--score-timeout",
        str(options.score_timeout),
        "--python",
        options.python,
    ]
    if options.tasks:
        command += ["--tasks", options.tasks]
    if getattr(options, "suite", None):
        command += ["--suite", options.suite]
    if getattr(options, "junit_jar", None):
        command += ["--junit-jar", str(options.junit_jar)]
    if options.developer_home:
        command += ["--developer-home", str(options.developer_home)]
    if options.sandbox_users:
        command.append("--sandbox-users")
    if options.keep_privileges:
        command.append("--keep-privileges")
    if options.max_usd:
        command += ["--max-usd", options.max_usd]
    if getattr(options, "max_task_usd", None):
        command += ["--max-task-usd", options.max_task_usd]
    if getattr(options, "pair", None):
        command += ["--pair", options.pair]
    return command


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--models", help="Comma-separated model names to run")
    parser.add_argument("--out", help="Folder for results; must be outside the repo")
    parser.add_argument("--tasks", help="Comma-separated task ids (default: all)")
    parser.add_argument(
        "--keeplane",
        default=os.environ.get("KEEPLANE_CLI_COMMAND"),
        help="The command that runs a turn as the developer (default: this "
        "checkout's CLI, or $KEEPLANE_CLI_COMMAND)",
    )
    parser.add_argument(
        "--benchmark-command",
        help="The command that runs `benchmark run` (default: this checkout's CLI). "
        "In CI it is the checkout's, so the suite stays out of the turn's reach",
    )
    parser.add_argument("--timeout", type=int, default=600, help="Seconds per task")
    parser.add_argument("--score-timeout", type=int, default=180)
    parser.add_argument("--python", default=sys.executable, help="Python for pytest")
    parser.add_argument("--max-usd", help="Limit for each model's run (the command's default is $2)")
    parser.add_argument("--developer-home", type=Path, help="The signed-in developer's home folder")
    parser.add_argument(
        "--sandbox-users",
        action="store_true",
        help="Say this is a disposable container: as root, run the turn as uid "
        "65534 and scoring as 65533, and kill every process of those users "
        "after each task. Never use it on a machine with other users.",
    )
    parser.add_argument(
        "--keep-privileges",
        action="store_true",
        help="As root, run everything as root (rehearsals with the fake command)",
    )
    parser.add_argument("--list", action="store_true", help="List the tasks and stop")
    options = parser.parse_args(argv)
    options.keeplane = shlex.split(options.keeplane) if options.keeplane else [sys.executable, str(CLI)]
    options.benchmark = (
        shlex.split(options.benchmark_command) if options.benchmark_command else [sys.executable, str(CLI)]
    )
    env = {k: v for k, v in clean_environment().items() if not k.startswith("PYTHON")}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if options.list:
        return subprocess.run([*options.benchmark, "benchmark", "list"], env=env, check=False).returncode
    models = [m.strip() for m in (options.models or "").split(",") if m.strip()]
    if not models or not options.out:
        parser.error("--models and --out are required")
    if not outside_repo(options.out):
        parser.error("--out must be outside the repository")
    bad = [m for m in models if not MODEL_NAME.fullmatch(m)]
    if bad:
        parser.error("Model names start with a letter or digit: " + ", ".join(bad))
    options.out = Path(options.out)
    (options.out / "logs").mkdir(parents=True, exist_ok=True)
    records, stops, failed = [], {}, False
    for model in models:
        print(f"== {model}", flush=True)
        report_file = options.out / (re.sub(r"[^A-Za-z0-9._-]+", "_", model) + ".report.json")
        report_file.unlink(missing_ok=True)
        done = subprocess.run(benchmark_command(options, model, report_file), env=env, check=False)
        if not report_file.is_file():
            print(f"No report for {model} (exit {done.returncode}).", flush=True)
            stops[model] = f"no report (exit {done.returncode})"
            failed = failed or done.returncode not in (0, 2)
            continue
        report = json.loads(report_file.read_text())
        records += run_records(model, report)
        if report.get("stopped"):
            stops[model] = report["stopped"]
        write_results(options.out, records, models, stops)
    write_results(options.out, records, models, stops)
    print(table(records))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
