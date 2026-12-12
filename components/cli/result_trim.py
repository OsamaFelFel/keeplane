"""Trim old tool output in a chat-completions request (ADR 034 section 4).

The usage relay calls ``trim`` on each request before cache breakpoints are added.
Only the text of ``role: "tool"`` messages is changed, and only in the body of a
JSON chat-completions request; anything else is returned byte for byte, and so is
a request where nothing is trimmed.

There are two modes (ADR 034 section 4, trimming by provider), chosen once for the
turn by ``mode_for``. Trim mode is the rule below. Cache mode is for a provider
whose cache is in use: nothing is touched until the request, as the runtime sent it,
nears the model's limit (see ``cache_boundary``).

The rule of trim mode is a function of the request alone (the relay keeps no state between
requests). With ``n`` tool results and ``keep`` (K, default 6) protected at the
end, the results before them hold ``total`` characters in their untrimmed form (a
reference line counts as the length it stands for). When ``total`` is above
``threshold`` (T, default 24,000), results 1 to ``floor((n - K) / batch) * batch``
(B, default 8) are replaced by the fixed reference line. The boundary therefore
moves only in steps of ``batch`` results, and between two moves every request has
the same trimmed start. The system messages, the tool definitions, the first user
message and the last K results are never touched; no message is removed or moved.

Before a result is replaced, its full text is written to the tool-result cache
under its id (first 16 hex characters of its SHA-256), with the tool's name, the
path argument of its call and that file's hash. If that write fails the result is
left as it is, so a reference line always has something to recall.
"""

import json
import re

if __package__:
    from . import repo_files, result_cache
else:
    import repo_files
    import result_cache

KEEP = 6
THRESHOLD = 24000
BATCH = 8
# Cache mode (ADR 034 section 4). The size of a request is its characters, as the
# runtime sent it (before trimming and markers), divided by CHARS_PER_TOKEN. The
# runtime sends the whole history each time and only adds to it, so once the size
# passes the limit it stays past it. W is the model's context window in tokens.
DEFAULT_WINDOW = 128000
CHARS_PER_TOKEN = 3
LIMIT_SHARE = 0.75
CACHE_BATCH = 32  # B_c
CACHE, TRIM = "cache", "trim"
PREFIX = "[Keeplane trimmed"
LINE = (
    '[Keeplane trimmed this tool output ({count} characters). Call keeplane_recall '
    'with id "{id}" to see it again.]'
)
REFERENCE = re.compile(
    r'\[Keeplane trimmed this tool output \((\d{1,15}) characters\)\. '
    r'Call keeplane_recall with id "([0-9a-f]{16})" to see it again\.\]'
)
PATH_KEYS = ("filePath", "path", "file_path", "filepath")


def mode_for(provider_kind, prompt_cache):
    """``"cache"`` or ``"trim"`` for a turn, from the provider kind and whether
    cache markers are in use (ADR 034 section 4).

    Cache mode: ``anthropic`` with markers in use, and ``openai`` (its cached
    input is billed at a discount without any marker). Trim mode: everything else,
    that is ``openai_compatible``, ``other``, ``anthropic`` with caching off, and a
    kind not given (an older server) unless markers are in use.
    """
    if provider_kind == "openai":
        return CACHE
    if provider_kind in ("anthropic", None) and prompt_cache is True:
        return CACHE
    return TRIM


def cache_boundary(n, keep, size, window, batch=BATCH):
    """How many leading tool results cache mode trims: 0 below the limit.

    ``n`` tool results, ``keep`` protected at the end, ``size`` the request's
    characters as sent and ``window`` the model's context window in tokens. Over
    ``0.75 * window`` it is ``floor((n - keep) / s) * s`` with step ``s`` = 32 once
    ``n - keep >= 32`` and ``s`` = ``batch`` (B, default 8) below that, so the boundary only
    moves forward and in steps.
    """
    before = n - keep
    if before <= 0 or size / CHARS_PER_TOKEN <= LIMIT_SHARE * window:
        return 0
    step = CACHE_BATCH if before >= CACHE_BATCH else batch
    return (before // step) * step


def is_chat(path):
    return path.split("?")[0].rstrip("/").split("/")[-2:] == ["chat", "completions"]


def tool_text(message):
    """The text of a tool message: its string content, or its text parts joined."""
    content = message.get("content")
    if isinstance(content, str):
        return content
    if (
        isinstance(content, list)
        and content
        and all(
            isinstance(part, dict)
            and part.get("type") == "text"
            and isinstance(part.get("text"), str)
            for part in content
        )
    ):
        return "".join(part["text"] for part in content)
    return None


def untrimmed_length(text):
    """The characters a result held before it was trimmed (a reference line counts
    as the length it stands for)."""
    found = REFERENCE.fullmatch(text)
    return int(found.group(1)) if found else len(text)


def call_of(messages, index, message):
    """``(tool name, path argument)`` of the assistant's call this result answers."""
    wanted = message.get("tool_call_id")
    for earlier in reversed(messages[:index]):
        if not isinstance(earlier, dict) or earlier.get("role") != "assistant":
            continue
        for call in earlier.get("tool_calls") or []:
            if isinstance(call, dict) and call.get("id") == wanted:
                function = call.get("function")
                if not isinstance(function, dict):
                    return None, None
                name = function.get("name")
                path = None
                try:
                    arguments = json.loads(function.get("arguments") or "{}")
                except (ValueError, RecursionError):
                    arguments = None
                if isinstance(arguments, dict):
                    for key in PATH_KEYS:
                        if isinstance(arguments.get(key), str):
                            path = arguments[key]
                            break
                return (name if isinstance(name, str) else None), path
        break
    return None, None


class Trimmed:
    """What ``trim`` did: the new body, the count and size trimmed, and the index
    (in ``messages``) of the last trimmed result."""

    def __init__(self, body, characters=0, results=0, last=None):
        self.body, self.characters, self.results, self.last = body, characters, results, last


def keep_entry(cache, repo, messages, index, text, state):
    """Make sure the full text of one tool result is in the cache; True if it is.

    Written once, the first time the relay sees the result (the request right after
    the tool ran), with the file's hash at that moment, so a file edited later is
    never recalled as it was. An entry that exists is left as it is.
    """
    entry_id = result_cache.text_id(text)
    if cache.has_recall(entry_id):
        cache.touch(cache.path(result_cache.RECALL, entry_id))
        return True
    name, given = call_of(messages, index, messages[index])
    found = repo_files.file_hash(repo, given) if given is not None else None
    if "head" not in state:
        state["head"] = repo_files.head(repo)
    try:
        cache.put_recall(
            text, tool=name, path=given if found is not None else None,
            file_hash=found, head=state["head"],
        )
    except (OSError, ValueError):
        return False
    return True


def trim(path, body, cache, repo, *, keep=KEEP, threshold=THRESHOLD, batch=BATCH,
         mode=TRIM, window=DEFAULT_WINDOW):
    """The request body with old tool output replaced by reference lines.

    ``cache`` is a ``result_cache.Cache`` and ``repo`` the working tree (for the
    hash of the file a result was read from). Returns a ``Trimmed``; its ``body``
    is the original bytes when nothing was trimmed. ``mode`` is ``"trim"`` (the
    rule of ``K``, ``T`` and ``B``) or ``"cache"`` (only near ``window`` tokens).
    """
    untouched = Trimmed(body)
    if not body or cache is None or not is_chat(path) or batch < 1 or keep < 0:
        return untouched
    try:
        data = json.loads(body)
    except (ValueError, RecursionError):
        return untouched
    messages = data.get("messages") if isinstance(data, dict) else None
    if not isinstance(messages, list):
        return untouched
    tools = [
        index
        for index, message in enumerate(messages)
        if isinstance(message, dict) and message.get("role") == "tool"
    ]
    texts = {index: tool_text(messages[index]) for index in tools}
    shortest = len(LINE.format(count=0, id="0" * 16))
    state = {}
    stored = {}
    cache.evict_once()
    # Every result worth a reference line is kept the first time it is seen,
    # trimmed or not (see keep_entry).
    for index in tools:
        text = texts[index]
        if text is None or REFERENCE.fullmatch(text) or len(text) <= shortest:
            continue
        stored[index] = keep_entry(cache, repo, messages, index, text, state)
    before = len(tools) - keep
    if before <= 0:
        return untouched
    if mode == CACHE:
        size = len(body.decode("utf-8", errors="replace"))
        boundary = cache_boundary(len(tools), keep, size, window, batch)
        if boundary == 0:
            return untouched
    else:
        total = sum(
            untrimmed_length(texts[i]) for i in tools[:before] if texts[i] is not None
        )
        boundary = (before // batch) * batch
        if total <= threshold or boundary == 0:
            return untouched
    characters = results = 0
    last = None
    for index in tools[:boundary]:
        text = texts[index]
        if text is None:
            continue
        if REFERENCE.fullmatch(text):
            last = index
            continue
        if not stored.get(index):
            # Shorter than its own line, or not stored: left as it is.
            continue
        messages[index]["content"] = LINE.format(
            count=len(text), id=result_cache.text_id(text)
        )
        characters += len(text)
        results += 1
        last = index
    if not results:
        return Trimmed(body, 0, 0, last)
    try:
        raw = json.dumps(data, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    except UnicodeEncodeError:  # a lone surrogate in the text: keep it as an escape
        raw = json.dumps(data, separators=(",", ":")).encode("ascii")
    return Trimmed(raw, characters, results, last)


class Settings:
    """What the relay needs to trim: the cache, the working tree and the three numbers."""

    def __init__(self, cache, repo, keep=KEEP, threshold=THRESHOLD, batch=BATCH):
        self.cache, self.repo = cache, repo
        self.keep, self.threshold, self.batch = keep, threshold, batch

    def apply(self, path, body, mode=TRIM, window=DEFAULT_WINDOW):
        return trim(
            path, body, self.cache, self.repo,
            keep=self.keep, threshold=self.threshold, batch=self.batch,
            mode=mode, window=window,
        )
