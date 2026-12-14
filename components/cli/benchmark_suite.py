"""Benchmark suites: task format 1, the ready-made suite and installed suite sources.

A suite is a folder (see docs/guide/benchmark.md for the reference). Loading one
checks everything the run will read: the format, every field, and that no path
leaves the folder (no `..`, no absolute path, no link anywhere inside it).
"""

import hashlib
import json
import os
import re
import stat
from pathlib import Path

if __package__:
    from . import benchmark_extensions, substitution
else:
    import benchmark_extensions
    import substitution

FORMAT = 1
READY_MADE = "ready-made"
READY_MADE_JAVA = "ready-made-java"
READY_MADE_FOLDER = Path(__file__).resolve().parent / "benchmark_suites" / READY_MADE
READY_MADE_JAVA_FOLDER = Path(__file__).resolve().parent / "benchmark_suites" / READY_MADE_JAVA
SLUG = re.compile(r"[a-z0-9][a-z0-9._-]{0,62}")
KINDS = ("tests", "change")
RUNNERS = ("pytest", "junit")
TASK_FIELDS = {"id", "title", "prompt", "kind", "time_limit_s", "scored_files", "files",
               "hidden_tests", "tests", "runner", "java_release", "packages"}
PACKAGE = re.compile(r"[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)*")
JAVA_RELEASES = (8, 30)
MAX_TASKS = 200
MAX_FILES = 5000
MAX_TEXT = 20000
MAX_FILE = 5 * 1024 * 1024


class SuiteError(ValueError):
    """A suite Keeplane refuses; the message is for the developer."""


def safe_relative(text):
    """A path inside a folder: relative, no `..`, no empty parts, no backslash."""
    if (not isinstance(text, str) or not 0 < len(text) <= 200 or "\0" in text
            or "\\" in text or text.startswith(("/", "-"))):
        return False
    return all(part not in ("", ".", "..") for part in text.split("/"))


def _count(value, name, low=0, high=10**12):
    if type(value) is not int or not low <= value <= high:
        raise SuiteError("%s must be a whole number from %d to %d." % (name, low, high))
    return value


def _text(value, name, limit):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise SuiteError("%s must be text of up to %d characters." % (name, limit))
    return value


def _json(path, what):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise SuiteError("%s is missing or is not valid JSON." % what) from None
    if not isinstance(data, dict):
        raise SuiteError("%s must be a JSON object." % what)
    return data


def walk(folder):
    """Every file under ``folder`` as ``(relative path, absolute path)``, never
    following a link; a link, or a file that is not a regular one, is refused."""
    found = []
    for base, directories, names in os.walk(str(folder), followlinks=False):
        for name in sorted(directories) + sorted(names):
            path = os.path.join(base, name)
            mode = os.lstat(path).st_mode
            relative = os.path.relpath(path, str(folder)).replace(os.sep, "/")
            if stat.S_ISLNK(mode):
                raise SuiteError("%s is a link; a suite holds no links." % relative)
            if stat.S_ISREG(mode):
                found.append((relative, path))
            elif not stat.S_ISDIR(mode):
                raise SuiteError("%s is not a plain file or folder." % relative)
        if len(found) > MAX_FILES:
            raise SuiteError("The suite holds more than %d files." % MAX_FILES)
    return sorted(found)


def digest(folder):
    """The suite's hash: its file names and contents, in order."""
    total = hashlib.sha256()
    for relative, path in walk(folder):
        total.update(relative.encode("utf-8") + b"\0")
        with open(path, "rb") as stream:
            total.update(hashlib.sha256(stream.read(MAX_FILE + 1)).digest())
    return total.hexdigest()


class Suite:
    def __init__(self, folder, data, tasks, hashed):
        self.folder = folder
        self.id = data["id"]
        self.title = data["title"]
        self.version = data["version"]
        self.expected = data.get("expected_tokens")
        self.tasks = tasks
        self.hash = hashed


def load_task(folder, name):
    task_folder = folder / "tasks" / name
    task = _json(task_folder / "task.json", "tasks/%s/task.json" % name)
    where = "tasks/%s" % name
    if task.get("id") != name or not SLUG.fullmatch(name):
        raise SuiteError("%s: the id must be the folder's name, a short lower-case name." % where)
    unknown = sorted(str(k) for k in set(task) - TASK_FIELDS)
    if unknown:
        raise SuiteError("%s: task.json has a field Keeplane does not know: %s."
                         % (where, ", ".join(unknown)[:80]))
    kind = task.get("kind")
    if kind not in KINDS:
        raise SuiteError("%s: kind must be tests or change." % where)
    clean = {"id": name, "kind": kind, "dir": task_folder, "runner": "pytest"}
    if "runner" in task:
        if kind != "tests":
            raise SuiteError("%s: only a tests task has a runner." % where)
        if task["runner"] not in RUNNERS:
            raise SuiteError("%s: runner must be %s." % (where, " or ".join(RUNNERS)))
        clean["runner"] = task["runner"]
    clean["title"] = _text(task.get("title"), where + " title", 200)
    clean["prompt"] = _text(task.get("prompt"), where + " prompt", MAX_TEXT)
    try:
        substitution.refuse(clean["prompt"], where + " prompt")
    except substitution.Refused as error:
        raise SuiteError(str(error)) from None
    clean["time_limit_s"] = _count(task.get("time_limit_s"), where + " time_limit_s", 10, 3600)
    if not (task_folder / "repo").is_dir():
        raise SuiteError("%s has no repo folder." % where)
    listed = "scored_files" if kind == "tests" else "files"
    files = task.get(listed)
    if (not isinstance(files, list) or not files or len(files) > 200
            or not all(safe_relative(f) for f in files)):
        raise SuiteError("%s: %s must list paths inside the repo folder." % (where, listed))
    clean[listed] = list(files)
    if kind == "tests":
        hidden = task.get("hidden_tests")
        if clean["runner"] == "junit":
            release = task.get("java_release")
            if type(release) is not int or not JAVA_RELEASES[0] <= release <= JAVA_RELEASES[1]:
                raise SuiteError("%s: java_release must be a whole number from %d to %d."
                                 % ((where,) + JAVA_RELEASES))
            clean["java_release"] = release
            packages = task.get("packages")
            if (not isinstance(packages, list) or not packages or len(packages) > 20
                    or not all(isinstance(x, str) and PACKAGE.fullmatch(x) for x in packages)):
                raise SuiteError("%s: packages must list the Java packages the task may hold."
                                 % where)
            clean["packages"] = list(packages)
            if not safe_relative(hidden) or not (task_folder / "scoring" / hidden).is_dir():
                raise SuiteError("%s: hidden_tests must name a folder of Java tests in the "
                                 "scoring folder." % where)
        elif not safe_relative(hidden) or not (task_folder / "scoring" / hidden).is_file():
            raise SuiteError("%s: hidden_tests must name a file in the scoring folder." % where)
        clean["hidden_tests"] = hidden
        clean["tests"] = _count(task.get("tests"), where + " tests", 1, 100000)
    return clean


def load(folder):
    """The suite in ``folder``, checked against format 1, or SuiteError."""
    folder = Path(folder)
    try:
        if stat.S_ISLNK(os.lstat(str(folder)).st_mode) or not folder.is_dir():
            raise SuiteError("%s is not a suite folder." % folder.name)
    except OSError:
        raise SuiteError("%s is not a suite folder." % folder.name) from None
    data = _json(folder / "suite.json", "suite.json")
    if data.get("format") != FORMAT:
        raise SuiteError(
            "This suite is in format %s, and this Keeplane reads format %d."
            % (str(data.get("format"))[:20], FORMAT))
    if not isinstance(data.get("id"), str) or not SLUG.fullmatch(data["id"]):
        raise SuiteError("suite.json: the id must be a short lower-case name.")
    _text(data.get("title"), "suite.json title", 200)
    _text(data.get("version"), "suite.json version", 40)
    expected = data.get("expected_tokens")
    if expected is not None:
        if (not isinstance(expected, dict) or set(expected) != {"input", "output"}):
            raise SuiteError("suite.json: expected_tokens needs input and output.")
        _count(expected["input"], "expected_tokens input")
        _count(expected["output"], "expected_tokens output")
    walk(folder)  # no link anywhere, before anything is read
    names = sorted(p.name for p in (folder / "tasks").iterdir()) if (folder / "tasks").is_dir() else []
    if not names or len(names) > MAX_TASKS:
        raise SuiteError("The suite needs from 1 to %d tasks." % MAX_TASKS)
    tasks = [load_task(folder, name) for name in names]
    return Suite(folder, data, tasks, digest(folder))


def available():
    """``(suites by id, warnings)``: the two shipped suites first, then installed sources."""
    suites = {READY_MADE: load(READY_MADE_FOLDER), READY_MADE_JAVA: load(READY_MADE_JAVA_FOLDER)}
    folders, warnings = benchmark_extensions.suite_folders()
    for source, text in folders:
        shown = benchmark_extensions.shown_name(source)
        try:
            suite = load(Path(text))
        except (SuiteError, OSError) as error:
            warnings.append("Keeplane: a benchmark suite from %s was left out: %s"
                            % (shown, " ".join(str(error).split())[:160]))
            continue
        if suite.id in suites:
            warnings.append("Keeplane: a benchmark suite from %s was left out: "
                            "the name %s is already used." % (shown, suite.id))
            continue
        suites[suite.id] = suite
    return suites, warnings
