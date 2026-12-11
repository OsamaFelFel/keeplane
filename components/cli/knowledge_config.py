"""Facts from files that are not code: SQL text, XML wiring, settings files, documents.

Part of the fact index (ADR 031 section 2). Every function takes the text of one
file and returns plain data that does not depend on the file's path, so it can be
cached by Git blob id. Nothing here reads a file or opens a connection.
"""

import re
from xml.parsers import expat

MAX_KEYS = 5000
MAX_TOKENS = 400

SQL_START = re.compile(
    r"^\s*(?:select\b.*?\bfrom\b|insert\s+(?:ignore\s+)?into\b|update\s+\S+\s+set\b"
    r"|delete\s+from\b|replace\s+into\b|merge\s+into\b|with\b.*?\bselect\b)",
    re.IGNORECASE | re.DOTALL,
)
SQL_TABLE = re.compile(
    r"\b(delete\s+from|insert\s+(?:ignore\s+)?into|replace\s+into|merge\s+into|update"
    r"|from|join)\s+([`\"\[]?[A-Za-z_][\w$]*[`\"\]]?(?:\.[`\"\[]?[A-Za-z_][\w$]*[`\"\]]?)?)",
    re.IGNORECASE,
)
SQL_WORDS = frozenset(
    "select set values where dual lateral unnest table only generate_series "
    "the a an of".split()
)
WRITE = ("delete", "insert", "replace", "merge", "update")


def looks_like_sql(text):
    return len(text) < 20000 and bool(SQL_START.match(text))


def sql_tables(text):
    """[(table, "read" | "write")] for the tables a piece of SQL names."""
    found = []
    for verb, name in SQL_TABLE.findall(text):
        table = re.sub(r"[`\"\[\]]", "", name).lower()
        if table.split(".")[-1] in SQL_WORDS:
            continue
        access = "write" if verb.lower().split()[0] in WRITE else "read"
        found.append((table, access))
    return found


STATEMENTS = ("select", "insert", "update", "delete", "sql")
CLASS_ATTRS = ("resultType", "parameterType", "type", "javaType", "ofType", "class")
DOTTED_CLASS = re.compile(r"^[a-z][\w]*(?:\.[a-z][\w]*)*\.[A-Z][\w$]*(?:\$[\w]+)?$")


LISTENER_ATTRS = ("destination", "queue-names", "queues", "topics")


def xml_facts(text):
    """Wiring read from an XML file: classes it names, SQL tables, servlets.

    Parsed with expat directly: no external document or DTD is ever fetched, and a
    document that declares an entity is refused.
    """
    facts = {
        "lang": "xml",
        "status": "ok",
        "classes": [],
        "namespace": "",
        "tables": [],
        "servlets": [],
        "listeners": [],
        "dynamic": 0,
    }
    classes, tables, servlets = facts["classes"], facts["tables"], facts["servlets"]
    parser = expat.ParserCreate()
    stack, buffers = [], []
    pattern_of = {}

    def entity(*_):
        raise ValueError("entity")

    def listen(local, line, attrs):
        """Destinations a Spring listener declaration names: ``<jms:listener
        destination>``, ``<rabbit:listener queue-names>`` and a ``topics`` property of a
        listener container bean. A placeholder or an expression is counted, not read."""
        found = []
        if local == "listener":
            for key in LISTENER_ATTRS:
                if attrs.get(key):
                    found.append((attrs[key], attrs.get("ref", "")))
        elif (
            local == "property"
            and attrs.get("name") in ("topics", "queueNames")
            and attrs.get("value")
            and len(stack) > 1
            and "Container" in stack[-2][2].get("class", "")
        ):
            found.append((attrs["value"], stack[-2][2].get("id", "")))
        for value, part in found:
            for one in value.split(","):
                one = one.strip()
                if not one:
                    continue
                if "${" in one or "#{" in one:
                    facts["dynamic"] += 1
                else:
                    facts["listeners"].append({"name": one, "line": line, "part": part})

    def start(name, attrs):
        line = parser.CurrentLineNumber
        stack.append((name, line, attrs))
        local = name.split(":")[-1]
        if local == "mapper" and attrs.get("namespace"):
            facts["namespace"] = attrs["namespace"]
            classes.append([attrs["namespace"], line, "namespace"])
        for key in CLASS_ATTRS:
            value = attrs.get(key)
            if value and DOTTED_CLASS.match(value):
                classes.append([value, line, key])
        if local in STATEMENTS:
            buffers.append([line, attrs.get("id", ""), []])
        listen(local, line, attrs)

    def data(chunk):
        if buffers:
            buffers[-1][2].append(chunk)
        elif stack:
            stack[-1][2].setdefault("\0text", [])
            stack[-1][2]["\0text"].append(chunk)

    def end(name):
        top = stack.pop()
        local = name.split(":")[-1]
        if local in STATEMENTS and buffers:
            line, ident, parts = buffers.pop()
            for table, access in sql_tables(" ".join("".join(parts).split())):
                tables.append(
                    {"table": table, "line": line, "part": ident, "access": access}
                )
        text = "".join(top[2].get("\0text", [])).strip()
        parent = stack[-1][0].split(":")[-1] if stack else ""
        if parent == "servlet" and local in ("servlet-name", "servlet-class"):
            entry = pattern_of.setdefault(id(stack[-1]), {"line": stack[-1][1]})
            entry[local] = text
            entry["servlet-line"] = stack[-1][1]
        if parent == "servlet-mapping" and local in ("servlet-name", "url-pattern"):
            entry = pattern_of.setdefault(id(stack[-1]), {"line": stack[-1][1]})
            entry.setdefault("mapping", {})
            entry.setdefault("patterns", [])
            if local == "servlet-name":
                entry["mapping"]["name"] = text
            else:
                entry["patterns"].append(text)

    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = data
    parser.EntityDeclHandler = entity
    try:
        parser.Parse(text.encode("utf-8", "replace"), True)
    except (expat.ExpatError, ValueError):
        facts["status"] = "partial"
    # web.xml servlets and their mappings
    by_name = {}
    for entry in pattern_of.values():
        if "servlet-class" in entry:
            by_name[entry.get("servlet-name", "")] = entry
    mapped = set()
    for entry in pattern_of.values():
        if "mapping" in entry:
            target = by_name.get(entry["mapping"].get("name", ""))
            if target:
                for pattern in entry["patterns"]:
                    mapped.add(target["servlet-class"])
                    servlets.append(
                        {
                            "class": target["servlet-class"],
                            "name": pattern,
                            "line": target["line"],
                        }
                    )
    for name_, target in by_name.items():
        if target["servlet-class"] not in mapped:
            servlets.append(
                {
                    "class": target["servlet-class"],
                    "name": name_ or target["servlet-class"],
                    "line": target["line"],
                }
            )
    classes.sort()
    return facts


def bean_classes(text):
    """Classes named in ``class="..."`` of Spring ``bean`` elements, found with the XML
    facts above (kept for callers that want only these)."""
    return [c for c in xml_facts(text)["classes"] if c[2] == "class"]


def properties_keys(text):
    """[[key, line]] of a ``.properties`` file."""
    keys, continued = [], False
    for number, line in enumerate(text.splitlines(), 1):
        if continued:
            continued = line.rstrip().endswith("\\")
            continue
        stripped = line.strip()
        if not stripped or stripped[0] in "#!":
            continue
        continued = stripped.endswith("\\")
        match = re.match(r"((?:\\.|[^\s=:\\])+)", stripped)
        if match and len(keys) < MAX_KEYS:
            keys.append([match.group(1), number])
    return keys


def yaml_key(text):
    """(key, value) of a ``key: value`` line, or None; one pass, no backtracking."""
    if not text or text[0] in "#[]{}":
        return None
    if text[0] in "\"'":
        end = text.find(text[0], 1)
        if end < 0:
            return None
        rest = text[end + 1 :].lstrip()
        if not rest.startswith(":"):
            return None
        after = rest[1:]
        if after and not after[0].isspace():
            return None
        return text[1:end], after.strip()
    at = text.find(":")
    while at >= 0:
        if at + 1 == len(text) or text[at + 1].isspace():
            key = text[:at].strip()
            if not key or "#" in key:
                return None
            return key, text[at + 1 :].strip()
        at = text.find(":", at + 1)
    return None


def yaml_keys(text):
    """[[flattened key, line]] of a YAML file's mappings. Scalar lists and flow values
    are not entered; a list of mappings is read as ``key[0].sub``."""
    keys, stack, skip_above = [], [], None  # stack entries: [indent, path, items]
    for number, raw in enumerate(text.splitlines(), 1):
        if raw.startswith("---") or raw.startswith("..."):
            stack, skip_above = [], None
            continue
        body = raw.split(" #")[0].rstrip()
        stripped = body.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(body) - len(body.lstrip(" "))
        if skip_above is not None:
            if indent > skip_above:
                continue
            skip_above = None
        if stripped == "-" or stripped.startswith("- "):
            while stack and stack[-1][0] > indent:
                stack.pop()
            if not stack:
                continue
            parent = stack[-1]
            base = "%s[%d]" % (parent[1], parent[2])
            parent[2] += 1
            content = stripped[1:].lstrip()
            indent += len(stripped) - len(content)
            stripped = content
            stack.append([indent - 1, base, 0])
        found = yaml_key(stripped)
        if not found:
            continue
        key, value = found
        while stack and stack[-1][0] >= indent:
            stack.pop()
        path = (stack[-1][1] + "." if stack else "") + key
        stack.append([indent, path, 0])
        if len(keys) < MAX_KEYS:
            keys.append([path, number])
        if value[:1] in ("|", ">"):
            skip_above = indent
    return keys


PATHLIKE = re.compile(r"(?<![\w.@+-])[\w.@+-]+(?:/[\w.@+-]+)+")
DOTTED = re.compile(r"(?<![\w.])[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+(?!\w)")
HYPHEN = re.compile(r"(?<![\w-])[A-Za-z][A-Za-z0-9]*(?:[-_][A-Za-z0-9]+)+(?![\w-])")


def doc_facts(text):
    """The names a document mentions: paths, dotted module or package names and
    hyphenated module names (a document 'covers' a component that it names)."""
    found = set()
    for pattern in (PATHLIKE, DOTTED, HYPHEN):
        for token in pattern.findall(text[:400_000]):
            token = token.strip(".")
            if 2 < len(token) <= 200 and not token.startswith(("http", "www.")):
                found.add(token)
    return {"lang": "doc", "status": "ok", "tokens": sorted(found)[: MAX_TOKENS * 5]}


SECTION = re.compile(r"^\s*\[([^\]]+)\]\s*$")
SCRIPT_LINE = re.compile(
    r"""^\s*["']?([\w.-]+)["']?\s*=\s*["']([\w.]+):([\w.]+)(?:\s*\[.*)?["']\s*$"""
)
CFG_LINE = re.compile(r"^\s*([\w.-]+)\s*=\s*([\w.]+):([\w.]+)\s*$")


def python_scripts(text, name):
    """[[script, module, function, line]] from pyproject.toml or setup.cfg."""
    found, section, in_console = [], "", False
    for number, line in enumerate(text.splitlines(), 1):
        head = SECTION.match(line)
        if head:
            section, in_console = head.group(1).strip(), False
            continue
        if name == "pyproject.toml":
            if section in (
                "project.scripts",
                "project.gui-scripts",
                "tool.poetry.scripts",
            ):
                match = SCRIPT_LINE.match(line)
                if match:
                    found.append(
                        [match.group(1), match.group(2), match.group(3), number]
                    )
        else:
            if section == "options.entry_points":
                if re.match(r"^\s*(console_scripts|gui_scripts)\s*=\s*$", line):
                    in_console = True
                    continue
                if in_console:
                    match = CFG_LINE.match(line)
                    if match and line[:1] in (" ", "\t"):
                        found.append(
                            [match.group(1), match.group(2), match.group(3), number]
                        )
                    elif line.strip() and line[:1] not in (" ", "\t"):
                        in_console = False
    return {"lang": "pyconfig", "status": "ok", "scripts": found}
