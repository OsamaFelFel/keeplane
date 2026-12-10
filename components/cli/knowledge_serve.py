"""A read-only Model Context Protocol server for one repo's knowledge base.

Spec 013 K3, ADR 031 section 4. It speaks JSON-RPC 2.0 over standard input and
output, one message per line, which is how the coding runtime (OpenCode 2.0.27)
talks to a local MCP server: `initialize`, `notifications/initialized`,
`tools/list`, `tools/call`. Standard library only, no sockets, no processes,
nothing written anywhere. Every file is opened below the knowledge base's own
folder, one name at a time, never through a symbolic link, so nothing outside
the knowledge base can be read; every answer has a size cap.

Layout it reads (ADR 031 section 2): README.md, sources.md, map.md, rules.md,
components/<name>.md, flows/<name>.md. backtest/ and state.json are never
read; state.json only has to exist (a knowledge base has README.md and state.json).
"""

import json
import os
import re
import stat
import sys
from pathlib import Path

SERVER_NAME = "keeplane-knowledge"
SERVER_VERSION = "1"
# The newest protocol the runtime sends comes first; a client that asks for
# another listed version gets it back, any other gets the newest.
PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")

NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
MAX_LINE = 1024 * 1024  # one incoming message
MAX_FILE = 512 * 1024  # one knowledge file read
MAX_OUTPUT = 20000  # characters in one tool answer (about 5k tokens)
MAX_QUERY = 200
MAX_MATCHES = 20
MAX_MATCH_LINE = 200
MAX_FILES = 500  # files a search looks at
MAX_NAMES = 50  # names listed in a "no such name" answer
TOP_FILES = ("README.md", "sources.md", "map.md", "rules.md")
# backtest/ and state.json are never served, by any tool (ADR 031 amendment).
FOLDERS = ("components", "flows")

TOOLS = (
    {
        "name": "knowledge_overview",
        "description": "The overview of this repo's knowledge base: what the system is, "
        "its components and its flows. Start here.",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
    {
        "name": "knowledge_component",
        "description": "The written summary of one component, with that component's "
        "section of the code map (its files and what they define).",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["name"],
            "properties": {
                "name": {
                    "type": "string",
                    "description": "A component name from the overview",
                }
            },
        },
    },
    {
        "name": "knowledge_flow",
        "description": "One main flow through the system, step by step.",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["name"],
            "properties": {
                "name": {
                    "type": "string",
                    "description": "A flow name from the overview",
                }
            },
        },
    },
    {
        "name": "knowledge_search",
        "description": "Plain case-insensitive text search over the knowledge base's "
        "Markdown files. Returns at most %d matching lines." % MAX_MATCHES,
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["text"],
            "properties": {
                "text": {
                    "type": "string",
                    "description": "Text to look for (not a pattern)",
                }
            },
        },
    },
)
for _tool in TOOLS:
    _tool["annotations"] = {
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    }


class Refused(Exception):
    """A tool answer that is an error the model can read and act on."""


class Base:
    """The knowledge base folder, opened only through directory descriptors."""

    def __init__(self, path):
        # The folder is opened once, here; everything later is read below this
        # descriptor, so swapping the folder for a link afterwards changes nothing.
        resolved = Path(path).expanduser().resolve(strict=True)
        try:
            self.fd = os.open(
                resolved, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
            )
        except OSError:
            raise ValueError("The knowledge base must be a folder.") from None
        for name in ("README.md", "state.json"):
            try:
                regular = stat.S_ISREG(
                    os.stat(name, dir_fd=self.fd, follow_symlinks=False).st_mode
                )
            except OSError:
                regular = False
            if not regular:
                os.close(self.fd)
                raise ValueError("This folder is not a knowledge base (no %s)." % name)

    def close(self):
        os.close(self.fd)

    def _open(self, parts, directory):
        """A descriptor for the entry below the base; no link is ever followed."""
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC
        current = os.dup(self.fd)
        try:
            for index, part in enumerate(parts):
                last = index == len(parts) - 1
                if part in ("", ".", "..") or "/" in part or "\0" in part:
                    raise OSError("outside the knowledge base")
                kind = (
                    os.O_DIRECTORY | os.O_NONBLOCK
                    if not last or directory
                    else os.O_NONBLOCK
                )
                following = os.open(part, flags | kind, dir_fd=current)
                os.close(current)
                current = following
            descriptor, current = current, None
            return descriptor
        finally:
            if current is not None:
                os.close(current)

    def read(self, *parts):
        """The text of one regular file below the base, at most MAX_FILE bytes."""
        try:
            descriptor = self._open(parts, False)
        except OSError:
            return None
        with os.fdopen(descriptor, "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                return None
            raw = stream.read(MAX_FILE + 1)
        text = raw[:MAX_FILE].decode("utf-8", errors="replace")
        return text + "\n[file cut here]" if len(raw) > MAX_FILE else text

    def names(self, folder):
        """The names of the Markdown files directly in one of the folders."""
        try:
            descriptor = self._open((folder,), True)
        except OSError:
            return []
        try:
            found = []
            with os.scandir(descriptor) as entries:
                for entry in entries:
                    if (
                        entry.name.endswith(".md")
                        and not entry.is_symlink()
                        and entry.is_file(follow_symlinks=False)
                        and NAME.fullmatch(entry.name[:-3])
                    ):
                        found.append(entry.name[:-3])
            return sorted(found)
        except OSError:
            return []
        finally:
            os.close(descriptor)


def cut(text, limit=MAX_OUTPUT):
    if len(text) <= limit:
        return text
    return text[:limit].rstrip() + "\n[answer cut at %d characters]" % limit


def heading_section(text, name):
    """The part of a Markdown file under the heading that is exactly `name`."""
    lines, start, level = text.splitlines(), None, 0
    for index, line in enumerate(lines):
        match = re.match(r"(#{1,6})\s+(.*?)\s*#*\s*$", line)
        if not match:
            continue
        if start is not None and len(match.group(1)) <= level:
            return "\n".join(lines[start:index]).strip()
        if start is None and match.group(2).strip("` ").lower() == name:
            start, level = index, len(match.group(1))
    return None if start is None else "\n".join(lines[start:]).strip()


def known(base, folder, name):
    """A file's text, or a refusal that lists the names that do exist."""
    if not isinstance(name, str) or not NAME.fullmatch(name):
        raise Refused(
            "A name is lower-case letters, digits and hyphens, for example "
            "one listed in the overview."
        )
    text = base.read(folder, name + ".md")
    if text is None:
        available = base.names(folder)
        listed = ", ".join(available[:MAX_NAMES]) or "none"
        raise Refused("No %s named %s. Available: %s." % (folder[:-1], name, listed))
    return text


def overview(base, _):
    text = base.read("README.md")
    if text is None:
        raise Refused("This knowledge base has no README.md.")
    return cut(text)


def component(base, arguments):
    name = arguments.get("name")
    text = known(base, "components", name)
    answer = text.strip()
    code_map = base.read("map.md")
    section = None if code_map is None else heading_section(code_map, name)
    answer += "\n\n## Code map\n\n" + (
        section if section else "map.md has no section for this component."
    )
    return cut(answer)


def flow(base, arguments):
    return cut(known(base, "flows", arguments.get("name")))


def search(base, arguments):
    text = arguments.get("text")
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_QUERY:
        raise Refused("Give some text to look for, at most %d characters." % MAX_QUERY)
    wanted = text.strip().lower()
    files = list(TOP_FILES)
    for folder in FOLDERS:
        files += [folder + "/" + name + ".md" for name in base.names(folder)]
    rows, scanned = [], 0
    for path in files[:MAX_FILES]:
        content = base.read(*path.split("/"))
        if content is None:
            continue
        scanned += 1
        for number, line in enumerate(content.splitlines(), 1):
            if wanted in line.lower():
                shown = line.strip()
                if len(shown) > MAX_MATCH_LINE:
                    shown = shown[:MAX_MATCH_LINE] + "..."
                rows.append("%s:%d: %s" % (path, number, shown))
                if len(rows) >= MAX_MATCHES:
                    return cut(
                        "\n".join(rows) + "\n[stopped at %d matches]" % MAX_MATCHES
                    )
    return (
        cut("\n".join(rows))
        if rows
        else "No match for %r in %d files." % (wanted, scanned)
    )


HANDLERS = {
    "knowledge_overview": overview,
    "knowledge_component": component,
    "knowledge_flow": flow,
    "knowledge_search": search,
}


def call(base, params):
    name, arguments = params.get("name"), params.get("arguments", {})
    if name not in HANDLERS or not isinstance(arguments, dict):
        raise KeyError(name)
    try:
        return {
            "content": [{"type": "text", "text": HANDLERS[name](base, arguments)}],
            "isError": False,
        }
    except Refused as refusal:
        return {"content": [{"type": "text", "text": str(refusal)}], "isError": True}


def answer(base, request):
    """The response to one request, or None when it was a notification."""
    if (
        not isinstance(request, dict)
        or request.get("jsonrpc") != "2.0"
        or not isinstance(request.get("method"), str)
    ):
        return {
            "jsonrpc": "2.0",
            "id": None,
            "error": {"code": -32600, "message": "Invalid request"},
        }
    if "id" not in request:
        return None
    ident, method = request["id"], request["method"]
    params = request.get("params") or {}
    if (
        not isinstance(ident, (int, str))
        or isinstance(ident, bool)
        or not isinstance(params, dict)
    ):
        return {
            "jsonrpc": "2.0",
            "id": None,
            "error": {"code": -32600, "message": "Invalid request"},
        }
    if method == "initialize":
        asked = params.get("protocolVersion")
        result = {
            "protocolVersion": asked if asked in PROTOCOLS else PROTOCOLS[0],
            "capabilities": {"tools": {}},
            "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
        }
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": list(TOOLS)}
    elif method == "tools/call":
        try:
            result = call(base, params)
        except KeyError:
            return {
                "jsonrpc": "2.0",
                "id": ident,
                "error": {"code": -32602, "message": "Unknown tool or bad arguments"},
            }
    else:
        return {
            "jsonrpc": "2.0",
            "id": ident,
            "error": {"code": -32601, "message": "Method not found"},
        }
    return {"jsonrpc": "2.0", "id": ident, "result": result}


def lines(stream):
    """Each incoming line, or None for one longer than MAX_LINE (rest skipped)."""
    while True:
        raw = stream.readline(MAX_LINE + 1)
        if not raw:
            return
        if len(raw) > MAX_LINE and not raw.endswith(b"\n"):
            while raw and not raw.endswith(b"\n"):
                raw = stream.readline(MAX_LINE)
            yield None
            continue
        yield raw


def serve(knowledge, source=None, sink=None):
    """Answer requests until the input ends. Returns 0."""
    base = Base(knowledge)
    source = source if source is not None else sys.stdin.buffer
    sink = sink if sink is not None else sys.stdout.buffer
    try:
        return talk_on(base, source, sink)
    finally:
        base.close()


def talk_on(base, source, sink):
    for raw in lines(source):
        if raw is None:
            response = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32600, "message": "Message too long"},
            }
        elif not raw.strip():
            continue
        else:
            try:
                response = answer(base, json.loads(raw.decode("utf-8")))
            except (ValueError, RecursionError):
                response = {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32700, "message": "Parse error"},
                }
        if response is not None:
            sink.write((json.dumps(response) + "\n").encode("utf-8"))
            sink.flush()
    return 0


def run(args):
    """The `keeplane knowledge serve` command: `args.knowledge` is the folder."""
    return main(args.knowledge)


def main(knowledge):
    try:
        return serve(knowledge)
    except BrokenPipeError:
        return 0
    except (OSError, ValueError) as error:
        print("Cannot serve the knowledge base: %s" % error, file=sys.stderr)
        return 1
