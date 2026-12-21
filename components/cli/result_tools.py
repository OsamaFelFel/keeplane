"""The tool server's tools that read the working tree and the tool-result cache (ADR 034 sections 4 and 5).

``keeplane knowledge serve`` offers these beside the knowledge tools, or alone
when the repo has no knowledge base:

* ``recall(id)``: the full text of a tool output the relay trimmed, from the
  developer's tool-result cache, without running the tool again. If the entry
  names a file whose content has changed since, it says so and gives no old text.
* ``read(path, start_line, end_line)``: a file in the repo's working tree, with
  line numbers.
* ``search(pattern, path, regex)``: lines of the working tree that match a literal
  or a regular expression.

(The runtime names a tool ``<server>_<tool>``, so these are ``keeplane_recall``,
``keeplane_read`` and ``keeplane_search``.) Files are read only through
``repo_files``: inside the real working tree, never through a link, never Git's
own folder, bounded in size and time. Answers of ``read``, ``search`` and of the
knowledge and extension tools are cached under a key that holds the commit and
what was read (``result_cache.answer_key``), so a changed file, a new commit or a
rebuilt index is a miss. The server's own text goes through the same limit and
neutralisation as every other answer (``knowledge_serve.call``).
"""

import hashlib

from pathlib import Path

if __package__:
    from . import repo_files, result_cache, result_store
else:
    import repo_files
    import result_cache
    import result_store

NAMES = ("recall", "read", "search")


def offered_names(has_repo, has_results, cache_answers=True):
    """The tools a server started with these flags offers: the one rule, used by ``Tools``
    and by whoever must expect them (the backtest's preflight)."""
    return tuple(
        name
        for name in NAMES
        if (name == "recall" and has_results)
        or (name != "recall" and has_repo and cache_answers)
    )
MAX_RECALL = 7500  # characters of a recalled output in one answer
MAX_READ = 7500  # characters of a file shown in one answer
PREFER = (
    "Prefer this to the runtime's own %s tool: its answers are kept for this commit, "
    "so asking again costs nothing."
)
CHANGED = "That file has changed since; read it again."
NOT_FOUND = (
    "Nothing is stored under that id (it may be older than 7 days). Run the tool again."
)


def schema(name, description, properties, required):
    return {
        "name": name,
        "description": description,
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "required": required,
            "properties": properties,
        },
        "annotations": {
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": False,
        },
    }


def project_of(results):
    """The project id in the standard cache folder (``.../keeplane/results/<id>``), else None.

    A folder somewhere else (the backtest's own, ``KEEPLANE_RESULT_CACHE``) has no
    project, so no result store is asked or written for it.
    """
    if results is None:
        return None
    folder = Path(results)
    if folder.parent.name != "results" or folder.parent.parent.name != "keeplane":
        return None
    name = folder.name
    return name if name != "local" and result_store.PROJECT.fullmatch(name) else None


def whole(value, name):
    if value is None:
        return None
    if type(value) is not int or value < 1:
        raise ValueError("%s must be a whole number from 1." % name)
    return value


class Tools:
    """The three tools, over one repo's working tree and one cache folder."""

    def __init__(self, refused, repo=None, results=None, cache_answers=True):
        self.refused = refused
        self.repo = None if repo is None else repo_files.real_root(repo)
        self.cache = None if results is None else result_cache.Cache(results)
        self.folder = results
        self.project_id = project_of(results)
        # False: recall entries stay and only recall is offered (no read or search, and
        # no note to prefer Keeplane's tools); question answers are not kept.
        self.cache_answers = cache_answers
        if self.cache is not None:
            self.cache.evict_once()
        self.names = offered_names(self.repo is not None, self.cache is not None, cache_answers)

    def listing(self):
        rows = []
        if "recall" in self.names:
            rows.append(
                schema(
                    "recall",
                    "The full text of an earlier tool output that was trimmed from this "
                    "conversation, by the id in its reference line. Long outputs come in "
                    "parts: give `offset` to continue.",
                    {
                        "id": {"type": "string", "description": "The 16-character id"},
                        "offset": {
                            "type": "integer",
                            "minimum": 0,
                            "description": "Character to continue from (default 0)",
                        },
                    },
                    ["id"],
                )
            )
        if "read" in self.names:
            rows.append(
                schema(
                    "read",
                    "Read a file in the repo, with line numbers, optionally a range of "
                    "lines. " + PREFER % "read",
                    {
                        "path": {"type": "string", "description": "A path inside the repo"},
                        "start_line": {"type": "integer", "minimum": 1},
                        "end_line": {"type": "integer", "minimum": 1},
                    },
                    ["path"],
                )
            )
        if "search" in self.names:
            rows.append(
                schema(
                    "search",
                    "Search the repo's files for a literal text, or a regular expression "
                    "when `regex` is true; give `path` (a folder, a file or a glob such "
                    "as `*.py`) to narrow it. At most %d matches. " % repo_files.MAX_MATCHES
                    + PREFER % "search",
                    {
                        "pattern": {"type": "string", "description": "Text or expression"},
                        "path": {"type": "string", "description": "Folder, file or glob"},
                        "regex": {"type": "boolean"},
                    },
                    ["pattern"],
                )
            )
        return rows

    def stat(self, event, tool):
        if self.folder is not None:
            result_cache.add_stat(self.folder, event, tool)

    def check(self, arguments, allowed, required):
        if not set(arguments) <= set(allowed) or not set(required) <= set(arguments):
            raise self.refused(
                "Give %s." % " and ".join("`%s`" % name for name in required)
                + (" Optional: %s." % ", ".join("`%s`" % n for n in allowed if n not in required)
                   if len(allowed) > len(required) else "")
            )

    def answer(self, name, arguments):
        """The text answer of one of the three tools; raises ``refused`` with a reason."""
        if name == "recall":
            return self.recall(arguments)
        try:
            if name == "read":
                return self.read(arguments)
            return self.search(arguments)
        except repo_files.Refused as error:
            raise self.refused(str(error)) from None
        except ValueError as error:
            raise self.refused(str(error)) from None

    # recall

    def recall(self, arguments):
        self.check(arguments, ("id", "offset"), ("id",))
        name, offset = arguments["id"], arguments.get("offset", 0)
        if type(offset) is not int or offset < 0:
            raise self.refused("offset must be a whole number from 0.")
        if not isinstance(name, str) or not result_cache.ID.fullmatch(name.strip()):
            raise self.refused("The id is 16 hexadecimal characters, from the reference line.")
        entry = self.cache.get_recall(name.strip())
        if entry is None:
            return NOT_FOUND
        if entry.get("path") and entry.get("file_sha256"):
            if self.repo is None or repo_files.file_hash(self.repo, entry["path"]) != entry["file_sha256"]:
                return CHANGED
        self.stat("recall", "recall")
        text = entry["text"]
        end = offset + MAX_RECALL
        shown = text[offset:end]
        if len(text) <= MAX_RECALL and offset == 0:
            return shown
        footer = "[characters %d-%d of %d" % (offset, offset + len(shown), len(text))
        if end < len(text):
            footer += '; call keeplane_recall with id "%s" and offset %d for the rest' % (name.strip(), end)
        return shown + "\n" + footer + "]"

    # read and search

    def head(self):
        return repo_files.head(self.repo)

    def keep(self, tool, arguments, parts, compute, exact=True, store=None, sources=None):
        """The cached answer for this key, or ``compute()`` stored under it.

        With ``exact`` the key must follow the commit and the working tree's
        changes: if Git can't give them in full, nothing is kept or looked up
        (``read`` is keyed by the file's own content, so it need not). ``store``,
        if given, is asked after computing: when it says no (a search that stopped
        at its limits, a file Git ignores) the answer is given but not kept.

        After a local miss an installed result store is asked (``result_store.fetch``),
        and after a local write it is given the answer (``result_store.send``) with
        ``sources`` (a function giving the labels; Keeplane's own answers have
        ``REPO_SOURCES``). Only for ``read``, ``search`` and the knowledge and
        extension tools, never for recall entries.
        """
        head = self.head()
        if self.cache is None or not self.cache_answers or (exact and (head is None or None in parts)):
            return compute()
        key = result_cache.answer_key(tool, arguments, head or "none", *parts)
        found = self.cache.get_answer(key)
        if found is not None:
            self.stat("hit", tool)
            return found
        store_tool = tool if tool.startswith("kb_") else "keeplane_" + tool
        remote = result_store.fetch(store_tool, key, self.project_id) if self.project_id else None
        if remote is not None:
            self.stat("hit", tool)
            self.write_answer(key, remote["text"])
            return remote["text"]
        text = compute()
        self.stat("miss", tool)
        if store is not None and not store():
            return text
        if self.write_answer(key, text) and self.project_id:
            labels = sources() if sources is not None else list(result_store.REPO_SOURCES)
            result_store.send(store_tool, key, self.project_id, text, labels)
        return text

    def write_answer(self, key, text):
        try:
            self.cache.put_answer(key, text)
        except (OSError, ValueError):
            return False
        return True

    def read(self, arguments):
        self.check(arguments, ("path", "start_line", "end_line"), ("path",))
        start = whole(arguments.get("start_line"), "start_line") or 1
        end = whole(arguments.get("end_line"), "end_line")
        if end is not None and end < start:
            raise self.refused("end_line is before start_line.")
        path = repo_files.resolve(self.repo, arguments["path"])
        data = repo_files.read_bytes(path)
        if repo_files.is_binary(data):
            raise self.refused("That file is binary.")
        rel = repo_files.relative(self.repo, path)
        digest = hashlib.sha256(data).hexdigest()

        def compute():
            text, last, total = repo_files.numbered(data, start, end, MAX_READ)
            if start > total and total:
                return "%s has only %d lines." % (rel, total)
            head = "%s (lines %d-%d of %d)\n" % (rel, start, max(last, start - 1), total)
            tail = ""
            if last < total and (end is None or last < end):
                tail = "\n[more lines follow; call keeplane_read again with start_line %d]" % (last + 1)
            return head + text + tail

        return self.keep(
            "read", {"path": rel, "start_line": start, "end_line": end}, (digest,), compute,
            exact=False, store=lambda: not repo_files.ignored(self.repo, rel),
        )

    def search(self, arguments):
        self.check(arguments, ("pattern", "path", "regex"), ("pattern",))
        regex = arguments.get("regex", False)
        if type(regex) is not bool:
            raise self.refused("regex must be true or false.")
        where = arguments.get("path")
        if where is not None and not isinstance(where, str):
            raise self.refused("path must be text.")
        where = where.strip() if where else None
        pattern = arguments["pattern"]
        repo_files.pattern_for(pattern, regex)  # refused early, before any key
        if where and not any(mark in where for mark in "*?["):
            where = repo_files.relative(self.repo, repo_files.resolve(self.repo, where))
            where = None if where == "." else where
        normal = {"pattern": pattern, "path": where, "regex": regex}

        complete_run = []

        def compute():
            found, more, complete = repo_files.search(self.repo, pattern, regex, where)
            complete_run.append(complete)
            if not found:
                return "search(%s): no match.%s" % (
                    " ".join(pattern.split())[:80],
                    "" if complete else " (The search stopped at its limits.)",
                )
            lines = ["search(%s): %d match%s shown" % (
                " ".join(pattern.split())[:80], len(found), "" if len(found) == 1 else "es")]
            lines += ["%s:%d: %s" % row for row in found]
            if more:
                lines.append("%d more matches not shown; narrow the pattern or the path." % more)
            if not complete:
                lines.append("The search stopped at its limits; narrow it with a path.")
            return "\n".join(lines)

        return self.keep(
            "search", normal, ("", repo_files.change_digest(self.repo)), compute,
            store=lambda: bool(complete_run) and complete_run[-1],
        )

    # the knowledge and extension tools

    def cached(self, name, value, index_path, compute):
        """The text of ``compute()`` for a knowledge or extension tool, kept by commit, index and
        changes. ``compute`` returns ``(text, sources)``."""
        if self.cache is None or not self.cache_answers or self.repo is None:
            return compute()[0]
        index = "no-index"
        if index_path is not None:
            try:
                index = hashlib.sha256(
                    repo_files.read_bytes(str(index_path) + "/manifest.json", 8 * 1024 * 1024)
                ).hexdigest()
            except repo_files.Refused:
                index = "no-index"
        labels = []

        def text_of():
            text, found = compute()
            labels[:] = found
            return text

        return self.keep(
            name,
            {"argument": value},
            (index, repo_files.change_digest(self.repo)),
            text_of,
            sources=lambda: list(labels),
        )
