"""A small Java reader for the fact index (ADR 031 section 2).

Not a parser. A compiled-regex scanner cuts the source into identifiers, strings,
numbers and punctuation (comments dropped, strings kept apart), and one pass over
the tokens takes the package, imports, type and method declarations with lines,
annotations with their arguments and the type names the code mentions. Wiring is
read from annotations: Spring request mappings (with a class-level prefix),
``@Scheduled``, message listeners, ``@Value``, ``@ConfigurationProperties``,
JPA ``@Table`` and MyBatis-Plus ``@TableName``, plus ``public static void main``.

Limits (they are stated in docs/guide/knowledge-index.md): names are not resolved
through inheritance or type inference, so ``service.create()`` links to the type of
``service`` only where that type's name is written in the file; generics, lambdas
and anonymous classes are walked, not understood; a constant used in an annotation is
followed only when it is a string constant of the same repo and its class is named.

The result depends only on the text, so it can be cached by blob id.
"""

import re

if __package__:
    from . import knowledge_config
else:
    import knowledge_config

TOKEN = re.compile(
    r"""
    (?P<ws>\s+)
  | (?P<lc>//[^\n]*)
  | (?P<bc>/\*.*?(?:\*/|\Z))
  | (?P<tb>\"\"\".*?(?:\"\"\"|\Z))
  | (?P<str>"(?:\\.|[^"\\\n])*(?:"|(?=\n)|\Z))
  | (?P<chr>'(?:\\.|[^'\\\n])*(?:'|(?=\n)|\Z))
  | (?P<id>[^\W\d][\w$]*)
  | (?P<num>\d[\w.]*)
  | (?P<p>::|->|\.\.\.|.)
    """,
    re.VERBOSE | re.DOTALL,
)
KEYWORDS = frozenset(
    "abstract assert boolean break byte case catch char class const continue default "
    "do double else enum extends final finally float for goto if implements import "
    "instanceof int interface long native new package private protected public return "
    "short static strictfp super switch synchronized this throw throws transient try "
    "void volatile while var record yield sealed permits non-sealed true false null".split()
)
NOT_METHODS = KEYWORDS | {"this", "super"}
TYPE_WORDS = ("class", "interface", "enum", "record")
MAPPINGS = {
    "RequestMapping": None,
    "GetMapping": "GET",
    "PostMapping": "POST",
    "PutMapping": "PUT",
    "DeleteMapping": "DELETE",
    "PatchMapping": "PATCH",
}
JAXRS = {"GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"}
LISTENERS = {
    "KafkaListener": "message",
    "RabbitListener": "message",
    "JmsListener": "message",
    "SqsListener": "message",
    "RocketMQMessageListener": "message",
    "StreamListener": "message",
    "KafkaHandler": "message",
    "EventListener": "message",
}
# Listeners that name a topic or queue; the others in LISTENERS are not interfaces
# (an application event, or a handler that gets its topic from the class).
NOT_INTERFACES = frozenset({"EventListener", "KafkaHandler"})
# Client calls: RestTemplate-style methods and the HTTP method each one means. The
# first group is distinctive; the second needs a receiver whose name says "rest".
REST_DISTINCT = {
    "getForObject": "GET",
    "getForEntity": "GET",
    "postForObject": "POST",
    "postForEntity": "POST",
    "postForLocation": "POST",
    "patchForObject": "PATCH",
    "headForHeaders": "HEAD",
    "optionsForAllow": "OPTIONS",
}
REST_NEEDS_RECEIVER = {"put": "PUT", "delete": "DELETE", "exchange": None}
HTTP_VERBS = frozenset({"GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"})
CLIENT_VERBS = {"get", "post", "put", "delete", "patch", "head", "options"}
SEND_CALLS = ("send", "convertAndSend")
MAX_REFS = 4000
MAX_INTERFACES = 4000
MAX_TYPE_DEPTH = 32
READ_CALLS = ("getenv", "getProperty", "getRequiredProperty")
PLACEHOLDER = re.compile(r"\$\{([^}:#]+)(?::[^}]*)?\}")


def comment_line(value):
    """The first line of words in a comment (``/** ... */`` or ``// ...``), or ``""``.
    A line that starts with ``@`` (a tag) is not words."""
    for raw in value.splitlines():
        line = raw.strip().lstrip("/*").strip().rstrip("*/").strip()
        if line:
            return "" if line.startswith("@") else line
    return ""


def tokens(text, docs=None):
    """[(kind, text, line)] with kind 'i' identifier, 's' string, 'n' number, 'p' punctuation.

    When ``docs`` is a dict, it gets {index of the next token: first comment line} for
    each comment that starts its own line."""
    out, line = [], 1
    for found in TOKEN.finditer(text):
        kind = found.lastgroup
        value = found.group()
        if docs is not None and kind in ("lc", "bc"):
            before = text[text.rfind("\n", 0, found.start()) + 1 : found.start()]
            words = comment_line(value) if not before.strip() else ""
            if words:
                docs[len(out)] = words
        if kind == "ws" or kind == "lc":
            line += value.count("\n") if kind == "ws" else 0
        elif kind == "bc":
            line += value.count("\n")
        elif kind == "tb":
            out.append(("s", value[3:-3], line))
            line += value.count("\n")
        elif kind == "str":
            closed = (
                len(value) > 1 and value.endswith('"') and not value.endswith('\\"')
            )
            out.append(("s", value[1:-1] if closed else value[1:], line))
        elif kind == "chr":
            pass
        elif kind == "id":
            out.append(("i", value, line))
        elif kind == "num":
            out.append(("n", value, line))
        else:
            out.append(("p", value, line))
    return out


def pair_table(toks):
    """{index of '(': index of its ')'} in one pass; an unclosed '(' has none."""
    pair, stack = {}, []
    for index, tok in enumerate(toks):
        if tok[0] == "p":
            if tok[1] == "(":
                stack.append(index)
            elif tok[1] == ")" and stack:
                pair[stack.pop()] = index
    return pair


def string_value(raw):
    """A string literal's text with the common escapes undone."""
    return re.sub(
        r"\\(.)",
        lambda m: {"n": "\n", "t": "\t", '"': '"', "\\": "\\", "'": "'"}.get(
            m.group(1), m.group(1)
        ),
        raw,
    )


def annotation_args(toks):
    """{name: [values]} from the tokens between an annotation's parentheses.

    A positional argument is ``value``. Values are string literals (adjacent ones
    joined by ``+``), or ``<ref:A.B>`` for a constant, or the word for an enum constant.
    """
    args, parts, depth, current = {}, [], 0, []
    for tok in toks:
        if tok[1] in "([{" and tok[0] == "p":
            depth += 1
        elif tok[1] in ")]}" and tok[0] == "p":
            depth -= 1
        if tok[0] == "p" and tok[1] == "," and depth == 0:
            parts.append(current)
            current = []
        else:
            current.append(tok)
    parts.append(current)
    for part in parts:
        if not part:
            continue
        name = "value"
        if len(part) > 2 and part[0][0] == "i" and part[1][:2] == ("p", "="):
            name, part = part[0][1], part[2:]
        values, pieces, chain = [], [], []

        def flush_chain():
            if chain:
                pieces.append(chain_value(chain))
                chain.clear()

        def flush_value():
            flush_chain()
            if pieces:
                values.append("".join(pieces))
                pieces.clear()

        for kind, value, _ in part:
            if kind == "s":
                flush_chain()
                pieces.append(string_value(value))
            elif kind == "n":
                flush_chain()
                pieces.append(value)
            elif kind == "i":
                chain.append(value)
            elif kind == "p" and value == ".":
                pass
            elif kind == "p" and value == "+":
                flush_chain()
            elif kind == "p" and value in ",{}()":
                flush_value()
        flush_value()
        args.setdefault(name, []).extend(values)
    return args


def chain_value(chain):
    # RequestMethod.GET -> GET ; Constants.API -> <ref:Constants.API>
    if len(chain) >= 2 and chain[-2] == "RequestMethod":
        return chain[-1]
    if len(chain) == 1 and chain[0] in JAXRS:
        return chain[0]
    return "<ref:%s>" % ".".join(chain[-2:])


def first(values, default=""):
    return values[0] if values else default


def paths_of(args):
    values = args.get("value") or args.get("path") or args.get("name") or []
    return [v for v in values] or [""]


def reference_ok(name):
    return (
        len(name) > 1
        and name[0].isupper()
        and name != name.upper()
        and name not in KEYWORDS
    )


class Reader:
    def __init__(self, text):
        self.docs = {}
        self.toks = tokens(text, self.docs)
        self.pair = pair_table(self.toks)
        self.type_depth = 0
        self.facts = {
            "lang": "java",
            "status": "ok",
            "package": "",
            "imports": [],
            "types": [],
            "refs": [],
            "entries": [],
            "tables": [],
            "settings": [],
            "consts": [],
            "interfaces": [],
            "dynamic": 0,
            "comments": [],
        }
        self.seen_refs = set()
        self.scopes = []  # dicts: kind, name, depth, class_prefix, ...
        self.depth = 0
        self.pending = []  # annotations before the next declaration
        self.stmt_assign = False

    # --- helpers -------------------------------------------------------
    def part(self):
        return self.scopes[-1]["pname"] if self.scopes else ""

    def push(self, scope):
        """Add a scope, remembering the nearest type and the nearest named part."""
        parent = self.scopes[-1] if self.scopes else None
        scope["tname"] = (
            scope["name"]
            if scope["kind"] == "type"
            else (parent["tname"] if parent else "")
        )
        scope["pname"] = (
            scope["name"]
            if scope["kind"] in ("type", "method")
            else (parent["pname"] if parent else "")
        )
        if scope["kind"] == "type":
            self.type_depth += 1
        self.scopes.append(scope)

    def pop(self):
        scope = self.scopes.pop()
        if scope["kind"] == "type":
            self.type_depth -= 1

    def ref(self, name, member, line, part=None):
        if len(self.facts["refs"]) >= MAX_REFS or not reference_ok(name):
            return
        part = self.part() if part is None else part
        key = (part, name, member)
        if key in self.seen_refs:
            return
        self.seen_refs.add(key)
        self.facts["refs"].append([part, name, member, line])

    def entry(self, kind, name, line, handler):
        self.facts["entries"].append(
            {"kind": kind, "name": name, "line": line, "handler": handler}
        )

    def comment(self, i, part, line):
        """The first comment line before the declaration that has toks[i] in it."""
        found, depth = "", 0
        for j in range(i, -1, -1):
            tok = self.toks[j]
            if tok[0] == "p":
                if tok[1] == ")":
                    depth += 1
                elif tok[1] == "(":
                    depth -= 1
                elif depth <= 0 and tok[1] in (";", "{", "}"):
                    break
            if j in self.docs:
                found = self.docs[j]
        if found:
            self.facts["comments"].append({"part": part, "line": line, "text": found})

    def interface(self, role, kind, name, line, part, target=""):
        """An offer or a call. A name that is not a literal (a placeholder, a variable,
        a built string) is left out and counted."""
        if not name or "${" in name or "#{" in name:
            self.facts["dynamic"] += 1
        elif len(self.facts["interfaces"]) < MAX_INTERFACES:
            self.facts["interfaces"].append(
                {
                    "role": role,
                    "kind": kind,
                    "name": name,
                    "line": line,
                    "part": part,
                    "target": target,
                }
            )

    def listener_interfaces(self, note, line, part):
        """Offers of one listener annotation: every literal topic or queue it names."""
        a = note["args"]
        if "topicPattern" in a or "topicPatterns" in a:
            self.facts["dynamic"] += 1
            return
        topics = (
            a.get("topics")
            or a.get("topic")
            or a.get("queues")
            or a.get("destination")
            or a.get("value")
            or []
        )
        if not topics:
            self.facts["dynamic"] += 1
        for topic in topics:
            self.interface("offer", "message", topic, line, part)

    @staticmethod
    def feign_target(args):
        """(who a Feign client calls, the path its ``url`` ends with): the settings key
        its ``url`` is read from, else the host of a literal ``url``, else the client's
        name."""
        url = first(args.get("url") or [])
        if url:
            path, host = Reader.split_url(url)
            if host:
                return host, ("" if path in (None, "/") else path)
        name = first(args.get("name") or args.get("value") or [])
        key = re.match(r"^\$\{([^}:#]+)", name)
        return (key.group(1).strip() if key else name), ""

    def literal_at(self, k):
        """The literal that is the whole argument starting at toks[k], and None for
        anything else. A string, or a constant (``NAME`` or ``Class.NAME``) that
        assembly resolves like an annotation's."""
        toks = self.toks
        if k + 1 >= len(toks):
            return None
        if toks[k][0] == "s" and toks[k + 1][1] in (",", ")"):
            return string_value(toks[k][1])
        chain, j = [], k
        while j < len(toks) and toks[j][0] == "i":
            chain.append(toks[j][1])
            if toks[j + 1 : j + 2] and toks[j + 1][:2] == ("p", "."):
                j += 2
            else:
                j += 1
                break
        if (
            chain
            and j < len(toks)
            and toks[j][1] in (",", ")")
            and chain[-1] == chain[-1].upper()
            and len(chain[-1]) > 1
            and chain[-1][0].isalpha()
        ):
            return "<ref:%s>" % ".".join(chain[-2:])
        return None

    @staticmethod
    def split_url(text):
        """(path, host) of a literal URL: no scheme, no query; the host is "" for a
        bare path, and the settings key for a ``${key}`` base. (None, "") when the text
        is neither a path nor a full URL."""
        host = ""
        match = re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://([^/]*)(/.*)?$", text)
        base = re.match(r"^\$\{([^}:#]+)(?::[^}]*)?\}(/.*)?$", text)
        if match:
            host, text = match.group(1), match.group(2) or "/"
        elif base:
            host, text = base.group(1).strip(), base.group(2) or "/"
        elif not (text.startswith("/") or text.startswith("<ref:")):
            return None, ""
        key = re.match(r"^\$\{([^}:#]+)", host)
        if key:
            host = key.group(1).strip()
        elif re.search(r"[{$<]", host):
            host = ""
        else:
            host = host.rpartition("@")[2].split(":")[0]
        return re.split(r"[?#]", text, maxsplit=1)[0], host

    def client_call(self, verb, k, line):
        """A client's HTTP call whose first argument starts at toks[k]."""
        text = self.literal_at(k)
        path, host = self.split_url(text) if text is not None else (None, "")
        if path is None:
            self.facts["dynamic"] += 1
        else:
            self.interface(
                "call", "http", "%s %s" % (verb, path), line, self.part(), host
            )

    def http_method_at(self, k):
        """The verb of ``HttpMethod.GET`` at toks[k], or None for anything else (a
        call such as ``HttpMethod.valueOf(m)`` names no verb)."""
        toks = self.toks
        if (
            k + 3 < len(toks)
            and toks[k][1] == "HttpMethod"
            and toks[k + 1][1] == "."
            and toks[k + 2][0] == "i"
            and toks[k + 2][1].upper() in HTTP_VERBS
            and toks[k + 3][1] in (",", ")")
        ):
            return toks[k + 2][1].upper()
        return None

    def call_site(self, i):
        """toks[i] is an identifier: read a client call that starts here."""
        toks = self.toks
        name, line = toks[i][1], toks[i][2]
        if (
            name == "ProducerRecord"
            and i
            and toks[i - 1][1] == "new"
            and i + 1 < len(toks)
        ):
            k = i + 1
            if toks[k][1] == "<":
                depth = 0
                while k < len(toks):
                    depth += (toks[k][1] == "<") - (toks[k][1] == ">")
                    k += 1
                    if depth <= 0:
                        break
            if k + 1 < len(toks) and toks[k][1] == "(":
                topic = self.literal_at(k + 1)
                self.interface("call", "message", topic, line, self.part())
            return
        if not (
            i >= 2
            and toks[i - 1][:2] == ("p", ".")
            and i + 2 < len(toks)
            and toks[i + 1][:2] == ("p", "(")
        ):
            return
        receiver = toks[i - 2][1].lower() if toks[i - 2][0] == "i" else ""
        if name in REST_DISTINCT or (
            name in REST_NEEDS_RECEIVER and "rest" in receiver
        ):
            verb = REST_DISTINCT.get(name) or REST_NEEDS_RECEIVER.get(name)
            if verb is None:  # exchange(url, HttpMethod.X, ...)
                end = self.pair.get(i + 1, i + 1)
                for k in range(i + 2, end):
                    verb = self.http_method_at(k)
                    if verb:
                        break
            if verb is None:
                self.facts["dynamic"] += 1
            else:
                self.client_call(verb, i + 2, line)
        elif name == "uri" and toks[i - 2][:2] == ("p", ")"):
            # webClient.get().uri("/x"), .method(HttpMethod.X).uri("/x")
            close = i - 2
            opened = next((o for o, c in self.pair.items() if c == close), None)
            if opened is None or opened < 2 or toks[opened - 2][1] != ".":
                return
            head = toks[opened - 1][1]
            verb = None
            if head in CLIENT_VERBS and opened + 1 == close:
                verb = head.upper()
            elif head == "method":
                verb = self.http_method_at(opened + 1)
            if verb:
                self.client_call(verb, i + 2, line)
        elif name in SEND_CALLS and ("kafka" in receiver or "jms" in receiver):
            if toks[i + 2][1] == "new":
                return  # send(new ProducerRecord<>(...)) is read at the record
            self.interface("call", "message", self.literal_at(i + 2), line, self.part())

    def setting(self, key, line, part, prefix=False):
        self.facts["settings"].append(
            {"key": key, "line": line, "part": part, "prefix": prefix}
        )

    def sql(self, text, line):
        if knowledge_config.looks_like_sql(text):
            for table, access in knowledge_config.sql_tables(" ".join(text.split())):
                self.facts["tables"].append(
                    {
                        "table": table,
                        "line": line,
                        "part": self.part(),
                        "access": access,
                    }
                )

    def refs_in(self, toks, part=None):
        """References to type names in a run of tokens (not annotation names)."""
        for k, tok in enumerate(toks):
            if tok[0] == "s":
                self.sql(tok[1], tok[2])
                continue
            if tok[0] != "i" or not reference_ok(tok[1]):
                continue
            before = toks[k - 1] if k else None
            if before and (before[1] == "@" or (before[1] == "." and before[0] == "p")):
                continue
            self.mention(toks, k, part)

    def mention(self, toks, k, part=None):
        tok = toks[k]
        member = ""
        if (
            k + 2 < len(toks)
            and toks[k + 1][1] in (".", "::")
            and toks[k + 2][0] == "i"
        ):
            member = toks[k + 2][1]
            if member in ("class", "this", "super", "new"):
                member = ""
        self.ref(tok[1], member, tok[2], part)

    # --- annotations ---------------------------------------------------
    def read_annotation(self, i):
        """The annotation at toks[i] ('@'); returns (annotation, next index)."""
        toks = self.toks
        j = i + 1
        name = []
        while j < len(toks) and toks[j][0] == "i":
            name.append(toks[j][1])
            if (
                j + 1 < len(toks)
                and toks[j + 1][1] == "."
                and toks[j + 2 : j + 3]
                and toks[j + 2][0] == "i"
            ):
                j += 2
            else:
                break
        j += 1
        line = toks[i][2]
        args = {}
        if j < len(toks) and toks[j][:2] == ("p", "("):
            depth, k = 0, j
            while k < len(toks):
                if toks[k][0] == "p" and toks[k][1] == "(":
                    depth += 1
                elif toks[k][0] == "p" and toks[k][1] == ")":
                    depth -= 1
                    if depth == 0:
                        break
                k += 1
            inner = toks[j + 1 : k]
            args = annotation_args(inner)
            for tok in inner:
                if tok[0] == "s":
                    self.sql(tok[1], tok[2])
            j = k + 1
        return {"name": name[-1] if name else "", "args": args, "line": line}, j

    def immediate(self, note):
        """Annotations whose meaning doesn't depend on the declaration after them."""
        name, args = note["name"], note["args"]
        if name == "Value":
            for text in args.get("value", []):
                for key in PLACEHOLDER.findall(text):
                    self.setting(key.strip(), note["line"], self.part())

    # --- declarations --------------------------------------------------
    def type_declared(self, i):
        """toks[i] is class/interface/enum/record (or interface after '@'); handle it."""
        toks = self.toks
        j = i + 1
        if j >= len(toks) or toks[j][0] != "i" or self.type_depth >= MAX_TYPE_DEPTH:
            return i + 1
        short = toks[j][1]
        line = toks[j][2]
        outer = self.scopes[-1]["tname"] if self.scopes else ""
        name = (outer + "." + short) if outer else short
        # header up to '{'
        k = j + 1
        depth = 0
        header = []
        while k < len(toks):
            tok = toks[k]
            if tok[0] == "p" and tok[1] in "(<":
                depth += 1
            elif tok[0] == "p" and tok[1] in ")>":
                depth -= 1
            elif tok[0] == "p" and tok[1] in ("{", ";") and depth <= 0:
                break
            header.append(tok)
            k += 1
        self.facts["types"].append({"name": name, "line": line, "kind": "type"})
        self.comment(i, name, line)
        self.refs_in(header, part=name)
        notes, self.pending = self.pending, []
        prefixes = []
        feign, feign_path, feign_target, feign_url = False, "", "", ""
        for note in notes:
            n, a = note["name"], note["args"]
            if n in ("RequestMapping", "Path"):
                prefixes = paths_of(a)
            elif n == "ConfigurationProperties":
                prefix = first(a.get("prefix") or a.get("value") or [])
                if prefix:
                    self.setting(prefix, note["line"], name, True)
            elif n in ("Table", "TableName", "TableId"):
                table = first(a.get("name") or a.get("value") or [])
                if table and n != "TableId":
                    self.facts["tables"].append(
                        {
                            "table": table.lower(),
                            "line": note["line"],
                            "part": name,
                            "access": "map",
                        }
                    )
            elif n == "WebServlet":
                for pattern in a.get("urlPatterns") or a.get("value") or [""]:
                    self.entry("servlet", pattern or short, line, name)
            elif n == "FeignClient":
                feign = True
                feign_path = first(a.get("path") or [])
                feign_target, feign_url = self.feign_target(a)
            elif n in LISTENERS and short:
                if n not in NOT_INTERFACES:
                    self.listener_interfaces(note, line, name)
                topic = first(
                    a.get("topics")
                    or a.get("topic")
                    or a.get("queues")
                    or a.get("destination")
                    or a.get("value")
                    or [],
                    short,
                )
                self.entry("message", topic, line, name)
        scope = {
            "kind": "type",
            "name": name,
            "prefixes": prefixes,
            "feign": feign,
            "feign_path": feign_path,
            "feign_target": feign_target,
            "feign_url": feign_url,
            "depth": None,
            "enum": toks[i][1] == "enum",
        }
        if k < len(toks) and toks[k][1] == "{":
            self.depth += 1
            scope["depth"] = self.depth
            self.push(scope)
            self.stmt_assign = False
            return k + 1
        return k + 1

    def method_declared(self, i, scope):
        """toks[i] is an identifier followed by '(' directly in a type body."""
        toks = self.toks
        name = toks[i][1]
        k = self.pair.get(i + 1)
        if k is None:
            return None
        end = k + 1
        tail = end
        while tail < len(toks) and not (
            toks[tail][0] == "p" and toks[tail][1] in "{;="
        ):
            if toks[tail][0] == "p" and toks[tail][1] in ")}":
                return None
            tail += 1
        if tail >= len(toks) or toks[tail][1] == "=":
            return None
        qualified = scope["name"] + "." + name
        line = toks[i][2]
        before = toks[max(0, i - 8) : i]
        notes, self.pending = self.pending, []
        self.facts["types"].append({"name": qualified, "line": line, "kind": "method"})
        self.comment(i, qualified, line)
        self.refs_in(toks[i + 1 : tail], part=qualified)
        # return type / generics before the name
        if before:
            start = len(before)
            while start and before[start - 1][1] not in (";", "{", "}"):
                start -= 1
            self.refs_in(before[start:], part=qualified)
        words = [t[1] for t in before]
        if name == "main" and "static" in words and words[-1:] == ["void"]:
            self.entry("main", scope["name"].split(".")[0], line, qualified)
        verbs = []
        paths = None
        for note in notes:
            n, a = note["name"], note["args"]
            if n in MAPPINGS:
                verb = MAPPINGS[n]
                if verb is None:
                    verbs += a.get("method") or ["ANY"]
                else:
                    verbs.append(verb)
                paths = paths_of(a)
            elif n in JAXRS:
                verbs.append(n)
            elif n == "Path":
                paths = paths_of(a)
            elif n == "Scheduled":
                label = next(
                    (
                        "%s=%s" % (key, first(a[key]))
                        for key in (
                            "cron",
                            "fixedRate",
                            "fixedDelay",
                            "fixedRateString",
                            "fixedDelayString",
                        )
                        if key in a
                    ),
                    "scheduled",
                )
                self.entry("scheduled", label, line, qualified)
            elif n in LISTENERS:
                if n not in NOT_INTERFACES:
                    self.listener_interfaces(note, line, qualified)
                topic = first(
                    a.get("topics")
                    or a.get("topic")
                    or a.get("queues")
                    or a.get("destination")
                    or a.get("value")
                    or [],
                    name,
                )
                self.entry("message", topic, line, qualified)
            elif n in ("Bean",):
                pass
        if verbs and paths is not None or verbs:
            prefixes = scope["prefixes"] or [""]
            for verb in verbs:
                for prefix in prefixes[:4]:
                    for path in (paths or [""])[:4]:
                        base = (
                            scope.get("feign_url", ""),
                            scope.get("feign_path", ""),
                            prefix,
                            path,
                        )
                        full = "/" + "/".join(
                            p.strip("/") for p in base if p.strip("/")
                        )
                        route = "%s %s" % (verb, full)
                        if scope.get("feign"):
                            # a Feign client's mappings are calls it makes
                            self.interface(
                                "call",
                                "http",
                                route,
                                line,
                                qualified,
                                scope.get("feign_target", ""),
                            )
                        else:
                            self.entry("http", route, line, qualified)
                            self.interface("offer", "http", route, line, qualified)
        for note in notes:
            if note["name"] == "ConfigurationProperties":
                prefix = first(
                    note["args"].get("prefix") or note["args"].get("value") or []
                )
                if prefix:
                    self.setting(prefix, note["line"], qualified, True)
        if toks[tail][1] == "{":
            self.depth += 1
            self.push({"kind": "method", "name": qualified, "depth": self.depth})
            self.stmt_assign = False
            return tail + 1
        return tail + 1

    # --- the pass ------------------------------------------------------
    def run(self):
        toks = self.toks
        facts = self.facts
        i, n = 0, len(toks)
        while i < n:
            kind, value, line = toks[i]
            if kind == "p":
                if value == "{":
                    self.depth += 1
                    self.push({"kind": "block", "name": "", "depth": self.depth})
                    self.pending = []
                    self.stmt_assign = False
                elif value == "}":
                    while self.scopes and self.scopes[-1]["depth"] >= self.depth:
                        self.pop()
                    self.depth = max(0, self.depth - 1)
                    self.pending = []
                    self.stmt_assign = False
                elif value == ";":
                    if self.scopes and self.scopes[-1].get("enum"):
                        self.scopes[-1]["enum"] = False
                    self.pending = []
                    self.stmt_assign = False
                elif value == "=":
                    self.stmt_assign = True
                elif value == "@":
                    if i + 1 < n and toks[i + 1][1] == "interface":
                        i = self.type_declared(i + 1)
                        continue
                    note, i = self.read_annotation(i)
                    self.pending.append(note)
                    self.immediate(note)
                    continue
                i += 1
                continue
            if kind == "i":
                prev = toks[i - 1][1] if i else ""
                scope = self.scopes[-1] if self.scopes else None
                top = scope is None or scope["kind"] == "type"
                if value == "package" and not self.scopes and not facts["package"]:
                    j = i + 1
                    parts = []
                    while j < n and toks[j][1] != ";":
                        parts.append(toks[j][1])
                        j += 1
                    facts["package"] = "".join(parts)
                    i = j + 1
                    continue
                if value == "import" and not self.scopes:
                    j = i + 1
                    parts = []
                    while j < n and toks[j][1] != ";":
                        parts.append(toks[j][1])
                        j += 1
                    facts["imports"].append(["".join(parts), line])
                    i = j + 1
                    continue
                if (
                    value in TYPE_WORDS
                    and prev not in (".", "::")
                    and i + 1 < n
                    and toks[i + 1][0] == "i"
                    and (top or scope is None)
                ):
                    i = self.type_declared(i)
                    continue
                if (
                    top
                    and scope is not None
                    and i + 1 < n
                    and toks[i + 1][:2] == ("p", "(")
                    and value not in NOT_METHODS
                    and prev not in (".", "new", "=")
                    and not self.stmt_assign
                    and not scope.get("enum")
                ):
                    j = self.method_declared(i, scope)
                    if j is not None:
                        i = j
                        continue
                self.call_site(i)
                if (
                    value in READ_CALLS
                    and i + 3 < n
                    and toks[i + 1][1] == "("
                    and toks[i + 2][0] == "s"
                ):
                    self.setting(toks[i + 2][1], toks[i + 2][2], self.part())
                if (
                    value == "String"
                    and i >= 1
                    and toks[i - 1][1] == "final"
                    and scope is not None
                    and scope["kind"] == "type"
                    and i + 4 < n
                    and toks[i + 1][0] == "i"
                    and toks[i + 2][1] == "="
                    and toks[i + 3][0] == "s"
                    and toks[i + 4][1] == ";"
                ):
                    facts["consts"].append(
                        [
                            scope["name"] + "." + toks[i + 1][1],
                            string_value(toks[i + 3][1]),
                        ]
                    )
                if (
                    reference_ok(value)
                    and prev != "@"
                    and not (prev == "." and toks[i - 1][0] == "p")
                    and value[0].isupper()
                ):
                    self.mention(toks, i)
            elif kind == "s":
                self.sql(value, line)
            i += 1
        if self.depth != 0 or (not facts["types"] and self.toks and not self.is_info()):
            facts["status"] = "partial"
        return facts

    def is_info(self):
        return any(t[1] in ("module", "package") for t in self.toks[:3]) or not any(
            t[1] in TYPE_WORDS for t in self.toks
        )


def java_facts(text):
    """The facts of one Java file (see the top of this module)."""
    return Reader(text).run()
