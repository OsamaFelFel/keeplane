"""The fact index of a repo: its format, the reader and the entry points (Spec 013 K2, K6).

ADR 031 section 2 and 3. The index is a folder of JSON Lines files, one per kind of
fact, sorted, plus ``manifest.json``. It holds no timestamp of its own, so two builds
of one commit give identical bytes. It is built from Git's objects at one commit
without a model (``build_index``, see knowledge_index_build.py) and read, without
Git, by ``Index`` (the five questions of section 3).

This module is the format: ``SCHEMA`` says which fields each kind has, and the
writer, the validator and the fixture all use it. The format only grows by adding
fields or kinds; a reader ignores what it doesn't know.
"""

import json
import os
import re
import stat
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

if __package__:
    from . import knowledge_files, knowledge_map
else:
    import knowledge_files
    import knowledge_map

FORMAT = 2
DEFAULT_LIMIT = 10
MAX_LIMIT = 50
MAX_VALUE = 240  # characters of any text taken from the repo
BUILT_LANGUAGES = ("java", "python")
NOT_BUILT_LANGUAGES = (
    "cpp",
    "csharp",
    "go",
    "javascript",
    "kotlin",
    "php",
    "ruby",
    "rust",
    "scala",
    "typescript",
)
PATH_VALUE = 1024
PATH_FIELDS = ("file", "to_file", "test", "covers", "doc", "a", "b", "declared_in")
ACCESS = ("read", "write", "map")  # map: an entity or model declares its table
ROLES = ("read", "defined")
ROLE_WORDS = ("offer", "call")
INTERFACE_KINDS = ("http", "message", "table")
INTERFACE_ACCESS = ("", "read", "write")  # a table's access; "" for the others

# kind -> (fields, sort key). A field's type is "str", "int", "bool" or a tuple of
# allowed words. Records are written with exactly these fields.
SCHEMA = {
    "uses": (
        {
            "file": "str",
            "part": "str",
            "to_file": "str",
            "to_part": "str",
            "line": "int",
        },
        ("file", "part", "to_file", "to_part", "line"),
    ),
    "entry_points": (
        {
            "kind": (
                "http",
                "main",
                "scheduled",
                "message",
                "servlet",
                "console_script",
            ),
            "name": "str",
            "file": "str",
            "line": "int",
            "handler": "str",
            "declared_in": "str",
        },
        ("kind", "name", "file", "line", "handler"),
    ),
    "tests": (
        {"test": "str", "covers": "str", "why": ("name", "uses")},
        ("covers", "test", "why"),
    ),
    "tables": (
        {"table": "str", "file": "str", "line": "int", "part": "str", "access": ACCESS},
        ("table", "file", "line", "part", "access"),
    ),
    "settings": (
        {
            "key": "str",
            "role": ROLES,
            "file": "str",
            "line": "int",
            "part": "str",
            "prefix": "bool",
        },
        ("key", "role", "file", "line", "part"),
    ),
    # What a system offers to others and what it calls in others (ADR 031 section 8).
    # ``access`` is "read" or "write" for a table and "" for every other kind;
    # ``target`` is who is called (a client's name, a host, a settings key) when the
    # code says so literally, and "" otherwise.
    "interfaces": (
        {
            "role": ROLE_WORDS,
            "kind": INTERFACE_KINDS,
            "name": "str",
            "file": "str",
            "line": "int",
            "part": "str",
            "access": INTERFACE_ACCESS,
            "target": "str",
        },
        ("role", "kind", "name", "file", "line", "part", "access", "target"),
    ),
    # The first comment or docstring line of a named part.
    "comments": (
        {"file": "str", "part": "str", "line": "int", "text": "str"},
        ("file", "part", "line", "text"),
    ),
    "cochange": (
        {"a": "str", "b": "str", "count": "int"},
        ("a", "b"),
    ),
    "last_change": (
        {"file": "str", "commit": "str", "date": "str", "subject": "str"},
        ("file",),
    ),
    "docs": (
        {
            "doc": "str",
            "component": "str",
            "possibly_out_of_date": "bool",
            "via": ("inside", "mention"),
        },
        ("doc", "component"),
    ),
    # Words for `kb_locate` (ADR 031 section 8); see knowledge_terms.py. A file's
    # record has part ""; a docs record has file "" and the component as part.
    "terms": (
        {
            "file": "str",
            "part": "str",
            "line": "int",
            "field": ("names", "comments", "history", "docs"),
            "words": "str",
        },
        ("file", "part", "field", "line"),
    ),
}
KINDS = tuple(SCHEMA)
MANIFEST_FIELDS = ("format", "commit", "tree", "parser", "counts", "interfaces")

# OpenCode expands these anywhere in its settings text, so no text of the repo may
# carry them (ADR 031 section 3). Case-insensitive on purpose.
EXPANSION = re.compile(r"\{\s*(env|file)\s*:", re.IGNORECASE)


class IndexMissing(Exception):
    """The index folder is missing or isn't an index this CLI reads."""


def neutralise(text, limit=MAX_VALUE):
    """Text from the repo made safe for the runtime's settings text, and short.

    Control characters go first, so one inside the sequence can't hide it."""
    text = "".join(c if c >= " " and c != "\x7f" else " " for c in str(text))
    for _ in range(4):
        cleaned = EXPANSION.sub(lambda found: "(" + found.group(1) + ":", text)
        if cleaned == text:
            break
        text = cleaned
    if len(text) > limit:
        text = text[: limit - 1] + "…"
    return text


def neutralise_all(value):
    """``neutralise`` for every string inside a value made of dicts and lists."""
    if isinstance(value, str):
        return neutralise(value, PATH_VALUE)
    if isinstance(value, dict):
        return {neutralise(k): neutralise_all(v) for k, v in value.items()}
    if isinstance(value, list):
        return [neutralise_all(v) for v in value]
    return value


def has_expansion(text):
    return bool(EXPANSION.search(text))


def interface_name(kind, raw):
    """The name of an offer or a call, in one spelling, or None when nothing is left.

    ``http``: the upper-case method, a space and the path with every path variable
    written ``{}`` (Spring and FastAPI ``{id}``, ``{id:[0-9]+}``, Flask ``<int:id>``),
    no query, one slash between segments. ``message``: the topic or queue as written.
    ``table``: the table's name."""
    raw = str(raw).strip()
    if kind != "http":
        return raw or None
    method, _, path = raw.partition(" ")
    if not path:
        method, path = "ANY", raw
    path = re.split(r"[?#]", path, maxsplit=1)[0].strip()
    out, depth = [], 0
    for char in path:
        if char == "{":
            if depth == 0:
                out.append("{}")
            depth += 1
        elif char == "}" and depth:
            depth -= 1
        elif depth == 0:
            out.append(char)
    if depth:  # unbalanced: leave the path as it was written
        out = list(path)
    path = re.sub(r"<[^<>/]*>", "{}", "".join(out))
    path = re.sub(r"/{2,}", "/", path)
    if not path.startswith("/"):
        path = "/" + path
    return "%s %s" % (method.upper(), path)


def default_index_dir(repo):
    """``keeplane/index`` inside the clone's Git folder (``git rev-parse
    --git-common-dir``, so a linked worktree shares its clone's index). Inside the Git
    folder it is never among the files to commit. The manifest's commit says what it
    was built from."""
    done = knowledge_map.git(repo, "rev-parse", "--git-common-dir")
    if done.returncode:
        raise knowledge_map.MapError(
            "This folder isn't in a Git repo. Run the command inside one."
        )
    folder = Path(done.stdout.decode("utf-8", "replace").strip())
    if not folder.is_absolute():
        folder = Path(repo) / folder
    return Path(os.path.realpath(str(folder))) / "keeplane" / "index"


def languages():
    return {"built": list(BUILT_LANGUAGES), "not_built_yet": list(NOT_BUILT_LANGUAGES)}


def sort_key(kind, record):
    return tuple(record[name] for name in SCHEMA[kind][1])


def render(kind, records):
    """The text of one kind's file: unique records, sorted, one JSON object a line."""
    unique = {}
    for record in records:
        unique[json.dumps(record, sort_keys=True, separators=(",", ":"))] = record
    rows = sorted(unique.items(), key=lambda item: sort_key(kind, item[1]) + (item[0],))
    return "".join(line + "\n" for line, _ in rows), len(rows)


def write_index(out_dir, manifest, records):
    """Write ``manifest.json`` and one ``<kind>.jsonl`` file; returns the manifest.

    ``records`` is {kind: [record]}; every record must match SCHEMA. Text of the repo
    is neutralised here, once, for everything that is written.
    """
    files = knowledge_files.Files(out_dir)
    counts = {}
    for kind in KINDS:
        fields = SCHEMA[kind][0]
        clean = []
        for record in records.get(kind, ()):
            row = {}
            for name, type_ in fields.items():
                value = record[name]
                if type_ == "str":
                    value = neutralise(
                        value, PATH_VALUE if name in PATH_FIELDS else MAX_VALUE
                    )
                row[name] = value
            problem = check_record(kind, row)
            if problem:
                raise ValueError("%s: %s" % (kind, problem))
            clean.append(row)
        text, counts[kind] = render(kind, clean)
        files.write(kind + ".jsonl", text)
    manifest = dict(manifest, format=FORMAT, counts=counts)
    files.write(
        "manifest.json",
        json.dumps(manifest, sort_keys=True, indent=2, ensure_ascii=True) + "\n",
    )
    return manifest


def check_record(kind, record):
    """A problem with the record, or None."""
    fields = SCHEMA[kind][0]
    if set(record) != set(fields):
        return "fields %s, expected %s" % (sorted(record), sorted(fields))
    for name, type_ in fields.items():
        value = record[name]
        if type_ == "str":
            ok = isinstance(value, str)
        elif type_ == "int":
            ok = isinstance(value, int) and not isinstance(value, bool) and value >= 0
        elif type_ == "bool":
            ok = isinstance(value, bool)
        else:
            ok = value in type_
        if not ok:
            return "%s has a wrong value: %r" % (name, value)
    return None


def read_text(path):
    """A regular file's text, never through a link; None when it isn't one."""
    try:
        handle = os.open(str(path), os.O_RDONLY | knowledge_files.NOFOLLOW)
    except OSError:
        return None
    with os.fdopen(handle, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            return None
        return stream.read().decode("utf-8", "replace")


def validate_index(path):
    """Every way the folder departs from the format, as sentences ([] when it fits)."""
    problems = []
    text = read_text(Path(path) / "manifest.json")
    if text is None:
        return ["manifest.json is missing"]
    try:
        manifest = json.loads(text)
    except ValueError:
        return ["manifest.json isn't JSON"]
    for name in MANIFEST_FIELDS:
        if name not in manifest:
            problems.append("manifest.json has no %s" % name)
    if manifest.get("format") != FORMAT:
        problems.append("format is %r, expected %d" % (manifest.get("format"), FORMAT))
    if has_expansion(text):
        problems.append("manifest.json carries an expansion sequence")
    for kind in KINDS:
        body = read_text(Path(path) / (kind + ".jsonl"))
        if body is None:
            problems.append("%s.jsonl is missing" % kind)
            continue
        if has_expansion(body):
            problems.append("%s.jsonl carries an expansion sequence" % kind)
        previous, count = None, 0
        for number, line in enumerate(body.splitlines(), 1):
            try:
                record = json.loads(line)
            except ValueError:
                problems.append("%s.jsonl line %d isn't JSON" % (kind, number))
                continue
            problem = check_record(kind, record) if isinstance(record, dict) else "x"
            if problem:
                problems.append("%s.jsonl line %d: %s" % (kind, number, problem))
                continue
            key = sort_key(kind, record) + (line,)
            if previous is not None and key <= previous:
                problems.append(
                    "%s.jsonl line %d is out of order or repeated" % (kind, number)
                )
            previous, count = key, count + 1
        if manifest.get("counts", {}).get(kind) != count:
            problems.append("manifest count of %s is not %d" % (kind, count))
    return problems


def interfaces_output(directory, given=None, as_json=False):
    """What `keeplane knowledge interfaces` prints: the index's offers and calls."""
    path = Path(given).expanduser() if given else default_index_dir(directory)
    try:
        found = Index(path).interfaces()
    except IndexMissing as error:
        raise knowledge_map.MapError(
            "%s Run `keeplane knowledge build` first." % error
        ) from None
    if as_json:
        return json.dumps(found, indent=2, ensure_ascii=True)
    lines = ["Index commit %s" % found["commit"]]
    for role in ("offers", "calls"):
        lines.append("%s: %d" % (role.capitalize(), len(found[role])))
        for row in found[role]:
            lines.append(
                "  %s %s  %s:%d%s%s"
                % (
                    row["kind"],
                    row["name"],
                    row["file"],
                    row["line"],
                    "  " + row["part"] if row["part"] else "",
                    "  to " + row["target"] if row.get("target") else "",
                )
            )
    return "\n".join(lines)


def build_index(repo, commit="HEAD", out_dir=None, parse_log=None):
    """Build the index of ``commit`` into ``out_dir`` (default: the Git folder's own)
    and return its manifest. See knowledge_index_build.py."""
    if __package__:
        from . import knowledge_index_build
    else:
        import knowledge_index_build
    return knowledge_index_build.build(repo, commit, out_dir, parse_log)


@dataclass(frozen=True)
class Match:
    file: str
    line: int
    note: str

    def as_dict(self):
        return {"file": self.file, "line": self.line, "note": self.note}


@dataclass
class Result:
    matches: list
    total: int
    extra: dict = field(default_factory=dict)

    @property
    def more(self):
        return self.total - len(self.matches)

    def as_dict(self):
        return {
            "matches": [m.as_dict() for m in self.matches],
            "total": self.total,
            "more": self.more,
            **self.extra,
        }


def clamp(limit):
    try:
        limit = int(limit)
    except (TypeError, ValueError):
        limit = DEFAULT_LIMIT
    return max(1, min(limit, MAX_LIMIT))


def is_test_path(path):
    parts = PurePosixPath(path).parts
    name = parts[-1] if parts else ""
    return (
        "test" in parts
        or "tests" in parts
        or name.startswith("test_")
        or name.endswith(("Test.java", "Tests.java", "IT.java", "_test.py"))
    )


class Index:
    """Read-only questions over an index folder. It runs no Git and no model."""

    def __init__(self, path):
        self.path = Path(path)
        text = read_text(self.path / "manifest.json")
        if text is None:
            raise IndexMissing("There is no index in %s." % self.path)
        try:
            self.manifest = json.loads(text)
        except ValueError:
            raise IndexMissing(
                "The index manifest in %s is damaged." % self.path
            ) from None
        if not isinstance(self.manifest, dict) or self.manifest.get("format") != FORMAT:
            raise IndexMissing(
                "The index in %s has a format this CLI can't read." % self.path
            )
        self._cache = {}

    @property
    def commit(self):
        return self.manifest.get("commit", "")

    def rows(self, kind):
        """The records of one kind (those that don't fit the schema are left out)."""
        if kind not in self._cache:
            body = read_text(self.path / (kind + ".jsonl")) or ""
            rows = []
            for line in body.splitlines():
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                if isinstance(record, dict) and check_record(kind, record) is None:
                    rows.append(record)
            self._cache[kind] = rows
        return self._cache[kind]

    @staticmethod
    def _answer(scored, limit, extra=None):
        """``scored``: [(rank tuple, Match)]; the best ``limit``, and the total."""
        unique = {}
        for rank, match in scored:
            old = unique.get(match)
            if old is None or rank < old:
                unique[match] = rank
        ordered = sorted(
            unique.items(),
            key=lambda item: (item[1], item[0].file, item[0].line, item[0].note),
        )
        found = [
            Match(neutralise(m.file), m.line, neutralise(m.note))
            for m, _ in ordered[: clamp(limit)]
        ]
        return Result(found, len(ordered), neutralise_all(extra or {}))

    @staticmethod
    def _split(target):
        """(file or None, part, name) from ``path``, ``path:Part``, ``Class`` or ``Class.method``."""
        target = str(target).strip().replace("\\", "/")
        while target.startswith("./"):
            target = target[2:]
        file, part = None, ""
        for mark in (":", "#"):
            head, found, tail = target.rpartition(mark)
            if found and "/" not in tail and not tail.isdigit() and head:
                target, part = head, tail
                break
            if found and tail.isdigit() and head:
                target = head
        if "/" in target or target.endswith((".java", ".py", ".xml")):
            file = target
        return file, part, target

    def uses(self, target, limit=DEFAULT_LIMIT):
        """What uses a file or a named part: the code that refers to it."""
        file, part, name = self._split(target)
        scored = []
        for row in self.rows("uses"):
            rank = None
            if file is not None:
                if row["to_file"] == file:
                    if part:
                        if row["to_part"] == part:
                            rank = 0
                        elif row["to_part"].startswith(part + "."):
                            rank = 1
                    else:
                        stem = PurePosixPath(file).stem
                        rank = 0 if row["to_part"] in ("", stem) else 1
            else:
                to = row["to_part"]
                if to == name:
                    rank = 0
                elif to.startswith(name + "."):
                    rank = 1
                elif to.endswith("." + name):
                    rank = 2
                elif not to and PurePosixPath(row["to_file"]).stem == name:
                    rank = 1
            if rank is not None:
                who = row["part"] or row["file"]
                what = row["to_part"] or row["to_file"]
                scored.append(
                    (
                        (rank, is_test_path(row["file"])),
                        Match(row["file"], row["line"], "%s uses %s" % (who, what)),
                    )
                )
        return self._answer(scored, limit)

    def entry_points(self, query, limit=DEFAULT_LIMIT):
        """Where something starts, and the code that handles it."""
        words = [w for w in re.split(r"\s+", str(query).lower().strip()) if w]
        scored = []
        scored += self._interface_matches(words)
        for row in self.rows("entry_points"):
            name = row["name"].lower()
            other = " ".join((row["kind"], row["handler"], row["file"])).lower()
            if words and not all(w in name or w in other for w in words):
                continue
            phrase = " ".join(words)
            if phrase and name == phrase:
                rank = 0
            elif words and all(w in name for w in words):
                rank = 1
            else:
                rank = 2
            note = "%s %s%s" % (
                row["kind"],
                row["name"],
                " handled by " + row["handler"] if row["handler"] else "",
            )
            if row["declared_in"]:
                note += " (declared in %s)" % row["declared_in"]
            scored.append(
                (
                    (rank, is_test_path(row["file"])),
                    Match(row["file"], row["line"], note),
                )
            )
        return self._answer(scored, limit)

    def _interface_matches(self, words):
        """Offers an entry point does not already show (a topic listened on in Python,
        say) and the calls that reach them, for ``entry_points``."""
        covered = {(row["file"], row["line"]) for row in self.rows("entry_points")}
        scored = []
        for row in self.rows("interfaces"):
            role = row["role"] + "s"
            if row["kind"] == "table":
                continue
            if role == "offers" and (row["file"], row["line"]) in covered:
                continue
            if (
                role == "calls" and not words
            ):  # a call is not a place where things start
                continue
            name = row["name"].lower()
            other = " ".join((row["kind"], role, row["part"], row["file"])).lower()
            if words and not all(w in name or w in other for w in words):
                continue
            phrase = " ".join(words)
            if phrase and name == phrase:
                rank = 0
            elif words and all(w in name for w in words):
                rank = 1
            else:
                rank = 2
            where = " in " + row["part"] if row["part"] else ""
            note = "%s %s %s%s%s" % (
                role,
                row["kind"],
                row["name"],
                " to " + row["target"] if row["target"] else "",
                where,
            )
            scored.append(
                (
                    (rank + (3 if role == "calls" else 0), is_test_path(row["file"])),
                    Match(row["file"], row["line"], note),
                )
            )
        return scored

    def _touching(self, wanted):
        """What offers or calls a named route or topic, for ``touches``."""
        forms = {wanted}
        if wanted.startswith("/"):
            forms.add(wanted.split(" ", 1)[0])
        if wanted.startswith(("/", "get ", "post ", "put ", "delete ", "patch ")):
            made = interface_name("http", wanted.upper() if " " in wanted else wanted)
            forms.add(made.lower())
            forms.add(made.split(" ", 1)[1].lower())
        scored = []
        for row in self.rows("interfaces"):
            role = row["role"] + "s"
            if row["kind"] == "table":
                continue
            name = row["name"].lower()
            path = name.split(" ", 1)[-1] if row["kind"] == "http" else name
            if name not in forms and path not in forms:
                continue
            where = " in " + row["part"] if row["part"] else ""
            scored.append(
                (
                    (0, is_test_path(row["file"]), 6 + (role == "calls")),
                    Match(
                        row["file"],
                        row["line"],
                        "%s %s %s%s%s"
                        % (
                            role,
                            row["kind"],
                            row["name"],
                            " to " + row["target"] if row["target"] else "",
                            where,
                        ),
                    ),
                )
            )
        return scored

    def interfaces(self):
        """What the system offers and calls, in one stable shape (the export)."""

        def shape(row):
            out = {name: row[name] for name in ("kind", "name", "file", "line", "part")}
            if row["kind"] == "table":
                out["access"] = row["access"]
            if row["target"]:
                out["target"] = row["target"]
            return out

        def ordered(role):
            rows = sorted(
                (r for r in self.rows("interfaces") if r["role"] == role),
                key=lambda r: sort_key("interfaces", r),
            )
            return [neutralise_all(shape(row)) for row in rows]

        return {
            "format": self.manifest.get("format"),
            "commit": neutralise(self.commit),
            "offers": ordered("offer"),
            "calls": ordered("call"),
        }

    def tests_for(self, path, limit=DEFAULT_LIMIT):
        """Which tests cover a file."""
        file, _, name = self._split(path)
        scored = []
        for row in self.rows("tests"):
            hit = (
                row["covers"] == file
                if file
                else PurePosixPath(row["covers"]).stem == name
            )
            if hit:
                how = {"name": "test named after it", "uses": "test that uses it"}[
                    row["why"]
                ]
                scored.append(
                    ((0 if row["why"] == "name" else 1,), Match(row["test"], 0, how))
                )
        return self._answer(scored, limit)

    def touches(self, name, limit=DEFAULT_LIMIT):
        """What reads or writes a table, or reads a setting."""
        wanted = str(name).strip().lower()
        short = wanted.rsplit(".", 1)[-1]
        scored = []
        order = {"write": 0, "read": 1, "map": 2}
        for row in self.rows("tables"):
            table = row["table"].lower()
            if table == wanted or table.rsplit(".", 1)[-1] == short:
                verb = {"write": "writes", "read": "reads", "map": "maps"}[
                    row["access"]
                ]
                where = " in " + row["part"] if row["part"] else ""
                scored.append(
                    (
                        (0, is_test_path(row["file"]), order[row["access"]]),
                        Match(
                            row["file"],
                            row["line"],
                            "%s table %s%s" % (verb, row["table"], where),
                        ),
                    )
                )
        for row in self.rows("settings"):
            key = row["key"].lower()
            exact = key == wanted
            related = key.startswith(wanted + ".") or wanted.startswith(key + ".")
            if not (exact or related):
                continue
            verb = "reads" if row["role"] == "read" else "defines"
            what = "setting " + row["key"] + (" (prefix)" if row["prefix"] else "")
            where = " in " + row["part"] if row["part"] else ""
            scored.append(
                (
                    (
                        0 if exact else 1,
                        is_test_path(row["file"]),
                        4 + (row["role"] != "read"),
                    ),
                    Match(row["file"], row["line"], "%s %s%s" % (verb, what, where)),
                )
            )
        scored += self._touching(wanted)
        return self._answer(scored, limit)

    def locate(self, text, limit=DEFAULT_LIMIT):
        """The named parts (or files without any) that best match a requirement's
        words, ranked (see knowledge_terms.py); None when the index has no term table."""
        if "terms" not in (self.manifest.get("counts") or {}):
            return None
        if "table" not in self._cache:
            if __package__:
                from . import knowledge_terms
            else:
                import knowledge_terms
            self._cache["table"] = knowledge_terms.Table(self.rows("terms"))
        found, total, query = self._cache["table"].locate(text, clamp(limit))
        matches = [
            Match(
                neutralise(file),
                line,
                neutralise("%s matched %s" % (part or "file", ", ".join(fields))),
            )
            for file, part, line, fields in found
        ]
        return Result(matches, total, {"query": query})

    def changes_with(self, path, limit=DEFAULT_LIMIT):
        """What changes together with a file, and each file's last change."""
        file = self._split(path)[2]
        last = {row["file"]: row for row in self.rows("last_change")}
        scored = []
        for row in self.rows("cochange"):
            if file not in (row["a"], row["b"]):
                continue
            other = row["b"] if row["a"] == file else row["a"]
            note = "changed together %d times" % row["count"]
            change = last.get(other)
            if change:
                note += "; last change %s %s" % (change["date"][:10], change["subject"])
            scored.append(((-row["count"],), Match(other, 0, note)))
        own = last.get(file)
        extra = {"last_change": own} if own else {}
        return self._answer(scored, limit, extra)
