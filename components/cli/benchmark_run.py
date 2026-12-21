"""`keeplane benchmark run|list|price`: run a suite of tasks on a model.

Every task runs in a fresh temporary folder holding only the task's `repo/`,
through `keeplane code` itself (one turn, in a child process, so the runtime,
the relay and the gateway are the ones developers meet). Everything that needs
the sign-in (the turn, `keeplane usage --json`, the model's price) is also a
child `keeplane` command; this process never reads the profile. That is what
lets the CI container run the turn as an unprivileged user while the suite stays
out of its reach. After the turn ends, any process the turn's user left is
stopped, and only the files the task says are scored are copied into a new
folder beside the scoring files. Cost is the change in `keeplane usage` over the
turn, so tasks run one at a time and nobody else should use the account meanwhile.
"""

import hashlib
import json
import os
import re
import resource
import secrets
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from contextlib import contextmanager
from decimal import ROUND_DOWN, Decimal
from pathlib import Path

if __package__:
    from . import benchmark_answers, benchmark_extensions, benchmark_report, benchmark_suite, key_movement, log_scrub, provider_charge
else:
    import benchmark_answers
    import benchmark_extensions
    import benchmark_report
    import benchmark_suite
    import log_scrub
    import provider_charge
    import key_movement

CLI = Path(__file__).resolve().with_name("keeplane.py")
DEFAULT_LIMIT = Decimal("2")
MAX_LIMIT = Decimal("20")
UNPRICED_FACTOR = 2
COST_CAPPED = 125  # `keeplane code` exits with this when it stopped a turn at its cost cap.
MICRO = Decimal("0.000001")
GRACE = 30  # Seconds a turn gets to stop on its own after its own time limit.
LOG_LIMIT = 200_000
REPORT_LIMIT = 1_000_000  # Bytes of JUnit XML read back from a scoring run.
UNPRIVILEGED = 65534  # The turn: the CLI, the runtime and whatever the model starts.
SCORER = 65533  # Scoring only: a uid the model's processes never had.
MODEL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]*")
SECRET_NAMES = re.compile(r"api[_-]?key|secret|password|token|^live_", re.IGNORECASE)
# A made-up remote (never contacted) so each task is its own Keeplane project.
REMOTE = "https://git.example.test/keeplane-benchmark/{suite}-{task}.git"
# JUnit Platform Console Standalone 1.11.4 from Maven Central. Nothing is downloaded by
# Keeplane: the jar is named with --junit-jar or KEEPLANE_JUNIT_JAR and must hash to this.
JUNIT_JAR_SHA256 = "b016ef6b1c3454d6d7c2c88ce081dabf289699686af6622d6e4e2e1b54b4a2fc"
JUNIT_JAR_ENV = "KEEPLANE_JUNIT_JAR"
JUNIT_JAR_LIMIT = 16 * 1024 * 1024
JAVA_FILE = re.compile(r"[A-Za-z0-9_$][A-Za-z0-9_$-]*\.java")
JAVA_FOLDER = re.compile(r"[A-Za-z0-9_$][A-Za-z0-9_$-]*")
PACKAGE_LINE = re.compile(r"(?:^|[;{}\s])package\s+([A-Za-z0-9_$.\s]+?)\s*;")
COMMENTS = re.compile(r"/\*.*?\*/|//[^\n]*", re.DOTALL)
CONSOLE_MAIN = "org.junit.platform.console.ConsoleLauncher"
MAX_JAVA_FILES = 3000
MAX_JAVA_BYTES = 32 * 1024 * 1024
MAX_WRITTEN = 256 * 1024 * 1024  # Largest file a compile or a test run may write.
F1_PASS = 0.5
STOP_CALLS = 5
STOP_SHARE = 0.8
PAIRS_UNAVAILABLE = "pairs are not available on this server"
TOOLS_FAIL = "the model's tool calls fail"


class Refused(Exception):
    """The run is not started or is stopped; ``status`` is the exit status."""

    def __init__(self, message, status=2):
        super().__init__(message)
        self.status = status


def pair_arguments(pair):
    """The arguments that give the pair to the coding turn.

    ``keeplane code`` takes the pair's executor from the pair, so a pair run passes
    ``--pair`` and no ``--model``.
    """
    return [] if pair is None else ["--pair", pair]


def model_arguments(options):
    return [] if options.pair is not None else ["--model", options.model]


# ---------------------------------------------------------------- processes


def clean_environment(environ=None):
    """The environment for a child `keeplane`: without anything secret-like."""
    environ = os.environ if environ is None else environ
    return {k: v for k, v in environ.items() if not SECRET_NAMES.search(k)}


# A provider refusing the request for a reason that is not the model's doing: the
# sign-in or key, the account's spending, or a rate limit.
REFUSED_STATUSES = benchmark_answers.REFUSED_STATUSES
STOP_CAUSES = benchmark_answers.STOP_CAUSES
refusal_of = benchmark_answers.refusal_of


def cli_environment(home=None):
    env = {k: v for k, v in clean_environment().items() if not k.startswith("PYTHON")}
    if home:
        env["HOME"] = str(home)
        env["PATH"] = str(Path(home) / "bin") + os.pathsep + env.get("PATH", "")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def privileges(drop, uid=UNPRIVILEGED):
    """Arguments that run a child as the given uid/gid with no extra groups."""
    if not drop:
        return {}
    return {"user": uid, "group": uid, "extra_groups": []}


def should_drop(sandbox_users, keep_privileges):
    """Drop to the sandbox users only when told this is the disposable container."""
    return os.geteuid() == 0 and sandbox_users and not keep_privileges


@contextmanager
def scratch_folder(prefix):
    """A temporary folder; a failure to remove it is logged, never raised."""
    folder = tempfile.mkdtemp(prefix=prefix)
    try:
        yield folder
    finally:
        try:
            if os.path.islink(folder):
                raise OSError("the folder was replaced by a link")
            shutil.rmtree(folder)
        except OSError:
            print("Could not remove a scratch folder.", file=sys.stderr, flush=True)


def hand_over(path, uid=UNPRIVILEGED):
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
    """Kill every process of ``uid`` (as ``uid``: ``kill(-1)``), until none is left."""
    deadline = time.monotonic() + seconds
    while processes_of(uid):
        if time.monotonic() > deadline:
            raise RuntimeError("Processes of uid %d would not stop" % uid)
        subprocess.run(
            [sys.executable, "-c", "import os, signal; os.kill(-1, signal.SIGKILL)"],
            stdin=subprocess.DEVNULL, capture_output=True, timeout=30, check=False,
            **privileges(True, uid))
        time.sleep(0.05)


def read_source(root, parts, limit=1_000_000):
    """The bytes of ``root/part/part/...`` or None, never following a link.

    Each folder and the file are opened with O_NOFOLLOW, so a path the model
    controls can't send a privileged read somewhere else.
    """
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC
    opened = []
    try:
        opened.append(os.open(root, flags | os.O_DIRECTORY))
        for number, part in enumerate(parts):
            last = number == len(parts) - 1
            opened.append(os.open(part, flags | (os.O_NONBLOCK if last else os.O_DIRECTORY),
                                  dir_fd=opened[-1]))
        info = os.fstat(opened[-1])
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            return None
        return os.read(opened[-1], limit + 1)
    except OSError:
        return None
    finally:
        for descriptor in opened:
            os.close(descriptor)


def _limit_files():
    resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_WRITTEN, MAX_WRITTEN))


def run_process(command, cwd, env, timeout, drop=False, uid=UNPRIVILEGED, quiet=False):
    """Run a command in its own process group; (exit code or None, output, timed out).

    With ``quiet`` the output is thrown away and no file the command writes may be
    larger than ``MAX_WRITTEN``.
    """
    extra = {"preexec_fn": _limit_files} if quiet else {}
    process = subprocess.Popen(
        command, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL if quiet else subprocess.PIPE,
        stderr=subprocess.STDOUT, text=True, errors="replace", start_new_session=True,
        **extra, **privileges(drop, uid))
    try:
        out, _ = process.communicate(timeout=timeout)
        return process.returncode, out, False
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        out, _ = process.communicate()
        return None, out or "", True


def scrub(text, environ):
    for name, value in environ.items():
        if SECRET_NAMES.search(name) and len(value) >= 8:
            text = text.replace(value, "[redacted]")
    return text[-LOG_LIMIT:]


# ------------------------------------------------------------ usage and price


class UsageUnavailable(Exception):
    pass


def parse_usage(text):
    """``{model: {tokens by kind, cost, status}}`` for this month, from `usage --json`."""
    try:
        data = json.loads(text)
        found = {}
        for row in data["models"]:
            month = row["this_month"]
            cost = month.get("estimated_cost")
            found[row["model"]] = {
                "input": int(month["input_tokens"]),
                "cache_write": int(month.get("cache_write_tokens", 0)),
                "cache_read": int(month.get("cache_read_tokens", 0)),
                "output": int(month["output_tokens"]),
                "cost": Decimal(cost) if cost is not None else None,
                "status": row.get("cost_status"),
                # The provider's own charge (ADR 035 section 9), None when none was recorded.
                "charge": provider_charge.amount(month.get("provider_charge_usd")),
                "charged": int(month.get("provider_charge_requests") or 0),
                "requests": int(month.get("requests") or 0),
            }
        return found
    except (ValueError, KeyError, TypeError, ArithmeticError, AttributeError):
        raise UsageUnavailable("no usage") from None


def price_list_date(text):
    """The date of the price list `usage --json` priced from, or None when it gives none."""
    try:
        date = json.loads(text)["price_list"]["date"]
    except (ValueError, KeyError, TypeError):
        return None
    return date if isinstance(date, str) and 0 < len(date) <= 40 and date.isprintable() else None


def usage_delta(before, after):
    """Per model what changed between two readings; None when unreadable."""
    if before is None or after is None:
        return None
    delta = {}
    for model, now in after.items():
        old = before.get(model) or {"input": 0, "cache_write": 0, "cache_read": 0,
                                    "output": 0, "cost": Decimal(0)}
        change = {k: now[k] - old[k] for k in ("input", "cache_write", "cache_read", "output")}
        charged = now["charged"] - old.get("charged", 0)
        requests = now["requests"] - old.get("requests", 0)
        # The provider's charge is a floor: the charges of the requests that carried one.
        charge = None
        if now["charge"] is not None and charged >= 0:
            charge = now["charge"] - (old.get("charge") or Decimal(0))
        if min(change.values()) < 0:  # The month rolled over mid-run.
            return None
        if any(change.values()):
            cost = None
            if now["cost"] is not None and old.get("cost") is not None:
                cost = now["cost"] - old["cost"]
            elif now["cost"] is not None and old.get("cost") is None and model not in before:
                cost = now["cost"]
            change.update(cost=cost, status=now["status"], charge=charge,
                          charged=max(charged, 0), requests=requests)
            delta[model] = change
    return delta


PRICE_KEYS = ("input_per_million", "output_per_million")
CACHE_PRICE_KEYS = ("cache_write_per_million", "cache_read_per_million")


def read_price(raw):
    """A model's rates as Decimals, or None; the cache rates only when the server gave them."""
    if raw is None:
        return None
    price = {k: Decimal(raw[k]) for k in PRICE_KEYS}
    price.update({k: Decimal(raw[k]) for k in CACHE_PRICE_KEYS if raw.get(k) is not None})
    return price


def cost_rates_argument(price):
    """``new,write,read,output`` for ``keeplane code --cost-rates``: a cache kind the server
    gave no rate for is priced at the input rate, as the usage estimate does."""
    new = price["input_per_million"]
    return ",".join(format(rate, "f") for rate in (
        new, price.get("cache_write_per_million", new), price.get("cache_read_per_million", new),
        price["output_per_million"]))


def task_cap(figures, spent, options):
    """The cost cap of the next task: the smallest of what is left of the model's limit
    and the per-task cap; None when there is no limit in dollars (an unpriced run). It is
    zero when less than a millionth is left: the cap is never raised above what is left."""
    if figures["limit_usd"] is None:
        return None
    caps = [figures["limit_usd"] - spent]
    if options.max_task_usd is not None:
        caps.append(options.max_task_usd)
    return max(min(caps).quantize(MICRO, rounding=ROUND_DOWN), Decimal(0))


class Cli:
    """Runs `keeplane` commands as the turn's user, with a clean environment."""

    def __init__(self, command, home, drop, profile=None):
        self.command = command
        self.profile = ["--profile", str(profile)] if profile else []
        self.env = cli_environment(home)
        self.drop = drop
        self.price_list_date = None

    def run(self, arguments, cwd, timeout, extra_env=None):
        at = 2 if arguments[0] == "benchmark" else 1  # after the subcommand's name
        arguments = [*arguments[:at], *self.profile, *arguments[at:]]
        env = {**self.env, **extra_env} if extra_env else self.env
        return run_process([*self.command, *arguments], cwd, env, timeout, self.drop)

    def usage(self, cwd):
        code, out, timed_out = self.run(["usage", "--json"], cwd, 60)
        if timed_out or code != 0:
            raise UsageUnavailable("usage failed")
        found = parse_usage(out)
        self.price_list_date = price_list_date(out)
        return found

    def asker(self):
        """What asks for the usage reading of the key behind a model, from a task's folder."""
        return key_movement.Asker(lambda arguments, cwd: self.run(arguments, cwd, 60))

    def pair(self, name, cwd):
        """``{"executor", "advisor", "prices": {model: price or None}, "names": {...}}``.

        Asked in a throwaway Git folder, so the child has a project to ask the server about.
        """
        code, out, timed_out = self.run(["benchmark", "pair", "--name", name], cwd, 60)
        if timed_out or code != 0:
            why = last_message(out)
            raise Refused("Keeplane could not use the pair %s, so nothing was run." % name
                          + (" " + why if why else ""))
        try:
            data = json.loads(out.strip().splitlines()[-1])
            found = {"executor": data["executor"], "advisor": data["advisor"],
                     "prices": {}, "names": {},
                     "note": data["note"] if isinstance(data.get("note"), str) else None}
            for role in ("executor", "advisor"):
                answer = data[role + "_price"]
                found["prices"][found[role]] = read_price(answer["price"])
                found["names"][found[role]] = answer.get("provider_model")
            if not all(isinstance(found[r], str) and found[r] for r in ("executor", "advisor")):
                raise ValueError
            return found
        except (ValueError, KeyError, TypeError, ArithmeticError, IndexError):
            raise Refused("Keeplane could not read the pair %s, so nothing was run." % name) \
                from None

    def price(self, model, cwd):
        """``(price dict or None, provider model name or None)``."""
        code, out, timed_out = self.run(["benchmark", "price", "--model", model], cwd, 60)
        if timed_out or code != 0:
            why = last_message(out)
            raise Refused("Keeplane could not read this model's price, so nothing was run."
                          + (" " + why if why else ""))
        try:
            data = json.loads(out.strip().splitlines()[-1])
            price = read_price(data["price"])
            name = data.get("provider_model")
            return price, name if isinstance(name, str) and name else None
        except (ValueError, KeyError, TypeError, IndexError, ArithmeticError):
            raise Refused("Keeplane could not read this model's price, so nothing was run.") from None


# ------------------------------------------------------------------- scoring


def git_init(directory, suite, task):
    base = ["git", "-C", str(directory), "-c", "init.defaultBranch=main"]
    identity = ["-c", "user.name=Keeplane benchmark", "-c", "user.email=benchmark@example.test"]
    for step in (["init", "-q"], ["remote", "add", "origin", REMOTE.format(suite=suite, task=task)],
                 ["add", "."], [*identity, "commit", "-q", "-m", "Starting point"]):
        subprocess.run([*base, *step], check=True, timeout=60, stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def snapshot(folder):
    """``{relative path: sha256}`` of the regular files in a folder, links skipped, .git left out."""
    found = {}
    for base, directories, names in os.walk(str(folder), followlinks=False):
        directories[:] = [d for d in directories if d != ".git"]
        for name in names:
            path = os.path.join(base, name)
            relative = os.path.relpath(path, str(folder)).replace(os.sep, "/")
            data = read_source(str(folder), relative.split("/"), 5 * 1024 * 1024)
            if data is not None:
                found[relative] = hashlib.sha256(data).hexdigest()
            if len(found) > 20000:
                return found
    return found


def f1_score(changed, expected):
    changed, expected = set(changed), set(expected)
    hit = len(changed & expected)
    if not hit:
        return 0.0
    precision, recall = hit / len(changed), hit / len(expected)
    return 2 * precision * recall / (precision + recall)


def interrupted(command, code):
    """Say so when a scoring command was killed or timed out, so it is not mistaken for a
    failure of the model's code (never the command's output)."""
    if code is None or code < 0:
        say("Scoring was interrupted (%s was %s); the task scores nothing."
            % (command, "stopped at the time limit" if code is None else "killed"))


class JdkMissing(Exception):
    """No usable JDK; the message says what is wrong."""


def javac_release(environ=None):
    """The release of the ``javac`` on PATH (8, 11, 17, ...), or JdkMissing."""
    environ = os.environ if environ is None else environ
    try:
        done = subprocess.run(
            ["javac", "-version"], capture_output=True, text=True, timeout=60,
            stdin=subprocess.DEVNULL, check=False, errors="replace",
            env={"PATH": environ.get("PATH", "")})
    except (OSError, subprocess.SubprocessError):
        raise JdkMissing("no JDK (javac) is on PATH") from None
    found = re.search(r"javac\s+(\d+)(?:\.(\d+))?", done.stdout + done.stderr)
    if done.returncode != 0 or not found:
        raise JdkMissing("the JDK on PATH did not report its version")
    major = int(found.group(1))
    return int(found.group(2) or 8) if major == 1 else major


def read_junit_jar(path):
    """The bytes of the JUnit console jar, or Refused unless it is the pinned file."""
    path = path or os.environ.get(JUNIT_JAR_ENV)
    if not path:
        raise Refused("A junit task needs the JUnit console jar: pass --junit-jar FILE or set "
                      "%s. Nothing was run." % JUNIT_JAR_ENV, 2)
    data = read_source(os.path.dirname(os.path.abspath(path)) or "/",
                       [os.path.basename(path)], JUNIT_JAR_LIMIT)
    if data is None:
        raise Refused("The JUnit console jar could not be read. Nothing was run.", 2)
    if hashlib.sha256(data).hexdigest() != JUNIT_JAR_SHA256:
        raise Refused("The JUnit console jar is not the pinned one (junit-platform-console-"
                      "standalone 1.11.4, SHA-256 %s). Nothing was run." % JUNIT_JAR_SHA256, 2)
    return data


def check_junit(tasks, junit_jar):
    """Refuse, before any task starts, a run whose junit tasks cannot be scored."""
    junit = [t for t in tasks if t["runner"] == "junit"]
    if not junit:
        return
    read_junit_jar(junit_jar)
    need = max(t["java_release"] for t in junit)
    try:
        have = javac_release()
    except JdkMissing as error:
        raise Refused("%s; a JDK of at least release %d is needed. Nothing was run."
                      % (error, need), 2) from None
    if have < need:
        raise Refused("The JDK on PATH is release %d and a task needs at least %d. "
                      "Nothing was run." % (have, need), 2)


def declared_package(text):
    """The package a Java source declares ('' for none), comments left out."""
    found = PACKAGE_LINE.search(COMMENTS.sub(" ", text))
    return "".join(found.group(1).split()) if found else ""


def package_allowed(package, allowed):
    return any(package == name or package.startswith(name + ".") for name in allowed)


def java_sources(root, parts):
    """``{relative path: bytes}`` of the .java files under ``root/parts``, links never followed.

    Names that are not plain Java names are left out, as are folders that are links.
    """
    found, flags = {}, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_DIRECTORY
    total = 0

    def walk(names):
        nonlocal total
        descriptor = None
        try:
            descriptor = os.open(os.path.join(root, *names), flags)
            with os.scandir(descriptor) as entries:
                listed = sorted((e.name, e.is_dir(follow_symlinks=False),
                                 e.is_file(follow_symlinks=False)) for e in entries)
        except OSError:
            return
        finally:
            if descriptor is not None:
                os.close(descriptor)
        for name, is_folder, is_file in listed:
            if len(found) > MAX_JAVA_FILES or total > MAX_JAVA_BYTES:
                return
            if is_folder and JAVA_FOLDER.fullmatch(name):
                walk([*names, name])
            elif is_file and JAVA_FILE.fullmatch(name):
                data = read_source(root, [*names, name])
                if data is not None:
                    total += len(data)
                    found["/".join([*names[len(parts):], name])] = data

    walk(list(parts))
    return found


REPORT_NAME = "TEST-junit-jupiter.xml"  # The one report the console launcher writes.


def junit_result(folder, expected, classes, status):
    """``(passed, total)`` from the launcher's one report in ``folder``, or ValueError.

    The report must hold exactly ``expected`` test cases, every one of a class in
    ``classes``, and agree with the JVM's exit ``status``: 0 when nothing failed or
    errored, 1 when something did. A test with a failure, an error or a skip is not
    passed.
    """
    raw = read_source(folder, [REPORT_NAME], REPORT_LIMIT)
    if raw is None:
        raise ValueError("no report")
    passed = total = bad = 0
    for case in ET.fromstring(raw).iter("testcase"):
        total += 1
        if case.get("classname") not in classes:
            raise ValueError("a test of another class")
        failed = case.find("failure") is not None or case.find("error") is not None
        bad += failed
        if not failed and case.find("skipped") is None:
            passed += 1
    if total != expected:
        raise ValueError("the test count is not the expected one")
    if status != (1 if bad else 0):
        raise ValueError("the exit status does not match the report")
    return passed, total


def score_junit(work, task, timeout, drop, junit_jar):
    """``(passed, total)`` for a junit task.

    Only the .java files under the scored folders the model produced are copied (links
    never followed; a file declaring a package outside the task's ``packages``, or none,
    finishes nothing) into a new folder and compiled alone, with annotation processing
    off. The hidden
    tests are compiled into another folder, and run with ``--select-class`` for each
    hidden test class. The jar is first on every class path, so nothing the model wrote
    can stand in for JUnit. The commands run in a stripped environment, as the scoring user
    when in the container, under a time limit and a limit on file size.

    Model code runs inside the scoring process, so it can rewrite or replace the
    launcher's report and choose the exit status: a pass is a check, not proof (ADR 035
    section 4), as for the pytest runner. The report must come from its one known file,
    hold exactly the expected number of cases of the hidden classes and agree with the
    JVM's exit status, which only catches a careless forgery.
    """
    expected = int(task["tests"])
    jar = read_junit_jar(junit_jar)
    release = str(task["java_release"])
    allowed = task["packages"]
    if drop:
        kill_user(UNPRIVILEGED)
    sources = {}
    for name in task["scored_files"]:
        for path, data in java_sources(str(work.parent), [work.name, *name.split("/")]).items():
            package = declared_package(data.decode("utf-8", "replace"))
            if not (package and package_allowed(package, allowed)):
                return 0, expected  # A file outside the task's packages finishes nothing.
            sources["%s/%s" % (name, path)] = data
    tests = java_sources(str(task["dir"] / "scoring"), task["hidden_tests"].split("/"))
    with scratch_folder("keeplane-score-") as scratch:
        scratch = Path(scratch)
        for folder, files in (("main", sources), ("hidden", tests)):
            for path, data in files.items():
                target = scratch / folder / path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
        for folder in ("main", "hidden", "classes", "test-classes", "reports"):
            (scratch / folder).mkdir(exist_ok=True)
        (scratch / "jar.jar").write_bytes(jar)
        reports = scratch / "reports" / secrets.token_hex(8)
        reports.mkdir(mode=0o700)
        if drop:
            hand_over(scratch, SCORER)  # A different user from the model's.
        env = {"PATH": os.environ.get("PATH", ""), "HOME": str(scratch), "LC_ALL": "C.UTF-8"}
        jar_path = str(scratch / "jar.jar")

        def javac(folder, output, path):
            files = sorted(str(p) for p in (scratch / folder).rglob("*.java"))
            if not files:
                return False
            code, _, _ = run_process(
                ["javac", "--release", release, "-proc:none", "-nowarn", "-encoding", "UTF-8",
                 "-d", str(scratch / output), "-cp", path, *files],
                scratch, env, timeout, drop, SCORER, quiet=True)
            interrupted("javac", code)
            return code == 0

        classes = str(scratch / "classes")
        try:
            if not javac("main", "classes", jar_path):
                return 0, expected  # A compile failure finishes nothing.
            for base, _, names in os.walk(classes):  # Only the task's packages count.
                package = os.path.relpath(base, classes).replace(os.sep, ".")
                if package != "." and not package_allowed(package, allowed):
                    for name in names:
                        os.unlink(os.path.join(base, name))
            if not javac("hidden", "test-classes", jar_path + os.pathsep + classes):
                return 0, expected
            selected = []
            for path in sorted(tests):
                if path.endswith("Test.java"):
                    selected += ["--select-class", declared_package(tests[path].decode(
                        "utf-8", "replace")) + "." + path[:-5].rsplit("/", 1)[-1]]
            # The hidden tests come before the model's classes, so a class of the same name
            # in the model's code can't stand in for one of them.
            class_path = os.pathsep.join([jar_path, str(scratch / "test-classes"), classes])
            status, _, _ = run_process(
                ["java", "-Xmx768m", "-Duser.language=en", "-Duser.country=US",
                 "-Duser.timezone=UTC", "-Dfile.encoding=UTF-8", "-cp", class_path, CONSOLE_MAIN,
                 "execute", "--disable-banner", "--reports-dir", str(reports), *selected],
                scratch, env, timeout, drop, SCORER, quiet=True)
            interrupted("java", status)
        finally:
            if drop:
                kill_user(SCORER)
        try:
            names = {declared_package(tests[p].decode("utf-8", "replace")) + "."
                     + p[:-5].rsplit("/", 1)[-1] for p in tests if p.endswith("Test.java")}
            passed, total = junit_result(str(reports), expected, names, status)
        except (OSError, ET.ParseError, ValueError):
            return 0, expected  # The run never finished: nothing passed.
    return max(passed, 0), max(total, expected)


def score_tests(work, task, python, timeout, drop, junit_jar=None):
    """``(passed, total)`` for a `tests` task, as run.py scored it.

    pytest runs in a new folder holding only the scored files the model produced
    (read without following a link) and the pristine scoring files, with
    Keeplane's own pytest.ini, ``python -I``, no conftest, no plugin autoload,
    and, as root in the container, as a user the model never was. The result is
    read from a JUnit report with a random name in a folder only that user can
    write. A test run that never finished, or deleted tests, can't lower the bar:
    the total is at least the expected count.
    """
    runner = task.get("runner", "pytest")
    if runner == "junit":
        return score_junit(work, task, timeout, drop, junit_jar)
    if runner != "pytest":
        raise Refused("Unknown runner %s." % str(runner)[:40], 2)
    expected = int(task["tests"])
    if drop:
        kill_user(UNPRIVILEGED)  # Nothing the model started is still running.
    sources = {name: read_source(str(work.parent), [work.name, *name.split("/")])
               for name in task["scored_files"]}
    with scratch_folder("keeplane-score-") as scratch:
        scratch = Path(scratch)
        fresh = scratch / "run"
        fresh.mkdir()
        for name, data in sources.items():
            if data is not None:
                target = fresh / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
        shutil.copytree(str(task["dir"] / "scoring"), str(fresh), dirs_exist_ok=True)
        ini = scratch / "pytest.ini"
        ini.write_text("[pytest]\n")
        reports = scratch / "reports"
        reports.mkdir()
        report = reports / (secrets.token_hex(8) + ".xml")
        if drop:
            hand_over(scratch, SCORER)  # A different user from the model's.
        command = [python, "-I", "-m", "pytest", "-q", "-c", str(ini), "--rootdir", str(fresh),
                   "-p", "no:cacheprovider", "--noconftest", "--junitxml", str(report),
                   task["hidden_tests"]]
        env = {"PATH": os.environ.get("PATH", ""), "HOME": str(scratch),
               "PYTHONDONTWRITEBYTECODE": "1", "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"}
        run_process(command, fresh, env, timeout, drop, SCORER)
        if drop:
            kill_user(SCORER)
        try:
            raw = read_source(str(scratch), ["reports", report.name], REPORT_LIMIT)
            if raw is None:
                raise ValueError("no report")
            suite = ET.fromstring(raw)
            suite = suite if suite.tag == "testsuite" else suite.find("testsuite")
            total = int(suite.get("tests"))
            bad = sum(int(suite.get(k, 0)) for k in ("failures", "errors", "skipped"))
            passed = total - bad
        except (OSError, ET.ParseError, AttributeError, TypeError, ValueError):
            return 0, expected  # pytest never finished: nothing passed.
    return max(passed, 0), max(total, expected)


# ----------------------------------------------------------------------- run


class Options:
    """What a run needs, with the defaults the command line gives."""

    def __init__(self, **given):
        self.model = None
        self.pair = None
        self.roles = {}
        self.max_usd = None
        self.max_task_usd = None
        self.key_start = None  # {key_id: usd} from --key-start
        self.unpriced = False
        self.suite = benchmark_suite.READY_MADE
        self.tasks = []
        self.json = None
        self.turn_command = None
        self.home = None
        self.profile = None
        self.python = sys.executable
        self.junit_jar = None
        self.timeout = None
        self.score_timeout = 180
        self.log_dir = None
        self.sandbox_users = False
        self.keep_privileges = False
        self.quiet = False
        self.__dict__.update(given)


def say(message):
    print(message, file=sys.stderr, flush=True)


def plan(options, suite, tasks, cli, neutral, pair=None):
    """The cost figures printed before the first task: ``(limit_usd, token_limit, expected)``.

    With a ``pair`` (see ``Cli.pair``) both models must have a price, unless
    ``--unpriced`` is given; the limit is on the cost of both together, and the
    expected cost counts the executor's recorded tokens only.
    """
    if pair is None:
        price, provider_model = cli.price(options.model, neutral)
    else:
        price, provider_model = pair["prices"][pair["executor"]], pair["names"][pair["executor"]]
        lacking = [m for m in (pair["executor"], pair["advisor"]) if pair["prices"][m] is None]
        if lacking and not options.unpriced:
            raise Refused("%s has no price, so no cost can be worked out and nothing was run. "
                          "Pass --unpriced to run the pair with no cost figures, under a token "
                          "limit." % " and ".join(lacking))
        if not lacking and options.unpriced:
            raise Refused("Both models of the pair have a price, so --unpriced does not apply; "
                          "use --max-usd to set the cost limit.")
        if lacking:
            price = None
    plan = {"provider_model": provider_model, "limit_usd": None, "token_limit": None,
            "expected_usd": None, "price": price}
    if options.max_task_usd is not None and not (
            options.max_task_usd.is_finite() and 0 < options.max_task_usd <= MAX_LIMIT):
        raise Refused("--max-task-usd must be more than 0 and at most %s." % MAX_LIMIT)
    if options.max_task_usd is not None and (price is None or options.unpriced):
        raise Refused("--max-task-usd needs a model with a price; an unpriced run has a token "
                      "limit and no cost cap.")
    expected = suite.expected
    if pair is None and price is None and not options.unpriced:
        raise Refused("%s has no price, so no cost can be worked out and nothing was run. "
                      "Pass --unpriced to run it with no cost figures, under a token limit."
                      % options.model)
    if pair is None and price is not None and options.unpriced:
        raise Refused("%s has a price, so --unpriced does not apply; use --max-usd to set "
                      "the cost limit." % options.model)
    if price is None:
        if expected is None:
            raise Refused("This suite records no expected tokens, so a token limit can't be "
                          "set, and nothing was run.")
        plan["token_limit"] = UNPRICED_FACTOR * (expected["input"] + expected["output"]) * len(tasks)
        say("No cost figures. Token limit: %s tokens (twice the suite's expected tokens for %d tasks)."
            % (format(plan["token_limit"], ","), len(tasks)))
        return plan
    limit = DEFAULT_LIMIT if options.max_usd is None else options.max_usd
    if not limit.is_finite() or not 0 < limit <= MAX_LIMIT:
        raise Refused("--max-usd must be more than 0 and at most %s." % MAX_LIMIT)
    plan["limit_usd"] = limit
    if expected is not None:
        plan["expected_usd"] = (price["input_per_million"] * expected["input"]
                                + price["output_per_million"] * expected["output"]
                                ) * len(tasks) / Decimal(1_000_000)
        say("Expected cost: about %s for %d tasks (the suite's recorded tokens times the "
            "model's list rates, no cache discount%s). Limit: %s."
            % (benchmark_report.dollars(plan["expected_usd"]), len(tasks),
               "; the executor's tokens only, the advisor's cost is on top" if pair else "",
               benchmark_report.dollars(limit)))
    else:
        say("Expected cost: not known (this suite records no expected tokens). Limit: %s."
            % benchmark_report.dollars(limit))
    return plan


def run_task(options, suite, task, cli, drop, python, cap=None, rates=None, watch=None,
             asker=None):
    record = {"task": task["id"], "title": task["title"], "kind": task["kind"],
              "finished": False, "score": None, "passed": None, "total": None,
              "seconds": None, "exit_status": None, "input_tokens": None,
              "cache_write_tokens": None, "cache_read_tokens": None,
              "output_tokens": None, "cost_usd": None, "cost_note": None,
              "provider_charge_usd": None,
              "provider_charge_floor_usd": None, "provider_charge_requests": 0,
              "counted_requests": 0,
              "tool_calls": 0, "failed_tool_calls": 0, "not_run": None,
              "provider_status": None, "cost_capped_usd": None}
    limit = options.timeout or task["time_limit_s"]
    cap_arguments = [] if cap is None else [
        "--max-usd", format(cap, "f"), "--cost-rates", cost_rates_argument(rates)]
    with scratch_folder("keeplane-benchmark-") as scratch, \
            scratch_folder("keeplane-answers-") as answers_root:
        work = Path(scratch) / "repo"
        shutil.copytree(str(task["dir"] / "repo"), str(work), symlinks=True)
        git_init(work, suite.id, task["id"])
        if drop:
            hand_over(Path(scratch))
        start = snapshot(work) if task["kind"] == "change" else None
        # Where `keeplane code` writes the numbers of how the gateway answered. The folder
        # is the benchmark's own (outside the task's reach, in the sticky temporary folder);
        # the turn's user gets only the one file, to rewrite, never to replace.
        answers_dir = Path(answers_root)
        answers_file = answers_dir / "answers.json"
        answers_file.touch(mode=0o600)
        mark = secrets.token_hex(8)
        if drop:
            answers_dir.chmod(0o755)
            os.chown(answers_file, UNPRIVILEGED, UNPRIVILEGED)
        file_owner = UNPRIVILEGED if drop else os.geteuid()
        if watch is not None and not watch.started:
            # The run's start: before its first request, from this task's own project.
            watch.take(watched_models(options), asker, work)
        try:
            before = cli.usage(work)
        except UsageUnavailable:
            before = None
        started = time.monotonic()
        code, out, timed_out = cli.run(
            ["code", *model_arguments(options), "--timeout", str(limit), *cap_arguments,
             *pair_arguments(options.pair), task["prompt"]], work, limit + GRACE,
            {benchmark_answers.ENV: str(answers_file), benchmark_answers.MARK_ENV: mark})
        record["seconds"] = round(time.monotonic() - started, 1)
        record["exit_status"] = "timeout" if timed_out else code
        if cap is not None and not timed_out and code == COST_CAPPED:
            # Stopped at its cap: not finished, its cost counted, its work scored as for a
            # task that ran out of time.
            record["cost_capped_usd"] = format(cap, "f")
        if drop:
            kill_user(UNPRIVILEGED)
        try:
            after = cli.usage(work)
        except UsageUnavailable:
            after = None
        if watch is not None:
            # After the turn has ended, never inside it.
            watch.take(watched_models(options), asker, work)
        delta = usage_delta(before, after)
        record["_delta"] = delta
        # The date of the price list the estimate rests on (None when the reading gave none).
        record["price_list_date"] = getattr(cli, "price_list_date", None) if after is not None else None
        if before is not None and after is not None:
            # Every request the task sent, for every model, whether or not its tokens
            # changed (``usage_delta`` leaves out a model whose tokens did not).
            record["sent_requests"] = sum(
                v["requests"] - (before.get(m) or {}).get("requests", 0)
                for m, v in after.items())
        if delta is None:
            record["cost_note"] = "tokens unavailable"
        else:
            for key, name in (("input", "input_tokens"), ("cache_write", "cache_write_tokens"),
                              ("cache_read", "cache_read_tokens"), ("output", "output_tokens")):
                record[name] = sum(v[key] for v in delta.values())
            costs = [v["cost"] for v in delta.values()]
            if not delta:
                record["cost_note"] = "no tokens recorded"
            elif all(v["status"] == "estimate" and v["cost"] is not None for v in delta.values()):
                record["cost_usd"] = str(sum(costs))
                record["cost_by_model"] = {m: str(v["cost"]) for m, v in delta.items()}
            else:
                record["cost_note"] = "no list price"
        if delta:
            known = [v for v in delta.values() if v.get("charge") is not None]
            record["provider_charge_floor_usd"] = (
                str(sum((v["charge"] for v in known), Decimal(0))) if known else None)
            record["provider_charge_requests"] = sum(v["charged"] for v in known)
            record["counted_requests"] = sum(v["requests"] for v in delta.values())
            # The whole figure only when every counted request, those with no usage
            # included, carried a charge.
            whole = len(known) == len(delta) and all(
                v["charged"] >= v["requests"] > 0 for v in known)
            record["provider_charge_usd"] = record["provider_charge_floor_usd"] if whole else None
            record["charge_detail"] = {
                m: {"floor_usd": None if v.get("charge") is None else str(v["charge"]),
                    "charged": v["charged"], "requests": v["requests"]}
                for m, v in delta.items()}
            record["provider_charge_by_model"] = {
                m: str(v["charge"]) for m, v in delta.items()
                if v.get("charge") is not None and v["charged"] >= v["requests"] > 0}
        if options.pair is not None:
            record["roles"] = benchmark_report.roles_of(delta, options.roles)
        record["tool_calls"], record["failed_tool_calls"] = benchmark_report.tool_counts(out)
        if task["kind"] == "tests":
            record["passed"], record["total"] = score_tests(
                work, task, python, options.score_timeout, drop, options.junit_jar)
            record["finished"] = record["passed"] == record["total"]
        else:
            if drop:
                kill_user(UNPRIVILEGED)
            end = snapshot(work)
            changed = [n for n in set(start) | set(end) if start.get(n) != end.get(n)]
            record["score"] = round(f1_score(changed, task["files"]), 3)
            record["finished"] = record["score"] >= F1_PASS
        # Score first: a task that finished is finished, whatever a late answer said. Only
        # one that did not finish can be "not run" because the turn was refused.
        known = [options.model, *(options.roles or {})]
        answers = benchmark_answers.read(
            str(answers_file), known, folder_owner=os.geteuid(), file_owner=file_owner,
            mark=mark)
        refusal = None if record["finished"] else refusal_of(answers)
        if refusal is not None:
            record["not_run"], record["refusal"], status, model = refusal
            record["provider_status"], record["refused_model"] = status, model
            if delta is not None and not any(
                    record[k] for k in ("input_tokens", "cache_write_tokens",
                                        "cache_read_tokens", "output_tokens")):
                # Nothing was sent or answered: it cost nothing (not "unknown").
                record["cost_usd"], record["cost_note"] = "0", None
        if options.log_dir:
            Path(options.log_dir).mkdir(parents=True, exist_ok=True)
            # A pair's logs carry the pair's own name, never its executor's.
            name = re.sub(r"[^A-Za-z0-9._-]+", "_", "%s--%s.log" % (
                task["id"], "pair-" + options.pair if options.pair else options.model))
            (Path(options.log_dir) / name).write_text(
                scrub(log_scrub.scrub_log(out, log_scrub.answers_clean(answers)), os.environ))
        # Words about a stopped task never come from the provider's text: plain runtime
        # text only when the turn had no trouble, else the status or a plain note.
        record["_message"] = (
            log_scrub.stop_text(out, answers) if not record["tool_calls"] else "")
    return record


def watched_models(options):
    """The models whose keys a run's total limit counts: the pair's two, or the one."""
    return list(options.roles) if options.pair is not None and options.roles else [options.model]


def limit_stop(spent, limit, watch):
    """The stop line when the run's total limit is reached, else None.

    The run's own figure is checked first, with the line it has always had. The key's
    movement can only add a stop, with a line of its own, where the run's own figure is
    still below the limit: the run stops at the same task or earlier, never later."""
    if limit is None:
        return None
    if spent >= limit:
        return "Stopped: the limit of %s was reached (the cost counted for the limit %s)." % (
            benchmark_report.dollars(limit), benchmark_report.dollars(spent))
    moved = None if watch is None else watch.movement()
    if provider_charge.counted_total(spent, moved) >= limit:
        return "Stopped: " + key_movement.stop_text(
            moved, limit, spent, benchmark_report.dollars)
    return None


def keep_key_usage(report, watch):
    """Put the key's readings in the report (nothing when none was ever taken)."""
    if watch is None:
        return
    block = watch.summary()
    if block is not None:
        report["key_usage"] = block
        key_movement.stamp(block, benchmark_report.key_comparison(report))


def last_message(output):
    """The last plain (not JSON) line of a turn's output, for a stop message."""
    for line in reversed(output.strip().splitlines()):
        line = line.strip()
        if line and not line.startswith("{"):
            return " ".join(line.split())[:160]
    return ""


def run(options):
    """The whole run; returns ``(report, exit status)``. Raises Refused before any task."""
    suites, warnings = benchmark_suite.available()
    for warning in warnings:
        say(warning)
    suite = suites.get(options.suite)
    if suite is None:
        raise Refused("There is no suite called %s. `keeplane benchmark list` lists them."
                      % options.suite)
    tasks = suite.tasks
    if options.tasks:
        known = {t["id"] for t in tasks}
        missing = [n for n in options.tasks if n not in known]
        if missing:
            raise Refused("Unknown task: " + ", ".join(missing))
        tasks = [t for t in tasks if t["id"] in options.tasks]
    if options.pair is None and not options.model:
        raise Refused("Name a model with --model, or a pair with --pair.")
    if options.model is not None and not MODEL_NAME.fullmatch(options.model):
        raise Refused("Model names start with a letter or digit.")
    if options.pair is not None and not MODEL_NAME.fullmatch(options.pair):
        raise Refused("Pair names start with a letter or digit.")
    if os.geteuid() == 0 and not (options.sandbox_users or options.keep_privileges):
        raise Refused("Running as root: pass --sandbox-users inside a disposable container "
                      "(it kills every process of uid 65534 and 65533), or --keep-privileges "
                      "to run everything as root for a rehearsal.", 2)
    if options.sandbox_users and (options.keep_privileges or os.geteuid() != 0):
        raise Refused("--sandbox-users needs root, in a disposable container, "
                      "and excludes --keep-privileges.", 2)
    check_junit(tasks, options.junit_jar)
    drop = should_drop(options.sandbox_users, options.keep_privileges)
    command = options.turn_command or [sys.executable, str(CLI)]
    cli = Cli(command, options.home, drop, options.profile)
    python = options.python
    stop = None
    pair = None
    with scratch_folder("keeplane-benchmark-start-") as neutral:
        if drop:
            if options.home:
                hand_over(Path(options.home))
            hand_over(Path(neutral))
        if options.pair is not None:
            probe = Path(neutral) / "pair"
            probe.mkdir()
            (probe / "README").write_text("pair check\n")
            git_init(probe, suite.id, "pair")
            if drop:
                hand_over(probe)
            pair = cli.pair(options.pair, probe)
            if options.model is not None and options.model != pair["executor"]:
                raise Refused("--model %s is not the executor of the pair %s (%s). Leave "
                              "--model out, or name the executor." % (
                                  options.model, options.pair, pair["executor"]))
            options.model = pair["executor"]
            options.roles = {pair["executor"]: "executor", pair["advisor"]: "advisor"}
        report = benchmark_report.start(suite, options, len(tasks))
        if pair is not None:
            report.update(executor_model=pair["executor"], advisor_model=pair["advisor"],
                          note=pair["note"])
        figures = plan(options, suite, tasks, cli, neutral, pair)
        report.update(provider_model=figures["provider_model"],
                      limit_usd=_text(figures["limit_usd"]),
                      token_limit=figures["token_limit"],
                      expected_cost_usd=_text(figures["expected_usd"]))
    spent, tokens, quiet_first = Decimal(0), 0, []
    # The key's own usage counts against the total limit of a run that has one in dollars.
    watch = key_movement.Watch(options.key_start) if figures["limit_usd"] is not None else None
    asker = cli.asker() if watch is not None else None
    for task in tasks:
        say("== %s on %s" % (task["id"], options.model))
        cap = task_cap(figures, spent, options)
        if cap is not None and cap <= 0:
            stop = "Stopped: the limit of %s was reached (the cost counted for the limit %s)." % (
                benchmark_report.dollars(figures["limit_usd"]), benchmark_report.dollars(spent))
            break
        record = run_task(options, suite, task, cli, drop, python, cap, figures["price"],
                          watch, asker)
        delta = record.pop("_delta")
        message = record.pop("_message")
        report["tasks"].append(record)
        keep_key_usage(report, watch)
        # A partial provider charge is a floor, and counts as well.
        counted = provider_charge.larger(
            record["cost_usd"], record.get("provider_charge_floor_usd"))
        if counted is not None:
            spent += counted
        tokens += sum(v["input"] + v["output"] for v in (delta or {}).values())
        say("   %s, %s s, exit %s" % (
            "not run (%s)" % record["not_run"] if record["not_run"]
            else "finished" if record["finished"]
            else "not finished, stopped at its cost cap of %s" % benchmark_report.dollars(
                record["cost_capped_usd"]) if record.get("cost_capped_usd")
            else "not finished",
            record["seconds"], record["exit_status"]))
        if record["not_run"]:
            # Stop here: the rest of the unit would meet the same refusal.
            report["stop_kind"] = record["refusal"]
            if record["provider_status"] is not None:
                report["provider_refused"] = record["provider_status"]
                report["refused_model"] = record["refused_model"]
            stop = "Stopped: %s, so the remaining tasks were not run." % record["not_run"]
            report["not_started"] = [
                {"task": later["id"], "not_run": record["not_run"]}
                for later in tasks[len(report["tasks"]):]]
            benchmark_report.finish(report, stopped=stop)
            if options.json:
                benchmark_report.write_json(options.json, report)
            break
        benchmark_report.finish(report, stopped=None)
        if options.json:
            benchmark_report.write_json(options.json, report)
        successes = record["tool_calls"] - record["failed_tool_calls"]
        # A task stopped at its cost cap was cut short, so it says nothing about the tools.
        capped = bool(record.get("cost_capped_usd"))
        if not capped:
            quiet_first.append((successes, message, delta))
        if (not capped and record["tool_calls"] >= STOP_CALLS
                and record["failed_tool_calls"] >= STOP_SHARE * record["tool_calls"]):
            stop = "Stopped early: %s." % TOOLS_FAIL
        elif not capped and len(quiet_first) == 2 and all(s == 0 for s, _, _ in quiet_first):
            if any(d for _, _, d in quiet_first):
                stop = "Stopped early: %s." % TOOLS_FAIL
            else:
                stop = ("Stopped early: the first two tasks did not reach the model"
                        + (" (%s)" % quiet_first[-1][1] if quiet_first[-1][1] else "") + ".")
        elif figures["limit_usd"] is not None and (
                delta is None or (delta and record["cost_usd"] is None)):
            stop = "Stopped: the cost could not be read, so the limit can't be kept."
        elif figures["token_limit"] is not None and delta is None:
            stop = "Stopped: the tokens could not be read, so the limit can't be kept."
        elif (reached := limit_stop(spent, figures["limit_usd"], watch)) is not None:
            stop = reached
        elif figures["token_limit"] is not None and tokens >= figures["token_limit"]:
            stop = "Stopped: the token limit of %s tokens was reached (%s used)." % (
                format(figures["token_limit"], ","), format(tokens, ","))
        if stop:
            break
    benchmark_report.finish(report, stopped=stop)
    return report, (2 if stop else 0)


def _text(value):
    return None if value is None else str(value)


def finish_up(report, options):
    """Write the JSON, hand the report to installed handlers; warnings only."""
    if options.json:
        benchmark_report.write_json(options.json, report)
    for warning in benchmark_extensions.send_results(report):
        say(warning)
