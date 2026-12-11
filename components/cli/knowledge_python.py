"""Python facts for the fact index, read with the standard library's ``ast``.

Imports, definitions with lines, the imported names each function or class uses,
``__main__`` blocks, Flask and FastAPI route decorators, environment reads, SQL text
and ``__tablename__``. Console scripts come from pyproject.toml and setup.cfg
(knowledge_config.python_scripts). The result depends only on the text.
"""

import ast
import re

if __package__:
    from . import knowledge_config
else:
    import knowledge_config

ROUTE_VERBS = {"get", "post", "put", "delete", "patch", "head", "options", "websocket"}
MAX_REFS = 4000
MAX_INTERFACES = 4000
HTTP_VERBS = {"get", "post", "put", "delete", "patch", "head", "options"}
HTTP_MODULES = {"requests", "httpx"}
PRODUCE_CALLS = {"send", "produce", "send_and_wait"}
CONSUMER_TYPES = {"KafkaConsumer", "AIOKafkaConsumer"}


class Visitor(ast.NodeVisitor):
    def __init__(self):
        self.facts = {
            "lang": "python",
            "status": "ok",
            "imports": [],
            "defs": {},
            "refs": [],
            "entries": [],
            "tables": [],
            "settings": [],
            "interfaces": [],
            "dynamic": 0,
            "comments": [],
        }
        self.parts = []
        self.locals = {}
        self.seen = set()

    def part(self):
        return ".".join(self.parts)

    def mark(self, chain, line):
        if len(self.facts["refs"]) >= MAX_REFS:
            return
        key = (self.part(), tuple(chain))
        if key not in self.seen:
            self.seen.add(key)
            self.facts["refs"].append([self.part(), chain, line])

    def visit_Import(self, node):
        for alias in node.names:
            local = alias.asname or alias.name.split(".")[0]
            self.locals[local] = True
            self.facts["imports"].append(
                {
                    "module": alias.name,
                    "name": "",
                    "asname": alias.asname or "",
                    "level": 0,
                    "line": node.lineno,
                }
            )

    def visit_ImportFrom(self, node):
        for alias in node.names:
            if alias.name == "*":
                continue
            self.locals[alias.asname or alias.name] = True
            self.facts["imports"].append(
                {
                    "module": node.module or "",
                    "name": alias.name,
                    "asname": alias.asname or "",
                    "level": node.level or 0,
                    "line": node.lineno,
                }
            )

    def visit_ClassDef(self, node):
        self.define(node)
        self.parts.append(node.name)
        for base in node.bases:
            self.visit(base)
        for item in node.body:
            self.table_name(item)
            self.visit(item)
        self.parts.pop()

    def table_name(self, item):
        if isinstance(item, ast.Assign) and isinstance(item.value, ast.Constant):
            for target in item.targets:
                if (
                    isinstance(target, ast.Name)
                    and target.id in ("__tablename__", "db_table")
                    and isinstance(item.value.value, str)
                ):
                    self.facts["tables"].append(
                        {
                            "table": item.value.value.lower(),
                            "line": item.lineno,
                            "part": self.part(),
                            "access": "map",
                        }
                    )

    def define(self, node):
        name = ".".join(self.parts + [node.name])
        self.facts["defs"][name] = node.lineno
        words = (ast.get_docstring(node, clean=True) or "").strip()
        words = words.splitlines()[0].strip() if words else ""
        if words:
            self.facts["comments"].append(
                {"part": name, "line": node.lineno, "text": words}
            )

    def visit_FunctionDef(self, node):
        self.define(node)
        for decorator in node.decorator_list:
            self.route(decorator, node)
            self.visit(decorator)
        self.parts.append(node.name)
        for child in ast.iter_child_nodes(node):
            if child not in node.decorator_list:
                self.visit(child)
        self.parts.pop()

    visit_AsyncFunctionDef = visit_FunctionDef

    def route(self, decorator, node):
        if not (
            isinstance(decorator, ast.Call)
            and isinstance(decorator.func, ast.Attribute)
        ):
            return
        verb = decorator.func.attr.lower()
        if verb != "route" and verb not in ROUTE_VERBS:
            return
        if (
            verb != "patch"  # ``mock.patch(target)`` is not a route
            and decorator.args
            and not isinstance(decorator.args[0], ast.Constant)
        ):
            self.facts["dynamic"] += 1
            return
        if not (
            decorator.args
            and isinstance(decorator.args[0], ast.Constant)
            and isinstance(decorator.args[0].value, str)
            and decorator.args[0].value.startswith("/")
        ):
            return
        path = decorator.args[0].value
        methods = []
        if verb == "route":
            for keyword in decorator.keywords:
                if keyword.arg == "methods" and isinstance(
                    keyword.value, (ast.List, ast.Tuple)
                ):
                    methods = [
                        e.value.upper()
                        for e in keyword.value.elts
                        if isinstance(e, ast.Constant) and isinstance(e.value, str)
                    ]
            methods = methods or ["GET"]
        else:
            methods = [verb.upper()]
        handler = ".".join(self.parts + [node.name])
        for method in methods:
            self.interface(
                "offer", "http", "%s %s" % (method, path), node.lineno, handler
            )
            self.facts["entries"].append(
                {
                    "kind": "http",
                    "name": "%s %s" % (method, path),
                    "line": node.lineno,
                    "handler": handler,
                }
            )

    def visit_If(self, node):
        test = node.test
        if (
            isinstance(test, ast.Compare)
            and isinstance(test.left, ast.Name)
            and test.left.id == "__name__"
            and test.comparators
            and isinstance(test.comparators[0], ast.Constant)
            and test.comparators[0].value == "__main__"
        ):
            handler = ""
            for sub in ast.walk(node):
                if (
                    isinstance(sub, ast.Call)
                    and isinstance(sub.func, ast.Name)
                    and sub.func.id not in ("SystemExit", "exit", "print", "quit")
                ):
                    handler = sub.func.id
                    break
            self.facts["entries"].append(
                {"kind": "main", "name": "", "line": node.lineno, "handler": handler}
            )
        self.generic_visit(node)

    def visit_Constant(self, node):
        if isinstance(node.value, str) and knowledge_config.looks_like_sql(node.value):
            for table, access in knowledge_config.sql_tables(
                " ".join(node.value.split())
            ):
                self.facts["tables"].append(
                    {
                        "table": table,
                        "line": node.lineno,
                        "part": self.part(),
                        "access": access,
                    }
                )

    def visit_Subscript(self, node):
        if self.environ(node.value):
            key = node.slice
            if isinstance(key, ast.Constant) and isinstance(key.value, str):
                self.read_setting(key.value, node.lineno)
        self.generic_visit(node)

    @staticmethod
    def environ(node):
        return (
            isinstance(node, ast.Attribute)
            and node.attr == "environ"
            and isinstance(node.value, ast.Name)
            and node.value.id == "os"
        )

    def read_setting(self, key, line):
        self.facts["settings"].append(
            {"key": key, "line": line, "part": self.part(), "prefix": False}
        )

    def interface(self, role, kind, name, line, part=None, target=""):
        if name is None:
            self.facts["dynamic"] += 1
        elif len(self.facts["interfaces"]) < MAX_INTERFACES:
            self.facts["interfaces"].append(
                {
                    "role": role,
                    "kind": kind,
                    "name": name,
                    "line": line,
                    "part": self.part() if part is None else part,
                    "target": target,
                }
            )

    @staticmethod
    def segment_ends(values, position):
        """Whether the hole at ``position`` is a whole path segment: what follows it
        is the end, a slash, or a query."""
        if position + 1 == len(values):
            return True
        after = values[position + 1]
        return (
            isinstance(after, ast.Constant)
            and isinstance(after.value, str)
            and after.value[:1] in ("/", "?", "#")
        )

    @staticmethod
    def literal(node, template=False):
        """The text of a string literal, or None when the value is anything else. With
        ``template``, an f-string that starts with text is read too, each variable
        becoming ``{}`` (for a URL path, not for a topic)."""
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value
        if template and isinstance(node, ast.JoinedStr):
            text = ""
            for position, part in enumerate(node.values):
                if isinstance(part, ast.Constant) and isinstance(part.value, str):
                    text += part.value
                elif (
                    isinstance(part, ast.FormattedValue)
                    and (
                        "?" in text
                        or (
                            text.endswith("/")
                            and Visitor.segment_ends(node.values, position)
                        )
                    )
                    and part.format_spec is None
                ):
                    text += "{}"
                else:
                    return None
            return text
        return None

    @staticmethod
    def split_url(text):
        """(path, host) of a literal URL (no scheme, no query), or (None, "") when the
        text is neither a path nor a full URL, or its host is not literal."""
        host = ""
        if text is None:
            return None, ""
        match = re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://([^/]*)(/.*)?$", text)
        if match:
            host, text = match.group(1), match.group(2) or "/"
            host = host.rpartition("@")[2].split(":")[0]
            if not host or "{" in host:
                return None, ""
        elif not text.startswith("/"):
            return None, ""
        return re.split(r"[?#]", text, maxsplit=1)[0], host

    def argument(self, node, position, keyword):
        """A call's positional argument or, failing that, its keyword."""
        if len(node.args) > position and not isinstance(
            node.args[position], ast.Starred
        ):
            return node.args[position]
        for item in node.keywords:
            if item.arg == keyword:
                return item.value
        return None

    def http_call(self, node, verb, target, module):
        """One client call. Beside ``requests`` and ``httpx`` themselves, a session or
        client is only counted when its URL is built, because ``session.get(key)``
        is often not an HTTP call."""
        if target is None:
            return
        text = self.literal(target, True)
        path, host = self.split_url(text)
        if path is not None and verb:
            self.interface(
                "call", "http", "%s %s" % (verb.upper(), path), node.lineno, None, host
            )
        elif module or (
            text is None and isinstance(target, (ast.JoinedStr, ast.BinOp, ast.Call))
        ):
            self.interface("call", "http", None, node.lineno)

    def read_interfaces(self, node):
        """Client calls and message producers and consumers with literal names."""
        func = node.func
        chain = self.chain_of(func) if isinstance(func, ast.Attribute) else None
        if isinstance(func, ast.Name) and func.id in CONSUMER_TYPES:
            for arg in node.args:
                text = self.literal(arg)
                self.interface("offer", "message", text, node.lineno)
            return
        if not chain or len(chain) < 2:
            return
        receiver, attr = chain[:-1], chain[-1]
        last = receiver[-1].lower()
        module = receiver[0] in HTTP_MODULES
        http = module or last.endswith(("session", "client"))
        if http and attr in HTTP_VERBS:
            self.http_call(node, attr.upper(), self.argument(node, 0, "url"), module)
        elif http and attr == "request":
            verb = self.literal(self.argument(node, 0, "method"))
            self.http_call(node, verb, self.argument(node, 1, "url"), module)
        elif attr in PRODUCE_CALLS and ("producer" in last or "kafka" in last):
            topic = self.argument(node, 0, "topic")
            if topic is not None:
                self.interface("call", "message", self.literal(topic), node.lineno)
        elif attr == "subscribe" and ("consumer" in last or "kafka" in last):
            topics = self.argument(node, 0, "topics")
            if isinstance(topics, (ast.List, ast.Tuple, ast.Set)):
                for item in topics.elts:
                    self.interface("offer", "message", self.literal(item), node.lineno)
            elif topics is not None:
                self.interface("offer", "message", None, node.lineno)

    def visit_Call(self, node):
        func = node.func
        self.read_interfaces(node)
        if (
            node.args
            and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, str)
        ):
            name = node.args[0].value
            if isinstance(func, ast.Attribute) and (
                (
                    func.attr == "getenv"
                    and isinstance(func.value, ast.Name)
                    and func.value.id == "os"
                )
                or (func.attr in ("get", "pop") and self.environ(func.value))
            ):
                self.read_setting(name, node.lineno)
        self.generic_visit(node)

    def chain_of(self, node):
        names = []
        while isinstance(node, ast.Attribute):
            names.append(node.attr)
            node = node.value
        if isinstance(node, ast.Name):
            names.append(node.id)
            return names[::-1]
        return None

    def visit_Attribute(self, node):
        chain = self.chain_of(node)
        if chain and chain[0] in self.locals:
            self.mark(chain[:4], node.lineno)
            return
        self.generic_visit(node)

    def visit_Name(self, node):
        if node.id in self.locals and isinstance(node.ctx, ast.Load):
            self.mark([node.id], node.lineno)


def python_facts(text):
    """The facts of one Python file; ``status`` is ``partial`` when it doesn't parse."""
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return {
            "lang": "python",
            "status": "partial",
            "imports": [],
            "defs": {},
            "refs": [],
            "entries": [],
            "tables": [],
            "settings": [],
            "interfaces": [],
            "dynamic": 0,
            "comments": [],
        }
    visitor = Visitor()
    try:
        # imports first (module level and nested) so a use before a late import still links
        imports = [
            n for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom))
        ]
        for node in imports:
            visitor.visit(node)
        skip = set(map(id, imports))
        for node in tree.body:
            if id(node) not in skip:
                visitor.visit(node)
    except (RecursionError, MemoryError):
        # a file nested too deeply to walk: keep what was read
        visitor.facts["status"] = "partial"
    return visitor.facts
