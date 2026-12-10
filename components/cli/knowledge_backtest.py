"""Score a knowledge base with a backtest of past changes (Spec 013 K4, ADR 031 section 5).

Two modes of ``keeplane knowledge backtest``:

(default)      run each case of the cases file, with and without the knowledge
               base, through ``keeplane code`` and score the files the model names.
``--report``   combine one or more results files into the report.

The cases are chosen by rule by a script outside the shipped CLI
(``tests/support/select_backtest_cases.py``). The cases file holds only the
pull request number, merge commit, parent commit and requirement; the scored
files are read from Git (the merge commit against its first parent) when a
case is scored.

Each case runs in a fresh folder holding only the files of the change's parent
commit (``git archive``), committed once with no history, so the model cannot
look the real change up. The folder's own ``docs/knowledge`` is removed so the
runtime finds a knowledge base only when the run passes one. The model gets the
requirement only; the cases file is read by this process alone.

Tokens per case are the change in ``keeplane usage`` ("This month") across one
case, so cases run one at a time and nobody else should use the account
meanwhile. Cost is tokens times the shipped list price (ADR 029): an estimate.
"""

import argparse
import contextlib
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

EXCLUDED_PREFIXES = ("tests/", "docs/", ".github/")
ANSWER_LIMIT = 15
MODEL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]*")
# A new, harmless remote so every case folder is one Keeplane project.
REMOTE = "https://git.example.test/keeplane-backtest/repo.git"
KNOWLEDGE_DIR = "docs/knowledge"
SECRET_NAMES = re.compile(r"api[_-]?key|secret|password|token|^live_", re.IGNORECASE)
UNPRIVILEGED = 65534
GRACE = 30
LOG_LIMIT = 200_000
CONDITIONS = ("with", "without")
VERDICT_NO = "The knowledge base did not improve the score."
VERDICT_YES = "The knowledge base improved the mean F1 from {without} to {with_}."
VERDICT_NOISE = (
    "The knowledge base improved the mean F1 from {without} to {with_}, a gain "
    "within the noise of {n} cases from one run."
)
NOISE = 0.05
PRICE_LIST = (
    Path(__file__).resolve().parents[1]
    / "control-plane/model_registry/prices/list-prices.json"
)


class BacktestError(Exception):
    """A problem to tell the person plainly; nothing sensitive in the message."""


# ---------------------------------------------------------------- selection


def git(repo, *args, check=True, binary=False):
    """Run git in ``repo``; the checkout may belong to another user (a container)."""
    done = subprocess.run(
        ["git", "-c", "safe.directory=*", "-C", str(repo), *args],
        capture_output=True,
        stdin=subprocess.DEVNULL,
        timeout=300,
        check=False,
    )
    if check and done.returncode:
        text = done.stderr.decode("utf-8", "replace").strip()
        raise BacktestError(f"git {args[0]} failed: {text[:300]}")
    return done.stdout if binary else done.stdout.decode("utf-8", "replace")


def is_scored(path):
    """Scored files: not under tests/, docs/ or .github/, and not Markdown."""
    return not path.startswith(EXCLUDED_PREFIXES) and not path.lower().endswith(".md")


def scored_files(repo, parent, merge):
    """Files the change modified or added (never deleted), minus the excluded ones."""
    raw = git(repo, "diff", "--name-status", "--no-renames", "-z", parent, merge).split(
        "\0"
    )
    found = []
    for status, path in zip(raw[0::2], raw[1::2]):
        if status in ("M", "A") and is_scored(path):
            found.append(path)
    return sorted(set(found))


def read_cases(path):
    """The cases document from the JSON block of a cases file."""
    try:
        text = Path(path).read_text()
        blocks = re.findall(r"```json\n(.*?)\n```", text, flags=re.DOTALL)
        document = json.loads(blocks[-1])
        for case in document["cases"]:
            case["pr"], case["parent_commit"], case["requirement"]
    except (OSError, ValueError, IndexError, KeyError, TypeError):
        raise BacktestError("The cases file has no readable JSON block.") from None
    return document


# ------------------------------------------------------------------ scoring


def normalise(path):
    path = str(path).strip().replace("\\", "/")
    while path.startswith("./"):
        path = path[2:]
    return path.lstrip("/")


def runtime_events(output):
    """The JSON events the runtime printed, in order (dicts only)."""
    events = []
    for line in output.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict) and "type" in event:
            events.append(event)
    return events


def event_text(event):
    part = event.get("part")
    text = part.get("text") if isinstance(part, dict) else event.get("text")
    return text if isinstance(text, str) else None


def parse_answer(output):
    """The paths in the last ``{"files": [...]}`` object of the model's final text.

    Returns ``(paths, parsed)``. The runtime prints JSON events: only the last
    ``text`` event (the model's own final words) is read, never a tool's output,
    which could hold a file's contents. Plain text with no events is read as is.
    An empty answer or one with more than 15 paths is not valid: ``([], False)``.
    """
    events = runtime_events(output)
    if events:
        texts = [
            t for t in (event_text(e) for e in events if e.get("type") == "text") if t
        ]
        text = texts[-1] if texts else ""
    else:
        text = output
    found = last_files_object([text])
    if found is None:
        return [], False
    paths = []
    for item in found:
        path = normalise(item)
        if path and path not in paths:
            paths.append(path)
    if not paths or len(paths) > ANSWER_LIMIT:
        return [], False
    return paths, True


KNOWLEDGE_TOOL = "keeplane_knowledge_"


def count_knowledge_calls(output):
    """How many different knowledge tool calls the runtime's events show."""
    calls, anonymous = set(), 0
    stack = runtime_events(output)
    while stack:
        value = stack.pop()
        if isinstance(value, dict):
            name = value.get("tool") or value.get("name")
            if isinstance(name, str) and name.startswith(KNOWLEDGE_TOOL):
                key = value.get("callID") or value.get("id")
                if key is None:
                    anonymous += 1
                else:
                    calls.add(str(key))
            stack.extend(value.values())
        elif isinstance(value, list):
            stack.extend(value)
    return len(calls) + anonymous


def last_files_object(texts):
    decoder = json.JSONDecoder()
    answer = None
    for text in texts:
        index = text.find("{")
        while index != -1:
            try:
                value, end = decoder.raw_decode(text, index)
            except ValueError:
                index = text.find("{", index + 1)
                continue
            if (
                isinstance(value, dict)
                and isinstance(value.get("files"), list)
                and all(isinstance(item, str) for item in value["files"])
            ):
                answer = value["files"]
            index = text.find("{", end)
    return answer


def score(predicted, truth):
    """``(f1, recall, precision)`` of two path lists as sets."""
    predicted, truth = set(predicted), set(truth)
    hits = len(predicted & truth)
    precision = hits / len(predicted) if predicted else 0.0
    recall = hits / len(truth) if truth else 0.0
    f1 = 2 * precision * recall / (precision + recall) if hits else 0.0
    return f1, recall, precision


# ---------------------------------------------------------- usage and prices

USAGE_TODAY = re.compile(r"^(\S+)\s+Today\s+[\d,]+\s+[\d,]+(?:\s|$)")
USAGE_MONTH = re.compile(r"^\s*(?:(\S+)\s+)?This month\s+([\d,]+)\s+([\d,]+)(?:\s|$)")


class UsageUnavailable(Exception):
    """`keeplane usage` didn't give a table this runner can read."""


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
        try:
            data = json.loads(Path(path).read_text())
            self.date = data.get("date")
            self.rows = {
                row["model"]: (
                    Decimal(row["input_per_million"]),
                    Decimal(row["output_per_million"]),
                )
                for row in data["prices"]
            }
        except (OSError, ValueError, KeyError, TypeError, ArithmeticError):
            raise BacktestError(
                "Could not read the price list; pass --price-list."
            ) from None

    def cost(self, model, tokens_in, tokens_out):
        """Estimated US dollars, or None when the model has no list price."""
        price = self.rows.get(model)
        if price is None:
            return None
        return (price[0] * tokens_in + price[1] * tokens_out) / Decimal(1_000_000)


# ------------------------------------------------------------ process helpers


def privileges(drop, uid=UNPRIVILEGED):
    return {"user": uid, "group": uid, "extra_groups": []} if drop else {}


def run_process(command, cwd, env, timeout, drop=False):
    """Run in its own process group; (exit code or None, output, timed out)."""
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
        **privileges(drop),
    )
    try:
        out, _ = process.communicate(timeout=timeout)
        return process.returncode, out, False
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        out, _ = process.communicate()
        return None, out or "", True


def hand_over(path, uid=UNPRIVILEGED):
    """Give a folder and everything in it to the unprivileged user."""
    path = Path(path)
    for item in (path, *path.rglob("*")):
        os.chown(item, uid, uid, follow_symlinks=False)


def processes_of(uid):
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


def kill_user(uid=UNPRIVILEGED, seconds=15):
    """Kill every process of ``uid`` so nothing a model started outlives its case."""
    deadline = time.monotonic() + seconds
    while processes_of(uid):
        if time.monotonic() > deadline:
            raise BacktestError(f"Processes of uid {uid} would not stop.")
        subprocess.run(
            [sys.executable, "-c", "import os, signal; os.kill(-1, signal.SIGKILL)"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=30,
            check=False,
            **privileges(True, uid),
        )
        time.sleep(0.05)


@contextlib.contextmanager
def scratch_folder(prefix):
    """A temporary folder; failing to remove it is logged, never raised."""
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


def clean_environment(environ=None):
    environ = os.environ if environ is None else environ
    return {k: v for k, v in environ.items() if not SECRET_NAMES.search(k)}


def cli_environment(developer_home=None):
    """What `keeplane` gets: no secrets, no PYTHONPATH, the developer's home."""
    env = {k: v for k, v in clean_environment().items() if not k.startswith("PYTHON")}
    if developer_home:
        env["HOME"] = str(developer_home)
        env["PATH"] = (
            str(Path(developer_home) / "bin") + os.pathsep + env.get("PATH", "")
        )
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def scrub(text, environ):
    for name, value in environ.items():
        if SECRET_NAMES.search(name) and len(value) >= 8:
            text = text.replace(value, "[redacted]")
    return text[-LOG_LIMIT:]


# --------------------------------------------------------------- case folders


def make_case_folder(repo, parent, folder):
    """The files of ``parent`` in ``folder``: one commit, no history, no knowledge base."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    archive = subprocess.Popen(
        [
            "git",
            "-c",
            "safe.directory=*",
            "-C",
            str(repo),
            "archive",
            "--format=tar",
            parent,
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        stdin=subprocess.DEVNULL,
    )
    unpack = subprocess.run(
        ["tar", "-x", "-C", str(folder)],
        stdin=archive.stdout,
        capture_output=True,
        timeout=600,
        check=False,
    )
    archive.stdout.close()
    error = archive.stderr.read().decode("utf-8", "replace")
    archive.stderr.close()
    if archive.wait() or unpack.returncode:
        raise BacktestError(f"Could not export commit {parent[:12]}: {error[:200]}")
    # A later knowledge base must not be found by the runtime, nor leak the answer.
    shutil.rmtree(folder / KNOWLEDGE_DIR, ignore_errors=True)
    base = ["git", "-C", str(folder), "-c", "init.defaultBranch=main"]
    identity = ["-c", "user.name=Backtest", "-c", "user.email=backtest@example.test"]
    for command in (
        [*base, "init", "-q"],
        [*base, "remote", "add", "origin", REMOTE],
        [*base, "add", "-A", "."],
        [*base, *identity, "commit", "-q", "--allow-empty", "-m", "Starting point"],
    ):
        subprocess.run(command, check=True, timeout=300, stdin=subprocess.DEVNULL)


def stage_knowledge(source, destination):
    """A read-only copy of the knowledge base without its backtest folder.

    The knowledge base layout keeps ``backtest/cases.md`` inside it, and that
    file lists the scored files, so it is never given to the model.
    """
    source = Path(source)
    if not (source / "README.md").is_file():
        raise BacktestError(
            "--knowledge must be a knowledge base (it has no README.md)."
        )
    destination = Path(destination)
    for path in sorted(source.rglob("*")):
        relative = path.relative_to(source)
        if relative.parts[0] == "backtest" or path.is_symlink():
            continue
        target = destination / relative
        if path.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        elif path.is_file():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, target)
    for root, dirs, files in os.walk(destination):
        os.chmod(root, 0o755)
        for name in files:
            os.chmod(Path(root) / name, 0o644)
    return destination


def check_knowledge_commit(knowledge, base_commit):
    """Refuse a knowledge base that wasn't built from the cases' base commit."""
    try:
        state = json.loads((Path(knowledge) / "state.json").read_text())
        commit = state["commit"]
    except (OSError, ValueError, KeyError, TypeError):
        raise BacktestError(
            "The knowledge base has no readable state.json commit."
        ) from None
    if not (
        isinstance(commit, str)
        and len(commit) >= 7
        and isinstance(base_commit, str)
        and base_commit.startswith(commit)
    ):
        raise BacktestError(
            "The knowledge base was built from a different commit than the "
            "cases' base commit; build it again at the base commit."
        )


def prompt_for(requirement):
    """The one prompt both conditions get. The knowledge condition adds only the
    knowledge note and the server's tools, which ``keeplane code`` supplies."""
    return (
        "Look at this repository without changing it: do not create, edit or "
        "delete any file, and run nothing that modifies anything. Work out which "
        "files in the repository would have to change to carry out the "
        "requirement below. Tests, files under docs/ and .github/ and Markdown "
        "files do not count, so leave them out. End your reply with one JSON "
        'object and nothing after it, in the form {"files": ["path/one", '
        '"path/two"]}, with at most 15 paths relative to the repository root, '
        "the most likely first.\n\nRequirement: " + requirement
    )


# ------------------------------------------------------------------ running


def serve_check(command, env, drop, timeout=30):
    """The knowledge server must answer MCP ``initialize`` and ``tools/list``."""
    requests = [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "backtest-preflight", "version": "1"},
            },
        },
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
    ]
    process = subprocess.Popen(
        command,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        start_new_session=True,
        **privileges(drop),
    )
    try:
        answer, _ = process.communicate(
            "".join(json.dumps(r) + "\n" for r in requests), timeout=timeout
        )
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        process.communicate()
        raise BacktestError("The knowledge server did not answer in time.") from None
    finally:
        with contextlib.suppress(OSError):
            os.killpg(process.pid, signal.SIGKILL)
    replies = {}
    for line in answer.splitlines():
        with contextlib.suppress(ValueError):
            reply = json.loads(line)
            if isinstance(reply, dict) and "id" in reply:
                replies[reply["id"]] = reply
    tools = (replies.get(2, {}).get("result") or {}).get("tools")
    if "result" not in replies.get(1, {}) or not isinstance(tools, list) or not tools:
        raise BacktestError(
            "The knowledge server did not answer initialize and tools/list."
        )


def dollars(value):
    return "$" + format(Decimal(value).quantize(Decimal("0.0001")), "f")


class Runner:
    def __init__(self, options, prices, knowledge):
        self.options = options
        self.prices = prices
        self.knowledge = knowledge  # the staged copy, or None
        self.drop = (
            os.geteuid() == 0 and options.sandbox_users and not options.keep_privileges
        )
        self.env = cli_environment(options.developer_home)
        self.profile = ["--profile", options.profile] if options.profile else []

    def read_usage(self, cwd):
        command = [*self.options.keeplane, "usage", *self.profile]
        code, out, timed_out = run_process(command, cwd, self.env, 60, self.drop)
        if timed_out or code != 0:
            raise UsageUnavailable("`keeplane usage` failed")
        return parse_usage(out)

    def preflight(self):
        """Prove the knowledge base can be served before any case is spent on it."""
        code, out, timed_out = run_process(
            [*self.options.keeplane, "code", "--help", *self.profile],
            Path.cwd(),
            self.env,
            60,
            self.drop,
        )
        if timed_out or code != 0 or "--knowledge" not in out:
            raise BacktestError(
                "`keeplane code` does not offer --knowledge, so the with "
                "condition can't use a knowledge base."
            )
        serve_check(
            [
                *self.options.keeplane,
                "knowledge",
                "serve",
                "--knowledge",
                str(self.knowledge),
            ],
            self.env,
            self.drop,
        )

    def run_case(self, case, condition):
        options = self.options
        record = {
            "pr": case["pr"],
            "condition": condition,
            "files": [],
            "parsed": False,
            "f1": 0.0,
            "recall": 0.0,
            "precision": 0.0,
            "input_tokens": None,
            "output_tokens": None,
            "cost_usd": None,
            "cost_note": None,
            "seconds": None,
            "exit_status": None,
            "knowledge_calls": 0,
        }
        with scratch_folder("keeplane-backtest-") as scratch:
            scratch = Path(scratch)
            work = scratch / "repo"
            make_case_folder(options.repo, case["parent_commit"], work)
            if self.drop:
                hand_over(scratch)
            try:
                before = self.read_usage(work)
            except UsageUnavailable:
                before = None
            command = [
                *options.keeplane,
                "code",
                "--model",
                options.model,
                "--timeout",
                str(options.timeout),
                *self.profile,
            ]
            if condition == "with":
                command += ["--knowledge", str(self.knowledge)]
            command.append(prompt_for(case["requirement"]))
            started = time.monotonic()
            code, out, timed_out = run_process(
                command, work, self.env, options.timeout + GRACE, self.drop
            )
            record["seconds"] = round(time.monotonic() - started, 1)
            record["exit_status"] = "timeout" if timed_out else code
            try:
                after = self.read_usage(work)
            except UsageUnavailable:
                after = None
            if self.drop:
                kill_user()
        self.add_tokens(record, usage_delta(before, after))
        record["knowledge_calls"] = count_knowledge_calls(out)
        files, parsed = parse_answer(out)
        # The same rule as the truth: tests, docs, workflows and Markdown don't count.
        files = [f for f in files if is_scored(f)]
        record["files"], record["parsed"] = files, parsed
        record["f1"], record["recall"], record["precision"] = score(
            files, case["scored_files"]
        )
        logs = Path(options.out) / "logs"
        logs.mkdir(exist_ok=True)
        name = re.sub(r"[^A-Za-z0-9._-]+", "_", f"pr-{case['pr']}--{condition}.log")
        (logs / name).write_text(scrub(out, os.environ))
        return record

    def add_tokens(self, record, delta):
        if delta is None:
            record["cost_note"] = "tokens unavailable"
            return
        record["input_tokens"] = sum(v[0] for v in delta.values())
        record["output_tokens"] = sum(v[1] for v in delta.values())
        costs = [self.prices.cost(m, *v) for m, v in delta.items()]
        if delta and all(c is not None for c in costs):
            record["cost_usd"] = str(sum(costs))
        elif delta:
            record["cost_note"] = "no list price"
        else:
            # Nothing recorded (a failed run): no cost is claimed, which is
            # not the same as costing nothing.
            record["cost_note"] = "no tokens recorded"


def spent(records):
    return sum((Decimal(r["cost_usd"]) for r in records if r["cost_usd"]), Decimal(0))


def write_results(out, document):
    out = Path(out)
    (out / "results.json").write_text(json.dumps(document, indent=2) + "\n")
    (out / "report.md").write_text(build_report([document]))


def outside_repo(path, repo):
    resolved = Path(path).resolve()
    repo = Path(repo).resolve()
    return resolved != repo and repo not in resolved.parents


def run_backtest(options):
    """Run the cases; write results.json and report.md after every case."""
    if not options.cases or not options.model or not options.out:
        raise BacktestError("--cases, --model and --out are required.")
    if not MODEL_NAME.fullmatch(options.model):
        raise BacktestError("Model names start with a letter or digit.")
    if not outside_repo(options.out, options.repo):
        raise BacktestError("--out must be outside the repository.")
    if options.sandbox_users and options.keep_privileges:
        raise BacktestError("--sandbox-users and --keep-privileges exclude each other.")
    if options.sandbox_users and os.geteuid() != 0:
        raise BacktestError("--sandbox-users needs root, in the disposable container.")
    if os.geteuid() == 0 and not (options.sandbox_users or options.keep_privileges):
        raise BacktestError(
            "Running as root: pass --sandbox-users inside the disposable container "
            "(it kills every process of uid 65534), or --keep-privileges to run "
            "everything as root for a rehearsal."
        )
    conditions = CONDITIONS if options.condition == "both" else (options.condition,)
    if "with" in conditions and not options.knowledge:
        raise BacktestError("--knowledge is required for the with condition.")
    if options.max_cost is not None and options.max_cost <= 0:
        raise BacktestError("--max-cost must be more than zero.")
    document = read_cases(options.cases)
    for case in document["cases"]:
        case["scored_files"] = scored_files(
            options.repo, case["parent_commit"], case["merge_commit"]
        )
    prices = Prices(options.price_list)
    if options.model not in prices.rows:
        raise BacktestError(f"No list price for {options.model} (no case was started).")
    options.out = Path(options.out)
    options.out.mkdir(parents=True, exist_ok=True)
    options.keeplane = (
        shlex.split(options.keeplane)
        if options.keeplane
        else default_keeplane_command()
    )
    results = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "price_list_date": prices.date,
        "model": options.model,
        "base_commit": document.get("base_commit"),
        "cutoff_commit": document.get("cutoff_commit"),
        "case_count": len(document["cases"]),
        "conditions": list(conditions),
        "max_cost": None if options.max_cost is None else str(options.max_cost),
        "stopped": None,
        "runs": [],
        "cases": [
            {
                "pr": c["pr"],
                "requirement": c["requirement"],
                "scored_files": c["scored_files"],
            }
            for c in document["cases"]
        ],
    }
    with contextlib.ExitStack() as stack:
        knowledge = None
        if "with" in conditions:
            staging = stack.enter_context(scratch_folder("keeplane-knowledge-"))
            check_knowledge_commit(options.knowledge, document.get("base_commit"))
            knowledge = stage_knowledge(options.knowledge, staging)
        runner = Runner(options, prices, knowledge)
        if knowledge is not None:
            runner.preflight()
        if runner.drop and options.developer_home:
            hand_over(options.developer_home)
        for case in document["cases"]:
            if options.max_cost is not None and spent(results["runs"]) >= Decimal(
                str(options.max_cost)
            ):
                results["stopped"] = (
                    f"Stopped before PR #{case['pr']}: the estimated cost "
                    f"{dollars(spent(results['runs']))} reached --max-cost "
                    f"{dollars(options.max_cost)}."
                )
                print(results["stopped"], flush=True)
                break
            for condition in conditions:
                print(f"== PR #{case['pr']} {condition} knowledge base", flush=True)
                record = runner.run_case(case, condition)
                results["runs"].append(record)
                write_results(options.out, results)
                print(
                    f"   F1 {record['f1']:.2f}, {record['seconds']} s, "
                    f"exit {record['exit_status']}",
                    flush=True,
                )
                if options.max_cost is not None and record["cost_usd"] is None:
                    # Fails closed: without an estimate the limit can't be kept.
                    results["stopped"] = (
                        f"Stopped after PR #{case['pr']} ({condition}): the cost "
                        f"could not be estimated ({record['cost_note']}), so "
                        "--max-cost can't be kept."
                    )
                    print(results["stopped"], flush=True)
                    break
            if results["stopped"]:
                break
    write_results(options.out, results)
    return (options.out / "report.md").read_text()


def default_keeplane_command():
    here = Path(__file__).resolve().parent / "keeplane.py"
    return [sys.executable, str(here)]


# ------------------------------------------------------------------- report


def mean(values):
    values = list(values)
    return sum(values) / len(values) if values else 0.0


def verdict(f1_with, f1_without, n=20):
    """The sentence the report ends on. Compared as printed, to three places."""
    with_, without = round(f1_with, 3), round(f1_without, 3)
    if with_ <= without:
        return VERDICT_NO
    numbers = {"without": f"{without:.3f}", "with_": f"{with_:.3f}", "n": n}
    if round(with_ - without, 3) < NOISE:
        return VERDICT_NOISE.format(**numbers)
    return VERDICT_YES.format(**numbers)


def merge_documents(documents):
    if not documents:
        raise BacktestError("No results to combine.")
    first = documents[0]
    merged = dict(first)
    merged["runs"] = []
    merged["conditions"] = []
    stops = []
    for document in documents:
        if document.get("model") != first.get("model"):
            raise BacktestError("The results files are for different models.")
        if document.get("base_commit") != first.get("base_commit"):
            raise BacktestError("The results files are for different cases.")
        merged["runs"] += document.get("runs", [])
        for condition in document.get("conditions", []):
            if condition not in merged["conditions"]:
                merged["conditions"].append(condition)
        if document.get("stopped"):
            stops.append(document["stopped"])
    merged["stopped"] = " ".join(stops) or None
    merged["build"] = next((d["build"] for d in documents if d.get("build")), None)
    return merged


def tokens_text(value):
    return "n/a" if value is None else format(value, ",")


def cost_text(record_or_total, partial=False):
    if record_or_total is None:
        return "n/a"
    return dollars(record_or_total) + ("+" if partial else "")


def build_report(documents):
    """The Markdown report from one or more results documents."""
    document = merge_documents(documents)
    runs = document["runs"]
    by_condition = {c: [r for r in runs if r["condition"] == c] for c in CONDITIONS}
    present = [c for c in CONDITIONS if by_condition[c]]
    paired = None
    if len(present) == 2:
        both = {r["pr"] for r in by_condition["with"]} & {
            r["pr"] for r in by_condition["without"]
        }
        paired = both
    scored = {
        c: [r for r in by_condition[c] if paired is None or r["pr"] in paired]
        for c in present
    }
    n = (
        len(paired)
        if paired is not None
        else max((len(scored[c]) for c in present), default=0)
    )
    lines = [
        "# Knowledge base backtest",
        "",
        (
            f"Model: {document.get('model')}. Base commit: `{document.get('base_commit')}`. "
            f"Cutoff commit: `{document.get('cutoff_commit')}`."
        ),
        "",
        f"n = {n}, single run. A difference of a few points is noise at this size.",
        "",
    ]
    failed = [r for r in runs if r.get("exit_status") != 0]
    if failed:
        lines += [
            f"{len(failed)} run{'s' if len(failed) != 1 else ''} failed, so there is no verdict.",
            "",
        ]
    elif paired is not None:
        lines += [
            verdict(
                mean(r["f1"] for r in scored["with"]),
                mean(r["f1"] for r in scored["without"]),
                n,
            ),
            "",
        ]
    else:
        lines += ["Only one condition was run, so there is nothing to compare.", ""]
    if document.get("stopped"):
        lines += [document["stopped"], ""]
    if by_condition["with"]:
        used = sum(1 for r in by_condition["with"] if r.get("knowledge_calls"))
        lines += [
            f"Knowledge tools used in {used} of {len(by_condition['with'])} cases.",
            "",
        ]
    lines += [
        "## Totals",
        "",
        (
            "| Condition | Cases | Mean F1 | Mean recall | Mean precision "
            "| Input tokens | Output tokens | Estimated cost |"
        ),
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for condition in present:
        rows = scored[condition]
        every = by_condition[condition]
        known_in = [r["input_tokens"] for r in every if r["input_tokens"] is not None]
        known_out = [
            r["output_tokens"] for r in every if r["output_tokens"] is not None
        ]
        costs = [Decimal(r["cost_usd"]) for r in every if r["cost_usd"] is not None]
        missing = len(every) - len(costs)
        label = {"with": "With knowledge base", "without": "Without"}[condition]
        lines.append(
            f"| {label} | {len(rows)} | {mean(r['f1'] for r in rows):.3f} "
            f"| {mean(r['recall'] for r in rows):.3f} "
            f"| {mean(r['precision'] for r in rows):.3f} "
            f"| {tokens_text(sum(known_in) if known_in else None)} "
            f"| {tokens_text(sum(known_out) if known_out else None)} "
            f"| {cost_text(sum(costs) if costs else None, partial=bool(costs) and missing > 0)} |"
        )
    build = document.get("build")
    if build:
        lines += [
            "",
            "## Knowledge base build",
            "",
            (
                f"The model's tokens to write the knowledge base once: "
                f"{tokens_text(build.get('input_tokens'))} input, "
                f"{tokens_text(build.get('output_tokens'))} output, estimated cost "
                f"{cost_text(build.get('cost_usd'))}. It is not part of the per-case totals above."
            ),
        ]
    lines += ["", "## Per case", ""]
    lines += [
        (
            "| PR | Scored files | Condition | F1 | Recall | Precision | Input tokens "
            "| Output tokens | Estimated cost | Exit | Knowledge calls | Answer |"
        ),
        "| ---: | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- | ---: | --- |",
    ]
    counts = {c["pr"]: len(c["scored_files"]) for c in document.get("cases", [])}
    ordered = sorted(runs, key=lambda r: (-r["pr"], CONDITIONS.index(r["condition"])))
    for r in ordered:
        if r["cost_usd"] is not None:
            cost = dollars(r["cost_usd"])
        else:
            cost = r.get("cost_note") or "n/a"
        answer = (
            f"{len(r['files'])} files" if r["parsed"] else "no answer in the output"
        )
        lines.append(
            f"| #{r['pr']} | {counts.get(r['pr'], '')} | {r['condition']} "
            f"| {r['f1']:.2f} | {r['recall']:.2f} | {r['precision']:.2f} "
            f"| {tokens_text(r['input_tokens'])} | {tokens_text(r['output_tokens'])} "
            f"| {cost} | {r.get('exit_status')} | {r.get('knowledge_calls', '')} "
            f"| {answer} |"
        )
    lines += [
        "",
        (
            "Scores compare the files the model named (at most 15) with the files the "
            "change modified or added (not tests, docs, workflows or Markdown). A case "
            "with no readable answer scores 0. Costs are estimates from the list price "
            f"of {document.get('price_list_date')} (tokens times list price, never a "
            "bill); a trailing + means some runs had no cost. Tokens come from "
            "`keeplane usage`, so they are the model's own and may include "
            "retries."
        ),
        "",
    ]
    return "\n".join(lines)


def run_snapshot(options):
    """Write the tokens `keeplane usage` shows now, for the build's before and after."""
    keeplane = (
        shlex.split(options.keeplane)
        if options.keeplane
        else default_keeplane_command()
    )
    drop = os.geteuid() == 0 and options.sandbox_users and not options.keep_privileges
    profile = ["--profile", options.profile] if options.profile else []
    env = cli_environment(options.developer_home)
    code, out, timed_out = run_process(
        [*keeplane, "usage", *profile], Path.cwd(), env, 60, drop
    )
    try:
        if timed_out or code != 0:
            raise UsageUnavailable("failed")
        totals = parse_usage(out)
    except UsageUnavailable:
        raise BacktestError(
            "`keeplane usage` gave nothing this command can read."
        ) from None
    Path(options.usage_snapshot).write_text(
        json.dumps({m: list(v) for m, v in totals.items()})
    )


def build_usage(before, after, prices):
    """The knowledge base build's tokens and cost, from two usage snapshots."""
    try:
        old = {m: tuple(v) for m, v in json.loads(Path(before).read_text()).items()}
        new = {m: tuple(v) for m, v in json.loads(Path(after).read_text()).items()}
    except (OSError, ValueError, TypeError):
        raise BacktestError("Could not read the build usage snapshots.") from None
    delta = usage_delta(old, new)
    if delta is None:
        return {"input_tokens": None, "output_tokens": None, "cost_usd": None}
    costs = [prices.cost(m, *v) for m, v in delta.items()]
    known = bool(delta) and all(c is not None for c in costs)
    return {
        "input_tokens": sum(v[0] for v in delta.values()),
        "output_tokens": sum(v[1] for v in delta.values()),
        "cost_usd": str(sum(costs)) if known else None,
    }


def run_report(options):
    if not options.report or not options.out:
        raise BacktestError("--report needs results files and --out.")
    documents = []
    for path in options.report:
        try:
            documents.append(json.loads(Path(path).read_text()))
        except (OSError, ValueError):
            raise BacktestError(f"Could not read {path}.") from None
    if options.build_usage:
        documents[0]["build"] = build_usage(
            *options.build_usage, Prices(options.price_list)
        )
    merged = merge_documents(documents)
    out = Path(options.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "results.json").write_text(json.dumps(merged, indent=2) + "\n")
    text = build_report(documents)
    (out / "report.md").write_text(text)
    return text


# ---------------------------------------------------------------- CLI glue


def add_arguments(parser):
    """The options of ``keeplane knowledge backtest`` (and of this module run alone)."""
    parser.add_argument(
        "--report",
        nargs="+",
        metavar="RESULTS",
        help="Combine results.json files into report.md in --out",
    )
    parser.add_argument(
        "--build-usage",
        nargs=2,
        metavar=("BEFORE", "AFTER"),
        type=Path,
        help="--report: usage snapshots taken before and after the knowledge base build",
    )
    parser.add_argument(
        "--usage-snapshot",
        type=Path,
        metavar="FILE",
        help="Write the current `keeplane usage` tokens to FILE and stop",
    )
    parser.add_argument(
        "--cases", type=Path, help="The cases file (written by the selection script)"
    )
    parser.add_argument("--model", help="The model to run")
    parser.add_argument(
        "--out",
        type=Path,
        help="Folder for results.json, report.md and logs; outside the repo",
    )
    parser.add_argument(
        "--knowledge",
        type=Path,
        help="The knowledge base for the with condition (built at the base commit)",
    )
    parser.add_argument(
        "--condition", choices=("with", "without", "both"), default="both"
    )
    parser.add_argument(
        "--max-cost",
        type=Decimal,
        help="Stop before the next case once the estimated cost in US dollars reaches this",
    )
    parser.add_argument(
        "--repo",
        type=Path,
        default=Path.cwd(),
        help="The Git repo the cases come from (full history)",
    )
    parser.add_argument("--keeplane", help="The command to run (default: this CLI)")
    parser.add_argument("--timeout", type=int, default=300, help="Seconds per case")
    parser.add_argument("--price-list", default=str(PRICE_LIST))
    parser.add_argument(
        "--developer-home", type=Path, help="The signed-in developer's home folder"
    )
    parser.add_argument(
        "--sandbox-users",
        action="store_true",
        help="In the disposable container, as root, run the CLI as uid 65534 and kill its processes after each case",
    )
    parser.add_argument(
        "--keep-privileges",
        action="store_true",
        help="As root, run everything as root (rehearsals with a fake command)",
    )
    parser.add_argument("--profile", help="Default: ~/.config/keeplane/account")
    return parser


DEFAULTS = {
    "report": None,
    "build_usage": None,
    "usage_snapshot": None,
    "cases": None,
    "model": None,
    "out": None,
    "knowledge": None,
    "condition": "both",
    "max_cost": None,
    "repo": None,
    "keeplane": None,
    "timeout": 300,
    "price_list": str(PRICE_LIST),
    "developer_home": None,
    "sandbox_users": False,
    "keep_privileges": False,
    "profile": None,
}


def with_defaults(args):
    """The parsed options of the group's own parser, with every option this run uses.

    The CLI's ``knowledge backtest`` parser may name fewer options than this
    module's own; the rest take these defaults.
    """
    values = dict(DEFAULTS)
    values.update({k: v for k, v in vars(args).items() if k in DEFAULTS})
    if values["repo"] is None:
        values["repo"] = Path.cwd()
    if values["max_cost"] is not None:
        values["max_cost"] = Decimal(str(values["max_cost"]))
    return argparse.Namespace(**values)


def run(args):
    """Run whichever mode the options name.

    Returns the text to print (the report), or None. A known error is printed
    to standard error and ends the command with status 2.
    """
    if getattr(args, "select", False):
        print(
            "Cases are chosen by tests/support/select_backtest_cases.py, "
            "not by this command; pass its cases file with --cases.",
            file=sys.stderr,
        )
        raise SystemExit(2)
    options = with_defaults(args)
    try:
        if options.usage_snapshot:
            return run_snapshot(options)
        if options.report:
            return run_report(options)
        return run_backtest(options)
    except BacktestError as error:
        print(str(error), file=sys.stderr)
        raise SystemExit(2) from None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    add_arguments(parser)
    result = run(parser.parse_args(argv))
    if isinstance(result, str):
        print(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
