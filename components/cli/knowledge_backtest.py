"""Score a knowledge base with a backtest of past changes (Spec 013 K4, ADR 031 section 4).

Two modes of ``keeplane knowledge backtest``:

(default)      run each case of the cases file, with and without the knowledge
               base, through ``keeplane code`` and score the files the model names.
``--report``   combine one or more results files into the report.

The cases are chosen by rule by a script outside the shipped CLI
(``tests/support/select_backtest_cases.py``). The cases file holds only the
pull request number, commit, parent commit and requirement, and the rule; the
scored files are read from Git (the commit against its first parent) when a
case is scored.

Each case runs in a fresh folder holding only the files of the change's parent
commit (``git archive``), committed once with no history, so the model cannot
look the real change up. The folder's own ``docs/knowledge`` is removed so the
runtime finds a knowledge base only when the run passes one. The model gets the
requirement only; the cases file is read by this process alone.

Tokens per case are the change in ``keeplane usage`` ("This month") across one
case, so cases run one at a time and nobody else should use the account
meanwhile. Cost is tokens times the shipped list price (ADR 029): an estimate.

Other modes: ``--plan`` (the spending limit split between the jobs and the
expected cost), ``--write-key`` and ``--check-baseline`` (the kept run without
the knowledge base) and ``--build-usage BEFORE AFTER --reserve USD`` (the
knowledge base build stayed in its reserve).
"""

import argparse
import contextlib
import fnmatch
import hashlib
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
from decimal import ROUND_DOWN, Decimal
from pathlib import Path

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
KNOWLEDGE_TOOLS = (
    "kb_uses",
    "kb_entry_points",
    "kb_tests_for",
    "kb_touches",
    "kb_changes_with",
)
MIN_MEAN_F1 = Decimal("0.10")  # below this for both conditions, there is no verdict
NOT_PROOF = "A difference this small over {n} cases from one run is not proof."
BUILD_RESERVE = Decimal("0.50")  # the build is one call of at most 800 tokens
SHARE_STEP = Decimal("0.50")  # a job's share is rounded down to this
MARGIN = Decimal("1.25")  # a case may cost this much more than the dearest so far
CASE_FLOOR = Decimal("0.50")  # what the first case is assumed to cost
CACHE_WRITE, CACHE_READ = Decimal("1.25"), Decimal("0.1")  # times the input price
# What a case is expected to use, for the cost shown before the run: the
# input measured on the last run, and an assumed answer length.
EXPECTED_INPUT_TOKENS = 250_000
EXPECTED_OUTPUT_TOKENS = 3_000
CASE_COUNT = 20
MAX_TOTAL = Decimal(15)  # the owner's limit; raising it is the owner's call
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


class Rule:
    """Which files a case scores and which pull requests can be cases.

    One object feeds the selection, the truth, the filter on the model's
    answer and the wording of the prompt, so they cannot drift apart. It is
    written into the cases file, so the cases hash covers it.
    """

    FIELDS = (
        "extensions",
        "excluded_prefixes",
        "excluded_segments",
        "excluded_names",
        "bot_markers",
        "min_files",
        "max_files",
    )

    def __init__(
        self,
        extensions,
        excluded_prefixes,
        excluded_segments,
        excluded_names,
        bot_markers,
        min_files=1,
        max_files=12,
    ):
        self.extensions = tuple(extensions)
        self.excluded_prefixes = tuple(excluded_prefixes)
        self.excluded_segments = tuple(excluded_segments)
        self.excluded_names = tuple(excluded_names)
        self.bot_markers = tuple(m.lower() for m in bot_markers)
        self.min_files, self.max_files = int(min_files), int(max_files)

    def to_dict(self):
        return {name: getattr(self, name) for name in self.FIELDS}

    @classmethod
    def from_dict(cls, data):
        if data is None:
            return DOLPHINSCHEDULER
        try:
            return cls(**{name: data[name] for name in cls.FIELDS})
        except (KeyError, TypeError, ValueError):
            raise BacktestError("The cases file's rule is not readable.") from None

    def is_scored(self, path):
        """Scored: a wanted extension, outside test folders, docs and the like."""
        if not path.endswith(self.extensions):
            return False
        if path.startswith(self.excluded_prefixes):
            return False
        wrapped = "/" + path  # so a test folder at the root is caught too
        if any(segment in wrapped for segment in self.excluded_segments):
            return False
        return not any(
            fnmatch.fnmatchcase(path.rsplit("/", 1)[-1], pattern)
            for pattern in self.excluded_names
        )

    def is_bot(self, name, email):
        text = f"{name} {email}".lower()
        return any(marker in text for marker in self.bot_markers)

    def describe(self):
        """The sentence the prompt gives the model about what does not count."""
        return (
            "Only source and settings files count: "
            + ", ".join(self.extensions)
            + " files. Tests, and anything under "
            + ", ".join(self.excluded_prefixes)
            + " do not count, so leave them out."
        )


# Apache DolphinScheduler: Java wired by Spring, MyBatis and YAML settings.
DOLPHINSCHEDULER = Rule(
    extensions=(".java", ".py", ".xml", ".yaml", ".yml", ".properties", ".sql"),
    excluded_prefixes=("docs/", ".github/", "dolphinscheduler-ui/"),
    excluded_segments=("/src/test/", "/test/", "/tests/"),
    excluded_names=("*Test.java", "*Tests.java", "*IT.java", "test_*.py"),
    bot_markers=("[bot]", "dependabot", "renovate"),
)


def is_scored(path, rule=None):
    return (rule or DOLPHINSCHEDULER).is_scored(path)


def scored_files(repo, parent, commit, rule=None):
    """Files the change modified or added (never deleted) that the rule scores."""
    raw = git(
        repo, "diff", "--name-status", "--no-renames", "-z", parent, commit
    ).split("\0")
    found = []
    for status, path in zip(raw[0::2], raw[1::2]):
        if status in ("M", "A") and is_scored(path, rule):
            found.append(path)
    return sorted(set(found))


def read_cases(path):
    """The cases document from the JSON block of a cases file."""
    try:
        text = Path(path).read_text()
        blocks = re.findall(r"```json\n(.*?)\n```", text, flags=re.DOTALL)
        document = json.loads(blocks[-1])
        for case in document["cases"]:
            case["pr"], case["parent_commit"], case["commit"], case["requirement"]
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


def tool_of(name):
    """Which of the five questions a runtime tool name is, or None.

    The runtime names an MCP tool after its server, then an underscore, then the
    tool's own name; the match is on the end of the name.
    """
    if isinstance(name, str):
        for tool in KNOWLEDGE_TOOLS:
            if name == tool or name.endswith("_" + tool):
                return tool
    return None


def answer_size(part):
    """Characters of what a tool answered: its output, or its error text."""
    state = part.get("state")
    if not isinstance(state, dict):
        return 0
    value = state.get("output")
    if value is None:
        value = state.get("error")
    if value is None:
        return 0
    return len(value) if isinstance(value, str) else len(json.dumps(value))


def tool_usage(output):
    """``{tool: {"calls": n, "chars": c}}`` for the five questions, from the events.

    Read by the harness after the case, from the runtime's event stream, never
    by the model. A call is one tool-use id (the runtime may print it twice).
    """
    calls = {}
    anonymous = 0
    for event in runtime_events(output):
        part = event.get("part")
        if event.get("type") != "tool_use" or not isinstance(part, dict):
            continue
        tool = tool_of(part.get("tool"))
        if tool is None:
            continue
        key = part.get("callID") or part.get("id")
        if key is None:
            anonymous += 1
            key = ("anonymous", anonymous)
        calls[(tool, str(key) if not isinstance(key, tuple) else key)] = answer_size(
            part
        )
    usage = {tool: {"calls": 0, "chars": 0} for tool in KNOWLEDGE_TOOLS}
    for (tool, _), chars in calls.items():
        usage[tool]["calls"] += 1
        usage[tool]["chars"] += chars
    return usage


def count_knowledge_calls(output):
    return sum(v["calls"] for v in tool_usage(output).values())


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
    if any("didn't report tokens" in line for line in lines):
        # Totals that may be low can't be compared: no verdict.
        raise UsageUnavailable("requests without tokens")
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

    def cost(self, model, tokens_in, tokens_out, cache_write=0, cache_read=0):
        """Estimated US dollars, or None when the model has no list price.

        ``tokens_in`` includes cached input (the gateway counts cache reads and
        writes in prompt tokens). When the usage gives the cache parts
        separately, writes are priced at 1.25 times and reads at 0.1 times the
        input price; otherwise all input is priced at the list price.
        """
        price = self.rows.get(model)
        if price is None:
            return None
        plain = tokens_in - cache_write - cache_read
        if plain < 0:
            return None
        weighted = plain + CACHE_WRITE * cache_write + CACHE_READ * cache_read
        return (price[0] * weighted + price[1] * tokens_out) / Decimal(1_000_000)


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


def stage_index(source, destination):
    """A read-only copy of the index folder: regular files only, no links.

    It is built at the base commit, so it holds no history after it.
    """
    source = Path(source)
    if not (source / "manifest.json").is_file():
        raise BacktestError("--index must be an index (it has no manifest.json).")
    destination = Path(destination)
    for path in sorted(source.rglob("*")):
        if path.is_symlink():
            continue
        target = destination / path.relative_to(source)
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


def check_index_commit(index, base_commit):
    """Refuse an index that wasn't built from exactly the cases' base commit."""
    try:
        commit = json.loads((Path(index) / "manifest.json").read_text())["commit"]
    except (OSError, ValueError, KeyError, TypeError):
        raise BacktestError("The index has no readable manifest commit.") from None
    if not (isinstance(commit, str) and commit and commit == base_commit):
        raise BacktestError(
            "The index was built from a different commit than the cases' base "
            "commit; build it again at the base commit."
        )


def prompt_for(requirement, rule=None):
    """The one prompt both conditions get. The knowledge condition adds only the
    knowledge note and the server's tools, which ``keeplane code`` supplies."""
    return (
        "Look at this repository without changing it: do not create, edit or "
        "delete any file, and run nothing that modifies anything. Work out which "
        "files in the repository would have to change to carry out the "
        "requirement below. " + (rule or DOLPHINSCHEDULER).describe() + " End "
        "your reply with one JSON object and nothing after it, in the form "
        '{"files": ["path/one", "path/two"]}, with at most 15 paths relative to '
        "the repository root, the most likely first.\n\nRequirement: " + requirement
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
    if "result" not in replies.get(1, {}) or not isinstance(tools, list):
        raise BacktestError(
            "The knowledge server did not answer initialize and tools/list."
        )
    names = sorted(t.get("name") for t in tools if isinstance(t, dict))
    if names != sorted(KNOWLEDGE_TOOLS):
        raise BacktestError(
            "The knowledge server lists the wrong tools; it must list exactly "
            + ", ".join(KNOWLEDGE_TOOLS)
            + "."
        )


def dollars(value):
    return "$" + format(Decimal(value).quantize(Decimal("0.0001")), "f")


class Runner:
    def __init__(self, options, prices, knowledge, index, rule=None):
        self.options = options
        self.prices = prices
        self.knowledge = knowledge  # the staged copy, or None
        self.index = index  # the staged index, or None
        self.rule = rule or DOLPHINSCHEDULER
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
        if timed_out or code != 0 or "--knowledge" not in out or "--index" not in out:
            raise BacktestError(
                "`keeplane code` does not offer --knowledge and --index, so the "
                "with condition can't use a knowledge base."
            )
        serve_check(
            [
                *self.options.keeplane,
                "knowledge",
                "serve",
                "--knowledge",
                str(self.knowledge),
                "--index",
                str(self.index),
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
            "questions": {},
            "models": [],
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
                command += ["--index", str(self.index)]
            command.append(prompt_for(case["requirement"], self.rule))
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
        delta = usage_delta(before, after)
        self.add_tokens(record, delta)
        record["models"] = sorted(delta) if delta else []
        record["questions"] = tool_usage(out)
        record["knowledge_calls"] = sum(
            v["calls"] for v in record["questions"].values()
        )
        files, parsed = parse_answer(out)
        # The same rule as the truth: tests, docs and the like don't count.
        files = [f for f in files if is_scored(f, self.rule)]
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


def dearest(records):
    """The most one case has cost so far: its runs' costs added up."""
    per_case = {}
    for record in records:
        if record["cost_usd"]:
            per_case[record["pr"]] = per_case.get(record["pr"], Decimal(0)) + Decimal(
                record["cost_usd"]
            )
    return max(per_case.values(), default=Decimal(0))


def write_results(out, document):
    out = Path(out)
    (out / "results.json").write_text(json.dumps(document, indent=2) + "\n")
    (out / "report.md").write_text(build_report([document]))


def outside_repo(path, repo):
    resolved = Path(path).resolve()
    repo = Path(repo).resolve()
    return resolved != repo and repo not in resolved.parents


def file_sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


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
    if "with" in conditions and not (options.knowledge and options.index):
        raise BacktestError(
            "--knowledge and --index are required for the with condition."
        )
    if options.max_cost is None or options.max_cost <= 0:
        raise BacktestError("--max-cost is required and must be more than zero.")
    if options.max_cost > MAX_TOTAL:
        raise BacktestError(f"--max-cost is at most {dollars(MAX_TOTAL)}.")
    document = read_cases(options.cases)
    rule = Rule.from_dict(document.get("rule"))
    for case in document["cases"]:
        case["scored_files"] = scored_files(
            options.repo, case["parent_commit"], case["commit"], rule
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
    expected = expected_cost(prices, options.model, len(document["cases"])) * len(
        conditions
    )
    print(
        f"Expected cost about {dollars(expected)}; this run stops at "
        f"{dollars(options.max_cost)}.",
        flush=True,
    )
    results = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "price_list_date": prices.date,
        "model": options.model,
        "base_commit": document.get("base_commit"),
        "cutoff_commit": document.get("cutoff_commit"),
        "cases_sha256": file_sha256(options.cases),
        "case_count": len(document["cases"]),
        "conditions": list(conditions),
        "max_cost": str(options.max_cost),
        "expected_cost": str(expected),
        "timeout": options.timeout,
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
        knowledge = index = None
        if "with" in conditions:
            staging = stack.enter_context(scratch_folder("keeplane-knowledge-"))
            check_index_commit(options.index, document.get("base_commit"))
            knowledge = stage_knowledge(options.knowledge, Path(staging) / "knowledge")
            index = stage_index(options.index, Path(staging) / "index")
            os.chmod(staging, 0o755)
        runner = Runner(options, prices, knowledge, index, rule)
        if knowledge is not None:
            runner.preflight()
        if runner.drop and options.developer_home:
            hand_over(options.developer_home)
        limit = Decimal(str(options.max_cost))
        for case in document["cases"]:
            total = spent(results["runs"])
            worst = max(dearest(results["runs"]), CASE_FLOOR)
            if total + MARGIN * worst > limit:
                results["stopped"] = (
                    f"Stopped before PR #{case['pr']}: the estimated cost "
                    f"{dollars(total)} plus 25% over the dearest case so far "
                    f"({dollars(MARGIN * worst)}) would pass the spending limit "
                    f"{dollars(limit)}."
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
                if record["cost_usd"] is None:
                    # Fails closed: without an estimate the limit can't be kept.
                    results["stopped"] = (
                        f"Stopped after PR #{case['pr']} ({condition}): the cost "
                        f"could not be estimated ({record['cost_note']}), so the "
                        "spending limit can't be kept."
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


def percent(part, whole):
    return f"{abs(part - whole) / whole * 100:.1f}%"


def pass_mark(with_runs, without_runs, case_count):
    """``(passed, sentence)`` for the fixed pass mark, or ``(None, reason)`` for none.

    Passes when total input tokens with the knowledge base are lower than
    without it AND the mean F1 with it is at least the mean without it (both
    to three decimals). No verdict when a run failed, timed out or has no
    token count, when fewer cases ran than were chosen, when the spending
    limit stopped the run (the caller checks that), or when both mean F1
    values are below 0.10.
    """
    runs = [*with_runs, *without_runs]
    failed = [r for r in runs if r.get("exit_status") != 0]
    if failed:
        word = "run" if len(failed) == 1 else "runs"
        return (
            None,
            f"{len(failed)} {word} failed or timed out, so there is no verdict.",
        )
    if any(r.get("input_tokens") is None for r in runs):
        return None, "Some runs have no token count, so there is no verdict."
    if len(with_runs) != case_count or len(without_runs) != case_count:
        return None, (
            f"Only {min(len(with_runs), len(without_runs))} of {case_count} cases ran "
            "under both conditions, so there is no verdict."
        )
    f1_with = round(mean(r["f1"] for r in with_runs), 3)
    f1_without = round(mean(r["f1"] for r in without_runs), 3)
    if Decimal(str(f1_with)) < MIN_MEAN_F1 and Decimal(str(f1_without)) < MIN_MEAN_F1:
        return None, (
            f"No verdict: both mean F1 scores are below {MIN_MEAN_F1} "
            f"({f1_with:.3f} with, {f1_without:.3f} without), so the comparison says nothing."
        )
    tokens_with = sum(r["input_tokens"] for r in with_runs)
    tokens_without = sum(r["input_tokens"] for r in without_runs)
    fewer = tokens_with < tokens_without
    no_worse = f1_with >= f1_without
    scores = f"mean F1 {f1_with:.3f} with, {f1_without:.3f} without"
    proof = NOT_PROOF.format(n=case_count)
    if fewer and no_worse:
        return True, (
            f"Pass: the knowledge base used {percent(tokens_with, tokens_without)} "
            f"fewer input tokens at a score that is no worse ({scores}). {proof}"
        )
    if fewer:
        text = (
            f"the score was worse ({scores}), although it used "
            f"{percent(tokens_with, tokens_without)} fewer input tokens"
        )
    elif no_worse and tokens_with == tokens_without:
        text = f"it did not use fewer input tokens (the same number; {scores})"
    elif no_worse:
        text = (
            f"it used {percent(tokens_with, tokens_without)} more input tokens "
            f"(the score was no worse: {scores})"
        )
    else:
        text = (
            f"it used {'the same number of' if tokens_with == tokens_without else percent(tokens_with, tokens_without) + ' more'} "
            f"input tokens and the score was worse ({scores})"
        )
    return False, f"Fail: {text}. {proof}"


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
        if document.get("cases_sha256") != first.get("cases_sha256"):
            raise BacktestError("The results files are for different cases.")
        if document.get("timeout") != first.get("timeout"):
            raise BacktestError("The results files used different per-case limits.")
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


def questions_table(runs):
    """Per tool: calls, answer characters and the tokens they are estimated to take."""
    total = {tool: {"calls": 0, "chars": 0} for tool in KNOWLEDGE_TOOLS}
    for record in runs:
        for tool, numbers in (record.get("questions") or {}).items():
            if tool in total:
                total[tool]["calls"] += numbers.get("calls", 0)
                total[tool]["chars"] += numbers.get("chars", 0)
    lines = [
        "## Questions used",
        "",
        (
            "From the runtime's event stream in the cases with the knowledge base. "
            "Tokens are an estimate: answer characters divided by 4."
        ),
        "",
        "| Tool | Calls | Answer characters | Estimated tokens |",
        "| --- | ---: | ---: | ---: |",
    ]
    for tool in KNOWLEDGE_TOOLS:
        n = total[tool]
        lines.append(
            f"| {tool} | {n['calls']} | {format(n['chars'], ',')} "
            f"| {format(n['chars'] // 4, ',')} |"
        )
    calls = sum(n["calls"] for n in total.values())
    chars = sum(n["chars"] for n in total.values())
    lines.append(
        f"| All | {calls} | {format(chars, ',')} | {format(chars // 4, ',')} |"
    )
    return lines


def build_report(documents, baseline_run=None, earlier_runs=()):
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
    case_count = document.get("case_count") or len(document.get("cases", []))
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
    if baseline_run:
        lines += [
            f"The run without the knowledge base is the kept result of workflow run {baseline_run}.",
            "",
        ]
    if earlier_runs:
        lines += [
            "Earlier paid runs on these same cases (repeated runs tune towards them): "
            + ", ".join(str(r) for r in earlier_runs)
            + ".",
            "",
        ]
    lines += [
        (
            "The target repo's own AGENTS.md and CLAUDE.md, if it has them, are loaded "
            "by the runtime in both conditions alike."
        ),
        "",
    ]
    models = {
        c: {m for r in by_condition[c] for m in r.get("models", [])} for c in present
    }
    if len(present) == 2 and models["with"] != models["without"]:
        lines += [
            "The two conditions ran on different model IDs, so there is no verdict.",
            "",
        ]
    elif len(present) == 2 and document.get("stopped"):
        lines += ["No verdict: the spending limit stopped the run.", ""]
    elif len(present) == 2:
        _, sentence = pass_mark(scored["with"], scored["without"], case_count)
        lines += [sentence, ""]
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
    lines += [
        "",
        (
            "Input tokens are the usage totals `keeplane usage` reports for each case. "
            "The gateway (agentgateway v1.6.0) counts cache reads and cache creation "
            "in prompt tokens, so they are included."
        ),
    ]
    if by_condition["with"]:
        lines += [""] + questions_table(by_condition["with"])
    build = document.get("build")
    if build:
        lines += [
            "",
            "## Knowledge base build",
            "",
            (
                f"The model's tokens to write the overview once: "
                f"{tokens_text(build.get('input_tokens'))} input, "
                f"{tokens_text(build.get('output_tokens'))} output, estimated cost "
                f"{cost_text(build.get('cost_usd'))}. It is not part of the totals or the pass mark."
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
    lines += ["", "## Requirements", ""]
    lines += [
        (
            "The text the model got for each case, after stripping, so you can judge "
            "whether it is too thin or gives the answer away."
        ),
        "",
    ]
    for case in sorted(document.get("cases", []), key=lambda c: -c["pr"]):
        lines.append(f"- #{case['pr']}: {case.get('requirement', '')}")
    lines += [
        "",
        (
            "Scores compare the files the model named (at most 15) with the files the "
            "change modified or added that the rule scores. A case "
            "with no readable answer scores 0. Costs are estimates from the list price "
            f"of {document.get('price_list_date')} (tokens times list price, never a "
            "bill); a trailing + means some runs had no cost."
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


def expected_cost(prices, model, cases):
    """Dollars one condition's cases are expected to cost: an estimate."""
    cost = prices.cost(
        model, EXPECTED_INPUT_TOKENS * cases, EXPECTED_OUTPUT_TOKENS * cases
    )
    if cost is None:
        raise BacktestError(f"No list price for {model}.")
    return cost


def plan_budget(total, reuse_baseline, prices, model, cases=CASE_COUNT):
    """Split one spending limit over the jobs that spend, and state the expected cost.

    The knowledge base build gets a fixed reserve; the with job and, when the
    baseline is not reused, the without job split the rest equally (rounded
    down to the cent, so the shares never add up to more than the limit).
    """
    try:
        total = Decimal(str(total))
    except ArithmeticError:
        raise BacktestError("The spending limit is a number of US dollars.") from None
    if not total.is_finite() or total <= 0:
        raise BacktestError("The spending limit must be more than zero.")
    if total > MAX_TOTAL:
        raise BacktestError(
            f"The spending limit is at most {dollars(MAX_TOTAL)}; raising it is the owner's call."
        )
    if total <= BUILD_RESERVE:
        raise BacktestError(
            f"The spending limit must be more than the {dollars(BUILD_RESERVE)} "
            "kept for building the knowledge base."
        )
    conditions = ["with"] if reuse_baseline else ["with", "without"]

    def split(jobs):
        each = ((total - BUILD_RESERVE) / jobs / SHARE_STEP).to_integral_value(
            rounding=ROUND_DOWN
        ) * SHARE_STEP
        return each.quantize(Decimal("0.01"))

    # Reusing the baseline does not raise the with job's share: it stays what
    # it would be with both jobs, so the unused money is a margin, not spending.
    share = split(2)
    per_condition = expected_cost(prices, model, cases)
    if per_condition > share:
        raise BacktestError(
            f"One condition is expected to cost about {dollars(per_condition)} but "
            f"its share of the limit is {dollars(share)}; the run could not finish."
        )
    expected = per_condition * len(conditions) + BUILD_RESERVE
    return {
        "limit": str(total),
        "build_reserve": str(BUILD_RESERVE),
        "job_share": str(share),
        "conditions": conditions,
        "expected_cost": str(expected.quantize(Decimal("0.01"))),
        "expected_per_condition": str(per_condition.quantize(Decimal("0.01"))),
    }


def run_plan(options):
    if options.max_total_usd is None or not options.model:
        raise BacktestError("--plan needs --max-total-usd and --model.")
    plan = plan_budget(
        options.max_total_usd,
        options.reuse_baseline,
        Prices(options.price_list),
        options.model,
        options.case_count,
    )
    return json.dumps(plan)


# The kept run without the knowledge base.

SETTINGS_FILES = ("opencode_adapter.py", "instructions.py", "coding.py")


def settings_hash(cli_dir=None):
    """A hash of the code that writes the runtime's settings and prompt text."""
    cli_dir = Path(cli_dir or Path(__file__).resolve().parent)
    digest = hashlib.sha256()
    for name in SETTINGS_FILES:
        try:
            digest.update(name.encode() + b"\0" + (cli_dir / name).read_bytes())
        except OSError:
            raise BacktestError(
                f"Could not read {name} for the settings hash."
            ) from None
    return digest.hexdigest()


def prompt_hash(rule=None):
    return hashlib.sha256(prompt_for("{requirement}", rule).encode()).hexdigest()


def baseline_key(options, models, timeout=None):
    """What must be equal for an earlier run without the knowledge base to be reused."""
    document = read_cases(options.cases)
    return {
        "format": 1,
        "model": options.model,
        "resolved_models": sorted(models),
        "cases_sha256": file_sha256(options.cases),
        "prompt_sha256": prompt_hash(Rule.from_dict(document.get("rule"))),
        "runtime_version": options.runtime_version,
        "runtime_sha256": options.runtime_sha256,
        "runtime_settings_sha256": settings_hash(),
        "per_case_timeout": options.timeout if timeout is None else timeout,
        "answer_limit": ANSWER_LIMIT,
        "harness_commit": options.harness_commit,
        "cutoff": document.get("cutoff_commit"),
    }


def complete_baseline(results, cases):
    """The kept run must hold every case, all finished, none stopped."""
    runs = results.get("runs", [])
    if results.get("conditions") != ["without"] or results.get("stopped"):
        raise BacktestError(
            "The kept run is not a finished run without the knowledge base."
        )
    wanted = {c["pr"] for c in cases}
    if {r.get("pr") for r in runs} != wanted or len(runs) != len(wanted):
        raise BacktestError("The kept run does not hold every case once.")
    if any(r.get("exit_status") != 0 or r.get("input_tokens") is None for r in runs):
        raise BacktestError("The kept run has a failed or timed-out case.")
    if results.get("case_count") != len(wanted):
        raise BacktestError("The kept run is for a different number of cases.")


def write_key(options):
    """Write the key beside the results of the run without the knowledge base."""
    results = json.loads((Path(options.out) / "results.json").read_text())
    models = {m for r in results["runs"] for m in r.get("models", [])}
    key = baseline_key(options, models, results.get("timeout"))
    path = Path(options.write_key)
    path.write_text(json.dumps({"key": key, "run_id": options.run_id}, indent=2) + "\n")
    return f"Wrote the baseline key to {path}."


def check_baseline(options):
    """Refuse a kept run whose key differs in any field, or that is incomplete."""
    folder = Path(options.check_baseline)
    try:
        kept = json.loads((folder / "baseline-key.json").read_text())["key"]
        results = json.loads((folder / "results.json").read_text())
    except (OSError, ValueError, KeyError, TypeError):
        raise BacktestError("The kept run has no readable key and results.") from None
    try:
        saved = json.loads((folder / "baseline-key.json").read_text())
    except (OSError, ValueError):
        raise BacktestError("The kept run has no readable key.") from None
    if not options.baseline_run or str(saved.get("run_id")) != str(
        options.baseline_run
    ):
        raise BacktestError("The kept run's key is for a different workflow run.")
    document = read_cases(options.cases)
    for field, wanted in (
        ("model", options.model),
        ("cases_sha256", file_sha256(options.cases)),
        ("base_commit", document.get("base_commit")),
        ("timeout", options.timeout),
    ):
        if results.get(field) != wanted:
            raise BacktestError(
                f"The kept run's results differ from this run ({field}); "
                "run without baseline_run to pay for a new one."
            )
    expected = baseline_key(options, kept.get("resolved_models") or [])
    differing = sorted(k for k in expected if kept.get(k) != expected[k])
    if differing or not kept.get("resolved_models"):
        raise BacktestError(
            "The kept run does not match this run ("
            + ", ".join(differing or ["resolved_models"])
            + "); run without baseline_run to pay for a new one."
        )
    complete_baseline(results, read_cases(options.cases)["cases"])
    return f"The kept run from workflow run {options.baseline_run or '?'} matches."


def check_build_cost(options):
    """The build's cost must be known and inside its reserve."""
    build = build_usage(*options.build_usage, Prices(options.price_list))
    reserve = Decimal(str(options.reserve))
    if build["cost_usd"] is None:
        raise BacktestError("The knowledge base build's cost could not be estimated.")
    cost = Decimal(build["cost_usd"])
    if cost > reserve:
        raise BacktestError(
            f"The knowledge base build cost {dollars(cost)}, over its reserve of {dollars(reserve)}."
        )
    return f"The build cost {dollars(cost)} of its {dollars(reserve)} reserve."


def earlier_runs(files, cases_sha256, this_run):
    """Run IDs of earlier key files for the same cases, oldest first."""
    found = set()
    for path in files:
        try:
            data = json.loads(Path(path).read_text())
            if data["key"]["cases_sha256"] == cases_sha256 and str(
                data["run_id"]
            ) != str(this_run):
                found.add(str(data["run_id"]))
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return sorted((r for r in found if r.isdigit()), key=int)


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
    earlier = earlier_runs(
        options.earlier_keys, merged.get("cases_sha256"), options.run_id
    )
    out = Path(options.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "results.json").write_text(json.dumps(merged, indent=2) + "\n")
    text = build_report(documents, options.baseline_run, earlier)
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
        "--index",
        type=Path,
        help="The index for the with condition (built at the base commit)",
    )
    parser.add_argument(
        "--condition", choices=("with", "without", "both"), default="both"
    )
    parser.add_argument(
        "--max-cost",
        type=Decimal,
        help="This job's share of the spending limit in US dollars (at most 15); "
        "it stops before a case that could pass it",
    )
    parser.add_argument("--plan", action="store_true", help="Print the budget as JSON")
    parser.add_argument(
        "--max-total-usd", type=Decimal, help="--plan: the whole run's limit"
    )
    parser.add_argument(
        "--reuse-baseline", action="store_true", help="--plan: no without job"
    )
    parser.add_argument("--case-count", type=int, default=CASE_COUNT)
    parser.add_argument(
        "--write-key",
        type=Path,
        metavar="FILE",
        help="Write the baseline key (after the without run)",
    )
    parser.add_argument(
        "--check-baseline",
        type=Path,
        metavar="DIR",
        help="Check a downloaded kept run against this run's key",
    )
    parser.add_argument("--runtime-version")
    parser.add_argument("--runtime-sha256")
    parser.add_argument("--harness-commit")
    parser.add_argument("--run-id", help="This workflow run's ID")
    parser.add_argument(
        "--baseline-run", help="The run whose without results are reused"
    )
    parser.add_argument("--earlier-keys", nargs="*", default=[], metavar="FILE")
    parser.add_argument(
        "--reserve",
        type=Decimal,
        help="--build-usage: the build's reserve in US dollars",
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
    "index": None,
    "plan": False,
    "max_total_usd": None,
    "reuse_baseline": False,
    "case_count": CASE_COUNT,
    "write_key": None,
    "check_baseline": None,
    "runtime_version": None,
    "runtime_sha256": None,
    "harness_commit": None,
    "run_id": None,
    "baseline_run": None,
    "earlier_keys": [],
    "reserve": None,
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
    for name in ("max_cost", "max_total_usd", "reserve"):
        if values[name] is not None:
            values[name] = Decimal(str(values[name]))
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
        if options.plan:
            return run_plan(options)
        if options.write_key:
            return write_key(options)
        if options.check_baseline:
            return check_baseline(options)
        if options.build_usage and options.reserve is not None and not options.report:
            return check_build_cost(options)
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
