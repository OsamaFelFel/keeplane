"""Build the fact index of a repo at one commit (Spec 013 K2, K6; ADR 031 section 2).

No model and no network. The files are read from Git's objects at the commit
(``knowledge_map.tracked`` and ``knowledge_map.blobs``: links, submodules, odd paths
and secret files are left out, nothing is fetched); each file's own facts depend only
on its text and are cached under ``<out_dir>/blobs/<parser version>/<blob id>.json``,
so a rebuild parses only blobs it has not seen. The links between files, the tests,
the documents and the history are put together every time from those facts. Two
builds of one commit write identical files.
"""

import json
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

if __package__:
    from . import (
        knowledge_config,
        knowledge_files,
        knowledge_history,
        knowledge_index as ki,
        knowledge_java,
        knowledge_map,
        knowledge_python,
        knowledge_terms,
    )
else:
    import knowledge_config
    import knowledge_files
    import knowledge_history
    import knowledge_index as ki
    import knowledge_java
    import knowledge_map
    import knowledge_python
    import knowledge_terms

PARSER_VERSION = "p2"
CHUNK = 300
EXTENSIONS = {
    ".java": "java",
    ".py": "python",
    ".xml": "xml",
    ".properties": "props",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".md": "doc",
    ".rst": "doc",
    ".adoc": "doc",
}
CONFIG_NAMES = {"pyproject.toml": "pyconfig", "setup.cfg": "pyconfig"}
COVERED = ("java", "python", "xml", "props", "yaml", "doc", "pyconfig")
JAVA_TEST = re.compile(r"^(Test.+|.+(Test|Tests|IT|ITCase|TestCase))\.java$")
JAVA_SUFFIX = re.compile(r"(TestCase|ITCase|Tests|Test|IT)$")
PY_TEST = re.compile(r"^(test_.+|.+_test)\.py$")
REF = re.compile(r"<ref:([^>]*)>")
COVER_CAP = 20
DOC_COMPONENTS = 12


def language(path):
    name = PurePosixPath(path).name
    if name in CONFIG_NAMES:
        return CONFIG_NAMES[name]
    return EXTENSIONS.get(PurePosixPath(path).suffix.lower())


def parse(lang, text, path):
    """The path-independent facts of one file's text."""
    if lang == "java":
        facts = knowledge_java.java_facts(text)
    elif lang == "python":
        facts = knowledge_python.python_facts(text)
    elif lang == "xml":
        facts = knowledge_config.xml_facts(text)
    elif lang == "props":
        facts = {
            "lang": "props",
            "status": "ok",
            "keys": knowledge_config.properties_keys(text),
        }
    elif lang == "yaml":
        keys = [] if "{{" in text else knowledge_config.yaml_keys(text)
        facts = {"lang": "yaml", "status": "ok", "keys": keys}
    elif lang == "doc":
        facts = knowledge_config.doc_facts(text)
    else:
        facts = knowledge_config.python_scripts(text, PurePosixPath(path).name)
    return json.loads(json.dumps(facts))


LAST_EPOCH = 253402300799  # 9999-12-31T23:59:59Z


def timestamp(epoch):
    """An ISO date in UTC; a time Git allows but a date can't hold is clamped."""
    epoch = max(0, min(int(epoch), LAST_EPOCH))
    return datetime.fromtimestamp(epoch, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def is_test_named(path):
    name = PurePosixPath(path).name
    return bool(JAVA_TEST.match(name) or PY_TEST.match(name))


def is_test_file(path):
    return ki.is_test_path(path) or is_test_named(path)


def cache_lang(path, lang):
    """What a file's facts depend on besides its content: its language and, for the
    build configuration files, which one it is."""
    return "pyconfig-" + PurePosixPath(path).name if lang == "pyconfig" else lang


def cache_file(version, blob, key):
    return "blobs/%s/%s-%s.json" % (version, blob, key)


def _list(value):
    return isinstance(value, list)


def _interfaces_ok(value):
    return _list(value) and all(
        isinstance(r, dict)
        and r.get("role") in ("offer", "call")
        and r.get("kind") in ("http", "message")
        and isinstance(r.get("name"), str)
        and isinstance(r.get("line"), int)
        and isinstance(r.get("part"), str)
        and isinstance(r.get("target"), str)
        for r in value
    )


def _comments_ok(value):
    return _list(value) and all(
        isinstance(r, dict)
        and isinstance(r.get("part"), str)
        and isinstance(r.get("line"), int)
        and isinstance(r.get("text"), str)
        for r in value
    )


def _count_ok(value):
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


SHAPES = {
    "java": {
        "package": lambda v: isinstance(v, str),
        "imports": lambda v: (
            _list(v)
            and all(
                _list(r)
                and len(r) == 2
                and isinstance(r[0], str)
                and isinstance(r[1], int)
                for r in v
            )
        ),
        "types": lambda v: (
            _list(v)
            and all(
                isinstance(r, dict)
                and isinstance(r.get("name"), str)
                and isinstance(r.get("line"), int)
                and r.get("kind") in ("type", "method")
                for r in v
            )
        ),
        "refs": lambda v: (
            _list(v)
            and all(
                _list(r)
                and len(r) == 4
                and all(isinstance(x, str) for x in r[:3])
                and isinstance(r[3], int)
                for r in v
            )
        ),
        "entries": lambda v: (
            _list(v)
            and all(
                isinstance(r, dict)
                and isinstance(r.get("kind"), str)
                and isinstance(r.get("name"), str)
                and isinstance(r.get("line"), int)
                and isinstance(r.get("handler"), str)
                for r in v
            )
        ),
        "tables": lambda v: (
            _list(v)
            and all(
                isinstance(r, dict)
                and isinstance(r.get("table"), str)
                and isinstance(r.get("line"), int)
                and isinstance(r.get("part"), str)
                and r.get("access") in ki.ACCESS
                for r in v
            )
        ),
        "settings": lambda v: (
            _list(v)
            and all(
                isinstance(r, dict)
                and isinstance(r.get("key"), str)
                and isinstance(r.get("line"), int)
                and isinstance(r.get("part"), str)
                and isinstance(r.get("prefix"), bool)
                for r in v
            )
        ),
        "consts": lambda v: (
            _list(v)
            and all(
                _list(r) and len(r) == 2 and all(isinstance(x, str) for x in r)
                for r in v
            )
        ),
        "interfaces": _interfaces_ok,
        "dynamic": _count_ok,
        "comments": _comments_ok,
    },
    "python": {
        "imports": lambda v: (
            _list(v)
            and all(
                isinstance(r, dict)
                and isinstance(r.get("module"), str)
                and isinstance(r.get("name"), str)
                and isinstance(r.get("asname"), str)
                and isinstance(r.get("level"), int)
                and isinstance(r.get("line"), int)
                for r in v
            )
        ),
        "defs": lambda v: (
            isinstance(v, dict) and all(isinstance(x, int) for x in v.values())
        ),
        "refs": lambda v: (
            _list(v)
            and all(
                _list(r)
                and len(r) == 3
                and isinstance(r[0], str)
                and _list(r[1])
                and r[1]
                and all(isinstance(x, str) for x in r[1])
                and isinstance(r[2], int)
                for r in v
            )
        ),
        "entries": lambda v: (
            _list(v)
            and all(
                isinstance(r, dict)
                and isinstance(r.get("kind"), str)
                and isinstance(r.get("name"), str)
                and isinstance(r.get("line"), int)
                and isinstance(r.get("handler"), str)
                for r in v
            )
        ),
        "tables": lambda v: (
            _list(v)
            and all(
                isinstance(r, dict)
                and isinstance(r.get("table"), str)
                and isinstance(r.get("line"), int)
                and isinstance(r.get("part"), str)
                and r.get("access") in ki.ACCESS
                for r in v
            )
        ),
        "settings": lambda v: (
            _list(v)
            and all(
                isinstance(r, dict)
                and isinstance(r.get("key"), str)
                and isinstance(r.get("line"), int)
                and isinstance(r.get("part"), str)
                and isinstance(r.get("prefix"), bool)
                for r in v
            )
        ),
        "interfaces": _interfaces_ok,
        "dynamic": _count_ok,
        "comments": _comments_ok,
    },
    "xml": {
        "classes": lambda v: (
            _list(v)
            and all(
                _list(r)
                and len(r) == 3
                and isinstance(r[0], str)
                and isinstance(r[1], int)
                and isinstance(r[2], str)
                for r in v
            )
        ),
        "tables": lambda v: (
            _list(v)
            and all(
                isinstance(r, dict)
                and isinstance(r.get("table"), str)
                and isinstance(r.get("line"), int)
                and isinstance(r.get("part"), str)
                and r.get("access") in ki.ACCESS
                for r in v
            )
        ),
        "listeners": lambda v: (
            _list(v)
            and all(
                isinstance(r, dict)
                and isinstance(r.get("name"), str)
                and isinstance(r.get("line"), int)
                and isinstance(r.get("part"), str)
                for r in v
            )
        ),
        "dynamic": _count_ok,
        "servlets": lambda v: (
            _list(v)
            and all(
                isinstance(r, dict)
                and isinstance(r.get("class"), str)
                and isinstance(r.get("name"), str)
                and isinstance(r.get("line"), int)
                for r in v
            )
        ),
    },
    "props": {
        "keys": lambda v: (
            _list(v)
            and all(
                _list(r)
                and len(r) == 2
                and isinstance(r[0], str)
                and isinstance(r[1], int)
                for r in v
            )
        )
    },
    "yaml": {
        "keys": lambda v: (
            _list(v)
            and all(
                _list(r)
                and len(r) == 2
                and isinstance(r[0], str)
                and isinstance(r[1], int)
                for r in v
            )
        )
    },
    "doc": {"tokens": lambda v: _list(v) and all(isinstance(x, str) for x in v)},
    "pyconfig": {
        "scripts": lambda v: (
            _list(v)
            and all(
                _list(r)
                and len(r) == 4
                and all(isinstance(x, str) for x in r[:3])
                and isinstance(r[3], int)
                for r in v
            )
        )
    },
}


def valid_facts(lang, found):
    """Whether a cached entry has the shape ``parse`` makes (anything else is parsed
    again: the cache folder is only a file on disk)."""
    if not isinstance(found, dict) or found.get("lang") != lang:
        return False
    if "skip" in found:
        return found["skip"] in ("secret", "binary")
    if found.get("status") not in ("ok", "partial"):
        return False
    return all(
        name in found and check(found[name]) for name, check in SHAPES[lang].items()
    )


def collect(repo, rows, cache, version, parse_log):
    """{path: facts, or {"skip": reason}} for the files worth reading; parses only
    blobs that are not in the cache."""
    facts, missing = {}, []
    for path, blob, size, lang in rows:
        if knowledge_map.secret_named(path):
            facts[path] = {"skip": "secret"}
        elif size is None:
            facts[path] = {"skip": "unavailable"}
        elif size > knowledge_map.MAX_FILE_BYTES:
            facts[path] = {"skip": "large"}
        else:
            key = cache_lang(path, lang)
            text = cache.read(cache_file(version, blob, key))
            found = None
            if text:
                try:
                    found = json.loads(text)
                except ValueError:
                    found = None
            if valid_facts(lang, found):
                facts[path] = found
            else:
                missing.append((path, blob, size, lang, key))
    by_blob = {}
    for item in missing:
        by_blob.setdefault(item[1], {}).setdefault(item[4], []).append(item)
    ids = sorted(by_blob)
    for start in range(0, len(ids), CHUNK):
        chunk = ids[start : start + CHUNK]
        data = knowledge_map.blobs(repo, chunk)
        for blob in chunk:
            for key, group in sorted(by_blob[blob].items()):
                path, _, size, lang, _ = group[0]
                loaded = knowledge_map.load(path, blob, size, data.get(blob))
                if loaded.status == knowledge_map.READ:
                    result = parse(lang, loaded.text, path)
                    if parse_log is not None:
                        parse_log.append(path)
                    cache.write(
                        cache_file(version, blob, key),
                        json.dumps(result, sort_keys=True),
                    )
                else:
                    reason = {
                        knowledge_map.SECRET: "secret",
                        knowledge_map.BINARY: "binary",
                        knowledge_map.LARGE: "large",
                    }.get(loaded.status, "unavailable")
                    result = {"lang": lang, "skip": reason}
                    if reason in ("secret", "binary"):
                        cache.write(
                            cache_file(version, blob, key),
                            json.dumps(result, sort_keys=True),
                        )
                for item in group:
                    facts[item[0]] = result
    return facts


class Assembly:
    """The index's records, put together from the facts of every file."""

    def __init__(self, files, facts, history):
        self.files = files  # {path: lang or None}
        self.facts = facts
        self.records = {kind: [] for kind in ki.KINDS}
        self.uses_seen = set()
        self._of = {}
        self.last, self.pairs = history
        self.not_literal = 0

    def good(self, path):
        found = self.facts.get(path)
        return found if found and "skip" not in found else None

    def of(self, lang):
        if lang not in self._of:
            self._of[lang] = sorted(
                p for p, f in self.files.items() if f == lang and self.good(p)
            )
        return self._of[lang]

    def add_use(self, path, part, target, to_part, line):
        if not target or target == path:
            return
        key = (path, part, target, to_part)
        if key in self.uses_seen:
            return
        self.uses_seen.add(key)
        self.records["uses"].append(
            {
                "file": path,
                "part": part,
                "to_file": target,
                "to_part": to_part,
                "line": line,
            }
        )

    # --- Java and XML --------------------------------------------------
    def java(self):
        records = self.records
        fqns, simple = {}, {}
        constants = {}
        for path in self.of("java"):
            facts = self.facts[path]
            package = facts["package"]
            for item in facts["types"]:
                if item["kind"] != "type":
                    continue
                fqn = (package + "." if package else "") + item["name"]
                fqns.setdefault(fqn, (path, item["line"], item["name"]))
                simple.setdefault(item["name"].split(".")[-1], []).append(path)
            for key, value in facts["consts"]:
                owner, _, name = key.rpartition(".")
                pair = (owner.split(".")[-1], name)
                constants[pair] = value if constants.get(pair, value) == value else None
        by_name = {}
        for (owner, name), value in constants.items():
            if value is not None:
                by_name.setdefault(name, []).append((owner, value))
        self.fqns, self.simple = fqns, simple

        def fill(text, path):
            def one(match):
                parts = match.group(1).split(".")
                key = (parts[-2], parts[-1]) if len(parts) > 1 else None
                value = constants.get(key) if key else None
                if value is None and len(parts) == 1:
                    for (owner, name), val in constants.items():
                        if (
                            name == parts[0]
                            and val is not None
                            and owner in own_owner(path)
                        ):
                            return val
                return value if value is not None else "<%s>" % match.group(1)

            return re.sub(r"(?<!:)/{2,}", "/", REF.sub(one, text))

        self.fill = fill

        def own_owner(path):
            return {t["name"].split(".")[0] for t in self.facts[path]["types"]}

        for path in self.of("java"):
            facts = self.facts[path]
            package = facts["package"]
            explicit, wild = {}, []
            for text, line in facts["imports"]:
                if text.startswith("static "):
                    cls = text[7:].rpartition(".")[0]
                    target = fqns.get(cls)
                    if target:
                        self.add_use(path, "", target[0], target[2], line)
                elif text.endswith(".*"):
                    wild.append(text[:-2])
                else:
                    explicit[text.rpartition(".")[2]] = text
            own = {
                t["name"].split(".")[-1] for t in facts["types"] if t["kind"] == "type"
            }
            for part, name, member, line in facts["refs"]:
                if name in own:
                    continue
                candidates = []
                if name in explicit:
                    candidates.append(explicit[name])
                candidates.append((package + "." if package else "") + name)
                candidates += [w + "." + name for w in wild]
                for fqn in candidates:
                    target = fqns.get(fqn)
                    if target:
                        to_part = target[2] + ("." + member if member else "")
                        self.add_use(path, part, target[0], to_part, line)
                        break
            for entry in facts["entries"]:
                records["entry_points"].append(
                    {
                        "kind": entry["kind"],
                        "name": fill(entry["name"], path),
                        "file": path,
                        "line": entry["line"],
                        "handler": entry["handler"],
                        "declared_in": "",
                    }
                )
            for table in facts["tables"]:
                records["tables"].append(dict(table, file=path))
            for setting in facts["settings"]:
                records["settings"].append(dict(setting, file=path, role="read"))

    def xml(self):
        for path in self.of("xml"):
            facts = self.facts[path]
            for fqn, line, _ in facts["classes"]:
                target = self.fqns.get(fqn)
                if target:
                    self.add_use(path, "", target[0], target[2], line)
            for table in facts["tables"]:
                self.records["tables"].append(dict(table, file=path))
            for servlet in facts["servlets"]:
                target = self.fqns.get(servlet["class"])
                self.records["entry_points"].append(
                    {
                        "kind": "servlet",
                        "name": servlet["name"],
                        "file": target[0] if target else path,
                        "line": target[1] if target else servlet["line"],
                        "handler": servlet["class"].split(".")[-1],
                        "declared_in": path,
                    }
                )

    def settings_files(self):
        for lang in ("props", "yaml"):
            for path in self.of(lang):
                if path.startswith(".github/"):
                    continue
                for key, line in self.facts[path]["keys"]:
                    self.records["settings"].append(
                        {
                            "key": key,
                            "role": "defined",
                            "file": path,
                            "line": line,
                            "part": "",
                            "prefix": False,
                        }
                    )

    # --- Python --------------------------------------------------------
    def python(self):
        records = self.records
        paths = self.of("python")
        exact, suffix = {}, {}
        for path in paths:
            parts = path[:-3].split("/")
            if parts[-1] == "__init__":
                parts = parts[:-1]
            if not parts:
                continue
            exact[".".join(parts)] = path
            for k in range(len(parts)):
                suffix.setdefault(".".join(parts[k:]), []).append(path)
        self.py_exact, self.py_suffix = exact, suffix

        def resolve(dotted, importer):
            if dotted in exact:
                return exact[dotted]
            found = suffix.get(dotted)
            if not found:
                return None
            if len(found) == 1:
                return found[0]
            here = importer.split("/")[:-1]

            def shared(path):
                n = 0
                for a, b in zip(here, path.split("/")[:-1]):
                    if a != b:
                        break
                    n += 1
                return n

            ranked = sorted(((shared(p), p) for p in found), reverse=True)
            return ranked[0][1] if ranked[0][0] > ranked[1][0] else None

        self.py_resolve = resolve
        for path in paths:
            facts = self.facts[path]
            binds = {}
            for item in facts["imports"]:
                module, name, level = item["module"], item["name"], item["level"]
                if level:
                    here = path.split("/")[:-1]
                    base = here[: len(here) - (level - 1)] if level > 1 else here
                    if level > 1 and len(here) < level - 1:
                        continue
                    dotted = ".".join(base + ([module] if module else []))
                    exact_only = True
                else:
                    dotted, exact_only = module, False

                def look(d):
                    if not d:
                        return None
                    return exact.get(d) if exact_only else resolve(d, path)

                if name:
                    target = look(dotted)
                    sub = look(dotted + "." + name if dotted else name)
                    local = item["asname"] or name
                    defs = (
                        self.facts[target]["defs"]
                        if target and target in self.facts and self.good(target)
                        else {}
                    )
                    if target and (name in defs or not sub):
                        binds.setdefault(local, ("part", target, name))
                        self.add_use(
                            path, "", target, name if name in defs else "", item["line"]
                        )
                    elif sub:
                        binds.setdefault(local, ("module", sub, ""))
                        self.add_use(path, "", sub, "", item["line"])
                else:
                    target = look(dotted)
                    if item["asname"]:
                        if target:
                            binds.setdefault(item["asname"], ("module", target, ""))
                            self.add_use(path, "", target, "", item["line"])
                    else:
                        root = dotted.split(".")[0]
                        binds.setdefault(root, ("dotted", root, dotted))
                        if target:
                            self.add_use(path, "", target, "", item["line"])
            for part, chain, line in facts["refs"]:
                bound = binds.get(chain[0])
                if not bound:
                    continue
                kind, target, extra = bound
                if kind == "part":
                    to_part = extra if len(chain) == 1 else extra + "." + chain[1]
                    self.add_use(path, part, target, to_part, line)
                elif kind == "module":
                    self.add_use(
                        path, part, target, chain[1] if len(chain) > 1 else "", line
                    )
                else:
                    found = None
                    for k in range(len(chain), 0, -1):
                        found = resolve(".".join(chain[:k]), path) if k > 1 else None
                        if found:
                            self.add_use(
                                path,
                                part,
                                found,
                                chain[k] if k < len(chain) else "",
                                line,
                            )
                            break
            for entry in facts["entries"]:
                handler = entry["handler"]
                records["entry_points"].append(
                    {
                        "kind": entry["kind"],
                        "name": entry["name"] or path,
                        "file": path,
                        "line": entry["line"],
                        "handler": handler,
                        "declared_in": "",
                    }
                )
            for table in facts["tables"]:
                records["tables"].append(dict(table, file=path))
            for setting in facts["settings"]:
                records["settings"].append(dict(setting, file=path, role="read"))
        for path in self.of("pyconfig"):
            for script, module, function, line in self.facts[path]["scripts"]:
                target = resolve(module, path) or exact.get(module)
                parts = module.split(".")
                for k in range(1, len(parts)):
                    target = target or resolve(".".join(parts[k:]), path)
                defs = (
                    self.facts[target]["defs"] if target and self.good(target) else {}
                )
                records["entry_points"].append(
                    {
                        "kind": "console_script",
                        "name": script,
                        "file": target or path,
                        "line": defs.get(function, line) if target else line,
                        "handler": function,
                        "declared_in": path,
                    }
                )

    # --- what a system offers and calls (ADR 031 section 8) -------------
    def interfaces(self):
        """``interfaces`` (offers and calls) from the readers' facts and from the
        table records, and ``comments``, the first comment line of each named part. Test files are left out: they exercise a system's interfaces, they
        are not part of them. A name that is not a literal was left out by the reader
        or stays a ``<constant>`` here, and is counted."""
        records = self.records["interfaces"]
        for lang in ("java", "python"):
            for path in self.of(lang):
                facts = self.facts[path]
                for item in facts["comments"]:
                    self.records["comments"].append(
                        {
                            "file": path,
                            "part": item["part"],
                            "line": item["line"],
                            "text": item["text"],
                        }
                    )
                if is_test_file(path):
                    continue
                self.not_literal += facts["dynamic"]
                for item in facts["interfaces"]:
                    name, target = item["name"], item["target"]
                    if lang == "java":
                        # constants are resolved only now, so a name is checked again
                        name = self.fill(name, path)
                        if "<" in name or "${" in name or "#{" in name:
                            self.not_literal += 1
                            continue
                        if item["kind"] == "http":
                            method, _, rest = name.partition(" ")
                            found, host = knowledge_java.Reader.split_url(rest)
                            if found is None:
                                self.not_literal += 1
                                continue
                            name, target = "%s %s" % (method, found), target or host
                    name = ki.interface_name(item["kind"], name)
                    if name:
                        records.append(
                            {
                                "role": item["role"],
                                "kind": item["kind"],
                                "name": name,
                                "file": path,
                                "line": item["line"],
                                "part": item["part"],
                                "access": "",
                                "target": target,
                            }
                        )
        for path in self.of("xml"):
            if is_test_file(path):
                continue
            facts = self.facts[path]
            self.not_literal += facts["dynamic"]
            for item in facts["listeners"]:
                records.append(
                    {
                        "role": "offer",
                        "kind": "message",
                        "name": item["name"],
                        "file": path,
                        "line": item["line"],
                        "part": item["part"],
                        "access": "",
                        "target": "",
                    }
                )
        # A table: writing it offers its contents, reading it is a call on it.
        for table in self.records["tables"]:
            role = {"write": "offer", "read": "call"}.get(table["access"])
            if role and not is_test_file(table["file"]):
                records.append(
                    {
                        "role": role,
                        "kind": "table",
                        "name": table["table"],
                        "file": table["file"],
                        "line": table["line"],
                        "part": table["part"],
                        "access": table["access"],
                        "target": "",
                    }
                )

    # --- tests ---------------------------------------------------------
    def tests(self):
        by_test = {}
        for record in self.records["uses"]:
            if is_test_named(record["file"]) and not is_test_file(record["to_file"]):
                by_test.setdefault(record["file"], {}).setdefault(
                    record["to_file"], record["line"]
                )
        named = {}
        for path in sorted(self.files):
            if not is_test_named(path) or not self.good(path):
                continue
            targets = self.named_targets(path)
            for target in targets:
                named[(path, target)] = True
                self.records["tests"].append(
                    {"test": path, "covers": target, "why": "name"}
                )
        for test, found in by_test.items():
            ordered = sorted(found.items(), key=lambda item: (item[1], item[0]))
            for target, _ in ordered[:COVER_CAP]:
                if (test, target) not in named:
                    self.records["tests"].append(
                        {"test": test, "covers": target, "why": "uses"}
                    )

    def named_targets(self, path):
        name = PurePosixPath(path).name
        if name.endswith(".java"):
            facts = self.facts[path]
            base = name[:-5]
            base = JAVA_SUFFIX.sub("", base) if JAVA_SUFFIX.search(base) else base[4:]
            if not base:
                return []
            package = facts["package"]
            fqn = (package + "." if package else "") + base
            hit = self.fqns.get(fqn)
            if hit and not is_test_file(hit[0]):
                return [hit[0]]
            found = [p for p in self.simple.get(base, []) if not is_test_file(p)]
            return found[:1] if len(found) == 1 else []
        if name.endswith(".py"):
            stem = name[:-3]
            base = stem[5:] if stem.startswith("test_") else stem[:-5]
            if not hasattr(self, "_stems"):
                self._stems = {}
                for p in self.of("python"):
                    self._stems.setdefault(PurePosixPath(p).stem, []).append(p)
            found = [p for p in self._stems.get(base, ()) if not is_test_file(p)]
            here = path.split("/")[:-1]

            def shared(p):
                n = 0
                for a, b in zip(here, p.split("/")[:-1]):
                    if a != b:
                        break
                    n += 1
                return n

            found.sort(key=lambda p: (-shared(p), p))
            return found[:3]
        return []

    # --- history and documents -----------------------------------------
    def history(self):
        for path, (sha, epoch, subject) in sorted(self.last.items()):
            self.records["last_change"].append(
                {
                    "file": path,
                    "commit": sha,
                    "date": timestamp(epoch),
                    "subject": subject,
                }
            )
        for (a, b), count in sorted(self.pairs.items()):
            self.records["cochange"].append({"a": a, "b": b, "count": count})

    def documents(self):
        folders, names, packages = {}, {}, {}
        members = {}
        for path in self.files:
            members.setdefault(knowledge_map.component_of(path), []).append(path)
        for name, paths in sorted(members.items()):
            parts = PurePosixPath(sorted(paths)[0]).parts
            top = parts[0].lower()
            if name == "root" or len(parts) == 1:
                continue
            folder = "/".join(
                parts[:2]
                if top in knowledge_map.CONTAINERS and len(parts) > 2
                else parts[:1]
            )
            folders[folder] = name
            names.setdefault(PurePosixPath(folder).name.lower(), set()).add(name)
            names.setdefault(name, set()).add(name)
            if "/" in folder:
                packages[folder.replace("/", ".")] = name
            pkgs = [
                self.facts[p]["package"]
                for p in paths
                if self.files[p] == "java" and self.good(p) and self.facts[p]["package"]
            ]
            if pkgs:
                common = pkgs[0].split(".")
                for pkg in pkgs[1:]:
                    cut = 0
                    for a, b in zip(common, pkg.split(".")):
                        if a != b:
                            break
                        cut += 1
                    common = common[:cut]
                if len(common) >= 2:
                    packages[".".join(common)] = name
        newest = {}
        for path, (sha, epoch, subject) in self.last.items():
            if self.files.get(path) != "doc":
                comp = knowledge_map.component_of(path)
                newest[comp] = max(newest.get(comp, 0), epoch)
        for doc in self.of("doc"):
            hits = {}
            own = knowledge_map.component_of(doc)
            if own not in ("root", "docs"):
                hits[own] = ["inside", 1]
            for token in self.facts[doc]["tokens"]:
                found = set()
                clean = token[2:] if token.startswith("./") else token
                if "/" in clean:
                    parts = clean.split("/")
                    for k in range(1, len(parts) + 1):
                        if "/".join(parts[:k]) in folders:
                            found.add(folders["/".join(parts[:k])])
                else:
                    if (
                        len(clean) >= 4
                        and clean.lower() in names
                        and len(names[clean.lower()]) == 1
                    ):
                        found |= names[clean.lower()]
                    parts = clean.split(".")
                    for k in range(2, len(parts) + 1):
                        if ".".join(parts[:k]) in packages:
                            found.add(packages[".".join(parts[:k])])
                for comp in found:
                    entry = hits.setdefault(comp, ["mention", 0])
                    entry[1] += 1
            ranked = sorted(
                hits.items(),
                key=lambda item: (item[1][0] != "inside", -item[1][1], item[0]),
            )
            when = self.last.get(doc, (None, 0, ""))[1]
            for comp, (via, _) in ranked[:DOC_COMPONENTS]:
                stale = bool(when and newest.get(comp) and when < newest[comp])
                self.records["docs"].append(
                    {
                        "doc": doc,
                        "component": comp,
                        "possibly_out_of_date": stale,
                        "via": via,
                    }
                )


def term_table(repo, rows, files, facts, comments, subjects, docs):
    """The ``terms`` records for ``kb_locate`` (ADR 031 section 8): for each file the
    words of its path and of the subjects of the commits that changed it, for each
    named part the words of its name and of its first comment line (the ``comments``
    records), and for each component the words of the first heading and the first
    line of each document that covers it (read from Git). The named parts are the
    parsers' (Java ``types``, Python ``defs``)."""
    said, parts, covering = {}, {}, {}
    for record in comments:
        said[(record["file"], record["part"])] = (record["line"], record["text"])
    for path in sorted(files):
        if knowledge_map.secret_named(path):
            continue
        found = facts.get(path)
        named = {}
        if found and "skip" not in found:
            if files[path] == "python":
                named = dict(found.get("defs", {}))
            elif files[path] == "java":
                named = {item["name"]: item["line"] for item in found["types"]}
        for (file, part), (line, _) in said.items():
            if file == path:
                named.setdefault(part, line)
        parts[path] = [
            (part, line, said.get((path, part), (0, ""))[1])
            for part, line in sorted(named.items())
        ]
    wanted = {record["doc"] for record in docs}
    found = [r for r in rows if r[0] in wanted and not knowledge_map.secret_named(r[0])]
    data = {}
    for start in range(0, len(found), CHUNK):
        data.update(
            knowledge_map.blobs(repo, [r[1] for r in found[start : start + CHUNK]])
        )
    heads = {}
    for path, blob, size, _ in found:
        loaded = knowledge_map.load(path, blob, size, data.get(blob))
        heads[path] = (
            knowledge_terms.heads(loaded.text)
            if loaded.status == knowledge_map.READ
            else ""
        )
    for record in docs:
        if heads.get(record["doc"]):
            covering.setdefault(record["component"], set()).add(heads[record["doc"]])
    return knowledge_terms.rows_of(parts, subjects, covering, set(parts))


def git_folder(repo):
    """The clone's Git folder: where the index lives, so a link on the way to it, inside
    that folder, is refused."""
    done = knowledge_map.git(repo, "rev-parse", "--git-common-dir")
    folder = Path(done.stdout.decode("utf-8", "replace").strip() or ".git")
    if not folder.is_absolute():
        folder = Path(repo) / folder
    return Path(os.path.realpath(str(folder)))


def build(repo, commit="HEAD", out_dir=None, parse_log=None):
    """Build the index of ``commit`` into ``out_dir`` and return the manifest."""
    repo = str(repo)
    sha = knowledge_map.resolve_commit(repo, commit)
    tree = knowledge_map.git(
        repo, "rev-parse", "--verify", "--end-of-options", sha + "^{tree}"
    )
    tree = tree.stdout.decode().strip()
    out_dir = Path(out_dir) if out_dir else ki.default_index_dir(repo)
    try:
        cache = knowledge_files.Files(out_dir, repo=git_folder(repo))
    except knowledge_files.UnsafeFolder as error:
        raise knowledge_map.MapError(str(error)) from None
    found, skipped = knowledge_map.tracked(repo, sha)
    files, rows, odd = {}, [], 0
    for path, blob, size in found:
        if ki.has_expansion(path) or len(path) > ki.PATH_VALUE:
            odd += 1
            continue
        lang = language(path)
        files[path] = lang
        if lang:
            rows.append((path, blob, size, lang))
    facts = collect(repo, rows, cache, PARSER_VERSION, parse_log)
    history = knowledge_history.analyse(
        repo, sha, {p for p in files if not knowledge_map.secret_named(p)}
    )
    assembly = Assembly(files, facts, history[:2])
    assembly.java()
    assembly.xml()
    assembly.settings_files()
    assembly.python()
    assembly.interfaces()
    assembly.tests()
    assembly.history()
    assembly.documents()
    assembly.records["terms"] = term_table(
        repo,
        rows,
        files,
        facts,
        assembly.records["comments"],
        history[2]["subjects"],
        assembly.records["docs"],
    )
    coverage = {}
    for lang in COVERED:
        listed = [p for p, f in files.items() if f == lang]
        reasons = [facts[p].get("skip") for p in listed if "skip" in facts.get(p, {})]
        parsed = sum(
            1 for p in listed if assembly.good(p) and facts[p]["status"] == "ok"
        )
        coverage[lang] = {
            "files": len(listed),
            "parsed": parsed,
            "partial": sum(1 for p in listed if assembly.good(p)) - parsed,
            "not_read": len(reasons),
        }
    manifest = {
        "commit": sha,
        "tree": tree,
        "parser": PARSER_VERSION,
        "languages": ki.languages(),
        "coverage": coverage,
        "history": {
            "commits": history[2]["commits"],
            "depth_limit": knowledge_history.DEPTH,
            "max_files_per_commit": knowledge_history.MAX_FILES,
        },
        "skipped_paths": skipped + odd,
        # Names read from the code that were not literal and so are not in `offers`
        # or `calls`.
        "interfaces": {"not_literal": assembly.not_literal},
    }
    try:
        return ki.write_index(out_dir, manifest, assembly.records)
    except knowledge_files.UnsafeFolder as error:
        raise knowledge_map.MapError(str(error)) from None


def timed(repo, commit="HEAD", out_dir=None):
    """(manifest, seconds): a build and how long it took."""
    start = time.monotonic()
    manifest = build(repo, commit, out_dir)
    return manifest, time.monotonic() - start
