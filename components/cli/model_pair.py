"""An executor model with an advisor model (ADR 035 section 5).

``keeplane code --pair NAME`` runs the task on the pair's executor, as it always runs
on one model. The advisor never edits and has no tools: it is asked, through the turn's
relay and with the turn's sign-in, for text only.

- **The plan.** Before the first executor step the advisor is asked once for a short
  plan (at most 300 words), given the task and the list of files in the working
  folder. The plan is added to the executor's first message, marked as advice.
- **When stuck.** The relay reads each executor request, which carries the whole
  conversation. A tool call has failed when its tool result is marked as an error or,
  for a shell command, says it ended with a non-zero exit status. The executor is
  stuck when the same tool call (same tool, same arguments) has failed twice in a row.
  Before that request goes on, the advisor is asked once for this stuck point, given
  the task, the plan and the last steps (at most 12,000 characters in all, oldest cut
  first), and its answer is added to the request as a message marked as advice. The
  answer is kept and added again, in the same place, to every later request of the
  conversation, so the start of the conversation stays as the provider's cache saw it.
- **The limit.** Advice requests in one task, the plan and any that failed included,
  are counted. At the pair's limit the executor carries on alone, and the turn report
  says so.
- **Only text.** An advisor request has no ``tools`` and no ``tool_choice``. Only the
  text of the answer is kept; any tool call in it is dropped.

The relay calls ``Turn`` in three places (``usage_relay.Relay``): it asks which models
the turn accepts, hands each request to ``before_forward``, and asks which model's usage
row is the advisor's. Everything else is here.
"""

import hashlib
import json
import os
import re
import threading

if __package__:
    from . import substitution, usage_relay
    from .server_connection import ConnectionError, SignInExpired, request
else:
    import substitution
    import usage_relay
    from server_connection import ConnectionError, SignInExpired, request

HEADING = "Advice from the advisor (guidance only):"
PLAN_WORDS = 300
ADVICE_WORDS = 300
MAX_TEXT = 4000  # characters of one piece of advice kept, after the word cut
CUT_MARK = "[earlier steps cut]\n"
REQUEST_BUDGET = 12000  # characters of task, plan and last steps sent for a stuck point
TASK_BUDGET = 3000
FILES_BUDGET = 4000
MAX_FILES = 500
STEP_TEXT = 600
STEP_RESULT = 1200
ADVISOR_TIMEOUT = 120
MAX_NOTE = 400
OLD_SERVER = ("This Keeplane server doesn't support pairs yet, so nothing was sent. "
              "Ask your admin to update it.")
SKIPPED_FOLDERS = frozenset({"node_modules", "__pycache__", "venv", "dist", "build", "target"})

SYSTEM = (
    "You advise a coding assistant (the executor) that works in a developer's repository. "
    "You cannot run commands, read files or change anything; you give guidance only, as "
    "plain text. Be specific and brief."
)
PLAN_REQUEST = (
    "Task:\n{task}\n\nFiles in the working folder:\n{files}\n\n"
    "Write a short plan for the executor: what to look at first, the steps to take and "
    "the checks to run. At most {words} words."
)
STUCK_REQUEST = (
    "Task:\n{task}\n\nYour plan:\n{plan}\n\nThe executor's last steps, oldest first:\n"
    "{steps}\n\nThe executor called {call} and it failed twice in a row. Say what is "
    "probably wrong and what to try instead. At most {words} words. Guidance only."
)


class AdvisorFailed(Exception):
    """An advice request did not give text. ``status`` is the HTTP status, or None."""

    def __init__(self, status=None):
        super().__init__("The advisor did not answer")
        self.status = status


class AdvisorUnavailable(ConnectionError):
    """The plan could not be had, so the task was not started."""


class Pair:
    """The pair the server chose for the task (``start``)."""

    def __init__(self, name, executor, advisor, limit, note=None):
        self.name, self.executor, self.advisor = name, executor, advisor
        self.limit, self.note = limit, note


def start(issuer, project_id, name, credential):
    """The server's answer to a request to use pair ``name``: a ``Pair`` or a refusal.

    The server checks both models for the project and its data class, and the
    installed policies. It may name another pair (the first one a policy left in)
    and says so in ``note``.
    """
    try:
        body = request(issuer, "/api/runtime/projects/" + project_id + "/pair-start",
                       credential, method="POST", payload={"name": name})
    except SignInExpired:
        raise
    except ConnectionError as error:
        if error.status == 404:
            raise ConnectionError(OLD_SERVER, 404) from None
        if error.status == 403 and error.detail:
            raise ConnectionError(error.detail, 403) from None
        raise
    try:
        data = json.loads(body)
        names = ("name", "executor", "advisor")
        if (not isinstance(data, dict)
                or set(data) != {"project_id", "requested", "note", "advice_limit", *names}
                or data["project_id"] != project_id or data["requested"] != name
                or any(not isinstance(data[n], str) or not 0 < len(data[n]) <= 256
                       or any(ord(c) < 32 or ord(c) == 127 for c in data[n])
                       for n in names)
                or data["executor"] == data["advisor"]
                or type(data["advice_limit"]) is not int
                or not 1 <= data["advice_limit"] <= 20
                or not (data["note"] is None or (
                    isinstance(data["note"], str) and len(data["note"]) <= MAX_NOTE
                    and all(32 <= ord(c) < 127 for c in data["note"])))):
            raise ValueError
    except (ValueError, UnicodeError, RecursionError):
        raise ConnectionError("The server returned an invalid pair.") from None
    return Pair(data["name"], data["executor"], data["advisor"], data["advice_limit"],
                data["note"])


# -- reading the conversation ------------------------------------------------------

SHELL_TOOLS = frozenset({"bash", "shell", "sh", "zsh", "run_command", "execute",
                         "execute_command", "exec", "terminal", "command"})
ERROR_START = re.compile(r"\s*(?:Error|ERROR|error)\s*:")
EXIT_STATUS = (
    re.compile(r"<exit[_-]?code>\s*(-?\d{1,5})\s*</exit[_-]?code>", re.IGNORECASE),
    re.compile(r"\bexit(?:ed)?\s+(?:with\s+)?(?:code|status)\s*[:=]?\s*(-?\d{1,5})",
               re.IGNORECASE),
    re.compile(r'"exit(?:_?code|Code)?"\s*:\s*(-?\d{1,5})'),
)
ERROR_FLAGS = ("is_error", "isError", "error")


def text_of(content):
    """The text of a message's content: a string, or its text parts joined."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(part["text"] for part in content
                       if isinstance(part, dict) and isinstance(part.get("text"), str))
    return ""


def exit_status(text):
    """The last exit status the text states, or None."""
    found = None
    for pattern in EXIT_STATUS:
        for match in pattern.finditer(text):
            if found is None or match.start() >= found[0]:
                found = (match.start(), int(match.group(1)))
    return None if found is None else found[1]


def failed(tool, result):
    """Whether a tool result says its call failed (the one place that reads it).

    The relay reads chat-completions requests, where a result arrives as
    ``{"role": "tool", "content": <string>}`` and a failed shell call reads
    ``Exited with code N``; that exit-status rule is the one that applies to them. The
    error-flag and error-part branches read the structured results of other message
    formats (Anthropic-style ``is_error``) and do not fire on chat-completions input.

    Failed: the result carries an error flag (``is_error``, ``isError``, ``error``,
    ``status: "error"`` or an error part), or its text starts with ``Error:``, or, for
    a shell tool, it states a non-zero exit status (``exit code 1``,
    ``<exit_code>2</exit_code>``, ``"exit": 1``). Anything else is not a failure.
    """
    if any(result.get(flag) for flag in ERROR_FLAGS) or result.get("status") == "error":
        return True
    content = result.get("content")
    if isinstance(content, list) and any(
            isinstance(part, dict) and (part.get("type") in ("tool-error", "error")
                                        or part.get("is_error") or part.get("isError"))
            for part in content):
        return True
    text = text_of(content)
    if ERROR_START.match(text):
        return True
    if isinstance(tool, str) and tool.lower() in SHELL_TOOLS:
        status = exit_status(text)
        return status is not None and status != 0
    return False


def signature(function):
    """Same tool and same arguments: the tool name and the arguments as sorted JSON."""
    arguments = function.get("arguments")
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments or "{}")
        except (ValueError, RecursionError):
            arguments = arguments.strip()
    name = function.get("name") if isinstance(function.get("name"), str) else ""
    try:
        canonical = json.dumps(arguments, sort_keys=True, separators=(",", ":"))
    except (TypeError, ValueError):
        canonical = str(arguments)
    return name + "\0" + canonical


class Call:
    def __init__(self, ordinal, index, call):
        function = call["function"]
        self.ordinal, self.index, self.id = ordinal, index, call.get("id")
        self.name = function.get("name") if isinstance(function.get("name"), str) else ""
        self.arguments = function.get("arguments")
        self.signature = signature(function)
        self.result = None  # the index of its tool message, once seen
        self.failed = None  # None until a result is seen


def tool_calls(messages):
    """Every tool call of the conversation, in order, with whether it failed."""
    calls, by_id = [], {}
    for index, message in enumerate(messages):
        if not isinstance(message, dict):
            continue
        if message.get("role") == "assistant":
            for call in message.get("tool_calls") or []:
                if isinstance(call, dict) and isinstance(call.get("function"), dict):
                    found = Call(len(calls), index, call)
                    calls.append(found)
                    if isinstance(found.id, str):
                        by_id[found.id] = found
        elif message.get("role") == "tool":
            found = by_id.get(message.get("tool_call_id"))
            if found is not None and found.failed is None:
                found.result, found.failed = index, failed(found.name, message)
    return calls


def stuck_points(messages):
    """``[(point, call)]``: calls of the latest step that have now failed twice in a row.

    ``point`` names the failing run of that call (its signature and where the run
    began), so a run of many failures is one stuck point and the same call failing
    again after it worked is a new one.
    """
    calls = tool_calls(messages)
    latest = max((c.index for c in calls), default=None)
    runs, found = {}, []
    for call in calls:
        if call.failed is None:
            continue
        if not call.failed:
            runs.pop(call.signature, None)
            continue
        run = runs.setdefault(call.signature, [0, call.ordinal])
        run[0] += 1
        if run[0] >= 2 and call.index == latest:
            point = hashlib.sha256(
                (call.signature + "\0" + str(run[1])).encode("utf-8", "replace")
            ).hexdigest()[:16]
            if all(point != other for other, _ in found):
                found.append((point, call))
    return found


def conversation(messages):
    """A key for one conversation: its system and first user message.

    Another conversation of the runtime shares the relay and the executor model but starts its own.
    """
    first = []
    for role in ("system", "user"):
        message = next((m for m in messages if isinstance(m, dict) and m.get("role") == role),
                       None)
        first.append(text_of(message.get("content")) if message else "")
    return hashlib.sha256(json.dumps(first).encode("utf-8", "replace")).hexdigest()[:16]


def first_user_text(messages):
    message = next((m for m in messages if isinstance(m, dict) and m.get("role") == "user"),
                   None)
    return text_of(message.get("content")) if message else ""


def clip(text, limit):
    text = str(text)
    return text if len(text) <= limit else text[:limit] + " [cut]"


def steps(messages, budget):
    """The conversation after its first user message as lines, the last ones that fit.

    Oldest steps are cut first; a cut is marked.
    """
    calls = tool_calls(messages)
    by_result = {c.result: c for c in calls if c.result is not None}
    first = next((i for i, m in enumerate(messages)
                  if isinstance(m, dict) and m.get("role") == "user"), -1)
    lines = []
    for index, message in enumerate(messages):
        if index <= first or not isinstance(message, dict):
            continue
        role = message.get("role")
        if role == "assistant":
            text = text_of(message.get("content")).strip()
            if text:
                lines.append("executor: " + clip(text, STEP_TEXT))
            for call in message.get("tool_calls") or []:
                if isinstance(call, dict) and isinstance(call.get("function"), dict):
                    function = call["function"]
                    lines.append("call %s %s" % (
                        function.get("name"), clip(function.get("arguments") or "", 400)))
        elif role == "tool":
            call = by_result.get(index)
            label = "failed" if call is not None and call.failed else "result"
            lines.append("%s: %s" % (label, clip(text_of(message.get("content")).strip(),
                                                 STEP_RESULT)))
        elif role == "user":
            lines.append("user: " + clip(text_of(message.get("content")).strip(), STEP_TEXT))
    if budget <= len(CUT_MARK):
        return ""
    budget -= len(CUT_MARK)  # room for the marker, so the whole stays inside the budget
    kept, used = [], 0
    for line in reversed(lines):
        if used + len(line) + 1 > budget:
            break
        kept.append(line)
        used += len(line) + 1
    cut = len(kept) < len(lines)
    if not kept and lines:
        kept = [lines[-1][:max(budget, 0)]]
    text = "\n".join(reversed(kept))
    return (CUT_MARK + text) if cut else text


def words(text, count, characters=MAX_TEXT):
    """The text cut after ``count`` words (whitespace kept), and to ``characters``."""
    end = None
    for number, match in enumerate(re.finditer(r"\S+", text), 1):
        if number == count:
            end = match.end()
            break
    if end is not None:
        text = text[:end]
    return text.strip()[:characters]


def with_advice(messages, items):
    """``messages`` with each piece of advice added at its anchor.

    ``items`` are ``(anchor, text)``: the number of the conversation's own messages
    that came before the advice when it was given. A request shorter than the anchor
    (the runtime shortened its history) gets it last. Advice never goes between an
    assistant message's tool calls and their results, nor before one: such a place
    moves on to the next one.
    """
    pending = sorted(items, key=lambda item: item[0])
    out, queue = [], list(pending)

    def safe(position):
        before = messages[position - 1] if position > 0 else None
        after = messages[position] if position < len(messages) else None
        return not (isinstance(before, dict) and before.get("role") == "assistant"
                    and before.get("tool_calls")) and not (
            isinstance(after, dict) and after.get("role") == "tool")

    for position in range(len(messages) + 1):
        last = position == len(messages)
        while queue and (queue[0][0] <= position or last) and safe(position):
            out.append({"role": "user", "content": HEADING + "\n" + queue.pop(0)[1]})
        if position < len(messages):
            out.append(messages[position])
    return out


def file_list(directory, budget=FILES_BUDGET):
    """The files of the working folder, as relative paths, cut to a budget.

    Hidden folders, common dependency and build folders and links are left out.
    """
    lines, used, more = [], 0, False
    root = str(directory)
    for folder, names, files in os.walk(root, followlinks=False):
        names[:] = sorted(n for n in names
                          if not n.startswith(".") and n not in SKIPPED_FOLDERS
                          and not os.path.islink(os.path.join(folder, n)))
        for name in sorted(files):
            path = os.path.join(folder, name)
            relative = os.path.relpath(path, root).replace(os.sep, "/")
            if (os.path.islink(path) or name.startswith(".")
                    or any(ord(c) < 32 or ord(c) == 127 for c in relative)):
                continue
            if len(lines) >= MAX_FILES or used + len(relative) + 1 > budget:
                more = True
                break
            lines.append(relative)
            used += len(relative) + 1
        if more:
            break
    return "\n".join(lines) + ("\n[more files not shown]" if more else "")


# -- the turn -----------------------------------------------------------------------


class Turn:
    """One task's pair: the advice it asked, the limit, and the advice to add again."""

    def __init__(self, pair, project_id):
        self.pair, self.project_id = pair, project_id
        self.executor, self.advisor = pair.executor, pair.advisor
        self.models = frozenset((pair.executor, pair.advisor))
        self.limit = pair.limit
        self.lock = threading.RLock()
        self.relay = None
        self.plan = ""
        self.asked = 0  # advice requests, the plan included, failed ones too
        self.failures = 0  # advice requests that gave no text
        self.skipped = 0  # stuck points found after the limit was reached
        self.done = set()  # stuck points that were asked about
        self.advice = {}  # conversation -> [(anchor, text)]

    # What the relay asks.

    def accepts(self, model):
        return model in self.models

    def begin(self, relay, directory, prompt):
        """Ask for the plan, once; the prompt with the plan added.

        Raises ``AdvisorUnavailable`` when no plan came: Keeplane doesn't quietly run
        without the advisor.
        """
        self.relay = relay
        with self.lock:
            self.asked += 1
            try:
                text = self.ask(PLAN_REQUEST.format(
                    task=clip(prompt, TASK_BUDGET), files=file_list(directory) or "(none)",
                    words=PLAN_WORDS))
            except AdvisorFailed as error:
                self.failures += 1
                if error.status == 401:
                    raise SignInExpired() from None
                if error.status is None:
                    raise AdvisorUnavailable(
                        "Keeplane could not reach the advisor %s, so nothing was sent to "
                        "the executor." % self.advisor) from None
                if error.status == 200:
                    raise AdvisorUnavailable(
                        "The advisor %s gave no answer, so nothing was sent to the "
                        "executor." % self.advisor) from None
                raise AdvisorUnavailable(
                    "The advisor %s could not answer (HTTP %d), so nothing was sent to "
                    "the executor. Check that it is allowed for this project, or ask "
                    "your admin." % (self.advisor, error.status)) from None
            self.plan = substitution.neutralise(words(text, PLAN_WORDS))
        return prompt + "\n\n" + HEADING + "\n" + self.plan

    def before_forward(self, relay, path, body, model):
        """The request body to send on: an advisor request stripped of tools, or an
        executor request with the advice of its conversation added (and a new piece
        asked for first, when the executor is stuck). Whatever goes wrong, the request
        goes on as it was."""
        try:
            return self.handle(path, body, model)
        except Exception:  # noqa: BLE001 - the advisor is help, never a reason to fail
            return body

    # The work.

    def handle(self, path, body, model):
        if not body:
            return body
        data = json.loads(body)
        if not isinstance(data, dict):
            return body
        if model == self.advisor:
            # Whatever route and whoever sends a request for the advisor, it carries no tools.
            if not any(name in data for name in ("tools", "tool_choice", "functions",
                                                 "function_call")):
                return body
            for name in ("tools", "tool_choice", "functions", "function_call"):
                data.pop(name, None)
            return dump(data)
        if not path.split("?")[0].rstrip("/").endswith("/chat/completions"):
            return body
        messages = data.get("messages")
        if not isinstance(messages, list):
            return body
        with self.lock:
            key = conversation(messages)
            self.consider(key, messages)
            items = self.advice.get(key)
            if not items:
                return body
            data["messages"] = with_advice(messages, items)
        return dump(data)

    def consider(self, key, messages):
        points = [(point, call) for point, call in stuck_points(messages)
                  if (key, point) not in self.done]
        if not points:
            return
        last = messages[-1] if messages else None
        if isinstance(last, dict) and last.get("role") == "assistant" and last.get("tool_calls"):
            return  # a request that ends in unanswered calls: wait for the results
        for point, _ in points:
            self.done.add((key, point))
        if self.asked >= self.limit:
            self.skipped += 1
            return
        task = first_user_text(messages)
        plan = self.plan
        if HEADING in task:
            task = task.split(HEADING, 1)[0]
        else:
            plan = ""
        call = points[0][1]
        head = STUCK_REQUEST.format(
            task=clip(task.strip(), TASK_BUDGET), plan=plan or "(none)", steps="",
            call="%s with %s" % (call.name, clip(call.arguments or "", 300)),
            words=ADVICE_WORDS)
        budget = max(REQUEST_BUDGET - len(head), 0)
        self.asked += 1
        try:
            text = self.ask(STUCK_REQUEST.format(
                task=clip(task.strip(), TASK_BUDGET), plan=plan or "(none)",
                steps=steps(messages, budget),
                call="%s with %s" % (call.name, clip(call.arguments or "", 300)),
                words=ADVICE_WORDS))
        except AdvisorFailed:
            self.failures += 1
            return
        self.advice.setdefault(key, []).append(
            (len(messages), substitution.neutralise(words(text, ADVICE_WORDS))))

    def ask(self, user):
        """One advice request through the relay's gateway connection: its text.

        No tools and no ``tool_choice``, not streamed. The usage of the answer is
        counted for the advisor like any model's.
        """
        relay = self.relay
        payload = json.dumps({
            "model": self.advisor,
            "messages": [{"role": "system", "content": SYSTEM},
                         {"role": "user", "content": user}],
            "stream": False,
        }).encode("utf-8")
        added = ()
        # Which connections ask for the charge: step P1 moves the choice into the
        # provider's description; until then it is every openai_compatible one.
        if getattr(relay, "provider_kind", None) == "openai_compatible":
            payload, added = usage_relay.with_usage_request(payload, (relay.netloc, self.advisor))
        try:
            status, data = relay.post_gateway(
                "/chat/completions", payload, {"X-Keeplane-Project-ID": self.project_id},
                ADVISOR_TIMEOUT)
            if added and status == 400:
                # ADR 035 section 9: once more without the fields we added; the server is
                # remembered only if that succeeds.
                status, data = relay.post_gateway(
                    "/chat/completions", usage_relay.without_fields(payload, added),
                    {"X-Keeplane-Project-ID": self.project_id}, ADVISOR_TIMEOUT)
                if 200 <= status < 300:
                    usage_relay.remember((relay.netloc, self.advisor), added)
        except OSError:
            raise AdvisorFailed() from None
        if not 200 <= status < 300 or len(data) > usage_relay.MAX_ANSWER:
            raise AdvisorFailed(status)
        reader = usage_relay.Reader(False)
        reader.feed(data)
        relay.record(self.advisor, reader.finish(), reader.reported, reader.charge)
        text = answer_text(data)
        if not text:
            raise AdvisorFailed(status)
        return text

    def summary(self):
        with self.lock:
            return {"name": self.pair.name, "executor": self.executor,
                    "advisor": self.advisor, "asked": self.asked, "limit": self.limit,
                    "failed": self.failures, "limit_reached": self.skipped > 0,
                    "skipped": self.skipped}


def dump(data):
    try:
        return json.dumps(data, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    except UnicodeEncodeError:  # a lone surrogate in the text: keep it as an escape
        return json.dumps(data, separators=(",", ":")).encode("ascii")


def answer_text(data):
    """The text of a chat-completions answer; tool calls and anything else are dropped."""
    try:
        message = json.loads(data)["choices"][0]["message"]
        return text_of(message["content"]).strip()
    except (ValueError, RecursionError, KeyError, IndexError, TypeError):
        return ""


# -- the turn report ----------------------------------------------------------------


def tokens(row):
    return "{:,} tokens in, {:,} out in {} request{}".format(
        row.get("input_tokens", 0), row.get("output_tokens", 0), row.get("requests", 0),
        "" if row.get("requests", 0) == 1 else "s")


def report(summary, usage):
    """The lines the turn report adds for a pair: each model with its role, and the advice."""
    usage = usage or {}
    lines = ['Pair {}:'.format(summary["name"])]
    for role in ("executor", "advisor"):
        model = summary[role]
        row = usage.get(model)
        lines.append("  {:<8} {}: {}".format(
            role, model, tokens(row) if isinstance(row, dict) else "no requests"))
    lines.append("Advice was asked {} of {} times, the plan included.".format(
        summary["asked"], summary["limit"]))
    if summary["failed"]:
        lines.append("{} advice request{} gave no answer; the executor carried on "
                     "alone.".format(summary["failed"], "" if summary["failed"] == 1 else "s"))
    if summary["limit_reached"]:
        lines.append("The advice limit was reached, so the executor carried on alone.")
    lines.append("`keeplane usage` shows each model's tokens and cost apart.")
    return "\n".join(lines) + "\n"
