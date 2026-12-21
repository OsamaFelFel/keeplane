"""Score a knowledge base with a backtest of past changes (Spec 013 K4, ADR 031 section 4).

Two modes of ``keeplane knowledge backtest``:

(default)      run each case of the cases file, with and without the knowledge
               base, through ``keeplane code`` and score the files the model names.
``--report``   combine one or more results files into the report.

The cases are chosen by rule by a script outside the shipped CLI
(``tests/support/select_backtest_cases.py``). The cases file holds only the
pull request number, commit, parent commit, the pull request's title and
description as fetched, the requirement made from them (``clean_requirement``)
and the rule; the scored files are read from Git (the commit against its first
parent) when a case is scored.

Each case runs in a fresh folder holding only the files of the change's parent
commit (``git archive``), committed once with no history, so the model cannot
look the real change up. The folder's own ``docs/knowledge`` is removed so the
runtime finds a knowledge base only when the run passes one. The model gets the
requirement only; the cases file is read by this process alone.

Tokens per case are the change in ``keeplane usage`` ("This month") across one
case, so cases run one at a time and nobody else should use the account
meanwhile. They are kept by kind (new input, cache write, cache read, output)
and each kind is priced at its own rate from the shipped list (ADR 031
section 6). A case whose usage lacks the kinds has no cost and the run has no
verdict; list price is never used as a fallback.

Other modes: ``--plan`` (the spending limit split between the jobs and the
expected cost), ``--write-key`` and ``--check-baseline`` (the kept run without
the knowledge base) and ``--build-usage BEFORE AFTER --reserve USD`` (the
knowledge base build stayed in its reserve).
"""

import argparse
import contextlib
import fnmatch
import hashlib
import html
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
import textwrap
import time
from collections import namedtuple
from datetime import datetime, timezone
from decimal import ROUND_DOWN, Decimal, InvalidOperation
from pathlib import Path

try:
    from . import benchmark_answers, cost_ledger, key_movement, log_scrub, provider_charge, substitution
    from . import cost_figures
except ImportError:  # run as a script, or copied next to its neighbours
    import benchmark_answers
    import cost_ledger
    import key_movement
    import log_scrub
    import provider_charge
    import substitution
    import cost_figures

try:
    from . import result_cache, result_tools
except ImportError:  # run as a script, or copied next to its neighbours
    import result_cache
    import result_tools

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
    "kb_locate",
    "kb_overview",
    "kb_uses",
    "kb_entry_points",
    "kb_tests_for",
    "kb_touches",
    "kb_changes_with",
)
KNOWLEDGE_LAYERS_OFF = (
    "The knowledge base is switched off by the knowledge_layers setting, so the with "
    "condition would run without it. Nothing was sent."
)
LAYERS_UNREADABLE = (
    "The knowledge layers setting could not be read before the run; each case checks it "
    "before anything is sent."
)
TOOLS_NOT_OFFERED = "the knowledge tools were not offered to the model"
OFFERED = re.compile(r"^Knowledge tools offered to the model: (\d+)", re.M)
MIN_MEAN_F1 = Decimal("0.10")  # below this for both conditions, there is no verdict
NOT_PROOF = "A difference this small over {n} cases from one run is not proof."
# The build's overview asks for at most 16,800 output tokens in all (the first request
# of 800, then 3,200 and 12,800 when a model that reasons has spent its whole limit
# before writing), in at most three requests; one more is not sent. At $3 per million
# output tokens and $1 per million input tokens, and 4,000 input tokens a request
# (3,000 characters of the repository's README and the component lines): 12,000 in =
# $0.012 and 16,800 out = $0.0504, in all about $0.06 inside the $0.50 reserve. A model
# with dearer rates (how dear depends on its input rate too) can pass the reserve, and
# the plan refuses it before anything is paid for.
BUILD_RESERVE = Decimal("0.50")
SHARE_STEP = Decimal("0.01")  # a job's share is rounded down to this (a cent)
TITLE_LIMIT = 300  # characters of a fetched pull request title that are kept
BODY_LIMIT = 20000  # characters of a fetched pull request description that are kept
MARGIN = Decimal("1.25")  # a case may cost this much more than the dearest so far
CASE_FLOOR = Decimal("0.50")  # what the first case is assumed to cost without a cost cap
# `keeplane code` exits 124 when its own limit is reached; the harness records
# "timeout" when it had to stop the command itself.
TIMED_OUT = (124, "timeout")
# `keeplane code --max-usd` exits 125 when it stopped a turn at its cost cap.
COST_CAPPED = 125
PRICED_USAGE = "from the usage it recorded before it was stopped"
PRICED_DEAREST = "the dearest case so far in the job"
PRICED_EXPECTED = "the expected cost per case"
PRICED_PARTLY = "partly estimated"
# What a case is expected to use, for the cost shown before the run: the
# last measured run's cost per case (ADR 031 section 6), turned into tokens at
# the basis model's new-input price. They are priced with the model's three
# rates (new input, cache write, cache read).
EXPECTED_COST_WITH = Decimal("0.85")  # US dollars per case at claude-haiku-4-5
EXPECTED_COST_WITHOUT = Decimal("1.24")
# When the run without the knowledge base is reused, the with job's cost is
# rebased on workflow run 48822882056's measured real cost with the knowledge
# base: $3.4580 for its 20 cases.
EXPECTED_REUSED_WITH_PER_CASE = Decimal("3.4580") / 20
EXPECTED_BASIS_PRICE = Decimal(1)  # that model's input price per million tokens
EXPECTED_INPUT_TOKENS = {
    "with": int(EXPECTED_COST_WITH / EXPECTED_BASIS_PRICE * 1_000_000),
    "without": int(EXPECTED_COST_WITHOUT / EXPECTED_BASIS_PRICE * 1_000_000),
}
# An assumption from ADR 031 section 7, not a measurement: how those tokens
# are priced when prompt caching is on. The shares must add up to 1.
CACHE_READ_SHARE = Decimal("0.85")  # read again, at the row's cache read rate
CACHE_WRITE_SHARE = Decimal("0.10")  # stored for reuse, at the cache write rate
NEW_INPUT_SHARE = Decimal("0.05")  # new input, at the new input rate
# ADR 034 section 11: the run without the knowledge base alone. The expected cost
# is rebased on workflow run 48822882056's measured real cost without it: $3.37 for
# its 20 cases (trimming and the result cache are expected to lower it).
EXPECTED_WITHOUT_ONLY_PER_CASE = Decimal("3.37") / 20
ON_OFF = ("off", "on")
SANDBOX = "uid 65534, loopback only"
TRIM_UNAVAILABLE = "couldn't use its tool-result cache"
MISSING_FILE = b"\0missing"
# The relay and the tool server that trimming and the result cache add to a turn.
RELAY_FILES = (
    "usage_relay.py",
    "cost_source.py",
    "cost_sources.py",
    "cost_standard_usage.py",
    "cost_usage_cost_field.py",
    "result_trim.py",
    "result_tools.py",
    "result_cache.py",
    "repo_files.py",
)
CASE_COUNT = 20
MAX_TOTAL = Decimal(25)  # the owner's limit; raising it is the owner's call
REQUIREMENT_LIMIT = 2_000  # characters, cut at a sentence end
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


# ------------------------------------------------------------- requirement

# A word that ends with one of these is a file name (ADR 031 section 6): every
# scored extension plus the other kinds a change usually names.
PATH_EXTENSIONS = (
    "java",
    "py",
    "xml",
    "yaml",
    "yml",
    "properties",
    "sql",
    "md",
    "json",
    "ts",
    "tsx",
    "js",
    "sh",
    "txt",
    "gradle",
    "kts",
)
HTML_COMMENT = re.compile(r"<!--.*?(?:-->|\Z)", re.DOTALL)
# Every pattern that scans on from an opener is bounded, so a text of nothing
# but openers is read in linear time.
IMAGE = re.compile(
    r"!\[[^\[\]]{0,300}\](?:\([^)]{0,500}\)|\[[^\[\]]{0,300}\])|<img\b[^>]{0,1000}>?",
    re.IGNORECASE,
)
FENCE = re.compile(r"^\s*(```+|~~~+)")
SETEXT = re.compile(r"^\s{0,3}(?:=+|-+)\s*$")
TITLE_NUMBER = re.compile(r"\s*\(#\d+\)\s*\Z")
TITLE_TAGS = re.compile(r"\A(?:\s*\[[^\[\]]{0,100}\])+\s*")
CHECK_ITEM = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s*\[[ xX]?\]")
HEADING = re.compile(r"^\s{0,3}#{1,6}(?:\s|$)")
LINK_DEFINITION = re.compile(r"^\s{0,3}\[([^\]]+)\]:\s*\S+")
LINK = re.compile(r"\[([^\[\]]{0,300})\]\([^)]{0,500}\)")
REFERENCE_LINK = re.compile(r"\[([^\[\]]{1,300})\]\[([^\[\]]{0,300})\]")
AUTOLINK = re.compile(r"<(?:[A-Za-z][A-Za-z0-9+.-]{0,20}:|www\.)[^>\s]{0,500}>")
URL = re.compile(r"(?:[A-Za-z][A-Za-z0-9+.-]{0,20}://|www\.)\S+")
BULLET = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")
SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(\[])")
ABBREVIATIONS = ("e.g.", "i.e.", "etc.", "vs.", "cf.", "approx.")
# A word is a path when it holds a ``/`` between name characters, or a listed
# extension after a name character and before a non-name character or its end.
PATH_WORD = re.compile(r"[\w.~-]/[\w.~-]")
EXTENSION_WORD = re.compile(
    r"\w\.(?:" + "|".join(PATH_EXTENSIONS) + r")(?![\w-])", re.IGNORECASE
)
CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def drop_comments_and_code(text):
    """The text without HTML comments (also an unterminated one) and fenced code
    (also a fence never closed), with lines ended by ``\\n``."""
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    text = HTML_COMMENT.sub("\n", text)
    kept, fence = [], None
    for line in text.split("\n"):
        mark = FENCE.match(line)
        if fence is None and mark:
            fence = mark.group(1)[0] * 3
        elif fence is not None and mark and mark.group(1).startswith(fence):
            fence = None
        elif fence is None:
            kept.append(line)
    return "\n".join(kept)


def link_text(match):
    """A link's text, unless it is a path."""
    return " " if is_path_word(match.group(1).strip()) else match.group(1)


def plain_line(line, labels=()):
    """A line without images or link targets. ``labels`` are the reference
    labels the description defines (``[label]: target``); only those make
    ``[text][label]`` a link, so a title's ``[Fix-6][Core]`` tags stay."""
    line = IMAGE.sub(" ", line)
    line = LINK.sub(link_text, line)
    line = REFERENCE_LINK.sub(
        lambda m: (
            link_text(m)
            if (m.group(2) or m.group(1)).strip().lower() in labels
            else m.group(0)
        ),
        line,
    )
    line = AUTOLINK.sub(" ", line)
    return URL.sub(" ", line)


def line_key(line):
    """A line as the pull request template is compared with: no bullet, emphasis
    or case, one space between words."""
    line = BULLET.sub("", line.strip()).replace("*", "").replace("_", " ")
    return " ".join(line.lower().split())


def template_lines(template_text):
    """The comparable lines of DolphinScheduler's pull request template: its
    text, comment markers aside, without code, images, headings and check-lists."""
    lines = set()
    # The template's own comments hold the lines contributors keep or fill in.
    template_text = re.sub(r"<!--|-->", "\n", template_text or "")
    for line in drop_comments_and_code(template_text).split("\n"):
        if CHECK_ITEM.match(line) or HEADING.match(line):
            continue
        key = line_key(plain_line(line))
        if key:
            lines.add(key)
    return sorted(lines)


def is_path_word(word):
    return bool(PATH_WORD.search(word) or EXTENSION_WORD.search(word))


def holds_path(sentence):
    return any(is_path_word(word) for word in sentence.split())


def sentences(text):
    """Whole sentences of one line or paragraph."""
    for abbreviation in ABBREVIATIONS:
        text = text.replace(abbreviation, abbreviation.replace(".", "\x00"))
    return [
        part.replace("\x00", ".").strip()
        for part in SENTENCE_END.split(text)
        if part.strip()
    ]


def units(lines):
    """Paragraphs and list items of a description, each one string: a line
    that continues the one above is joined to it, so a hard-wrapped sentence is
    whole."""
    found, current = [], []
    for line in lines:
        if not line.strip():
            if current:
                found.append(" ".join(current))
            current = []
        elif BULLET.match(line):
            if current:
                found.append(" ".join(current))
            current = [BULLET.sub("", line.strip())]
        else:
            current.append(line.strip())
    if current:
        found.append(" ".join(current))
    return found


def clean_requirement(title, body, template=(), limit=REQUIREMENT_LIMIT):
    """The requirement made from a pull request's title and description.

    The text is untrusted, so by rule (ADR 031 section 6): HTML comments, fenced
    code, images, check-list lines, headings, link targets and the lines of the
    pull request template are dropped (a link's text stays unless it is a path);
    the rest is split into sentences and every sentence that holds a file path
    is dropped; ``{env:`` and ``{file:`` are neutralised; the text is cut at a
    sentence end, at most ``limit`` characters. Class and method names stay. A
    title that loses every sentence leaves only the description. The result may
    be empty.
    """
    template = {line_key(line) for line in template}
    title = TITLE_NUMBER.sub("", (title or "")[:TITLE_LIMIT])
    title = TITLE_TAGS.sub("", title)
    body = (body or "")[:BODY_LIMIT]
    title_text = CONTROL.sub(" ", plain_line(title))
    kept = sentences(" ".join(title_text.split()))
    lines = []
    body_lines = drop_comments_and_code(body).split("\n")
    labels = {
        m.group(1).strip().lower() for m in map(LINK_DEFINITION.match, body_lines) if m
    }
    for line in body_lines:
        if CHECK_ITEM.match(line) or HEADING.match(line) or LINK_DEFINITION.match(line):
            continue
        if SETEXT.match(line):
            # A heading's underline takes its text with it; alone it is a rule.
            while lines and lines[-1].strip() and not BULLET.match(lines[-1]):
                lines.pop()
            continue
        line = CONTROL.sub(" ", plain_line(line, labels))
        if line_key(line) in template:
            continue
        lines.append(line)
    for unit in units(lines):
        kept.extend(sentences(" ".join(unit.split())))
    result = []
    for sentence in kept:
        sentence = substitution.neutralise(sentence)
        if not holds_path(sentence):
            result.append(sentence)
    text = ""
    for sentence in result:
        joined = f"{text} {sentence}".strip()
        if len(joined) > limit:
            break
        text = joined
    if substitution.contains(text):
        raise BacktestError("A requirement still holds {env: or {file:.")
    return text


def read_cases(path):
    """The cases document from the JSON block of a cases file."""
    try:
        text = Path(path).read_text()
        blocks = re.findall(r"```json\n(.*?)\n```", text, flags=re.DOTALL)
        document = json.loads(blocks[-1])
        for case in document["cases"]:
            case["pr"], case["parent_commit"], case["commit"], case["requirement"]
            if not isinstance(case["requirement"], str):
                raise TypeError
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
    """Which of the seven questions a runtime tool name is, or None.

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
    """``{tool: {"calls": n, "chars": c}}`` for the seven questions, from the events.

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


class UsageUnavailable(Exception):
    """`keeplane usage --json` didn't give an answer this runner can read."""


# One month's tokens of one model. ``new``, ``write`` and ``read`` are None when
# the answer has no kinds (an older CLI); ``missing`` is the count of requests
# whose step lacked the kinds (None when not reported).
# ``unmetered`` is the count of requests whose answer carried no token counts; the
# totals are then low by those requests, which a case prices as an estimate.
# ``charge`` is the provider's own charge in dollars (a Decimal, None when none was
# recorded; a floor when ``charged`` is below ``requests``) and ``charged`` the requests
# that carried one (ADR 035 section 9).
Usage = namedtuple(
    "Usage",
    "input output new write read missing unmetered requests charge charged",
    defaults=(0, 0, None, 0),
)
KIND_FIELDS = ("cache_write_tokens", "cache_read_tokens", "requests_without_kinds")


def count_of(value):
    """A non-negative whole number from JSON, or None (a bool is not a number)."""
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return None


def month_usage(period, kinds_reported=True, unmetered=0, requests=0):
    """``Usage`` from one period of the usage answer."""
    tokens_in, tokens_out = (
        count_of(period.get("input_tokens")),
        count_of(period.get("output_tokens")),
    )
    if tokens_in is None or tokens_out is None:
        raise UsageUnavailable("no token counts")
    write, read, missing = (count_of(period.get(name)) for name in KIND_FIELDS)
    if not kinds_reported or write is None or read is None or missing is None:
        return Usage(
            tokens_in, tokens_out, None, None, None, None, unmetered, requests
        )
    if write + read > tokens_in:
        return Usage(
            tokens_in, tokens_out, None, None, None, missing, unmetered, requests
        )
    return Usage(
        tokens_in,
        tokens_out,
        tokens_in - write - read,
        write,
        read,
        missing,
        unmetered,
        requests,
    )


def parse_usage(text):
    """``{model: Usage}`` for this month, from ``keeplane usage --json``.

    The answer is ``{"models": [{"model": ..., "this_month": {"input_tokens"
    (all kinds), "output_tokens", "cache_write_tokens", "cache_read_tokens",
    "requests_without_usage", "requests_without_kinds", ...}}]}`` and a top-level
    ``"kinds_reported"``. When that is false (an older server), or the three
    kind fields are missing (an older CLI), the kinds are None, which gives no
    verdict.
    """
    try:
        data = json.loads(text)
        models = data["models"]
        if not isinstance(models, list):
            raise TypeError
    except (ValueError, KeyError, TypeError):
        raise UsageUnavailable("no usage answer") from None
    totals = {}
    for row in models:
        try:
            name, period = row["model"], row["this_month"]
            missing_usage = count_of(period.get("requests_without_usage"))
        except (KeyError, TypeError, AttributeError):
            raise UsageUnavailable("unreadable usage row") from None
        if not isinstance(name, str) or missing_usage is None:
            raise UsageUnavailable("unreadable usage row")
        # Requests without tokens are kept as a count: a case that had some is
        # priced as partly estimated, and a build that had some is refused.
        # A request with no counts that the relay priced as an estimate is in the
        # token totals already (``requests_estimated``).
        guessed = count_of(period.get("requests_estimated")) or 0
        found = month_usage(
            period,
            data.get("kinds_reported") is not False,
            max(missing_usage - guessed, 0),
            count_of(period.get("requests")) or 0,
        )
        charge = provider_charge.amount(period.get("provider_charge_usd"))
        if charge is not None:
            found = found._replace(
                charge=charge,
                charged=count_of(period.get("provider_charge_requests")) or 0,
            )
        totals[name] = found
    return totals


def trim_totals(text):
    """``(results, characters)`` trimmed this month, from the savings in ``keeplane
    usage --json``; ``(0, 0)`` when the answer has none.

    Never raises: the cost of a case does not depend on it. The usage answer gives
    the trimming layer as a count of results and the saved tokens (characters at
    four to a token), so the characters are that number times four, to the nearest
    four.
    """
    try:
        rows = json.loads(text)["savings"]
        results = tokens = 0
        for row in rows:
            layer = row["this_month"]["trimming"]
            results += count_of(layer.get("used")) or 0
            tokens += count_of(layer.get("tokens_saved")) or 0
        return results, tokens * 4
    except (ValueError, KeyError, TypeError, AttributeError):
        return 0, 0


def trim_delta(before, after):
    """``(results, characters)`` between two readings of ``trim_totals``."""
    if before is None or after is None:
        return 0, 0
    return max(after[0] - before[0], 0), max(after[1] - before[1], 0)


def tool_server_flags(options, repo, results):
    """``(flags, extra tool names)`` of the tool server a case's turn gets in this run.

    The same decision as the turn's own flags: with trimming off (`--no-trim`) the turn has
    no result tools; with trimming on it gets ``--repo`` and ``--results``, and
    ``--no-tool-cache`` exactly when `keeplane code` is passed ``--no-result-cache``
    (``result_cache_flags``). The names are what ``result_tools.Tools`` itself offers for
    those flags (``repo`` and ``results`` must be folders), so the two cannot drift apart.
    """
    if options.trimming != "on":
        return [], ()
    no_cache = bool(result_cache_flags(options))
    flags = ["--repo", str(repo), "--results", str(results)]
    names = result_tools.Tools(RuntimeError, repo, results, not no_cache).names
    return (flags + ["--no-tool-cache"] if no_cache else flags, tuple(names))


def result_cache_flags(options):
    """The `keeplane code` flags that keep the tool-result cache off.

    Only with trimming on and the result cache off (`--no-trim` turns both off).
    The CLI then still trims and keeps recall entries, and does not keep the
    answers of read, search and question tools.
    """
    if options.trimming == "on" and options.result_cache != "on":
        return ["--no-result-cache"]
    return []


def requests_total(text):
    """The requests `keeplane usage --json` counted this month, over models; None if unreadable."""
    try:
        rows = json.loads(text)["models"]
        total = 0
        for row in rows:
            count = count_of(row["this_month"].get("requests"))
            if count is None:
                return None
            total += count
        return total
    except (ValueError, KeyError, TypeError, AttributeError):
        return None


def charge_fields(delta):
    """The provider's charge over a change in usage: a floor over the requests that carried
    one (``provider_charge_floor_usd``), the whole figure only when every counted request did
    (``provider_charge_usd``), and the two counts that say which."""
    known = [v for v in delta.values() if v.charge is not None]
    floor = str(sum((v.charge for v in known), Decimal(0))) if known else None
    whole = bool(delta) and len(known) == len(delta) and all(
        v.charged >= v.requests > 0 for v in known
    )
    return {
        "provider_charge_floor_usd": floor,
        "provider_charge_requests": sum(v.charged for v in known),
        "counted_requests": sum(v.requests for v in delta.values()),
        "provider_charge_usd": floor if whole else None,
    }


PLAIN_PRICING = (None, PRICED_USAGE)


def whole_count(value):
    return type(value) is int and value >= 0


def case_sums(record):
    """One case's (or the build's) sums when every figure is known, else None.

    Known means: both counts are whole numbers (a missing count is never read as 0), the
    charges cover no more requests than were counted, an estimate above zero stands for at
    least one request, and the requests are priced, either by an estimate or by a charge on
    each of them. The pricing must also be one of ``PLAIN_PRICING`` (an allow-list: no
    ``priced_as``, or the usage the case recorded before it was stopped); a case priced any
    other way, a stand-in or any label added later, is known only when every one of its
    counted requests carried a charge.
    """
    charged, requests = record.get("provider_charge_requests"), record.get("counted_requests")
    if not (whole_count(charged) and whole_count(requests)) or charged > requests:
        return None
    # Only the known plain ways of pricing give an estimate that stands for the requests; a
    # case priced any other way (a stand-in, requests with no counts priced from other
    # cases, a label added later) is known only when every one of its requests was charged.
    if record.get("priced_as") not in PLAIN_PRICING and not (charged == requests > 0):
        return None
    ours = provider_charge.amount(record.get("cost_usd"))
    theirs = provider_charge.amount(record.get("provider_charge_floor_usd"))
    if ours and not requests:  # an estimate that stands for no request is not a figure
        return None
    if charged and theirs is None:
        return None
    if ours is None and not (requests > 0 and charged == requests):
        return None
    return ours, theirs, charged, requests


def runs_record(rows):
    """The cost of record over case records (or the build), from the sums they hold.

    None ("not known") when there is no case, when any case is not fully known, and when
    any error occurs: a malformed stored value never stops a report. Requests sent and
    never answered are in the counted requests, so they count as not charged.
    """
    try:
        parts = [case_sums(r) for r in rows]
        if not parts or any(p is None for p in parts):
            return None
        paid, requests = sum(p[2] for p in parts), sum(p[3] for p in parts)
        estimate = (sum((p[0] for p in parts), Decimal(0))
                    if all(p[0] is not None for p in parts) else None)
        if estimate is None and paid != requests:
            return None
        floors = [p[1] for p in parts if p[1] is not None]
        return cost_ledger.from_totals(
            estimate, sum(floors, Decimal(0)) if paid else None, paid, requests)
    except Exception:  # noqa: BLE001 - a bad stored value gives no figure, not a crash
        return None


def stand_in(record):
    """True for a case whose ``cost_usd`` is a stand-in price (no usage to price it from, or
    requests with no counts), not an estimate of its tokens. The limit and the verdict count
    that price; the report shows it apart and holds no Estimate for the case."""
    try:
        return bool(record.get("charged")) and record.get("priced_as") not in PLAIN_PRICING
    except AttributeError:
        return False


def case_cost(record, date=None):
    """The ``cost`` object of one case (or the build), from the sums it holds: the estimate,
    the charges the provider's answers stated, and how many requests there were.

    A case priced at a stand-in has no estimate: ``estimate_usd`` is null and
    ``limit_stand_in_usd`` holds the price the limit and the verdict used. Requests sent and
    not counted (``requests`` above ``counted_requests``) are requests that are not
    confirmed."""
    try:
        counted = record.get("counted_requests")
        sent = record.get("requests")
        total = sent if whole_count(sent) and whole_count(counted) and sent > counted else counted
        held = stand_in(record)
        found = cost_figures.figures(
            None if held else record.get("cost_usd"),
            record.get("provider_charge_floor_usd"),
            record.get("provider_charge_requests"), counted, date)
        if total != counted and found["requests"] is not None:
            found["requests"] = total
        if held:
            amount = provider_charge.amount(record.get("cost_usd"))
            found["limit_stand_in_usd"] = None if amount is None else str(amount)
        return found
    except Exception:  # noqa: BLE001 - a bad stored value is no figure, never a crash
        return cost_figures.figures(None, None, None, None, date)


def runs_cost(rows, date=None):
    """The ``cost`` object over cases: the estimate over the cases that have one, Confirmed
    when every case's counts are known.

    With cases priced at a stand-in the Estimate covers the others only, and the object also
    holds ``cases``, ``estimate_cases``, ``stand_in_cases`` and ``limit_stand_in_usd``."""
    costs = [case_cost(r, date) for r in rows]
    held = [c for c in costs if "limit_stand_in_usd" in c]
    if not held:
        return cost_figures.combine(costs, date)
    total = cost_figures.combine(costs, date)
    plain = [c for c in costs if "limit_stand_in_usd" not in c]
    covered = cost_figures.combine(plain, date) if plain else None
    estimate = None if covered is None else covered["estimate_usd"]
    total["estimate_usd"] = estimate
    total["price_list_date"] = covered["price_list_date"] if estimate is not None else None
    amounts = [provider_charge.amount(c["limit_stand_in_usd"]) for c in held]
    total["cases"] = len(costs)
    total["estimate_cases"] = len(plain) if estimate is not None else 0
    total["stand_in_cases"] = len(held)
    total["limit_stand_in_usd"] = (
        str(sum(amounts, Decimal(0))) if all(v is not None for v in amounts) else None)
    return total


def estimate_cell(rows):
    """The Estimate cell over cases: the estimates of the cases that have one (a case priced
    at a stand-in has none), with "+" when some case holds no figure."""
    rows = list(rows)
    costs = [Decimal(r["cost_usd"]) for r in rows
             if not stand_in(r) and r.get("cost_usd")]
    return cost_text(sum(costs) if costs else None,
                     partial=bool(costs) and len(costs) < len(rows))


def stand_in_lines(label, rows):
    """The sentence that says how many cases the Estimate covers and what the others were
    counted at for the limit and the verdict; empty when no case was priced at a stand-in."""
    rows = list(rows)
    held = [r for r in rows if stand_in(r)]
    if not held:
        return []
    amounts = [provider_charge.amount(r.get("cost_usd")) for r in held]
    price = (dollars(sum(amounts, Decimal(0)))
             if all(v is not None for v in amounts) else "n/a")
    plural = "case" if len(held) == 1 else "cases"
    return [f"{label}: the Estimate covers {len(rows) - len(held)} of {len(rows)} cases; "
            f"{len(held)} {plural} with no usage {'is' if len(held) == 1 else 'are'} counted at a "
            f"stand-in price of {price} for the limit and the verdict."]


OLD_COST_KEYS = ("cost_of_record_usd", "cost_basis")


def with_costs(document):
    """A copy of a results document with the ``cost`` object added to each case, each
    condition (``condition_costs``) and the build, and the two keys of an older file's cost of
    record taken out. Nothing else that was there changes.

    A condition covers the cases the report's cost lines use: those that ran, and, when
    both conditions are present, only those that ran in both."""
    document = json.loads(json.dumps(document))
    date = document.get("price_list_date")
    runs = document.get("runs") or []
    for r in runs:
        for key in OLD_COST_KEYS:
            r.pop(key, None)
        r["cost"] = case_cost(r, date)
    present = [c for c in CONDITIONS if any(r.get("condition") == c for r in runs)]
    ran = [r for r in runs if not r.get("not_run")]
    paired = None
    if len(present) == 2:
        paired = {r["pr"] for r in ran if r["condition"] == "with"} & {
            r["pr"] for r in ran if r["condition"] == "without"
        }
    document["condition_costs"] = {
        c: runs_cost(
            [r for r in ran if r["condition"] == c and (paired is None or r["pr"] in paired)],
            date)
        for c in present
    }
    if isinstance(document.get("build"), dict):
        for key in OLD_COST_KEYS:
            document["build"].pop(key, None)
        document["build"]["cost"] = case_cost(document["build"], date)
    return document


def kept_document(document):
    """``with_costs(document)``, or the document itself when it cannot be read: a results
    file is always written, with the new keys only where they could be worked out."""
    try:
        return with_costs(document)
    except Exception:  # noqa: BLE001
        return document


def snapshot_row(usage):
    """One model's ``Usage`` as plain JSON values: the charge is a dollar text, never a Decimal."""
    return [str(v) if isinstance(v, Decimal) else v for v in usage]


SNAPSHOT_BAD = "The build usage snapshot holds a value that is not a count."


def read_snapshot_row(row):
    """A ``Usage`` from a snapshot row; the charge comes back as a Decimal (or None).

    Every count must be a whole number of at least 0; only the kinds (new input,
    cache write and read, requests without kinds) and the charge may be null.
    Anything else is a ``BacktestError``, never a crash later on.
    """
    if not isinstance(row, list) or not 6 <= len(row) <= len(Usage._fields):
        raise BacktestError(SNAPSHOT_BAD)
    found = Usage(*row)
    nullable = ("new", "write", "read", "missing", "charge")
    for name, value in zip(Usage._fields, found):
        if name == "charge":
            if value is not None and provider_charge.amount(value) is None:
                raise BacktestError(SNAPSHOT_BAD)
        elif count_of(value) is None and not (value is None and name in nullable):
            raise BacktestError(SNAPSHOT_BAD)
    return found._replace(charge=provider_charge.amount(found.charge))


def charge_change(old, now, seen_before):
    """The provider's charge between two readings: ``charge`` (a floor: the charges of the
    requests that carried one) and ``charged``, how many did."""
    if now.charge is None:
        return {}  # the provider's answers carried none: nothing to compare
    charged = now.charged - old.charged
    if charged < 0:
        return {}
    base = old.charge if old.charge is not None else Decimal(0)
    if now.charge < base:
        return {}  # a total that went down is no reading (a new month)
    return {"charge": now.charge - base, "charged": charged}


def usage_delta(before, after):
    """``{model: Usage}`` used between two readings; None if unreadable.

    The kinds are None for a model when either reading lacks them, when any
    request in between lacked them, or when they do not add up.
    """
    if before is None or after is None:
        return None
    empty = Usage(0, 0, 0, 0, 0, 0, 0, 0)
    delta = {}
    for model, now in after.items():
        old = before.get(model, empty)
        tokens_in, tokens_out = now.input - old.input, now.output - old.output
        unmetered = now.unmetered - old.unmetered
        asked = max(now.requests - old.requests, 0)
        if min(tokens_in, tokens_out, unmetered) < 0:  # The month rolled over mid-run.
            return None
        kinds = None
        if None not in (now.write, now.read, now.missing) and None not in (
            old.write,
            old.read,
            old.missing,
        ):
            write, read = now.write - old.write, now.read - old.read
            missing = now.missing - old.missing
            if min(write, read, missing) < 0:
                return None
            if not missing and write + read <= tokens_in:
                kinds = (tokens_in - write - read, write, read)
            change = Usage(
                tokens_in, tokens_out, *(kinds or (None,) * 3), missing, unmetered, asked
            )
        else:
            change = Usage(
                tokens_in, tokens_out, None, None, None, None, unmetered, asked
            )
        change = change._replace(**charge_change(old, now, model in before))
        if tokens_in or tokens_out or change.missing or unmetered:
            delta[model] = change
    return delta


def sum_kinds(delta):
    """``(input, output, new, write, read)`` over models; the kinds None if any lacks."""
    totals = [sum(v[i] for v in delta.values()) for i in (0, 1)]
    if delta and all(v.new is not None for v in delta.values()):
        kinds = [
            sum(getattr(v, k) for v in delta.values()) for k in ("new", "write", "read")
        ]
    else:
        kinds = [None, None, None]
    return (*totals, *kinds)


PER_MILLION = Decimal(1_000_000)


class Prices:
    """Per-million list prices by model name, from the shipped price list.

    Each kind of input has its own rate: new input, cache write and cache
    read. The backtest needs a cache read rate (``require_cache_rates`` refuses
    a model without one). A row with a cache read rate and no cache write rate
    prices cache write at the row's input rate: a provider that caches
    implicitly bills written tokens as ordinary input, so this is exact for it.
    A kind is never priced at any other kind's rate.
    """

    def __init__(self, path=PRICE_LIST):
        try:
            data = json.loads(Path(path).read_text())
            self.date = data.get("date")
            self.rows = {}
            for row in data["prices"]:
                new = Decimal(row["input_per_million"])
                read = (
                    Decimal(row["cache_read_per_million"])
                    if row.get("cache_read_per_million") is not None
                    else None
                )
                if row.get("cache_write_per_million") is not None:
                    write = Decimal(row["cache_write_per_million"])
                else:
                    write = new if read is not None else None
                self.rows[row["model"]] = {
                    "new": new,
                    "write": write,
                    "read": read,
                    "output": Decimal(row["output_per_million"]),
                }
        except (OSError, ValueError, KeyError, TypeError, ArithmeticError):
            raise BacktestError(
                "Could not read the price list; pass --price-list."
            ) from None

    def rates(self, model):
        """The rates the model is priced at (strings, per million), or None."""
        row = self.rows.get(model)
        if row is None:
            return None
        return {kind: None if rate is None else str(rate) for kind, rate in row.items()}

    def require_cache_rates(self, model):
        row = self.rows.get(model)
        if row is None:
            raise BacktestError(f"No list price for {model} (no case was started).")
        if row["read"] is None:
            raise BacktestError(
                f"The price list has no cache read rate for {model}, "
                "so its cost by kind can't be worked out (no case was started)."
            )

    def cost_parts(self, model, usage):
        """``{kind: Decimal}`` in US dollars for new, write, read and output, or
        None when the model has no complete price or the usage lacks the kinds."""
        row = self.rows.get(model)
        if row is None or row["write"] is None or row["read"] is None:
            return None
        if usage.new is None:
            return None
        return {
            "new": row["new"] * usage.new / PER_MILLION,
            "write": row["write"] * usage.write / PER_MILLION,
            "read": row["read"] * usage.read / PER_MILLION,
            "output": row["output"] * usage.output / PER_MILLION,
        }

    def cost(self, model, usage):
        parts = self.cost_parts(model, usage)
        return None if parts is None else sum(parts.values())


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


def check_switches(trimming, result_cache_switch, condition="both", reuse_baseline=False):
    """Refuse a combination of the measurement switches the CLI can't express.

    Trimming on with the result cache off is allowed: `keeplane code --trim
    --no-result-cache` trims and recalls as usual but does not keep the cached
    answers of read, search and question tools. The CLI has no switch for the other
    way round (the cache on and trimming off): `--no-trim` turns both off, and
    trimming alone can only be set by a file in the checkout, which the backtest
    never writes. So that combination is refused.
    """
    if trimming not in ON_OFF or result_cache_switch not in ON_OFF:
        raise BacktestError("Trimming and the result cache are each on or off.")
    if trimming == "off" and result_cache_switch == "on":
        raise BacktestError(
            "The result cache on with trimming off can't be set from the command "
            "line (--no-trim turns both off, and there is no switch for the cache "
            "alone): leave the result cache off, or turn trimming on."
        )
    if condition not in ("both", "without"):
        raise BacktestError("The conditions input is both or without.")
    if condition == "without" and reuse_baseline:
        raise BacktestError(
            "conditions without runs no condition with the knowledge base, so "
            "baseline_run has nothing to reuse it for: leave one of them out."
        )


def parse_named_cases(text):
    """The pull request numbers of the ``cases`` input, in order; ``[]`` when empty.

    Space- or comma-separated, digits only (no sign, no leading zero), at most
    ``CASE_COUNT``, none twice.
    """
    text = "" if text is None else str(text)
    if re.search(r"[^0-9,\s]", text) or "\n" in text or "\r" in text:
        raise BacktestError("cases is a list of pull request numbers: digits, spaces and commas only.")
    tokens = [t for t in re.split(r"[,\s]+", text) if t]
    for token in tokens:
        if not token.isascii() or not re.fullmatch(r"[1-9][0-9]{0,8}", token):
            raise BacktestError(
                f"cases: {token!r} is not a pull request number (digits only, no leading zero)."
            )
    numbers = [int(t) for t in tokens]
    if len(numbers) > CASE_COUNT:
        raise BacktestError(f"cases names at most {CASE_COUNT} pull requests.")
    if len(set(numbers)) != len(numbers):
        again = sorted({n for n in numbers if numbers.count(n) > 1})
        raise BacktestError(f"cases names #{again[0]} more than once.")
    return numbers


def choose_named(cases, numbers):
    """The cases of ``cases`` named by ``numbers``, in the order named.

    Each number must be one of the cases the normal choice made; otherwise the
    error names the pull request.
    """
    by_number = {c["pr"]: c for c in cases}
    for number in numbers:
        if number not in by_number:
            raise BacktestError(
                f"#{number} is not one of the cases the normal choice picks at this cutoff."
            )
    return [by_number[n] for n in numbers]


def tool_stats_of(folder):
    """The recalls and cache hits and misses a case's tool server counted.

    The file is written in a folder the model's user owns, so only whole numbers
    are kept, as three totals: no name from the file reaches the report.
    """
    folder = Path(folder)
    zero = {"recalls": 0, "cache_hits": 0, "cache_misses": 0}
    if folder.is_symlink() or not folder.is_dir():
        return zero
    try:
        # A pipe the model's user made in its place would block the read.
        if not stat.S_ISREG(os.lstat(result_cache.stats_path(folder)).st_mode):
            return zero
    except OSError:
        return zero
    try:
        counts = result_cache.read_stats(folder)
    except (OSError, ValueError, TypeError, AttributeError):
        return zero

    def total(value):
        if isinstance(value, dict):
            value = sum(
                v for v in value.values() if isinstance(v, int) and not isinstance(v, bool)
            )
        return value if isinstance(value, int) and not isinstance(value, bool) else 0

    return {
        "recalls": total(counts.get("recalls")),
        "cache_hits": total(counts.get("cache_hits")),
        "cache_misses": total(counts.get("cache_misses")),
    }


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
        "the repository root, the most likely first.\n\nRequirement: "
        + substitution.neutralise(requirement)
    )


# ------------------------------------------------------------------ running


LAYERS_ROW = re.compile(r"^knowledge layers\s+(yes|no)\s+(on|off)\b", re.I | re.M)


def knowledge_layers_off(table):
    """True when `keeplane caching show` says knowledge layers are off or not allowed.

    The row is ``<label> <allowed yes|no> <on|off> <set by>`` (``caching_settings``'s
    ``Resolved.table``, label "knowledge layers").
    """
    row = LAYERS_ROW.search(table)
    return row is not None and (row.group(1).lower() == "no" or row.group(2).lower() == "off")


def keeplane_lines(out):
    """The lines `keeplane code` printed itself (the runtime's events are JSON objects)."""
    return [line for line in out.splitlines() if not line.lstrip().startswith("{")]


def offered_count(out):
    """How many knowledge tools the model was offered, from `keeplane code`'s own line."""
    found = OFFERED.findall("\n".join(keeplane_lines(out)))
    return int(found[0]) if found else None


def keeplane_stop(out):
    """The reason `keeplane code` stopped a with case before sending a request on, or None."""
    for line in keeplane_lines(out):
        text = line.lower()
        if TOOLS_NOT_OFFERED in text:
            return TOOLS_NOT_OFFERED
        if "knowledge_layers" in text and "nothing was sent" in text:
            return "the knowledge base is switched off by the knowledge_layers setting"
    return None


def serve_check(command, env, drop, timeout=30, extra=()):
    """The knowledge server must answer MCP ``initialize`` and ``tools/list``.

    ``extra`` are the other tool names the command's flags add (recall, read and search
    with ``--repo`` and ``--results``). Returns the sorted names the server listed.
    """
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
    wanted = sorted((*KNOWLEDGE_TOOLS, *extra))
    if names != wanted:
        raise BacktestError(
            "The knowledge server lists the wrong tools; it must list exactly "
            + ", ".join(wanted)
            + ". It listed "
            + ", ".join(str(n) for n in names)
            + "."
        )
    return names


def timed_out_run(record):
    return record.get("exit_status") in TIMED_OUT


def capped_run(record):
    """A case `keeplane code` stopped at its own cost cap (only with a cap set)."""
    return bool(record.get("cost_cap")) and record.get("exit_status") == COST_CAPPED


def cap_text(record):
    return "stopped at its cost cap of " + dollars(record["cost_cap"])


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
        self.requests_seen = None
        self.trim_seen = None
        self.watch = None  # a key_movement.Watch while the run counts the key's usage
        self.asker = key_movement.Asker(self.key_command)

    def key_command(self, arguments, cwd):
        """Runs ``keeplane benchmark reading ...`` as the case's user."""
        command = [*self.options.keeplane, *arguments[:2], *self.profile, *arguments[2:]]
        return run_process(command, cwd, self.env, 60, self.drop)

    def check_key(self, cwd):
        if self.watch is not None:
            self.watch.take([self.options.model], self.asker, cwd)

    def read_usage(self, cwd):
        command = [*self.options.keeplane, "usage", "--json", *self.profile]
        code, out, timed_out = run_process(command, cwd, self.env, 60, self.drop)
        if timed_out or code != 0:
            raise UsageUnavailable("`keeplane usage` failed")
        self.requests_seen = requests_total(out)
        self.trim_seen = trim_totals(out)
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
        command = [
            *self.options.keeplane,
            "knowledge",
            "serve",
            "--knowledge",
            str(self.knowledge),
            "--index",
            str(self.index),
        ]
        # The flags a case's turn uses in this run, and the tools they give.
        with scratch_folder("keeplane-preflight-") as folder:
            results = Path(folder) / "results"
            results.mkdir(mode=0o700)
            flags, extra = tool_server_flags(self.options, folder, results)
            if self.drop:
                hand_over(folder)  # after the names were worked out: the server reads these
            names = serve_check([*command, *flags], self.env, self.drop, extra=extra)
        print(
            f"Knowledge server (trimming {self.options.trimming}, result cache "
            f"{self.options.result_cache}): {', '.join(names)}",
            flush=True,
        )
        self.check_layers_on()

    def check_layers_on(self):
        """Refuse, before any model request, when ``knowledge_layers`` is switched off."""
        code, out, timed_out = run_process(
            [*self.options.keeplane, "caching", "show", "--directory",
             str(self.options.repo), *self.profile],
            Path.cwd(), self.env, 60, self.drop,
        )
        if timed_out or code != 0:
            # Best effort: the clone may belong to no registered project. The first case
            # with the knowledge base refuses (--require-knowledge-tools) before a request.
            print(LAYERS_UNREADABLE, flush=True)
            return
        if knowledge_layers_off(out):
            raise BacktestError(KNOWLEDGE_LAYERS_OFF)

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
            "new_tokens": None,
            "cache_write_tokens": None,
            "cache_read_tokens": None,
            "output_tokens": None,
            "cost_usd": None,
            "cost_parts": None,
            "cost_note": None,
            "seconds": None,
            "exit_status": None,
            "knowledge_calls": 0,
            "questions": {},
            "models": [],
            **(
                {"cost_cap": cap_text_of(options.max_case_usd)}
                if getattr(options, "max_case_usd", None) is not None
                else {}
            ),
        }
        with scratch_folder("keeplane-backtest-") as scratch, \
                scratch_folder("keeplane-answers-") as answers_root:
            scratch = Path(scratch)
            work = scratch / "repo"
            make_case_folder(options.repo, case["parent_commit"], work)
            if self.drop:
                hand_over(scratch)
            # ADR 034 section 5: each case keeps its own tool-result cache, beside the
            # checkout (never inside it), private to the user the CLI runs as, and
            # removed with the scratch folder.
            # With trimming off (the default for a run) there is no folder, and the CLI
            # is told not to trim (--no-trim). With trimming on it is passed --trim, the
            # folder always exists, for recall entries, and with the result cache off
            # the CLI is also told not to keep read, search and question answers.
            case_env = dict(self.env)
            case_env.pop("KEEPLANE_RESULT_CACHE", None)  # never one shared by every case
            results = scratch / "results"
            if options.trimming == "on":
                results.mkdir(mode=0o700)
                os.chmod(results, 0o700)
                if self.drop:
                    os.chown(results, UNPRIVILEGED, UNPRIVILEGED)
                case_env["KEEPLANE_RESULT_CACHE"] = str(results)
            # Where `keeplane code` writes the numbers of how the gateway answered: a file
            # in a folder of the harness's own, outside the case's reach.
            answers_file = Path(answers_root) / "answers.json"
            answers_file.touch(mode=0o600)
            mark = secrets.token_hex(8)
            if self.drop:
                Path(answers_root).chmod(0o755)
                os.chown(answers_file, UNPRIVILEGED, UNPRIVILEGED)
            case_env[benchmark_answers.ENV] = str(answers_file)
            case_env[benchmark_answers.MARK_ENV] = mark
            if self.watch is not None and not self.watch.started:
                self.check_key(work)  # the start, before the first request
            try:
                before = self.read_usage(work)
            except UsageUnavailable:
                before = None
            requests_before = self.requests_seen if before is not None else None
            trim_before = self.trim_seen if before is not None else None
            command = [
                *options.keeplane,
                "code",
                "--model",
                options.model,
                "--timeout",
                str(options.timeout),
                *self.profile,
            ]
            command.append("--trim" if options.trimming == "on" else "--no-trim")
            cap = getattr(options, "max_case_usd", None)
            if cap is not None:
                # The relay of the turn refuses further requests once the case's cost so
                # far reaches the cap; the rates are this run's own price list's.
                row = self.prices.rows[options.model]
                command += [
                    "--max-usd",
                    cap_text_of(cap),
                    "--cost-rates",
                    ",".join(format(row[k], "f") for k in ("new", "write", "read")) + ","
                    + format(row["output"], "f"),
                ]
            if condition == "with":
                command += ["--knowledge", str(self.knowledge)]
                command += ["--index", str(self.index)]
                # Stops the case before a request is sent on if the tools are not offered.
                command.append("--require-knowledge-tools")
            command += result_cache_flags(options)
            command.append(prompt_for(case["requirement"], self.rule))
            started = time.monotonic()
            code, out, timed_out = run_process(
                command, work, case_env, options.timeout + GRACE, self.drop
            )
            record["seconds"] = round(time.monotonic() - started, 1)
            record["exit_status"] = "timeout" if timed_out else code
            try:
                after = self.read_usage(work)
            except UsageUnavailable:
                after = None
            self.check_key(work)  # after the case's turn, never inside it
            requests_after = self.requests_seen if after is not None else None
            trim_after = self.trim_seen if after is not None else None
            if requests_before is not None and requests_after is not None:
                record["requests"] = requests_after - requests_before
            # What the relay trimmed in this case, from the usage it reported:
            # whole numbers, 0 when none (or when the answer says nothing).
            record["trimmed_results"], record["trimmed_chars"] = trim_delta(
                trim_before, trim_after
            )
            if options.trimming == "on":
                # Trimming and its tool server are dropped, with a notice, when the
                # cache can't be made: such a case did not run trimmed.
                record["trimmed"] = TRIM_UNAVAILABLE not in out
            if self.drop:
                kill_user()
            answers = benchmark_answers.read(
                str(answers_file), [options.model], folder_owner=os.geteuid(),
                file_owner=UNPRIVILEGED if self.drop else os.geteuid(), mark=mark)
            if options.trimming == "on":
                record["tool_stats"] = tool_stats_of(results)
        delta = usage_delta(before, after)
        self.add_tokens(record, delta)
        record["models"] = sorted(delta) if delta else []
        record["questions"] = tool_usage(out)
        record["knowledge_calls"] = sum(
            v["calls"] for v in record["questions"].values()
        )
        # Printed by `keeplane code` itself (names are not read here, only the count).
        record["knowledge_offered"] = offered_count(out) if condition == "with" else None
        if capped_run(record):
            # Stopped at its cost cap: scored by the same rule as a case that timed out.
            files, parsed = [], False
            record["capped"] = True
        elif timed_out_run(record):
            # ADR 031 section 9: a case that timed out is an answer with no files.
            files, parsed = [], False
            record["timed_out"] = True
        else:
            files, parsed = parse_answer(out)
        # The same rule as the truth: tests, docs and the like don't count.
        files = [f for f in files if is_scored(f, self.rule)]
        record["files"], record["parsed"] = files, parsed
        record["f1"], record["recall"], record["precision"] = score(
            files, case["scored_files"]
        )
        # Score first: a case with a readable answer keeps its score, whatever a late
        # answer said. Only one with none is "not run" because the provider refused.
        refusal = None if record["parsed"] else benchmark_answers.refusal_of(answers)
        if refusal is not None:
            # The same reading as the benchmark's: Keeplane's own stops (the sign-in, a
            # model not allowed) are named as such, a provider's refusal by its status only.
            record["not_run"], record["refusal"], status, _ = refusal
            record["provider_status"] = status
            record.pop("timed_out", None)
            record.pop("capped", None)
            if delta is not None and not delta:
                # Nothing was sent or answered: it cost nothing (not "unknown").
                record["cost_usd"], record["cost_note"] = "0", None
        elif condition == "with" and not record["parsed"] and not capped_run(record):
            # (A case stopped at its cost cap keeps that reason: money first.)
            stop = keeplane_stop(out)
            if stop is not None:
                # `keeplane code` refused before a request was sent on, so the job stops
                # here with the reason, and the money not spent is not asked for.
                record["not_run"], record["refusal"], record["provider_status"] = (
                    stop, "keeplane", None)
                record.pop("timed_out", None)
                if delta is not None and not delta:
                    record["cost_usd"], record["cost_note"] = "0", None
        logs = Path(options.out) / "logs"
        logs.mkdir(exist_ok=True)
        name = re.sub(r"[^A-Za-z0-9._-]+", "_", f"pr-{case['pr']}--{condition}.log")
        (logs / name).write_text(
            scrub(log_scrub.scrub_log(out, log_scrub.answers_clean(answers)), os.environ)
        )
        return record

    def price_timeout(self, record, runs):
        """Price a case that timed out (ADR 031 section 9); ``runs`` are the earlier ones.

        From the usage it recorded before it was stopped. With none (or none
        that can be priced by kind), the dearest case so far in this job; for
        the first case, the plan's expected cost per case. A charge counts
        towards the spending and the projection stop like any cost.
        """
        if not (timed_out_run(record) or capped_run(record)):
            return
        if not capped_run(record):
            record["timed_out"] = True
        if record["cost_usd"] is not None:
            record["priced_as"] = PRICED_USAGE
            return
        real = [r for r in runs if not r.get("charged")]
        worst = dearest(real)
        if worst > 0:
            charge, basis = worst, PRICED_DEAREST
        else:
            charge = expected_cost(
                self.prices, self.options.model, 1, record["condition"]
            )
            basis = PRICED_EXPECTED
        record["cost_usd"] = str(charge)
        record["cost_note"] = "charged: " + basis
        record["priced_as"] = basis
        record["charged"] = True

    def price_unmetered(self, record, runs):
        """Price a case some of whose requests carried no token counts.

        The requests that were counted keep their real cost; each one that was
        not is charged the dearest request so far (ADR 035 section 9). This job
        only knows a case's total and its request count, so "the dearest
        request" is the highest cost per request of a counted case (this one
        included); a single request's own cost is used nowhere because none is
        recorded. With no such figure the case is charged like a timed-out one
        (dearest case so far, else the plan's expected cost). The case is
        marked "partly estimated", counts toward the limit and gives no
        verdict. A case whose cost is unknown for another reason (no list
        price, kinds not reported) is left unpriced, which stops the job.
        """
        missing = record.get("unmetered_requests") or 0
        if not missing or record.get("charged"):
            return
        if record["cost_usd"] is None and record.get("cost_note") not in (
            None,
            "no tokens recorded",
        ):
            return
        units = [
            Decimal(r["cost_usd"]) / r["requests"]
            for r in runs
            if not r.get("charged") and r["cost_usd"] and r.get("requests")
        ]
        metered = (record.get("requests") or 0) - missing
        if record["cost_usd"] and metered > 0:
            units.append(Decimal(record["cost_usd"]) / metered)
        if units:
            extra = max(units) * missing
            charge = Decimal(record["cost_usd"] or 0) + extra
        else:
            worst = dearest([r for r in runs if not r.get("charged")])
            charge = worst or expected_cost(
                self.prices, self.options.model, 1, record["condition"]
            )
            charge += Decimal(record["cost_usd"] or 0)
        record["cost_usd"] = str(charge)
        record["cost_note"] = PRICED_PARTLY
        record["priced_as"] = PRICED_PARTLY
        record["charged"] = True

    def add_tokens(self, record, delta):
        if delta is None:
            record["cost_note"] = "tokens unavailable"
            return
        record["unmetered_requests"] = sum(v.unmetered for v in delta.values())
        # The provider's own charge (ADR 035 section 9): a floor over the requests that
        # carried one, and the whole figure only when every counted request did.
        record.update(charge_fields(delta))
        record["provider_charge_by_model"] = {
            m: str(v.charge)
            for m, v in delta.items()
            if v.charge is not None and v.charged >= v.requests > 0
        }
        record["cost_by_model"] = {}
        (
            record["input_tokens"],
            record["output_tokens"],
            record["new_tokens"],
            record["cache_write_tokens"],
            record["cache_read_tokens"],
        ) = sum_kinds(delta)
        if not delta:
            # Nothing recorded (a failed run): no cost is claimed, which is
            # not the same as costing nothing.
            record["cost_note"] = "no tokens recorded"
        elif record["new_tokens"] is None:
            # Never list price: without the kinds there is no real cost.
            record["cost_note"] = "kinds not reported"
        else:
            parts = [self.prices.cost_parts(m, v) for m, v in delta.items()]
            if all(p is not None for p in parts):
                total = {k: sum(p[k] for p in parts) for k in parts[0]}
                record["cost_parts"] = {k: str(v) for k, v in total.items()}
                record["cost_usd"] = str(sum(total.values()))
                record["cost_by_model"] = {
                    m: str(sum(p.values())) for m, p in zip(delta, parts)
                }
            else:
                record["cost_note"] = "no list price"


def limit_cost(record):
    """What a case counts against the spending limit: the larger of Keeplane's cost and the
    provider's own charge where both are known (ADR 035 section 9), or None."""
    # A partial provider charge is a floor, so it counts too.
    return provider_charge.larger(
        record.get("cost_usd"),
        record.get("provider_charge_floor_usd") or record.get("provider_charge_usd"),
    )


def spent(records):
    return sum((limit_cost(r) or Decimal(0) for r in records), Decimal(0))


def dearest(records):
    """The most one case has cost so far: its runs' costs added up."""
    per_case = {}
    for record in records:
        if limit_cost(record):
            per_case[record["pr"]] = per_case.get(record["pr"], Decimal(0)) + limit_cost(record)
    return max(per_case.values(), default=Decimal(0))


CAP_RULE = (
    "the case cost cap plus an allowance for requests in flight: the larger of 25% of the "
    "cap and the most an earlier case passed its cap by"
)
OPEN_RULE = "25% over the dearest case so far"


def case_hold(dearest_so_far, cap, conditions=1, overshoot=0):
    """``(held back, rule)`` before the next case: the money one more case may cost.

    Without a cost cap: 25% over the dearest case so far, at least the assumed cost of a
    first case. With a cap: the cap plus an allowance for the requests in flight when a
    case is stopped (for each condition the job runs). The allowance is not a bound: the
    relay refuses only the requests that start after the cap is reached, and nothing
    limits what the ones already sent cost. So it is the larger of 25% of the cap and
    ``overshoot``, the most any earlier case of this job passed its cap by. The floor and
    a dearer earlier case are not assumed.
    """
    if cap is None:
        return MARGIN * max(dearest_so_far, CASE_FLOOR), OPEN_RULE
    cap = Decimal(str(cap))
    allowance = max((MARGIN - 1) * cap, Decimal(str(overshoot)))
    return (cap + allowance) * conditions, CAP_RULE


def overshoot_of(runs, cap):
    """The most a case of this job has cost above its cost cap (0 when none did).

    A case charged by estimate (timed out, not metered) is not a measured overshoot."""
    if cap is None:
        return Decimal(0)
    cap = Decimal(str(cap))
    return max(
        (
            (limit_cost(r) or Decimal(0)) - cap
            for r in runs
            if not r.get("charged")
        ),
        default=Decimal(0),
    )


def room_for_next(runs, cap, conditions=1):
    return case_hold(dearest(runs), cap, conditions, max(overshoot_of(runs, cap), 0))


def hold_stop(case, total, held, rule, limit, moved=None):
    """The stop sentence before a case when its held-back money would pass ``limit``,
    else None. The run's own figure is checked first, with the sentence it has always
    had; the key's movement can only add a stop, with a sentence of its own, where the
    run's own figure still fits: never later than before."""
    if total + held > limit:
        return (
            f"Stopped before PR #{case['pr']}: the cost counted for the limit "
            f"{dollars(total)} plus {dollars(held)} held back for the next case "
            f"({rule}) would pass the spending limit {dollars(limit)}."
        )
    counted = provider_charge.counted_total(total, moved)
    if counted + held > limit:
        return (
            f"Stopped before PR #{case['pr']}: the key's own usage since the run "
            f"began ({dollars(counted)}) plus {dollars(held)} held back for the next "
            f"case ({rule}) would pass the spending limit {dollars(limit)}, though "
            f"this run's own requests came to {dollars(total)}."
        )
    return None


def projection_stop(runs, case, case_count, done, limit, moved=None):
    """The stop sentence when the run can't finish inside ``limit``, else None.

    After each case: what has been spent plus the mean cost per case so far
    times the cases left. The run then has no verdict.
    """
    left = case_count - done
    if left <= 0 or done <= 0:
        return None
    total = spent(runs)
    mean_cost = total / done
    projected = total + mean_cost * left
    if projected > limit:
        return (
            f"Stopped after PR #{case['pr']}: can't finish inside the limit. "
            f"{dollars(total)} spent over {done} cases is {dollars(mean_cost)} a case, "
            f"so the {left} cases left would bring it to {dollars(projected)}, over "
            f"the spending limit {dollars(limit)}."
        )
    # What is still to come stays on this run's own mean: the key's movement also holds
    # what other runs on the key spent, which is no forecast of this run's cases.
    counted = provider_charge.counted_total(total, moved)
    projected = counted + mean_cost * left
    if projected <= limit:
        return None
    return (
        f"Stopped after PR #{case['pr']}: can't finish inside the limit. "
        f"The key's own usage since the run began ({dollars(counted)}) plus the {left} "
        f"cases left at this run's {dollars(mean_cost)} a case would bring it to "
        f"{dollars(projected)}, over the spending limit {dollars(limit)}, though this "
        f"run's own requests came to {dollars(total)}."
    )


def counted_requests(rows):
    """The requests the rows counted; None when any row does not say."""
    counts = [r.get("counted_requests") for r in rows]
    return sum(counts) if all(whole_count(c) for c in counts) else None


def key_senders(documents, baseline_run=None):
    """The senders of a backtest for ``key_movement.compare``: each half this run ran (its
    cases, not_run ones too) and the knowledge base build, each with its cost of record from
    the stored sums and its readings. A half kept from an earlier run (the one without, when
    ``baseline_run`` is named) is not a sender. The build's start is the reading taken before
    it, which only the half it ran in can hold (and only when the flag says so); its end is
    that half's end. A build that was flagged but is not recorded is an unknown sender."""
    try:
        fresh = [d for d in documents
                 if not (baseline_run and d.get("conditions") == ["without"])]
        senders = []
        for d in fresh:
            rows = [r for r in d.get("runs") or []]
            if rows:
                found = runs_record(rows)
                cost = None if found is None else found.record_usd
                requests = counted_requests(rows)
            else:
                cost, requests = Decimal(0), 0
            start, end = key_movement.block_readings(d.get("key_usage"))
            name = "the %s half" % "+".join(d.get("conditions") or []) if d.get(
                "conditions") else "a half"
            senders.append(key_movement.Sender(name, cost, requests, start, end))
        owner = next((d for d in fresh if "with" in (d.get("conditions") or [])), None)
        usage = owner.get("key_usage") if owner is not None else None
        start, end = key_movement.block_readings(usage)
        if not (isinstance(usage, dict) and usage.get("before_build") is True):
            start = {}  # no reading came before the build: it has no start
        built = False
        for d in documents:
            if isinstance(d.get("build"), dict):
                built = True
                found = runs_record([d["build"]])
                senders.append(key_movement.Sender(
                    "the knowledge base build", None if found is None else found.record_usd,
                    counted_requests([d["build"]]), start if owner is not None else {},
                    end if owner is not None else {}))
        if not built and isinstance(usage, dict) and usage.get("before_build") is True:
            senders.append(key_movement.Sender(
                "the knowledge base build, which is not recorded", None, None, start, end))
        return senders
    except Exception:  # noqa: BLE001 - nothing is compared from what cannot be read
        return [key_movement.Sender("this run's requests", None, None, {}, {})]


def key_comparison(documents, baseline_run=None):
    """The key's movement against this run's requests: the one ``key_movement.compare``."""
    return key_movement.compare(key_senders(documents, baseline_run))


def keep_key_usage(results, watch):
    """Put the key's readings in the results (nothing when none was ever taken)."""
    if watch is None:
        return
    block = watch.summary()
    if block is not None:
        results["key_usage"] = block
        key_movement.stamp(block, key_comparison([results]))


def write_results(out, document):
    out = Path(out)
    (out / "results.json").write_text(
        json.dumps(kept_document(document), indent=2) + "\n"
    )
    (out / "report.md").write_text(build_report([document]))


def outside_repo(path, repo):
    resolved = Path(path).resolve()
    repo = Path(repo).resolve()
    return resolved != repo and repo not in resolved.parents


def file_sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def cap_text_of(cap):
    """A cap as one text, whatever its spelling (0.5 and 0.50 are the same cap)."""
    return None if cap is None else format(Decimal(str(cap)).normalize(), "f")


def dollar_amount(text):
    """A number of US dollars from a command-line value (the range is checked later)."""
    try:
        return Decimal(text)
    except ArithmeticError:
        raise argparse.ArgumentTypeError("must be a number of US dollars") from None


def check_case_cap(cap, limit):
    """The cost cap of one case, or None for none: above zero and not above the limit."""
    if cap is None:
        return None
    try:
        cap = Decimal(str(cap))
    except ArithmeticError:
        raise BacktestError("The cost cap of a case is a number of US dollars.") from None
    if not cap.is_finite() or cap <= 0:
        raise BacktestError("The cost cap of a case must be more than zero.")
    if limit is not None and cap > Decimal(str(limit)):
        raise BacktestError(
            f"The cost cap of a case ({dollars(cap)}) is above the spending limit "
            f"({dollars(limit)})."
        )
    return cap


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
    check_switches(options.trimming, options.result_cache)
    conditions = CONDITIONS if options.condition == "both" else (options.condition,)
    if "with" in conditions and not (options.knowledge and options.index):
        raise BacktestError(
            "--knowledge and --index are required for the with condition."
        )
    if options.max_cost is None or options.max_cost <= 0:
        raise BacktestError("--max-cost is required and must be more than zero.")
    if options.max_cost > MAX_TOTAL:
        raise BacktestError(f"--max-cost is at most {dollars(MAX_TOTAL)}.")
    check_case_cap(getattr(options, "max_case_usd", None), options.max_cost)
    document = read_cases(options.cases)
    named = parse_named_cases(getattr(options, "named_cases", None))
    if named:
        # ADR 034 section 11: the cases file stays the normal choice (so its hash is
        # the same as for the whole set); only these cases run, in this order.
        document["cases"] = choose_named(document["cases"], named)
    rule = Rule.from_dict(document.get("rule"))
    for case in document["cases"]:
        case["scored_files"] = scored_files(
            options.repo, case["parent_commit"], case["commit"], rule
        )
    prices = Prices(options.price_list)
    prices.require_cache_rates(options.model)
    options.out = Path(options.out)
    options.out.mkdir(parents=True, exist_ok=True)
    options.keeplane = (
        shlex.split(options.keeplane)
        if options.keeplane
        else default_keeplane_command()
    )
    cap = getattr(options, "max_case_usd", None)
    expected = sum(
        capped_cost(
            expected_cost(prices, options.model, len(document["cases"]), condition),
            len(document["cases"]),
            cap,
        )
        for condition in conditions
    )
    print(
        f"Expected cost about {dollars(expected)}; this run stops at "
        f"{dollars(options.max_cost)}.",
        flush=True,
    )
    results = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "price_list_date": prices.date,
        "rates": prices.rates(options.model),
        "model": options.model,
        "base_commit": document.get("base_commit"),
        "cutoff_commit": document.get("cutoff_commit"),
        "cases_sha256": file_sha256(options.cases),
        "case_count": len(document["cases"]),
        **({"named_cases": named} if named else {}),
        "conditions": list(conditions),
        "max_cost": str(options.max_cost),
        "expected_cost": str(expected),
        "timeout": options.timeout,
        "max_case_usd": cap_text_of(cap),
        "trimming": options.trimming,
        "result_cache": options.result_cache,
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
        try:
            handed = key_movement.parse_starts(getattr(options, "key_start", None))
        except ValueError as error:
            raise BacktestError(str(error)) from None
        runner.watch = key_movement.Watch(handed)
        runner.watch.before_build = bool(handed) and bool(
            getattr(options, "start_before_build", False)
        )
        if knowledge is not None:
            runner.preflight()
        if runner.drop and options.developer_home:
            hand_over(options.developer_home)
        limit = Decimal(str(options.max_cost))
        for case in document["cases"]:
            total = spent(results["runs"])
            held, rule = room_for_next(results["runs"], cap, len(conditions))
            held_stop = hold_stop(
                case, total, held, rule, limit, runner.watch.movement()
            )
            if held_stop:
                results["stopped"] = held_stop
                print(results["stopped"], flush=True)
                break
            for condition in conditions:
                print(f"== PR #{case['pr']} {condition} knowledge base", flush=True)
                record = runner.run_case(case, condition)
                if not record.get("not_run"):
                    runner.price_timeout(record, results["runs"])
                    runner.price_unmetered(record, results["runs"])
                results["runs"].append(record)
                keep_key_usage(results, runner.watch)
                write_results(options.out, results)
                if record.get("not_run"):
                    # Scored as nothing; what it spent still counts. The same connection
                    # would meet the same refusal, so no further case is started.
                    print(
                        f"   Not run: {record['not_run']}, {record['seconds']} s, "
                        f"exit {record['exit_status']}",
                        flush=True,
                    )
                    reason = (
                        f"the provider refused the request (HTTP {record['provider_status']})"
                        if record["refusal"] == "provider"
                        else record["not_run"]
                    )
                    results["stopped"] = f"Stopped after PR #{case['pr']}: {reason}."
                    print(results["stopped"], flush=True)
                    break
                print(
                    f"   F1 {record['f1']:.2f}, {record['seconds']} s, "
                    f"exit {record['exit_status']}",
                    flush=True,
                )
                if record.get("capped"):
                    print(
                        f"   {cap_text(record).capitalize()}: scored as an answer with "
                        f"no files, priced {dollars(record['cost_usd'])} "
                        f"({record['priced_as']}); carrying on.",
                        flush=True,
                    )
                if record.get("timed_out"):
                    print(
                        f"   Timed out: scored as an answer with no files, "
                        f"priced {dollars(record['cost_usd'])} "
                        f"({record['priced_as']}); carrying on.",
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
            results["stopped"] = projection_stop(
                results["runs"],
                case,
                len(document["cases"]),
                len({r["pr"] for r in results["runs"]}),
                limit,
                runner.watch.movement(),
            )
            if results["stopped"]:
                print(results["stopped"], flush=True)
                write_results(options.out, results)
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


def mean_text(values):
    """A mean to three decimals, or "n/a" when there is no case to take it over."""
    values = list(values)
    return f"{mean(values):.3f}" if values else "n/a"


def percent(part, other):
    if not other:
        return "n/a"
    return f"{abs(part - other) / other * 100:.1f}%"


def run_cost(record):
    return Decimal(record["cost_usd"])


def pass_mark(with_runs, without_runs, case_count):
    """``(passed, sentence)`` for the fixed pass mark, or ``(None, reason)`` for none.

    ``with_runs`` and ``without_runs`` are the cases that ran in both
    conditions. Passes when the total estimate (tokens by kind at each kind's
    own rate) with the knowledge base is lower than without it AND the mean F1
    with it is at least the mean without it (3 decimals). No verdict when a run
    failed or timed out, when a run lacks its token kinds or cost (list price is
    never a fallback), when fewer cases ran in both conditions than were chosen,
    when the spending limit stopped the run (the caller checks that), or when
    both mean F1 values are below 0.10.
    """
    runs = [*with_runs, *without_runs]
    # A case that timed out and was priced (ADR 031 section 9) is a scored case
    # with no files; any other failed run gives no verdict.
    priced_timeouts = [
        r
        for r in runs
        if (r.get("timed_out") or r.get("capped")) and r.get("cost_usd") is not None
    ]
    failed = [r for r in runs if r.get("exit_status") != 0 and r not in priced_timeouts]
    if any(r.get("priced_as") == PRICED_PARTLY for r in runs):
        return None, (
            "A case had requests with no token count and is only partly "
            "estimated, so there is no verdict."
        )
    if failed:
        word = "run" if len(failed) == 1 else "runs"
        return (
            None,
            f"{len(failed)} {word} failed or timed out, so there is no verdict.",
        )
    measured = [r for r in runs if not r.get("charged")]
    if any(r.get("input_tokens") is None for r in measured):
        return None, "Some runs have no token count, so there is no verdict."
    if any(r.get("new_tokens") is None for r in measured) or any(
        r.get("cost_usd") is None for r in runs
    ):
        return None, (
            "Some runs have no token kinds (new input, cache write, cache read), "
            "so their estimate is unknown and there is no verdict."
        )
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
    cost_with = sum((run_cost(r) for r in with_runs), Decimal(0))
    cost_without = sum((run_cost(r) for r in without_runs), Decimal(0))
    cheaper = cost_with < cost_without
    no_worse = f1_with >= f1_without
    scores = f"mean F1 {f1_with:.3f} with, {f1_without:.3f} without"
    # With a stand-in price in either half the amounts are not estimates: say what they are.
    what = "the cost counted for the limit" if any(stand_in(r) for r in runs) else "estimate"
    same_word = "cost counted for the limit" if what != "estimate" else "estimate"
    costs = f"{what} {dollars(cost_with)} with, {dollars(cost_without)} without"
    proof = NOT_PROOF.format(n=case_count)
    for label, kept in (
        ("timed-out", [r for r in priced_timeouts if r.get("timed_out")]),
        ("cost-capped", [r for r in priced_timeouts if r.get("capped")]),
    ):
        if kept:
            proof = (
                f"{len(kept)} {label} "
                f"{'case was' if len(kept) == 1 else 'cases were'} scored "
                "as an answer with no files and priced as listed below. " + proof
            )
    if cheaper and no_worse:
        return True, (
            f"Pass: the knowledge base cost {percent(cost_with, cost_without)} "
            f"less ({costs}) at a score that is no worse ({scores}). {proof}"
        )
    if cheaper:
        text = (
            f"the score was worse ({scores}), although it cost "
            f"{percent(cost_with, cost_without)} less ({costs})"
        )
    elif cost_with == cost_without:
        text = (
            f"it did not cost less (the same {same_word}, {dollars(cost_with)}; "
            f"{'the score was no worse' if no_worse else 'the score was worse'}: {scores})"
        )
    elif no_worse:
        text = (
            f"it cost {percent(cost_with, cost_without)} more ({costs}; "
            f"the score was no worse: {scores})"
        )
    else:
        text = (
            f"it cost {percent(cost_with, cost_without)} more ({costs}) "
            f"and the score was worse ({scores})"
        )
    return False, f"Fail: {text}. {proof}"


def cost_comparison(with_runs, without_runs):
    """The one line after a verdict that ranks the two halves by cost, or [] when a half has
    no cases. It ranks by Confirmed only when every request of both halves is confirmed, and
    by Estimate otherwise, and says which. The verdict itself always rests on the Estimate."""
    if not with_runs or not without_runs:
        return []
    mine, theirs = runs_cost(with_runs), runs_cost(without_runs)
    held = sum(1 for r in [*with_runs, *without_runs] if stand_in(r))
    if held:
        return [
            f"Not ranked by Estimate or Confirmed: {held} "
            f"{'case' if held == 1 else 'cases'} with no usage "
            f"{'is' if held == 1 else 'are'} counted at a stand-in price, so neither figure "
            "covers every case."
        ]
    basis = cost_figures.ranking_basis([mine, theirs])
    why = (
        "every request of both halves is confirmed"
        if basis == cost_figures.CONFIRMED
        else "not every request of both halves is confirmed"
    )
    head = f"Ranked by {basis} ({why})"
    a, b = (cost_figures.ranking_value(c, basis) for c in (mine, theirs))
    if a is None or b is None:
        return [f"{head}: the {basis} is not known for both halves, so they are not compared."]
    if a == b:
        return [f"{head}: the knowledge base cost the same."]
    word = "more" if a > b else "less"
    share = percent(a, b)
    amount = "" if share == "n/a" else f" {share}"
    return [f"{head}: the knowledge base cost{amount} {word}."]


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
        if document.get("max_case_usd") != first.get("max_case_usd"):
            raise BacktestError("The results files used different per-case cost caps.")
        merged["runs"] += document.get("runs", [])
        for condition in document.get("conditions", []):
            if condition not in merged["conditions"]:
                merged["conditions"].append(condition)
        if document.get("stopped"):
            stops.append(document["stopped"])
    merged["stopped"] = " ".join(stops) or None
    merged["build"] = next((d["build"] for d in documents if d.get("build")), None)
    found = key_movement.combine([d.get("key_usage") for d in documents])
    if found is not None:
        merged["key_usage"] = found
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


INDENT = "  "
ZERO_WIDTH_SPACE = "\u200b"
KINDS = (
    ("new", "New input", "new_tokens"),
    ("write", "Cache write", "cache_write_tokens"),
    ("read", "Cache read", "cache_read_tokens"),
)


def inert(text, width=96):
    """A pull request's text made harmless to print: HTML escaped, each ``@``
    followed by a zero-width space (no mentions), in an indented code block.

    Every line starts with spaces, so no line of a job log can start with
    ``::`` (a workflow command).
    """
    text = html.escape(" ".join(str(text).split()), quote=False)
    text = text.replace("@", "@" + ZERO_WIDTH_SPACE)
    lines = textwrap.wrap(text, width, break_long_words=False, break_on_hyphens=False)
    return ["    " + line for line in lines or ["(no text)"]]


def indented(text):
    """Report text for a job log: every line starts with spaces."""
    return "\n".join(INDENT + line for line in text.splitlines())


def sum_known(runs, field):
    values = [r[field] for r in runs if r.get(field) is not None]
    return (sum(values) if values else None), len(values) < len(runs)


def kinds_table(present, scored, rates):
    """Tokens and dollars by kind per condition, with the rate used for each."""
    labels = {"with": "With knowledge base", "without": "Without"}
    head = "| Kind | Rate per million |"
    rule = "| --- | ---: |"
    for condition in present:
        head += f" {labels[condition]}: tokens | {labels[condition]}: cost |"
        rule += " ---: | ---: |"
    lines = ["## Cost by kind", "", head, rule]
    rows = [(*k, rates.get(k[0]) if rates else None) for k in KINDS]
    rows.append(
        ("output", "Output", "output_tokens", rates.get("output") if rates else None)
    )
    for key, label, field, rate in rows:
        rate_text = "n/a" if rate is None else "$" + format(Decimal(rate), "f")
        line = f"| {label} | {rate_text} |"
        for condition in present:
            tokens, partial = sum_known(scored[condition], field)
            costs = [
                Decimal(r["cost_parts"][key])
                for r in scored[condition]
                if r.get("cost_parts")
            ]
            line += (
                f" {tokens_text(tokens)}{'+' if partial and tokens is not None else ''} "
                f"| {cost_text(sum(costs) if costs else None, partial=bool(costs) and len(costs) < len(scored[condition]))} |"
            )
        lines.append(line)
    total = "| Estimate | |"
    for condition in present:
        total += f" | {estimate_cell(scored[condition])} |"
    lines.append(total)
    return lines


def charge_flags(present, scored):
    """One line per condition and model whose Confirmed figure differs from the estimate of the
    same requests; only for models whose every case has both figures."""
    lines = []
    for condition in present:
        ours, theirs = {}, {}
        rows = scored[condition]
        for r in rows:
            by_model = r.get("cost_by_model") or {}
            charges = r.get("provider_charge_by_model") or {}
            if set(by_model) != set(charges) or not by_model:
                for name in set(by_model) | set(charges):
                    ours[name] = theirs[name] = None
                continue
            for name in by_model:
                if ours.get(name, 0) is None:
                    continue
                ours[name] = ours.get(name, Decimal(0)) + Decimal(by_model[name])
                theirs[name] = theirs.get(name, Decimal(0)) + Decimal(charges[name])
        for name in sorted(ours):
            if ours[name] is None:
                continue
            line = cost_figures.difference_text(
                f"{name} ({condition})", ours[name], theirs[name], dollars)
            if line:
                lines.append(line)
    return lines


def unfinished_lines(unfinished):
    """The first lines of a report when a condition that was asked for wrote no results."""
    return [
        f"The {c}-knowledge half did not finish: no results were written. "
        "See its job log."
        for c in CONDITIONS
        if c in unfinished
    ]


def build_report(documents, baseline_run=None, earlier_runs=(), unfinished=()):
    """The Markdown report from one or more results documents.

    ``unfinished`` names the conditions that were asked for and wrote no results."""
    document = merge_documents(documents)
    runs = document["runs"]
    # A case the provider refused is scored as nothing: it is in no mean, no count and no
    # comparison, only in the list of cases not run (with what it spent).
    not_run = [r for r in runs if r.get("not_run")]
    ran = [r for r in runs if not r.get("not_run")]
    by_condition = {c: [r for r in ran if r["condition"] == c] for c in CONDITIONS}
    present = [c for c in CONDITIONS if any(r["condition"] == c for r in runs)]
    paired = None
    if len(present) == 2:
        paired = {r["pr"] for r in by_condition["with"]} & {
            r["pr"] for r in by_condition["without"]
        }
    scored = {
        c: [r for r in by_condition[c] if paired is None or r["pr"] in paired]
        for c in present
    }
    unpaired = [r for r in ran if paired is not None and r["pr"] not in paired]
    n = (
        len(paired)
        if paired is not None
        else max((len(scored[c]) for c in present), default=0)
    )
    case_count = document.get("case_count") or len(document.get("cases", []))
    lines = [
        "# Knowledge base backtest",
        "",
        *[x for line in unfinished_lines(unfinished) for x in (line, "")],
        (
            f"Model: {document.get('model')}. Base commit: `{document.get('base_commit')}`. "
            f"Cutoff commit: `{document.get('cutoff_commit')}`."
        ),
        "",
        f"n = {n}, single run. A difference of a few points is noise at this size.",
        "",
    ]
    if document.get("max_case_usd"):
        lines += [
            f"Each case was capped at {dollars(document['max_case_usd'])}: its cost so far "
            "is checked as each request returns, and requests in flight when the cap is reached are "
            "finished and counted, so it can pass the cap.",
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
    elif not_run:
        first = not_run[0]
        why = (
            f"the provider refused the request (HTTP {first['provider_status']})"
            if first.get("refusal") == "provider"
            else first["not_run"]
        )
        lines += [f"No verdict: {why}, so the run stopped before every case ran.", ""]
    elif len(present) == 2 and document.get("stopped"):
        lines += ["No verdict: the spending limit stopped the run.", ""]
    elif len(present) == 2:
        passed, sentence = pass_mark(scored["with"], scored["without"], case_count)
        lines += [sentence, ""]
        # Added after a verdict, which stays on the Estimate; none after "no verdict".
        if passed is not None:
            added = cost_comparison(scored["with"], scored["without"])
            lines += [*added, *([""] if added else [])]
    elif not unfinished:
        lines += ["Only one condition was run, so there is nothing to compare.", ""]
    if document.get("stopped"):
        lines += [document["stopped"], ""]
    if by_condition["with"]:
        used = sum(1 for r in scored["with"] if r.get("knowledge_calls"))
        # A case that called a knowledge tool was offered them, whatever its record says.
        offered = sum(1 for r in scored["with"]
                      if r.get("knowledge_offered") or r.get("knowledge_calls"))
        lines += [
            f"Knowledge tools offered in {offered} of {len(scored['with'])} cases.",
            f"Knowledge tools used in {used} of {len(scored['with'])} cases.",
            "",
        ]
    only = (
        " Only cases that ran in both conditions are added up."
        if paired is not None
        else ""
    )
    lines += [
        "## Totals",
        "",
        ("Mean F1, tokens and cost use the same cases in each row." + only),
        "",
        (
            "| Condition | Cases | Mean F1 | Mean recall | Mean precision "
            "| Input tokens (all kinds) | Output tokens | Estimate | Confirmed |"
        ),
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for condition in present:
        rows = scored[condition]
        known_in, _ = sum_known(rows, "input_tokens")
        known_out, _ = sum_known(rows, "output_tokens")
        label = {"with": "With knowledge base", "without": "Without"}[condition]
        lines.append(
            f"| {label} | {len(rows)} | {mean_text(r['f1'] for r in rows)} "
            f"| {mean_text(r['recall'] for r in rows)} "
            f"| {mean_text(r['precision'] for r in rows)} "
            f"| {tokens_text(known_in)} "
            f"| {tokens_text(known_out)} "
            f"| {estimate_cell(rows)} "
            f"| {cost_figures.confirmed_text(runs_cost(rows), dollars)} |"
        )
    lines += ["", cost_figures.price_line([document.get("price_list_date")])]
    for condition in present:
        lines += stand_in_lines(
            {"with": "With knowledge base", "without": "Without"}[condition], scored[condition])
    differs = charge_flags(present, scored)
    if differs:
        lines += differs
    # The key's own reading is of the whole key, which the other half of the run shares.
    key_lines = key_movement.lines(
        document.get("key_usage"), key_comparison(documents, baseline_run), dollars,
        whole_key=True,
    )
    if key_lines:
        lines += ["", *key_lines]
    lines += ["", *kinds_table(present, scored, document.get("rates"))]
    lines += [
        "",
        (
            "Tokens are counted by kind from `keeplane usage --json` for each case: "
            "new input, input stored for reuse (cache write) and input read again "
            "(cache read). Each kind is priced at its own rate from the shipped list; "
            "list price is never used when the kinds are missing."
        ),
    ]
    if not_run:
        lines += [
            "",
            "## Cases not run",
            "",
            (
                "These cases were not run, so they are scored as nothing and are in no "
                "mean, no count and no comparison above. What they spent before the stop "
                "counts toward the spending limit."
            ),
            "",
            "| PR | Condition | Why | Estimate | Confirmed |",
            "| ---: | --- | --- | ---: | ---: |",
        ]
        for r in sorted(
            not_run, key=lambda r: (-r["pr"], CONDITIONS.index(r["condition"]))
        ):
            cost = (
                dollars(r["cost_usd"])
                if r["cost_usd"] is not None
                else (r.get("cost_note") or "n/a")
            )
            lines.append(
                f"| #{r['pr']} | {r['condition']} | {r['not_run']} | {cost} "
                f"| {cost_figures.confirmed_text(case_cost(r), dollars)} |"
            )
        counted = [limit_cost(r) for r in not_run if limit_cost(r) is not None]
        if counted:
            lines += ["", f"Spent on cases not run: {dollars(sum(counted, Decimal(0)))}."]
    if unpaired:
        lines += ["", "## Cases that did not run in both conditions", ""]
        lines += [
            (
                "These are not added up in the totals and do not count for the pass mark."
            ),
            "",
            "| PR | Condition | F1 | Estimate |",
            "| ---: | --- | ---: | ---: |",
        ]
        for r in sorted(
            unpaired, key=lambda r: (-r["pr"], CONDITIONS.index(r["condition"]))
        ):
            cost = (
                dollars(r["cost_usd"])
                if r["cost_usd"] is not None
                else (r.get("cost_note") or "n/a")
            )
            lines.append(f"| #{r['pr']} | {r['condition']} | {r['f1']:.2f} | {cost} |")
    if by_condition["with"]:
        lines += [""] + questions_table(scored["with"])
    build = document.get("build")
    if build:
        lines += [
            "",
            "## Knowledge base build",
            "",
            (
                f"The model's tokens to write the overview once: "
                f"{tokens_text(build.get('input_tokens'))} input, "
                f"{tokens_text(build.get('output_tokens'))} output, Estimate "
                f"{cost_text(build.get('cost_usd'))}, Confirmed "
                f"{cost_figures.confirmed_text(case_cost(build), dollars)}"
                + (
                    f", {build['estimated_requests']} request(s) with no count estimated"
                    if build.get("estimated_requests")
                    else ""
                )
                + ". It is not part of the totals or the pass mark."
            ),
        ]
        if build.get("overview_from_index") is True:
            lines += ["", OVERVIEW_FROM_INDEX_NOTE]
    lines += ["", "## Trimmed results by condition", ""]
    lines += ["| Condition | Cases | Trimmed results |", "| --- | ---: | ---: |"]
    for condition in CONDITIONS:
        if by_condition[condition]:
            lines.append(
                f"| {condition} | {len(by_condition[condition])} "
                f"| {number_cell(stat_total(by_condition[condition], 'trimmed_results'))} |"
            )
    lines += [
        "",
        "A result is trimmed when the relay replaced old tool output with a short note "
        "(only with trimming on). A run that did not record the count shows "
        f"{NOT_RECORDED}.",
    ]
    lines += ["", "## Per case", ""]
    lines += [
        (
            "| PR | Scored files | Condition | F1 | Recall | Precision | New input "
            "| Cache write | Cache read | Output tokens | Estimate | Confirmed "
            "| Trimmed results | Exit | Knowledge calls | Answer |"
        ),
        "| ---: | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- | ---: | --- |",
    ]
    counts = {c["pr"]: len(c["scored_files"]) for c in document.get("cases", [])}
    ordered = sorted(runs, key=lambda r: (-r["pr"], CONDITIONS.index(r["condition"])))
    for r in ordered:
        if r.get("charged"):
            how = "partly estimated, " if r.get("priced_as") == PRICED_PARTLY else ""
            cost = (f"no estimate: {dollars(r['cost_usd'])} ({how}stand-in price)"
                    if stand_in(r) else dollars(r["cost_usd"]))
        elif r["cost_usd"] is not None:
            cost = dollars(r["cost_usd"])
        else:
            cost = r.get("cost_note") or "n/a"
        answer = (
            f"{len(r['files'])} files" if r["parsed"] else "no answer in the output"
        )
        if r.get("timed_out"):
            answer = "no files (timed out)"
        if r.get("capped"):
            answer = f"no files ({cap_text(r)})"
        scores = (
            ("n/a", "n/a", "n/a")
            if r.get("not_run")
            else (f"{r['f1']:.2f}", f"{r['recall']:.2f}", f"{r['precision']:.2f}")
        )
        if r.get("not_run"):
            answer = f"not run: {r['not_run']}"
        lines.append(
            f"| #{r['pr']} | {counts.get(r['pr'], '')} | {r['condition']} "
            f"| {scores[0]} | {scores[1]} | {scores[2]} "
            f"| {tokens_text(r.get('new_tokens'))} "
            f"| {tokens_text(r.get('cache_write_tokens'))} "
            f"| {tokens_text(r.get('cache_read_tokens'))} "
            f"| {tokens_text(r['output_tokens'])} "
            f"| {cost} | {cost_figures.confirmed_text(case_cost(r), dollars)} "
            f"| {number_cell(r.get('trimmed_results'))} "
            f"| {r.get('exit_status')} | {r.get('knowledge_calls', '')} "
            f"| {answer} |"
        )
    capped = [r for r in ordered if r.get("capped")]
    if capped:
        lines += [
            "",
            "## Cases stopped at their cost cap",
            "",
            (
                "Each was stopped by the cost cap of one case (the larger of Keeplane's "
                "estimate and the provider's charge, counted as each request returned). "
                "Requests in flight when the cap was reached were finished and "
                "counted, so a case can pass its cap. Each is scored as "
                "an answer with no files, like a case that timed out, and the job went "
                "on to the next case. Its cost counts in the totals and the spending "
                "limit."
            ),
            "",
            "| PR | Condition | Exit | Seconds | Cost cap | Cost | How it was priced |",
            "| ---: | --- | --- | ---: | ---: | ---: | --- |",
        ]
        for r in capped:
            cost = dollars(r["cost_usd"]) if r.get("cost_usd") is not None else "n/a"
            lines.append(
                f"| #{r['pr']} | {r['condition']} | {r.get('exit_status')} "
                f"| {r.get('seconds')} | {dollars(r['cost_cap'])} | {cost} "
                f"| {r.get('priced_as') or 'n/a'} |"
            )
    timed = [r for r in ordered if r.get("timed_out")]
    if timed:
        lines += [
            "",
            "## Cases that timed out",
            "",
            (
                "Each scored as an answer with no files, and the job went on to the "
                "next case. Its cost is what it is priced at below, and the totals and "
                "the spending limit count it."
            ),
            "",
            "| PR | Condition | Exit | Seconds | Priced at | How it was priced |",
            "| ---: | --- | --- | ---: | ---: | --- |",
        ]
        for r in timed:
            priced = dollars(r["cost_usd"]) if r.get("cost_usd") is not None else "n/a"
            lines.append(
                f"| #{r['pr']} | {r['condition']} | {r.get('exit_status')} "
                f"| {r.get('seconds')} | {priced} | {r.get('priced_as') or 'n/a'} |"
            )
    lines += ["", "## Requirements", ""]
    lines += [
        (
            "The text the model got for each case: the pull request's title and "
            "description, cleaned by rule. It comes from outside, so it is printed "
            "inert (indented, HTML escaped, no mentions). Judge whether it is too "
            "thin or gives the answer away."
        ),
        "",
    ]
    for case in sorted(document.get("cases", []), key=lambda c: -c["pr"]):
        lines += [f"Pull request #{case['pr']}:", ""]
        lines += inert(case.get("requirement", ""))
        lines += [""]
    lines += [
        (
            "Scores compare the files the model named (at most 15) with the files the "
            "change modified or added that the rule scores. A case "
            "with no readable answer scores 0. Costs are Estimates by kind at the "
            f"list rates of {document.get('price_list_date')} (tokens times list "
            "price, never a bill); a trailing + means some runs had no cost."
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
        [*keeplane, "usage", "--json", *profile], Path.cwd(), env, 60, drop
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
        json.dumps({m: snapshot_row(v) for m, v in totals.items()})
    )


def run_key_reading(options):
    """Write the key's usage reading now as ``<key id>=<usd>`` (the form of --key-start) to
    FILE and stop: the start of a half that builds, taken before the build. With no reading
    nothing is written and nothing fails."""
    keeplane = (
        shlex.split(options.keeplane)
        if options.keeplane
        else default_keeplane_command()
    )
    drop = os.geteuid() == 0 and options.sandbox_users and not options.keep_privileges
    profile = ["--profile", options.profile] if options.profile else []
    env = cli_environment(options.developer_home)

    def run(arguments, cwd):
        command = [*keeplane, *arguments[:2], *profile, *arguments[2:]]
        return run_process(command, cwd, env, 60, drop)

    if not options.model:
        raise BacktestError("--key-reading needs --model.")
    found = key_movement.Asker(run).ask(options.model, Path.cwd())
    if found is not None:
        Path(options.key_reading).write_text(
            f"{found.key_id}={format(found.reading.usage_usd, 'f')}\n"
        )


def build_usage(before, after, prices):
    """The knowledge base build's tokens and cost, from two usage snapshots."""
    try:
        old = {
            m: read_snapshot_row(v)
            for m, v in json.loads(Path(before).read_text()).items()
        }
        new = {
            m: read_snapshot_row(v)
            for m, v in json.loads(Path(after).read_text()).items()
        }
    except (OSError, ValueError, TypeError, AttributeError):
        raise BacktestError("Could not read the build usage snapshots.") from None
    delta = usage_delta(old, new)
    empty = {"input_tokens": None, "output_tokens": None, "cost_usd": None}
    if delta is None:
        return empty
    tokens_in, tokens_out, *_ = sum_kinds(delta)
    charges = charge_fields(delta)
    costs = [prices.cost(m, v) for m, v in delta.items()]
    known = bool(delta) and all(c is not None for c in costs)
    total = sum(costs) if known else None
    missing = sum(v.unmetered for v in delta.values())
    estimated = 0
    if missing and known:
        # ADR 035 section 9: each request without a count is priced at the
        # dearest request so far in the build or else of the model this month
        # (the earlier snapshot). Only the build's total and request count are
        # known, so that is the highest cost per request of the two, never a
        # single request's own cost.
        units = []
        for model, change in delta.items():
            counted = change.requests - change.unmetered
            if counted > 0 and costs[list(delta).index(model)] is not None:
                units.append(costs[list(delta).index(model)] / counted)
            earlier = old.get(model)
            if earlier is not None and earlier.requests - earlier.unmetered > 0:
                price = prices.cost(model, earlier)
                if price is not None:
                    units.append(price / (earlier.requests - earlier.unmetered))
        if units:
            total += max(units) * missing
            estimated = missing
        else:
            total = None
    elif missing:
        total = None
    built = {
        "input_tokens": tokens_in,
        "output_tokens": tokens_out,
        "cost_usd": str(total) if total is not None else None,
        **charges,
        **({"estimated_requests": estimated} if estimated else {}),
    }
    built["cost"] = case_cost(built, prices.date)
    return built


def expected_cost(prices, model, cases, condition):
    """Dollars one condition's cases are expected to cost: an estimate.

    The tokens of the last measured cost per case, priced with prompt caching
    as assumed in ADR 031 section 7: the named shares read again, stored for
    reuse and new, each at its own rate. A row lacking a cache rate is refused.
    """
    prices.require_cache_rates(model)
    row = prices.rows[model]
    per_token = (
        row["read"] * CACHE_READ_SHARE
        + row["write"] * CACHE_WRITE_SHARE
        + row["new"] * NEW_INPUT_SHARE
    )
    return per_token * EXPECTED_INPUT_TOKENS[condition] * cases / PER_MILLION


def capped_cost(cost, cases, cap):
    """An expected cost with a cost cap per case: no case is expected to cost more than
    its cap (a case can pass it only by the requests in flight), so the cases cost
    at most ``cap`` each. Without a cap, ``cost`` as it is."""
    if cap is None or cases <= 0:
        return cost
    return min(cost, Decimal(str(cap)) * cases)


# What the build's overview may ask for (see knowledge_build.OVERVIEW_OUTPUT_BUDGET): at most
# three requests of about 4,000 input tokens, and 16,800 output tokens in all.
BUILD_REQUESTS = 3
BUILD_INPUT_TOKENS = 4000
BUILD_OUTPUT_TOKENS = 16800


def build_allowance_cost(prices, model):
    """The most the overview's requests can cost at the model's list rates."""
    row = prices.rows[model]
    dear_input = max(row["new"], row["write"])
    return (
        dear_input * BUILD_REQUESTS * BUILD_INPUT_TOKENS + row["output"] * BUILD_OUTPUT_TOKENS
    ) / PER_MILLION


def check_build_allowance(prices, model):
    """Refuse before anything is paid for when the build's allowance could pass its reserve."""
    cost = build_allowance_cost(prices, model)
    if cost > BUILD_RESERVE:
        raise BacktestError(
            f"The knowledge base build may ask for up to {dollars(cost)} at {model}'s "
            f"list rates ({BUILD_OUTPUT_TOKENS} output tokens and {BUILD_REQUESTS} requests of "
            f"about {BUILD_INPUT_TOKENS} input tokens), which could pass its reserve of "
            f"{dollars(BUILD_RESERVE)}. Choose a model with lower rates."
        )


def plan_budget(
    total, reuse_baseline, prices, model, cases=CASE_COUNT, condition="both", case_cap=None
):
    """Split one spending limit over the jobs that spend, and state the expected cost.

    The knowledge base build gets a fixed reserve; the with job and the
    without job split the rest equally (each half rounded down to the cent, so
    the shares never add up to more than the limit). When the baseline is
    reused the with job gets the whole remainder, and its expected cost is the
    measured real cost of the run it follows. With ``condition`` "without" there
    is no build and no with job: the one job gets the whole limit, and its expected
    cost is the measured real cost per case of run 48822882056's without job.
    """
    if condition not in ("both", "without"):
        raise BacktestError("The conditions input is both or without.")
    without_only = condition == "without"
    if without_only and reuse_baseline:
        check_switches("off", "off", condition, reuse_baseline)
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
    reserve = Decimal("0.00") if without_only else BUILD_RESERVE
    if not without_only and total <= BUILD_RESERVE:
        raise BacktestError(
            f"The spending limit must be more than the {dollars(BUILD_RESERVE)} "
            "kept for building the knowledge base."
        )
    prices.require_cache_rates(model)
    if not without_only:
        check_build_allowance(prices, model)
    case_cap = check_case_cap(case_cap, total)
    conditions = (
        ["without"]
        if without_only
        else ["with"] if reuse_baseline else ["with", "without"]
    )
    # One job that spends gets the whole remainder; two split it.
    jobs = 2 if conditions == ["with", "without"] else 1
    share = (
        ((total - reserve) / jobs / SHARE_STEP).to_integral_value(
            rounding=ROUND_DOWN
        )
        * SHARE_STEP
    ).quantize(Decimal("0.01"))
    per_condition = {c: expected_cost(prices, model, cases, c) for c in conditions}
    if without_only:
        per_condition["without"] = EXPECTED_WITHOUT_ONLY_PER_CASE * cases
    elif reuse_baseline:
        per_condition["with"] = EXPECTED_REUSED_WITH_PER_CASE * cases
    if case_cap is not None and case_cap > share:
        raise BacktestError(
            f"The cost cap of a case ({dollars(case_cap)}) is above a job's share of "
            f"the limit ({dollars(share)}), so a case could never reach it."
        )
    if case_cap is not None and cases > 0:
        # The job holds the cap plus an allowance back before each case (case_hold). The
        # cases are budgeted at the cap, not at their expected cost: a run the plan
        # accepts is then never stopped by that rule while every case stays inside its
        # cap. (A case that passes its cap raises the allowance, and can stop the job.)
        hold = case_hold(case_cap, case_cap)[0]
        peak = case_cap * (cases - 1) + hold
        if peak > share:
            raise BacktestError(
                f"A job needs room for {dollars(peak)} before its last case ({cases - 1} "
                f"earlier cases at the cost cap of {dollars(case_cap)}, then {dollars(hold)} "
                f"held back for the last one) but its share of the limit is "
                f"{dollars(share)}; raise the limit or lower the cost cap."
            )
    per_condition = {c: capped_cost(v, cases, case_cap) for c, v in per_condition.items()}
    for condition, cost in per_condition.items():
        if cost > share:
            raise BacktestError(
                f"The {condition} job is expected to cost about {dollars(cost)} but "
                f"its share of the limit is {dollars(share)}; the run could not finish."
            )
    expected = sum(per_condition.values()) + reserve
    return {
        "limit": str(total),
        "build_reserve": str(reserve),
        "job_share": str(share),
        "conditions": conditions,
        "expected_cost": str(expected.quantize(Decimal("0.01"))),
        "expected_per_condition": {
            c: str(v.quantize(Decimal("0.01"))) for c, v in per_condition.items()
        },
    }


def run_plan(options):
    if options.max_total_usd is None or not options.model:
        raise BacktestError("--plan needs --max-total-usd and --model.")
    check_switches(
        options.trimming, options.result_cache, options.condition, options.reuse_baseline
    )
    # With a kept run, the named cases are checked against the cases that run held
    # when it is fetched (check_baseline), before the build and before any case.
    named = parse_named_cases(getattr(options, "named_cases", None))
    plan = plan_budget(
        options.max_total_usd,
        options.reuse_baseline,
        Prices(options.price_list),
        options.model,
        len(named) if named else options.case_count,
        options.condition,
        getattr(options, "max_case_usd", None),
    )
    plan["named_cases"] = " ".join(str(n) for n in named)
    plan["case_count"] = len(named) if named else options.case_count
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


def relay_hash(cli_dir=None, read=None):
    """A hash of the code of the relay and the tool server (trimming, the cache).

    ``read(name)`` gives a file's bytes, or None when the file is missing (a commit
    from before the file existed); a missing file counts as a fixed marker there,
    and is an error when reading this checkout.
    """
    cli_dir = Path(cli_dir or Path(__file__).resolve().parent)
    digest = hashlib.sha256()
    for name in RELAY_FILES:
        if read is not None:
            data = read(name)
            data = MISSING_FILE if data is None else data
        else:
            try:
                data = (cli_dir / name).read_bytes()
            except OSError:
                raise BacktestError(
                    f"Could not read {name} for the relay hash."
                ) from None
        digest.update(name.encode() + b"\0" + data)
    return digest.hexdigest()


def derive_commit_fields(commit, repo="."):
    """What a kept run's key does not say, worked out from its commit's files.

    The relay hash over the relay files at that commit (a missing file is a fixed
    marker), the sandbox from the workflow at that commit (the same uid owner rule
    and the same unprivileged container user), and trimming and the result cache
    "off" when trimming did not exist there. {} when the commit can't be read.
    """
    if not isinstance(commit, str) or not re.fullmatch(r"[0-9a-f]{40}", commit):
        return {}

    def show(path):
        done = subprocess.run(
            ["git", "-c", "safe.directory=*", "-C", str(repo), "show", f"{commit}:{path}"],
            capture_output=True,
            stdin=subprocess.DEVNULL,
            timeout=60,
            check=False,
        )
        return done.stdout if done.returncode == 0 else None

    try:
        workflow = show(".github/workflows/knowledge-backtest.yml")
        if workflow is None or show("components/cli/usage_relay.py") is None:
            return {}
        fields = {"relay_sha256": relay_hash(read=lambda n: show(f"components/cli/{n}"))}
        text = workflow.decode("utf-8", "replace")
        fields["sandbox"] = (
            SANDBOX
            if "--uid-owner 65534 ! -o lo -j REJECT" in text
            and "--user 65534:65534" in text
            else "other"
        )
        if show("components/cli/result_trim.py") is None:
            fields["trimming"] = fields["result_cache"] = "off"
        return fields
    except (OSError, subprocess.SubprocessError):
        return {}


def prompt_hash(rule=None):
    return hashlib.sha256(prompt_for("{requirement}", rule).encode()).hexdigest()


def baseline_key(options, models, timeout=None):
    """What must be equal for an earlier run without the knowledge base to be reused."""
    document = read_cases(options.cases)
    named = parse_named_cases(getattr(options, "named_cases", None))
    return {
        "format": 2,
        "model": options.model,
        "resolved_models": sorted(models),
        "cases_sha256": file_sha256(options.cases),
        "prompt_sha256": prompt_hash(Rule.from_dict(document.get("rule"))),
        "runtime_version": options.runtime_version,
        "runtime_sha256": options.runtime_sha256,
        "runtime_settings_sha256": settings_hash(),
        "relay_sha256": relay_hash(),
        "sandbox": SANDBOX,
        "trimming": options.trimming,
        "result_cache": options.result_cache,
        "per_case_timeout": options.timeout if timeout is None else timeout,
        # None for no cap: a key written before the cap existed reads the same.
        "case_cost_cap": (
            cap_text_of(getattr(options, "max_case_usd", None))
        ),
        "answer_limit": ANSWER_LIMIT,
        "harness_commit": options.harness_commit,
        "cutoff": document.get("cutoff_commit"),
        # Left out when every case ran, so keys written before it still compare.
        **({"named_cases": named} if named else {}),
    }


def kept_cap_text(value):
    """A kept record's cap as text, or None when it is not a number."""
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return None
    try:
        return cap_text_of(value) if Decimal(str(value)).is_finite() else None
    except (ArithmeticError, ValueError):
        return None


def complete_baseline(results, cases, cap=None):
    """The kept run must hold every case, all finished, none stopped.

    Returns how many cases stopped at their cost cap. Such a case is a measured result
    under that cap, so it is accepted only when its cap is the cap of this run (`cap`).
    """
    runs = results.get("runs", [])
    if results.get("conditions") != ["without"] or results.get("stopped"):
        raise BacktestError(
            "The kept run is not a finished run without the knowledge base."
        )
    wanted = {c["pr"] for c in cases}
    if {r.get("pr") for r in runs} != wanted or len(runs) != len(wanted):
        raise BacktestError("The kept run does not hold every case once.")
    if any(r.get("not_run") for r in runs):
        raise BacktestError("The kept run has a case that was not run.")
    # A capped case carries exit 125, the recorded capped mark and its cap.
    capped = [r for r in runs if r.get("capped") is True and capped_run(r)]
    if any(cap is None or kept_cap_text(r.get("cost_cap")) != cap for r in capped):
        raise BacktestError(
            "The kept run has a case stopped at a cost cap this run does not use."
        )
    if any(
        r not in capped and (r.get("exit_status") != 0 or r.get("input_tokens") is None)
        for r in runs
    ):
        raise BacktestError("The kept run has a failed or timed-out case.")
    if any(r.get("new_tokens") is None or r.get("cost_usd") is None for r in runs):
        raise BacktestError(
            "The kept run has no token kinds for a case, so the cost counted for the limit is unknown."
        )
    if results.get("case_count") != len(wanted):
        raise BacktestError("The kept run is for a different number of cases.")
    return len(capped)


def write_key(options):
    """Write the key beside the results of the run without the knowledge base."""
    results = json.loads((Path(options.out) / "results.json").read_text())
    models = {m for r in results["runs"] for m in r.get("models", [])}
    key = baseline_key(options, models, results.get("timeout"))
    path = Path(options.write_key)
    path.write_text(json.dumps({"key": key, "run_id": options.run_id}, indent=2) + "\n")
    return f"Wrote the baseline key to {path}."


# The harness commit is not part of the equality. Instead the files changed
# between the kept run's commit and this one must all be of this kind, or the
# run without the knowledge base may have changed (ADR 031 section 8).
ALLOWED_CHANGE_PATTERNS = (
    "components/cli/knowledge_*.py",
    "docs/*",
    "tests/*",
    "*.md",
    ".github/workflows/knowledge-backtest.yml",
)
# Allowed only with lines added and none deleted (the new `knowledge` subcommand).
ADD_ONLY_PATHS = ("components/cli/keeplane.py",)
UNEQUAL_FIELDS_NOT_COMPARED = ("harness_commit",)
RETRY = "run without baseline_run to pay for a new one."


def allowed_change(path, deleted=0):
    if path in ADD_ONLY_PATHS:
        return deleted == 0
    if path.startswith("components/cli/knowledge_") and path.count("/") > 2:
        return False  # only the files in that folder, not below it
    return any(
        fnmatch.fnmatchcase(path, pattern) for pattern in ALLOWED_CHANGE_PATTERNS
    )


def changed_files(kept_commit, repo=".", head="HEAD"):
    """``[(path, added, deleted)]`` between two commits; a binary file has None."""
    if not isinstance(kept_commit, str) or not re.fullmatch(
        r"[0-9a-f]{40}", kept_commit
    ):
        raise BacktestError(f"The kept run has no commit to compare with; {RETRY}")
    try:
        done = subprocess.run(
            [
                "git",
                "-C",
                str(repo),
                "diff",
                "--no-renames",
                "--numstat",
                "-z",
                kept_commit,
                head,
                "--",
            ],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        raise BacktestError(
            f"The change since the kept run could not be read; {RETRY}"
        ) from None
    if done.returncode != 0:
        raise BacktestError(
            f"The kept run's commit {kept_commit[:12]} is not in this checkout, so "
            f"what changed since cannot be checked; {RETRY}"
        )
    rows = []
    for entry in done.stdout.split("\0"):
        if not entry:
            continue
        added, _, rest = entry.partition("\t")
        deleted, _, path = rest.partition("\t")
        number = lambda v: int(v) if v.isdigit() else None
        rows.append((path, number(added), number(deleted)))
    return rows


def check_kept_is_ancestor(kept_commit, repo=".", head="HEAD"):
    """Refuse a kept commit that is not an ancestor of this one."""
    if not isinstance(kept_commit, str) or not re.fullmatch(
        r"[0-9a-f]{40}", kept_commit
    ):
        raise BacktestError(f"The kept run has no commit to compare with; {RETRY}")
    try:
        done = subprocess.run(
            [
                "git",
                "-C",
                str(repo),
                "merge-base",
                "--is-ancestor",
                kept_commit,
                head,
            ],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        raise BacktestError(
            f"The change since the kept run could not be read; {RETRY}"
        ) from None
    if done.returncode == 1:
        raise BacktestError(
            f"The kept run's commit {kept_commit[:12]} is not an ancestor of this "
            f"commit, so what changed since cannot be trusted; {RETRY}"
        )
    if done.returncode != 0:
        raise BacktestError(
            f"The kept run's commit {kept_commit[:12]} is not in this checkout, so "
            f"what changed since cannot be checked; {RETRY}"
        )


def check_harness_diff(kept_commit, repo=".", head="HEAD"):
    """Refuse the reuse unless only harmless files changed since the kept run."""
    check_kept_is_ancestor(kept_commit, repo, head)
    offending = [
        path
        for path, _, deleted in changed_files(kept_commit, repo, head)
        if not allowed_change(path, 1 if deleted is None else deleted)
    ]
    if offending:
        shown = ", ".join(offending[:5])
        more = f" and {len(offending) - 5} more" if len(offending) > 5 else ""
        raise BacktestError(
            "Files changed since the kept run's commit may change the run without "
            f"the knowledge base: {shown}{more}; {RETRY}"
        )


def check_same_comparison(results, cases, prices, folder, rule=None):
    """Score and price every kept case again with this code; it must come out equal.

    Each answer is parsed again from the kept case's log (so a change to the
    parser is caught), then scored against the stored scored files, and priced
    from the stored tokens by kind. The F1 and the real cost must be what was stored, so the comparison
    means the same as when the run was paid for.
    """
    truth = {c["pr"]: c["scored_files"] for c in cases}
    for record in results.get("runs", []):
        pr = record.get("pr")
        files, models = record.get("files"), record.get("models")
        if (
            pr not in truth
            or not isinstance(files, list)
            or not isinstance(models, list)
            or len(models) != 1
        ):
            raise BacktestError(
                f"The kept case {pr} cannot be scored again (answer files or model "
                f"missing); {RETRY}"
            )
        name = re.sub(r"[^A-Za-z0-9._-]+", "_", f"pr-{pr}--without.log")
        try:
            log = (Path(folder) / "logs" / name).read_text(errors="replace")
        except OSError:
            raise BacktestError(f"The kept case {pr} has no log; {RETRY}") from None
        parsed_files, parsed = parse_answer(log)
        parsed_files = [f for f in parsed_files if is_scored(f, rule)]
        if (parsed_files, parsed) != (files, record.get("parsed")):
            raise BacktestError(
                f"The kept case {pr} is read differently with this code; {RETRY}"
            )
        f1, recall, precision = score(files, truth[pr])
        if (record.get("f1"), record.get("recall"), record.get("precision")) != (
            f1,
            recall,
            precision,
        ):
            raise BacktestError(
                f"The kept case {pr} scores differently with this code; {RETRY}"
            )
        usage = Usage(
            record.get("input_tokens"),
            record.get("output_tokens"),
            record.get("new_tokens"),
            record.get("cache_write_tokens"),
            record.get("cache_read_tokens"),
            0,
        )
        if any(
            v is None or isinstance(v, bool) or not isinstance(v, int) for v in usage[:6]
        ):
            raise BacktestError(f"The kept case {pr} has no tokens by kind; {RETRY}")
        parts = prices.cost_parts(models[0], usage)
        if parts is None or record.get("cost_usd") is None:
            raise BacktestError(f"The kept case {pr} cannot be priced again; {RETRY}")
        try:
            stored = Decimal(record["cost_usd"])
        except (InvalidOperation, TypeError, ValueError):
            raise BacktestError(
                f"The kept case {pr} has a cost that is not a number; {RETRY}"
            ) from None
        if not stored.is_finite() or sum(parts.values()) != stored:
            raise BacktestError(
                f"The kept case {pr} costs differently with this price list; {RETRY}"
            )


def _pr_list(value):
    """A list of pull request numbers from a kept file, or None if it is not one."""
    if not isinstance(value, list) or any(
        isinstance(n, bool) or not isinstance(n, int) for n in value
    ):
        return None
    return value


def check_same_case_set(kept_key, results, cases, named):
    """The cases of this run, when the kept run held exactly that set of cases.

    ``named`` is the list the run names (empty: every case of the cases file). The
    kept run's own key, its results and its case records must all say the same set
    of pull requests, in any order. Read from the kept files only, as data: nothing
    in them is run. Refuses with counts and numbers only.
    """
    chosen = choose_named(cases, named) if named else list(cases)
    wanted = [c["pr"] for c in chosen]
    every = [c["pr"] for c in cases]
    declared = [
        _pr_list(kept_key.get("named_cases", every)),
        _pr_list(results.get("named_cases", every)),
        _pr_list([r.get("pr") for r in results.get("runs", []) if isinstance(r, dict)]),
    ]
    if any(d is None for d in declared):
        raise BacktestError(f"The kept run's list of cases is not readable; {RETRY}")
    for held in declared:
        if len(held) != len(set(held)) or set(held) != set(wanted):
            only_kept = sorted(set(held) - set(wanted))
            only_here = sorted(set(wanted) - set(held))
            parts = [f"the kept run holds {len(set(held))} cases and this run {len(wanted)}"]
            if only_kept:
                parts.append("only in the kept run: " + ", ".join(f"#{n}" for n in only_kept))
            if only_here:
                parts.append("only in this run: " + ", ".join(f"#{n}" for n in only_here))
            if len(held) != len(set(held)):
                parts.append("the kept run lists a case twice")
            raise BacktestError(
                "The kept run did not run the same cases as this run ("
                + "; ".join(parts)
                + f"); {RETRY}"
            )
    return chosen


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
    wanted_cases = check_same_case_set(
        kept, results, document["cases"],
        parse_named_cases(getattr(options, "named_cases", None)),
    )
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
    differing = sorted(
        k
        for k in expected
        # The named cases were compared as sets above: their order is not part of it.
        if k not in UNEQUAL_FIELDS_NOT_COMPARED + ("named_cases",) and kept.get(k) != expected[k]
    )
    if differing or not kept.get("resolved_models"):
        raise BacktestError(
            "The kept run does not match this run ("
            + ", ".join(differing or ["resolved_models"])
            + "); run without baseline_run to pay for a new one."
        )
    capped = complete_baseline(
        results, wanted_cases, cap_text_of(getattr(options, "max_case_usd", None))
    )
    # The commit comes from the run API (--kept-commit); the key must agree.
    if kept.get("harness_commit") != options.kept_commit:
        raise BacktestError(
            f"The kept key names another commit than the kept run; {RETRY}"
        )
    check_harness_diff(options.kept_commit, options.harness_repo or ".")
    check_same_comparison(
        results,
        results.get("cases", []),
        Prices(options.price_list),
        folder,
        Rule.from_dict(document.get("rule")),
    )
    note = (
        f" The kept run has {capped} case(s) stopped at the cost cap." if capped else ""
    )
    return f"The kept run from workflow run {options.baseline_run or '?'} matches.{note}"


OVERVIEW_FROM_INDEX_NOTE = (
    "The overview was put together from the index: the model gave no text for it."
)


INDEX_MARK_LIMIT = 64 * 1024  # bytes of index.json that are read for the mark


def overview_from_index(after):
    """True when the knowledge base next to the build's usage files says its overview
    was put together from the index (a fixed word in its index.json, nothing else).

    The folder comes from a downloaded artifact: a link is never followed and a file
    over INDEX_MARK_LIMIT is not read.
    """
    folder = Path(after).parent / "knowledge"
    try:
        if folder.is_symlink():
            return False
        descriptor = os.open(
            str(folder / "index.json"),
            os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0),
        )
        with os.fdopen(descriptor, "rb") as handle:
            raw = handle.read(INDEX_MARK_LIMIT + 1)
        if len(raw) > INDEX_MARK_LIMIT:
            return False
        return json.loads(raw.decode("utf-8"))["overview_source"] == "index"
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return False


def check_build_cost(options):
    """The build's cost must be known and inside its reserve."""
    build = build_usage(*options.build_usage, Prices(options.price_list))
    reserve = Decimal(str(options.reserve))
    if build["cost_usd"] is None:
        raise BacktestError("The knowledge base build's cost could not be estimated.")
    # The reserve counts the larger of Keeplane's figure and the provider's charge, a
    # partial charge as a floor (ADR 035 section 9).
    cost = provider_charge.larger(
        build["cost_usd"],
        build.get("provider_charge_floor_usd") or build.get("provider_charge_usd"),
    )
    if cost > reserve:
        raise BacktestError(
            f"The knowledge base build cost {dollars(cost)}, over its reserve of {dollars(reserve)}."
        )
    return f"The build cost {dollars(cost)} of its {dollars(reserve)} reserve."


# ------------------------------------------------- comparison with a kept run

NOT_RECORDED = "not recorded"
COMPARED_FIELDS = (
    ("Model", "model"),
    ("Cases hash", "cases_sha256"),
    ("Cutoff", "cutoff"),
    ("Sandbox", "sandbox"),
    ("Runtime version", "runtime_version"),
    ("Runtime settings", "runtime_settings_sha256"),
    ("Relay and tool server", "relay_sha256"),
    ("Prompt", "prompt_sha256"),
    ("Per-case limit (s)", "per_case_timeout"),
    ("Per-case cost cap ($)", "case_cost_cap"),
    ("Trimming", "trimming"),
    ("Result cache", "result_cache"),
)


def cell(value, width=40):
    """A value from a results file made safe for a Markdown table cell."""
    if value is None:
        return NOT_RECORDED
    text = html.escape(" ".join(str(value).split()), quote=False)
    text = text.replace("|", "/").replace("@", "@" + ZERO_WIDTH_SPACE)
    if re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", text):
        text = text[:12]
    return text[:width] or NOT_RECORDED


def key_fields(document, key):
    """The comparable fields of one run: its key, and what its results also say."""
    fields = dict(key or {})
    for name in ("model", "cases_sha256", "trimming", "result_cache"):
        if fields.get(name) is None and document.get(name) is not None:
            fields[name] = document[name]
    if fields.get("cutoff") is None:
        fields["cutoff"] = document.get("cutoff_commit")
    if fields.get("per_case_timeout") is None:
        fields["per_case_timeout"] = document.get("timeout")
    if fields.get("case_cost_cap") is None:
        fields["case_cost_cap"] = document.get("max_case_usd") or "none"
    return fields


def stat_total(runs, name):
    """A number a case record holds, added up; None unless every case recorded it."""
    values = [r.get(name) for r in runs]
    if runs and all(isinstance(v, int) and not isinstance(v, bool) for v in values):
        return sum(values)
    return None


def tool_stat(runs, name):
    known = [
        r["tool_stats"][name]
        for r in runs
        if isinstance(r.get("tool_stats"), dict)
        and isinstance(r["tool_stats"].get(name), int)
    ]
    return sum(known) if known and len(known) == len(runs) else None


def number_cell(value):
    return NOT_RECORDED if value is None else format(value, ",")


def comparison_section(this, this_key, kept, kept_key, kept_run, derived=None):
    """The Markdown section that compares this run's without condition with a kept run's.

    Report only: nothing here reuses a result or skips a paid job. A field a run did
    not record is shown as not recorded, never as matching.
    """
    mine_all = [
        r for r in this.get("runs", [])
        if r.get("condition") == "without" and not r.get("not_run")
    ]
    theirs_all = [r for r in kept.get("runs", []) if r.get("condition") == "without"]
    # Only the pull requests both runs have are totalled, in the same order for both.
    # A case the limit stopped before it ran is not in its run.
    both = {r["pr"] for r in mine_all} & {r["pr"] for r in theirs_all}
    mine = sorted((r for r in mine_all if r["pr"] in both), key=lambda r: -r["pr"])
    theirs = sorted((r for r in theirs_all if r["pr"] in both), key=lambda r: -r["pr"])
    only_mine = sorted({r["pr"] for r in mine_all} - both, reverse=True)
    only_theirs = sorted({r["pr"] for r in theirs_all} - both, reverse=True)
    a, b = key_fields(this, this_key), key_fields(kept, kept_key)
    # What the kept key lacks, worked out from the kept commit's files: labelled.
    derived_names = set()
    for name, value in (derived or {}).items():
        if b.get(name) is None:
            b[name] = value
            derived_names.add(name)
    lines = [
        f"## Comparison with run {cell(kept_run)} without the knowledge base",
        "",
        "Report only: the kept run's results are not reused, and every case of this run was paid for.",
        "",
        (
            f"Compared on {len(both)} cases both runs have "
            f"(this run {len(mine_all)}, kept run {len(theirs_all)})."
        ),
        "",
    ]
    if only_mine:
        lines += [f"Only this run has: {pr_list(only_mine)}.", ""]
    if only_theirs:
        lines += [f"Only the kept run has: {pr_list(only_theirs)}.", ""]
    lines += [
        "### Key fields",
        "",
        "| Field | This run | Kept run | Result |",
        "| --- | --- | --- | --- |",
    ]
    for label, name in COMPARED_FIELDS:
        x, y = a.get(name), b.get(name)
        if x is None or y is None:
            result = NOT_RECORDED
        elif x == y:
            result = "matches"
        else:
            result = f"differs ({cell(x, 24)} vs {cell(y, 24)})"
        mark = " (derived from the kept commit)" if name in derived_names else ""
        lines.append(f"| {label} | {cell(x)} | {cell(y)}{mark} | {result} |")
    if not both:
        lines += [
            "",
            "There is nothing to compare: the two runs have no case in common, so "
            "there is no verdict.",
            "",
        ]
        return lines
    lines += ["", "### Cost by kind, F1 and timeouts (shared cases)", ""]
    lines += [
        "| | This run | Kept run |",
        "| --- | ---: | ---: |",
    ]
    for key, label, field in (*KINDS, ("output", "Output", "output_tokens")):
        row = [f"{label} tokens / cost"]
        for runs in (mine, theirs):
            tokens, partial = sum_known(runs, field)
            costs = [Decimal(r["cost_parts"][key]) for r in runs if r.get("cost_parts")]
            row.append(
                f"{tokens_text(tokens)} / "
                f"{cost_text(sum(costs) if costs else None, partial=bool(costs) and len(costs) < len(runs))}"
            )
        lines.append("| " + " | ".join(row) + " |")
    row = ["Estimate"]
    for runs in (mine, theirs):
        row.append(estimate_cell(runs))
    lines.append("| " + " | ".join(row) + " |")
    lines.append(
        "| Mean F1 | "
        + " | ".join(f"{mean(r['f1'] for r in runs):.3f}" for runs in (mine, theirs))
        + " |"
    )
    lines.append(
        "| Stopped at the cost cap | "
        + " | ".join(str(sum(1 for r in runs if r.get("capped"))) for runs in (mine, theirs))
        + " |"
    )
    lines.append(
        "| Timeouts | "
        + " | ".join(str(sum(1 for r in runs if r.get("timed_out"))) for runs in (mine, theirs))
        + " |"
    )
    row = ["Seconds"]
    for runs in (mine, theirs):
        values = [r.get("seconds") for r in runs]
        known = all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in values)
        row.append(format(round(sum(values), 1), ",.1f") if known else NOT_RECORDED)
    lines.append("| " + " | ".join(row) + " |")
    row = ["Cases that ran trimmed"]
    for runs in (mine, theirs):
        flags = [r.get("trimmed") for r in runs]
        known = [f for f in flags if isinstance(f, bool)]
        row.append(f"{sum(known)} of {len(runs)}" if known else NOT_RECORDED)
    lines.append("| " + " | ".join(row) + " |")
    for label, name in (("Requests", "requests"), ("Trimmed results", "trimmed_results")):
        lines.append(
            f"| {label} | "
            + " | ".join(number_cell(stat_total(runs, name)) for runs in (mine, theirs))
            + " |"
        )
    for label, name in (("Recalls", "recalls"), ("Result cache hits", "cache_hits"), ("Result cache misses", "cache_misses")):
        lines.append(
            f"| {label} | "
            + " | ".join(number_cell(tool_stat(runs, name)) for runs in (mine, theirs))
            + " |"
        )
    before = {r["pr"]: r for r in theirs}
    after = {r["pr"]: r for r in mine}
    lines += [
        "",
        "### F1 per shared case",
        "",
        "| PR | This run | Kept run | Change |",
        "| ---: | ---: | ---: | ---: |",
    ]
    for pr in sorted(both, reverse=True):
        x, y = after[pr], before[pr]
        lines.append(f"| #{pr} | {x['f1']:.2f} | {y['f1']:.2f} | {x['f1'] - y['f1']:+.2f} |")
    texts = case_texts_differ(this, kept, both)
    # ADR 034 section 11: a run the limit stopped, or that was compared on fewer cases
    # than it planned, has no verdict.
    planned = (
        len(this.get("named_cases") or [])
        or this.get("case_count")
        or len(this.get("cases", []))
    )
    incomplete = bool(this.get("stopped")) or len(both) < planned
    if incomplete:
        lines += [
            "",
            f"This run planned {planned} cases and was compared on {len(both)}"
            + (" (it was stopped)" if this.get("stopped") else "")
            + ", so there is no verdict.",
        ]
    if texts:
        lines += [
            "",
            f"The requirement or the scored files of {pr_list(texts)} differ between the "
            "two runs, so the cases are not the same and there is no verdict.",
        ]
    lines += ["", *cost_verdict(mine, theirs, no_verdict=bool(texts) or incomplete), ""]
    return lines


def pr_list(numbers):
    return ", ".join(f"#{n}" for n in numbers)


def case_texts_differ(this, kept, numbers):
    """The shared pull requests whose requirement or scored files differ in the two
    results (both record them); a run that does not record them is not doubted."""
    mine = {c.get("pr"): c for c in this.get("cases", []) if isinstance(c, dict)}
    theirs = {c.get("pr"): c for c in kept.get("cases", []) if isinstance(c, dict)}
    return sorted(
        (
            pr
            for pr in numbers
            if pr in mine
            and pr in theirs
            and any(
                mine[pr].get(name) != theirs[pr].get(name)
                for name in ("requirement", "scored_files")
            )
        ),
        reverse=True,
    )


def cost_verdict(mine, theirs, no_verdict=False):
    """The one line for the check: real cost on the shared cases, not above or above.

    Exact decimals; equal is not above. With a case that has no real cost, or one
    that was charged rather than counted, in either run, the total is not a real
    cost and the line says so, with no verdict. Report only.
    """
    label = "Estimate on the shared cases"
    totals = []
    for runs in (mine, theirs):
        try:
            costs = [Decimal(r["cost_usd"]) for r in runs]
        except (InvalidOperation, TypeError, ValueError):
            return [f"{label}: not known for every case, so there is no verdict."]
        if any(r.get("charged") for r in runs):
            return [
                f"{label}: a case was priced at a stand-in price, not counted, so there is "
                "no verdict."
            ]
        totals.append(sum(costs, Decimal(0)))
    line = f"{label}: this run {dollars(totals[0])}, kept run {dollars(totals[1])}"
    if no_verdict:
        return [line + ": no verdict."]
    return [line + (": above" if totals[0] > totals[1] else ": not above")]


def valid_kept_record(record):
    """A kept case with a whole pull request number, numeric scores and decimal costs."""

    def number(value):
        return isinstance(value, (int, float)) and not isinstance(value, bool)

    def decimal(value):
        try:
            return Decimal(value).is_finite()
        except (InvalidOperation, TypeError, ValueError):
            return False

    if not isinstance(record, dict):
        return False
    if not isinstance(record.get("pr"), int) or isinstance(record.get("pr"), bool):
        return False
    if record.get("condition") not in CONDITIONS or not number(record.get("f1")):
        return False
    if record.get("not_run"):
        return False  # a case that was not run is never a result to compare with
    if record.get("cost_usd") is not None and not (
        isinstance(record["cost_usd"], str) and decimal(record["cost_usd"])
    ):
        return False
    parts = record.get("cost_parts")
    if parts is not None and not (
        isinstance(parts, dict)
        and all(isinstance(v, str) and decimal(v) for v in parts.values())
        and {"new", "write", "read", "output"} <= set(parts)
    ):
        return False
    for name in (
        "new_tokens",
        "cache_write_tokens",
        "cache_read_tokens",
        "output_tokens",
        "requests",
        "trimmed_results",
        "trimmed_chars",
    ):
        value = record.get(name)
        if value is not None and (not isinstance(value, int) or isinstance(value, bool)):
            return False
    return True


def read_kept_for_comparison(folder):
    """``(results, key)`` of a downloaded kept run; the key may be missing."""
    folder = Path(folder)
    try:
        results = json.loads((folder / "results.json").read_text())
    except (OSError, ValueError):
        raise BacktestError("The kept run for the comparison has no readable results.") from None
    if not isinstance(results, dict) or not isinstance(results.get("runs"), list):
        raise BacktestError("The kept run for the comparison has no readable results.")
    for record in results["runs"]:
        if not valid_kept_record(record):
            raise BacktestError("The kept run for the comparison holds a case that can't be read.")
    try:
        key = json.loads((folder / "baseline-key.json").read_text()).get("key")
    except (OSError, ValueError, AttributeError):
        key = None
    return results, key if isinstance(key, dict) else None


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
    if options.baseline_run:
        # The kept result of an earlier run is not part of this run's key movement.
        for document in documents:
            if document.get("conditions") == ["without"]:
                document.pop("key_usage", None)
    if options.build_usage:
        documents[0]["build"] = build_usage(
            *options.build_usage, Prices(options.price_list)
        )
        if overview_from_index(options.build_usage[1]):
            documents[0]["build"]["overview_from_index"] = True
    merged = merge_documents(documents)
    if isinstance(merged.get("key_usage"), dict):
        # The whole run's figures: both halves' cases and the build, against the whole key.
        merged["key_usage"] = dict(merged["key_usage"])
        key_movement.stamp(
            merged["key_usage"], key_comparison(documents, options.baseline_run)
        )
    earlier = earlier_runs(
        options.earlier_keys, merged.get("cases_sha256"), options.run_id
    )
    out = Path(options.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "results.json").write_text(
        json.dumps(kept_document(merged), indent=2) + "\n"
    )
    text = build_report(
        documents, options.baseline_run, earlier, tuple(options.unfinished or ())
    )
    if options.compare_dir:
        if not options.compare_run or not str(options.compare_run).isdigit():
            raise BacktestError("compare_run is a run ID: digits only.")
        if "without" not in merged.get("conditions", []):
            raise BacktestError("This run has no condition without the knowledge base to compare.")
        kept, kept_key = read_kept_for_comparison(options.compare_dir)
        this_key = None
        if options.this_key:
            try:
                this_key = json.loads(Path(options.this_key).read_text()).get("key")
            except (OSError, ValueError, AttributeError):
                this_key = None
        derived = derive_commit_fields(
            options.compare_commit, options.harness_repo or "."
        )
        text += "\n" + "\n".join(
            comparison_section(
                merged, this_key, kept, kept_key, options.compare_run, derived
            )
        )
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
        "--key-reading",
        type=Path,
        metavar="FILE",
        help="Write the key's usage reading now, as KEY_ID=USD, to FILE and stop (needs --model)",
    )
    parser.add_argument(
        "--start-before-build",
        action="store_true",
        help="The --key-start readings were taken before the knowledge base build began, "
        "so the report subtracts the build's cost from the key's movement",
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
        help="This job's share of the spending limit in US dollars (at most 25); "
        "it stops before a case that could pass it",
    )
    parser.add_argument(
        "--key-start",
        action="append",
        type=key_movement.start_argument,
        metavar="KEY_ID=USD",
        help="The key's usage reading at the start of the whole run (repeat for each "
        "key). Without it this job reads the key before its first request. The "
        "spending limit also counts the key's own usage since that start, so a job "
        "may stop earlier than its own figures say, never later",
    )
    parser.add_argument(
        "--max-case-usd",
        type=dollar_amount,
        help="A cost cap for each case in US dollars (above zero, not above --max-cost): "
        "once a case's cost so far reaches it, no further request of the case is sent "
        "and the case is stopped like one that timed out. Requests in flight "
        "are finished and counted, so a case can pass the cap. Default: no cap",
    )
    parser.add_argument(
        "--trimming",
        choices=ON_OFF,
        default="off",
        help="Trim old tool output (off passes --no-trim to every case, which also "
        "turns the tool-result cache off)",
    )
    parser.add_argument(
        "--result-cache",
        choices=ON_OFF,
        default="off",
        help="Keep the answers of read, search and question tools in each case's own "
        "tool-result cache beside its checkout (needs trimming on; with trimming on "
        "and this off, each case still has a folder there for recalled output)",
    )
    parser.add_argument(
        "--compare-dir",
        type=Path,
        metavar="DIR",
        help="--report: a kept run's downloaded artifact (results.json, baseline-key.json)",
    )
    parser.add_argument(
        "--compare-run", help="--report: the ID of the kept run in --compare-dir"
    )
    parser.add_argument(
        "--compare-commit",
        help="--report: the kept run's commit, from the run API (its relay, sandbox "
        "and switches are worked out from that commit's files when its key lacks them)",
    )
    parser.add_argument(
        "--this-key",
        type=Path,
        metavar="FILE",
        help="--report: this run's key of the condition without (for the comparison)",
    )
    parser.add_argument(
        "--unfinished",
        nargs="+",
        choices=CONDITIONS,
        metavar="CONDITION",
        help="--report: conditions that were asked for but wrote no results",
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
        "--named-cases",
        metavar="PRS",
        help="Run only these pull requests, in this order (space- or comma-separated "
        "numbers, at most 20; each must be one of the cases the cases file holds)",
    )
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
    parser.add_argument(
        "--kept-commit",
        help="--check-baseline: the kept run's commit, from the run API",
    )
    parser.add_argument(
        "--harness-repo",
        help="--check-baseline: the checkout to diff in (default: here)",
    )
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
    "unfinished": None,
    "usage_snapshot": None,
    "key_reading": None,
    "start_before_build": False,
    "cases": None,
    "model": None,
    "out": None,
    "knowledge": None,
    "index": None,
    "plan": False,
    "trimming": "off",
    "result_cache": "off",
    "named_cases": None,
    "compare_dir": None,
    "compare_run": None,
    "this_key": None,
    "compare_commit": None,
    "max_total_usd": None,
    "max_case_usd": None,
    "reuse_baseline": False,
    "case_count": CASE_COUNT,
    "write_key": None,
    "check_baseline": None,
    "runtime_version": None,
    "runtime_sha256": None,
    "harness_commit": None,
    "harness_repo": None,
    "kept_commit": None,
    "run_id": None,
    "baseline_run": None,
    "earlier_keys": [],
    "reserve": None,
    "condition": "both",
    "max_cost": None,
    "key_start": None,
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
    for name in ("max_cost", "max_total_usd", "reserve", "max_case_usd"):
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
        if options.key_reading:
            return run_key_reading(options)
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
        # A report holds text from outside: every printed line starts with
        # spaces, so no line of a job log can start with `::`.
        print(indented(result) if result.startswith("# ") else result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
