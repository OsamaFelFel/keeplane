"""Run the real task set through ``keeplane code`` and record what each run cost.

For every model and task, one at a time: copy the task's starting repo to a
temporary folder, ``git init`` it, read ``keeplane usage``, run
``keeplane code --model MODEL "PROMPT"``, read ``keeplane usage`` again, then
copy the task's hidden scoring tests in over whatever the model left and run
pytest. Tokens are the change in the model's "This month" row of
``keeplane usage`` (the CLI prints no machine-readable usage), so tasks must
not run in parallel and nobody else should use the same account meanwhile.
Cost is those tokens times the shipped list price (ADR 029).

    python3 -m tests.real_tasks.run --models MODEL[,MODEL] --out DIR

Results (``results.json``, ``results.md`` and one log per run) go to ``DIR``,
which must be outside the repository. They are never committed.
"""

import argparse
import contextlib
import json
import os
import re
import secrets
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TASKS = Path(__file__).resolve().parent / "tasks"
CLI = REPO / "components/cli/keeplane.py"
PRICE_LIST = REPO / "components/control-plane/model_registry/prices/list-prices.json"
# A new, harmless remote so each task is its own Keeplane project.
REMOTE = "https://git.example.test/keeplane-real-tasks/{task}.git"
# Environment names that may hold a credential never reach `keeplane code`.
SECRET_NAMES = re.compile(r"api[_-]?key|secret|password|token|^live_", re.IGNORECASE)
GRACE = 30  # Seconds the CLI gets to stop on its own after its own timeout.
LOG_LIMIT = 200_000
REPORT_LIMIT = 1_000_000  # Bytes of junit XML read back from a scoring run.
UNPRIVILEGED = 65534  # The CLI, the runtime and whatever the model starts.
SCORER = 65533  # Scoring only: a uid the model's processes never had.
MODEL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]*")

USAGE_TODAY = re.compile(r"^(\S+)\s+Today\s+[\d,]+\s+[\d,]+(?:\s|$)")
USAGE_MONTH = re.compile(r"^\s*(?:(\S+)\s+)?This month\s+([\d,]+)\s+([\d,]+)(?:\s|$)")


class UsageUnavailable(Exception):
    """`keeplane usage` didn't give a table this runner can read."""


def clean_environment(environ=None):
    """The environment for `keeplane`: the caller's, without anything secret-like."""
    environ = os.environ if environ is None else environ
    return {k: v for k, v in environ.items() if not SECRET_NAMES.search(k)}


def cli_environment(options):
    """What `keeplane` gets: no secrets, no PYTHONPATH, the developer's home."""
    env = {k: v for k, v in clean_environment().items() if not k.startswith("PYTHON")}
    home = getattr(options, "developer_home", None)
    if home:
        env["HOME"] = str(home)
        env["PATH"] = str(Path(home) / "bin") + os.pathsep + env.get("PATH", "")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def load_tasks(root=TASKS, only=None):
    tasks = []
    for folder in sorted(Path(root).iterdir()):
        if not (folder / "task.json").is_file():
            continue
        task = json.loads((folder / "task.json").read_text())
        task["dir"] = folder
        tasks.append(task)
    if only:
        known = {t["id"] for t in tasks}
        missing = [name for name in only if name not in known]
        if missing:
            raise SystemExit("Unknown task: " + ", ".join(missing))
        tasks = [t for t in tasks if t["id"] in only]
    return tasks


def parse_usage(text):
    """``{model: (input_tokens, output_tokens)}`` for this month, from the table."""
    lines = text.splitlines()
    if not any(line.startswith("Your usage for today") for line in lines):
        raise UsageUnavailable("no usage heading")
    if any("haven't used any models" in line for line in lines):
        return {}
    totals, current = {}, None
    for line in lines:
        today = USAGE_TODAY.match(line)
        if today:
            current = today.group(1)
            continue
        month = USAGE_MONTH.match(line)
        if month and current:
            totals[current] = (
                int(month.group(2).replace(",", "")),
                int(month.group(3).replace(",", "")),
            )
    if not totals:
        raise UsageUnavailable("no usage rows")
    return totals


def usage_delta(before, after):
    """``{model: (input, output)}`` used between two readings; None if unreadable."""
    if before is None or after is None:
        return None
    delta = {}
    for model, (tokens_in, tokens_out) in after.items():
        old_in, old_out = before.get(model, (0, 0))
        change = (tokens_in - old_in, tokens_out - old_out)
        if min(change) < 0:  # The month rolled over mid-run.
            return None
        if any(change):
            delta[model] = change
    return delta


class Prices:
    """Per-million list prices by model name, from the shipped price list."""

    def __init__(self, path=PRICE_LIST):
        data = json.loads(Path(path).read_text())
        self.date = data.get("date")
        self.listed = {(row["provider"], row["model"]) for row in data["prices"]}
        self.rows = {
            row["model"]: (
                Decimal(row["input_per_million"]),
                Decimal(row["output_per_million"]),
            )
            for row in data["prices"]
        }

    def has(self, model, provider=None):
        """True when the list has a row for the model (of that provider, if given)."""
        if provider is None:
            return model in self.rows
        return (provider, model) in self.listed

    def cost(self, model, tokens_in, tokens_out):
        """Estimated US dollars, or None when the model has no list price."""
        price = self.rows.get(model)
        if price is None:
            return None
        return (price[0] * tokens_in + price[1] * tokens_out) / Decimal(1_000_000)


def privileges(drop, uid=UNPRIVILEGED):
    """Arguments that run a child as the given uid/gid with no extra groups."""
    if not drop:
        return {}
    return {"user": uid, "group": uid, "extra_groups": []}


def should_drop(options):
    """Drop to the sandbox users only when told this is the disposable container."""
    return os.geteuid() == 0 and options.sandbox_users and not options.keep_privileges


@contextlib.contextmanager
def scratch_folder(prefix):
    """A temporary folder; a failure to remove it is logged, never raised.

    The model can swap its folder for a link or leave it unremovable. That must
    not stop the rest of the run.
    """
    folder = tempfile.mkdtemp(prefix=prefix)
    try:
        yield folder
    finally:
        try:
            if os.path.islink(folder):
                raise OSError("the folder was replaced by a link")
            shutil.rmtree(folder)
        except OSError as error:
            print(f"Could not remove {folder}: {error}", file=sys.stderr, flush=True)


def hand_over(path, uid=UNPRIVILEGED):
    """Give a folder and everything in it to an unprivileged user."""
    for item in (path, *path.rglob("*")):
        os.chown(item, uid, uid, follow_symlinks=False)


def processes_of(uid):
    """The pids of live (not zombie) processes whose real uid is ``uid``."""
    found = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            status = (entry / "status").read_text()
        except OSError:
            continue
        fields = dict(line.split(":", 1) for line in status.splitlines() if ":" in line)
        state = fields.get("State", "").strip()
        owner = fields.get("Uid", "").split()
        if owner and owner[0] == str(uid) and not state.startswith("Z"):
            found.append(int(entry.name))
    return found


def kill_user(uid, seconds=15):
    """Kill every process of ``uid`` (as ``uid``: ``kill(-1)``), until none is left.

    A model's tool call can leave a process behind, even in its own session.
    Nothing it started may outlive the task, and none may be running while its
    files are read or the work is scored.
    """
    deadline = time.monotonic() + seconds
    while processes_of(uid):
        if time.monotonic() > deadline:
            raise RuntimeError(f"Processes of uid {uid} would not stop")
        subprocess.run(
            [sys.executable, "-c", "import os, signal; os.kill(-1, signal.SIGKILL)"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=30,
            check=False,
            **privileges(True, uid),
        )
        time.sleep(0.05)


def read_source(root, folder, name, limit=1_000_000):
    """The bytes of ``root/folder/name`` or None, never following a link.

    ``root`` and ``folder`` must be real directories (not symlinks) and ``name``
    a regular file, each opened with O_NOFOLLOW, so a path the model controls
    can't send a root-owned read somewhere else.
    """
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC
    opened = []
    try:
        for target, parent in ((root, None), (folder, 0), (name, 1)):
            extra = os.O_DIRECTORY if parent is None or parent == 0 else os.O_NONBLOCK
            descriptor = os.open(
                target,
                flags | extra,
                dir_fd=None if parent is None else opened[parent],
            )
            opened.append(descriptor)
        info = os.fstat(opened[2])
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            return None
        return os.read(opened[2], limit + 1)
    except OSError:
        return None
    finally:
        for descriptor in opened:
            os.close(descriptor)


def run_process(command, cwd, env, timeout, drop=False, uid=UNPRIVILEGED):
    """Run a command in its own process group; (exit code or None, output, timed out)."""
    process = subprocess.Popen(
        command,
        cwd=cwd,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
        start_new_session=True,
        **privileges(drop, uid),
    )
    try:
        out, _ = process.communicate(timeout=timeout)
        return process.returncode, out, False
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        out, _ = process.communicate()
        return None, out or "", True


def read_usage(keeplane, cwd, env, timeout=60, drop=False):
    code, out, timed_out = run_process([*keeplane, "usage"], cwd, env, timeout, drop)
    if timed_out or code != 0:
        raise UsageUnavailable("`keeplane usage` failed")
    return parse_usage(out)


def git_init(directory, task_id):
    base = ["git", "-C", str(directory), "-c", "init.defaultBranch=main"]
    identity = ["-c", "user.name=Real tasks", "-c", "user.email=tasks@example.test"]
    subprocess.run([*base, "init", "-q"], check=True, timeout=60)
    subprocess.run(
        [*base, "remote", "add", "origin", REMOTE.format(task=task_id)],
        check=True,
        timeout=60,
    )
    subprocess.run([*base, "add", "."], check=True, timeout=60)
    subprocess.run(
        [*base, *identity, "commit", "-q", "-m", "Starting point"],
        check=True,
        timeout=60,
    )


def score(work, task, python=sys.executable, timeout=180, drop=False):
    """Score what the model left: return (passed, total).

    pytest runs in a fresh folder holding only the task's expected source
    files, copied from the working copy, and the pristine hidden tests. Nothing
    else the model left (a conftest, a ``pytest.py``, a ``json.py``) is there to
    shadow the test tools, and the working copy is never the working folder.
    ``python -I`` keeps the current folder and the environment out of imports.
    With ``drop`` the run is uid/gid 65534: this process never runs model code.
    """
    expected = int(task["tests"])
    names = sorted(p.name for p in (task["dir"] / "solution").iterdir() if p.is_file())
    if drop:
        kill_user(UNPRIVILEGED)  # Nothing the model started is still running.
    # Root reads the working copy only through paths that are real directories
    # all the way down from its scratch folder, and never follows a link.
    sources = {n: read_source(str(work.parent), work.name, n) for n in names}
    with scratch_folder("keeplane-score-") as scratch:
        scratch = Path(scratch)
        fresh = scratch / "run"
        fresh.mkdir()
        for name, data in sources.items():
            if data is not None:
                (fresh / name).write_bytes(data)
        shutil.copyfile(
            task["dir"] / "scoring/hidden_tests.py", fresh / "test_hidden.py"
        )
        ini = scratch / "pytest.ini"
        ini.write_text("[pytest]\n")
        reports = scratch / "reports"
        reports.mkdir()
        report = reports / (secrets.token_hex(8) + ".xml")
        if drop:
            hand_over(scratch, SCORER)  # A different user from the model's.
        command = [
            python,
            "-I",
            "-m",
            "pytest",
            "-q",
            "-c",
            str(ini),
            "--rootdir",
            str(fresh),
            "-p",
            "no:cacheprovider",
            "--noconftest",
            "--junitxml",
            str(report),
            "test_hidden.py",
        ]
        env = {
            "PATH": os.environ.get("PATH", ""),
            "HOME": str(scratch),
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
        }
        run_process(command, fresh, env, timeout, drop, SCORER)
        if drop:
            kill_user(SCORER)
        try:
            raw = read_source(str(scratch), "reports", report.name, REPORT_LIMIT)
            if raw is None:
                raise ValueError("no report")
            suite = ET.fromstring(raw)
            suite = suite if suite.tag == "testsuite" else suite.find("testsuite")
            total = int(suite.get("tests"))
            bad = sum(int(suite.get(k, 0)) for k in ("failures", "errors", "skipped"))
            passed = total - bad
        except (OSError, ET.ParseError, AttributeError, TypeError, ValueError):
            return 0, expected  # pytest never finished: nothing passed.
    # A collection error or deleted tests can't lower the bar.
    return max(passed, 0), max(total, expected)


def scrub(text, environ):
    for name, value in environ.items():
        if SECRET_NAMES.search(name) and len(value) >= 8:
            text = text.replace(value, "[redacted]")
    return text[-LOG_LIMIT:]


def run_one(task, model, options, prices):
    """One task on one model; the record that goes into results.json."""
    record = {
        "task": task["id"],
        "model": model,
        "tests_passed": 0,
        "tests_total": int(task["tests"]),
        "input_tokens": None,
        "output_tokens": None,
        "cost_usd": None,
        "cost_note": None,
        "seconds": None,
        "exit_status": None,
        "per_model": {},
    }
    drop = should_drop(options)
    env = cli_environment(options)
    with scratch_folder("keeplane-real-task-") as scratch:
        work = Path(scratch) / "repo"
        shutil.copytree(task["dir"] / "repo", work)
        git_init(work, task["id"])
        if drop:
            hand_over(Path(scratch))
        try:
            before = read_usage(options.keeplane, work, env, drop=drop)
        except UsageUnavailable:
            before = None
        started = time.monotonic()
        code, out, timed_out = run_process(
            [
                *options.keeplane,
                "code",
                "--model",
                model,
                "--timeout",
                str(options.timeout),
                task["prompt"],
            ],
            work,
            env,
            options.timeout + GRACE,
            drop,
        )
        record["seconds"] = round(time.monotonic() - started, 1)
        record["exit_status"] = "timeout" if timed_out else code
        try:
            after = read_usage(options.keeplane, work, env, drop=drop)
        except UsageUnavailable:
            after = None
        delta = usage_delta(before, after)
        if delta is None:
            record["cost_note"] = "tokens unavailable"
        else:
            total_in = sum(v[0] for v in delta.values())
            total_out = sum(v[1] for v in delta.values())
            record["input_tokens"], record["output_tokens"] = total_in, total_out
            costs = {m: prices.cost(m, *v) for m, v in delta.items()}
            record["per_model"] = {
                m: {
                    "input_tokens": v[0],
                    "output_tokens": v[1],
                    "cost_usd": None if costs[m] is None else str(costs[m]),
                }
                for m, v in delta.items()
            }
            if delta and all(c is not None for c in costs.values()):
                record["cost_usd"] = str(sum(costs.values()))
            elif delta:
                record["cost_note"] = "no list price"
            else:
                # Nothing was recorded (a killed or failed run): no cost is
                # claimed, which is not the same as costing nothing.
                record["cost_note"] = "no tokens recorded"
        record["tests_passed"], record["tests_total"] = score(
            work, task, options.python, options.score_timeout, drop
        )
        logs = Path(options.out) / "logs"
        logs.mkdir(exist_ok=True)
        name = re.sub(r"[^A-Za-z0-9._-]+", "_", f"{task['id']}--{model}.log")
        (logs / name).write_text(scrub(out, os.environ))
    return record


def dollars(value):
    return "$" + format(Decimal(value).quantize(Decimal("0.0001")), "f")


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
        if r["cost_usd"] is not None:
            cost = dollars(r["cost_usd"])
        else:
            cost = r["cost_note"] or "n/a"
        lines.append(
            f"| {r['task']} | {r['model']} | {r['tests_passed']}/{r['tests_total']} "
            f"| {tokens[0]} | {tokens[1]} | {cost} | {r['seconds']} "
            f"| {r['exit_status']} |"
        )
    return "\n".join(lines) + "\n"


def summary(records):
    models = []
    for r in records:
        if r["model"] not in models:
            models.append(r["model"])
    lines = []
    for model in models:
        rows = [r for r in records if r["model"] == model]
        passed = sum(r["tests_passed"] for r in rows)
        total = sum(r["tests_total"] for r in rows)
        costs = [Decimal(r["cost_usd"]) for r in rows if r["cost_usd"] is not None]
        spent = dollars(sum(costs)) if costs else "n/a"
        lines.append(
            f"{model}: {passed}/{total} tests, {spent} estimated, "
            f"{round(sum(r['seconds'] or 0 for r in rows))} s"
        )
    return "\n".join(lines)


def outside_repo(path):
    resolved = Path(path).resolve()
    return resolved != REPO and REPO not in resolved.parents


def write_results(out, records, prices, models):
    out = Path(out)
    document = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "price_list_date": prices.date,
        "models": models,
        "runs": records,
    }
    (out / "results.json").write_text(json.dumps(document, indent=2) + "\n")
    text = (
        "# Real task set\n\n"
        + table(records)
        + "\nCosts are estimates from the list price of "
        + str(prices.date)
        + " (tokens times list price, never a bill).\n"
    )
    (out / "results.md").write_text(text)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--models", help="Comma-separated model names to run")
    parser.add_argument("--out", help="Folder for results; must be outside the repo")
    parser.add_argument("--tasks", help="Comma-separated task ids (default: all)")
    parser.add_argument(
        "--keeplane",
        default=os.environ.get("KEEPLANE_CLI_COMMAND"),
        help="The command to run (default: this checkout's CLI, or "
        "$KEEPLANE_CLI_COMMAND)",
    )
    parser.add_argument("--timeout", type=int, default=600, help="Seconds per task")
    parser.add_argument("--score-timeout", type=int, default=180)
    parser.add_argument("--python", default=sys.executable, help="Python for pytest")
    parser.add_argument(
        "--developer-home",
        type=Path,
        help="The signed-in developer's home folder (HOME for the CLI)",
    )
    parser.add_argument(
        "--sandbox-users",
        action="store_true",
        help="Say this is a disposable container: as root, run the CLI as uid "
        "65534 and scoring as 65533, and kill every process of those users "
        "after each task. Never use it on a machine with other users.",
    )
    parser.add_argument(
        "--keep-privileges",
        action="store_true",
        help="As root, run everything as root (rehearsals with the fake command)",
    )
    parser.add_argument("--price-list", default=str(PRICE_LIST))
    parser.add_argument("--list", action="store_true", help="List the tasks and stop")
    options = parser.parse_args(argv)
    only = [t for t in (options.tasks or "").split(",") if t]
    tasks = load_tasks(only=only)
    if options.list:
        for task in tasks:
            print(f"{task['id']}\t{task['title']}\t{task['tests']} tests")
        return 0
    models = [m.strip() for m in (options.models or "").split(",") if m.strip()]
    if not models or not options.out:
        parser.error("--models and --out are required")
    if not outside_repo(options.out):
        parser.error("--out must be outside the repository")
    if options.sandbox_users and options.keep_privileges:
        parser.error("--sandbox-users and --keep-privileges exclude each other")
    if options.sandbox_users and os.geteuid() != 0:
        parser.error("--sandbox-users needs root, in the disposable container")
    if os.geteuid() == 0 and not (options.sandbox_users or options.keep_privileges):
        parser.error(
            "Running as root: pass --sandbox-users inside the disposable "
            "container (it kills every process of uid 65534 and 65533), or "
            "--keep-privileges to run everything as root for a rehearsal"
        )
    bad = [m for m in models if not MODEL_NAME.fullmatch(m)]
    if bad:
        parser.error("Model names start with a letter or digit: " + ", ".join(bad))
    prices = Prices(options.price_list)
    unpriced = [m for m in models if not prices.has(m)]
    if unpriced:
        parser.error(
            "No list price for: " + ", ".join(unpriced) + " (no run was started)"
        )
    options.out = Path(options.out)
    options.out.mkdir(parents=True, exist_ok=True)
    options.keeplane = (
        shlex.split(options.keeplane)
        if options.keeplane
        else [sys.executable, str(CLI)]
    )
    if should_drop(options) and options.developer_home:
        hand_over(options.developer_home)
    records = []
    for model in models:
        for task in tasks:
            print(f"== {task['id']} on {model}", flush=True)
            records.append(run_one(task, model, options, prices))
            write_results(options.out, records, prices, models)
            last = records[-1]
            print(
                f"   {last['tests_passed']}/{last['tests_total']} tests, "
                f"{last['seconds']} s, exit {last['exit_status']}",
                flush=True,
            )
    print(table(records))
    print(summary(records))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
