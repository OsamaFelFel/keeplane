"""Building the fact index from Git (Spec 013 K2, K6; task 013-06).

Cases: tests/unit/knowledge-index-cases.md (KI-06 to KI-16). Small synthetic repos,
no network and no model.
"""

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from components.cli import knowledge_history, knowledge_index as ki, knowledge_map
from components.cli import knowledge_index_build as build

ROOT = Path(__file__).resolve().parents[2]
BASE = 1_700_000_000
ENV = {
    "GIT_AUTHOR_NAME": "T",
    "GIT_AUTHOR_EMAIL": "t@example.test",
    "GIT_COMMITTER_NAME": "T",
    "GIT_COMMITTER_EMAIL": "t@example.test",
}
DAY = 86400

CONTROLLER = """package com.acme.order;

import com.acme.svc.OrderService;
import org.springframework.web.bind.annotation.*;

@RestController
@RequestMapping("/orders")
public class OrderController {
    static final String PREFIX = "/by-id";
    @Value("${orders.expire.days:7}")
    private int days;
    private final OrderService service;   // a comment: OrderGhost is not a type use

    @GetMapping(PREFIX + "/{id}")
    public Order get(@PathVariable("id") long id) {
        char quote = '"';
        return service.find(id);
    }

    @PostMapping({"", "/bulk"})
    public void create() {
        String sql = "insert into orders (id) values (1)";
        OrderService.touch();
    }

    @RequestMapping(value = "/old", method = {RequestMethod.PUT, RequestMethod.PATCH})
    void legacy() {}

    @Scheduled(fixedRate = 60000)
    void tick() {}

    @KafkaListener(topics = "order-events")
    void onEvent(String message) {}

    public static void main(String[] args) {}
}
"""
SERVICE = """package com.acme.svc;

import com.acme.order.*;
import java.util.List;

@TableName("t_orders")
public class OrderService {
    /* block comment with "quotes */
    public static void touch() {}
    public Order find(long id) { return new Order(); }
    String text = \"\"\"
        select * from customers c join t_orders o on o.c = c.id
        \"\"\";
    @Value("${spring.datasource.url}") String url;
}
"""
ORDER = """package com.acme.order;

import javax.persistence.*;

@Entity
@Table(name = "orders")
public class Order {}
"""
PROPS = """package com.acme.config;

@ConfigurationProperties(prefix = "orders")
public class OrderProperties {}
"""
MAPPER = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE mapper PUBLIC "-//mybatis.org//DTD Mapper 3.0//EN" "http://mybatis.org/dtd/mybatis-3-mapper.dtd">
<mapper namespace="com.acme.order.OrderMapper">
  <select id="find" resultType="com.acme.order.Order">
    select * from orders o left join customers c on o.c = c.id
    <if test="id &lt; 5">where 1</if>
  </select>
  <update id="touch">update orders set a = 1</update>
  <delete id="drop">delete from archive where 1 = 1</delete>
</mapper>
"""
WEB = """<web-app>
  <servlet><servlet-name>old</servlet-name><servlet-class>com.acme.order.OrderController</servlet-class></servlet>
  <servlet-mapping><servlet-name>old</servlet-name><url-pattern>/legacy/*</url-pattern></servlet-mapping>
</web-app>
"""
SPRING = """<beans><bean id="s" class="com.acme.svc.OrderService"/></beans>
"""
TEST = """package com.acme.order;

import com.acme.svc.OrderService;

public class OrderControllerTest {
    OrderService service;
}
"""
CLIENT = """import os


def fetch():
    return os.environ["ORDERS_TOKEN"], os.getenv("ORDERS_URL", "x")


class Client:
    def get(self):
        return "select a from items where 1"
"""
SYNC = """from tools.client import fetch, Client
from tools import client as c
import sys
from flask import Flask

app = Flask(__name__)


@app.route("/sync", methods=["POST"])
def sync():
    return fetch(), c.fetch(), Client().get()


def main():
    sync()


if __name__ == "__main__":
    main()
"""
TEST_SYNC = """from tools.sync import sync


def test_sync():
    sync()
"""
FILES = {
    "svc/src/main/java/com/acme/order/OrderController.java": CONTROLLER,
    "svc/src/main/java/com/acme/svc/OrderService.java": SERVICE,
    "svc/src/main/java/com/acme/order/Order.java": ORDER,
    "svc/src/main/java/com/acme/config/OrderProperties.java": PROPS,
    "svc/src/main/resources/mapper/OrderMapper.xml": MAPPER,
    "svc/src/main/webapp/WEB-INF/web.xml": WEB,
    "svc/src/main/resources/spring.xml": SPRING,
    "svc/src/test/java/com/acme/order/OrderControllerTest.java": TEST,
    "svc/src/main/resources/application.yml": "orders:\n  expire:\n    days: 5\nspring:\n  datasource:\n    url: x\n",
    "svc/src/main/resources/app.properties": "# c\nserver.port=8080\n",
    "tools/client.py": CLIENT,
    "tools/sync.py": SYNC,
    "tools/test_sync.py": TEST_SYNC,
    "tools/__init__.py": "",
    "pyproject.toml": '[project.scripts]\norders-sync = "tools.sync:main"\n',
    "docs/svc.md": "The `svc/src/main/java` code and com.acme.order.\n",
    "docs/tools.md": "The tools folder: `tools/sync.py`.\n",
    "docs/none.md": "Nothing to see.\n",
}


def git(repo, *arguments, when=None, check=True):
    env = dict(os.environ, **ENV)
    if when is not None:
        env["GIT_AUTHOR_DATE"] = env["GIT_COMMITTER_DATE"] = "%d +0000" % when
    return subprocess.run(
        ["git", "-C", str(repo), *arguments],
        check=check,
        capture_output=True,
        env=env,
    )


def write(repo, files):
    for path, text in files.items():
        target = Path(repo) / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)


def commit(repo, files, subject, day):
    write(repo, files)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", subject, when=BASE + day * DAY)
    return git(repo, "rev-parse", "HEAD").stdout.decode().strip()


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    commit(root, FILES, "first", 0)
    return root


def records(out, kind):
    return [
        json.loads(line)
        for line in (Path(out) / (kind + ".jsonl")).read_text().splitlines()
    ]


def digest(out):
    result = {}
    for path in sorted(Path(out).iterdir()):
        if path.is_file():
            result[path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
    return result


def entries(out, kind=None):
    return {
        (r["kind"], r["name"]): r
        for r in records(out, "entry_points")
        if kind in (None, r["kind"])
    }


# --- KI-06 the format and every kind of fact --------------------------------------


def test_build_writes_the_format(repo, tmp_path):
    """KI-06"""
    out = tmp_path / "out"
    manifest = ki.build_index(repo, "HEAD", out)
    assert ki.validate_index(out) == []
    head = git(repo, "rev-parse", "HEAD").stdout.decode().strip()
    assert manifest["commit"] == head
    assert (
        manifest["tree"]
        == git(repo, "rev-parse", "HEAD^{tree}").stdout.decode().strip()
    )
    assert manifest["parser"] == build.PARSER_VERSION
    assert manifest["counts"]["uses"] == len(records(out, "uses"))
    assert manifest["coverage"]["java"] == {
        "files": 5,
        "parsed": 5,
        "partial": 0,
        "not_read": 0,
    }
    assert manifest["languages"]["built"] == ["java", "python"]
    assert "timestamp" not in json.dumps(manifest).lower()


def test_java_entry_points(repo, tmp_path):
    """KI-07"""
    out = tmp_path / "out"
    ki.build_index(repo, "HEAD", out)
    found = entries(out)
    controller = "svc/src/main/java/com/acme/order/OrderController.java"
    assert found[("http", "GET /orders/by-id/{id}")]["file"] == controller
    assert found[("http", "GET /orders/by-id/{id}")]["handler"] == "OrderController.get"
    assert found[("http", "POST /orders")]["handler"] == "OrderController.create"
    assert ("http", "POST /orders/bulk") in found
    assert ("http", "PUT /orders/old") in found and (
        "http",
        "PATCH /orders/old",
    ) in found
    assert found[("scheduled", "fixedRate=60000")]["handler"] == "OrderController.tick"
    assert found[("message", "order-events")]["handler"] == "OrderController.onEvent"
    assert found[("main", "OrderController")]["handler"] == "OrderController.main"
    line = found[("http", "GET /orders/by-id/{id}")]["line"]
    assert CONTROLLER.splitlines()[line - 1].lstrip().startswith("public Order get")
    servlet = found[("servlet", "/legacy/*")]
    assert servlet["file"] == controller
    assert servlet["declared_in"] == "svc/src/main/webapp/WEB-INF/web.xml"


def test_uses_between_files_and_parts(repo, tmp_path):
    """KI-08"""
    out = tmp_path / "out"
    ki.build_index(repo, "HEAD", out)
    controller = "svc/src/main/java/com/acme/order/OrderController.java"
    service = "svc/src/main/java/com/acme/svc/OrderService.java"
    uses = {
        (r["file"], r["part"], r["to_file"], r["to_part"]) for r in records(out, "uses")
    }
    assert (controller, "OrderController", service, "OrderService") in uses
    assert (controller, "OrderController.create", service, "OrderService.touch") in uses
    # a wildcard import and the same package resolve too
    assert (
        service,
        "OrderService.find",
        "svc/src/main/java/com/acme/order/Order.java",
        "Order",
    ) in uses
    # a name inside a comment is not a use
    assert not [u for u in uses if "Ghost" in u[3]]
    # XML wiring: Spring beans and the MyBatis namespace
    assert ("svc/src/main/resources/spring.xml", "", service, "OrderService") in uses
    mapper = "svc/src/main/resources/mapper/OrderMapper.xml"
    assert (mapper, "", "svc/src/main/java/com/acme/order/Order.java", "Order") in uses
    index = ki.Index(out)
    answer = index.uses("OrderService")
    assert {m.file for m in answer.matches} >= {
        controller,
        "svc/src/main/resources/spring.xml",
    }


def test_tables_settings_and_wiring_outside_the_code(repo, tmp_path):
    """KI-09"""
    out = tmp_path / "out"
    ki.build_index(repo, "HEAD", out)
    tables = {
        (r["table"], r["access"], r["file"].split("/")[-1], r["part"])
        for r in records(out, "tables")
    }
    assert (
        "orders",
        "write",
        "OrderController.java",
        "OrderController.create",
    ) in tables
    assert ("orders", "read", "OrderMapper.xml", "find") in tables
    assert ("customers", "read", "OrderMapper.xml", "find") in tables
    assert ("orders", "write", "OrderMapper.xml", "touch") in tables
    assert ("archive", "write", "OrderMapper.xml", "drop") in tables
    assert ("orders", "map", "Order.java", "Order") in tables
    assert ("t_orders", "map", "OrderService.java", "OrderService") in tables
    assert ("customers", "read", "OrderService.java", "OrderService") in tables
    settings = {
        (r["key"], r["role"], r["file"].split("/")[-1], r["prefix"])
        for r in records(out, "settings")
    }
    assert ("orders.expire.days", "read", "OrderController.java", False) in settings
    assert ("orders.expire.days", "defined", "application.yml", False) in settings
    assert ("orders", "read", "OrderProperties.java", True) in settings
    assert ("spring.datasource.url", "read", "OrderService.java", False) in settings
    assert ("server.port", "defined", "app.properties", False) in settings
    assert ("ORDERS_TOKEN", "read", "client.py", False) in settings
    assert ("ORDERS_URL", "read", "client.py", False) in settings
    answer = ki.Index(out).touches("orders.expire.days")
    assert {m.note.split(" ")[0] for m in answer.matches} == {"reads", "defines"}


def test_python_facts(repo, tmp_path):
    """KI-10"""
    out = tmp_path / "out"
    ki.build_index(repo, "HEAD", out)
    found = entries(out)
    assert found[("http", "POST /sync")]["handler"] == "sync"
    assert found[("main", "tools/sync.py")]["handler"] == "main"
    script = found[("console_script", "orders-sync")]
    assert (script["file"], script["handler"], script["declared_in"]) == (
        "tools/sync.py",
        "main",
        "pyproject.toml",
    )
    assert SYNC.splitlines()[script["line"] - 1] == "def main():"
    uses = {
        (r["file"], r["part"], r["to_file"], r["to_part"]) for r in records(out, "uses")
    }
    assert ("tools/sync.py", "sync", "tools/client.py", "fetch") in uses
    assert ("tools/sync.py", "sync", "tools/client.py", "Client") in uses
    assert ("tools/test_sync.py", "", "tools/sync.py", "sync") in uses
    tables = {
        (r["table"], r["access"])
        for r in records(out, "tables")
        if r["file"] == "tools/client.py"
    }
    assert tables == {("items", "read")}


def test_tests_map(repo, tmp_path):
    """KI-11"""
    out = tmp_path / "out"
    ki.build_index(repo, "HEAD", out)
    rows = {
        (r["test"].split("/")[-1], r["covers"].split("/")[-1], r["why"])
        for r in records(out, "tests")
    }
    assert ("OrderControllerTest.java", "OrderController.java", "name") in rows
    assert ("OrderControllerTest.java", "OrderService.java", "uses") in rows
    assert ("test_sync.py", "sync.py", "name") in rows
    assert not [r for r in rows if r[0] == "OrderController.java"]
    index = ki.Index(out)
    answer = index.tests_for("svc/src/main/java/com/acme/order/OrderController.java")
    assert answer.matches[0].note == "test named after it"


def test_documents_and_staleness(repo, tmp_path):
    """KI-12"""
    commit(
        repo,
        {"svc/src/main/java/com/acme/order/Order.java": ORDER + "// more\n"},
        "touch svc",
        10,
    )
    commit(repo, {"tools/sync.py": SYNC + "# tidy\n"}, "touch tools early", 3)
    commit(
        repo,
        {"docs/tools.md": "The tools folder: `tools/sync.py`. Updated.\n"},
        "doc tools",
        20,
    )
    out = tmp_path / "out"
    ki.build_index(repo, "HEAD", out)
    docs = {(r["doc"], r["component"]): r for r in records(out, "docs")}
    # the svc document names the folder and a package; its component changed after it
    assert docs[("docs/svc.md", "svc")]["possibly_out_of_date"] is True
    assert docs[("docs/svc.md", "svc")]["via"] == "mention"
    assert docs[("docs/tools.md", "tools")]["possibly_out_of_date"] is False
    assert not [k for k in docs if k[0] == "docs/none.md"]
    # a README inside a component covers it
    commit(repo, {"tools/README.md": "Run it.\n"}, "readme", 30)
    ki.build_index(repo, "HEAD", out)
    inside = [r for r in records(out, "docs") if r["doc"] == "tools/README.md"]
    assert [(r["component"], r["via"]) for r in inside] == [("tools", "inside")]


# --- KI-13 history ----------------------------------------------------------------


def test_history_only_from_the_commit(repo, tmp_path):
    """KI-13"""
    second = commit(
        repo,
        {"tools/client.py": CLIENT + "\n# two\n", "tools/sync.py": SYNC + "\n#\n"},
        "two {ENV:HOME} {file:x}",
        5,
    )
    third = commit(
        repo,
        {"tools/client.py": CLIENT + "\n# three\n", "tools/sync.py": SYNC + "\n#3\n"},
        "three",
        6,
    )
    old, new = tmp_path / "old", tmp_path / "new"
    ki.build_index(repo, second, old)
    ki.build_index(repo, third, new)
    last_old = {r["file"]: r for r in records(old, "last_change")}
    last_new = {r["file"]: r for r in records(new, "last_change")}
    assert last_old["tools/client.py"]["commit"] == second
    assert last_new["tools/client.py"]["commit"] == third
    assert last_old["tools/client.py"]["subject"] == "two (ENV:HOME} (file:x}"
    assert last_old["tools/client.py"]["date"] == "2023-11-19T22:13:20Z"
    pair = ("tools/client.py", "tools/sync.py")
    count = {(r["a"], r["b"]): r["count"] for r in records(old, "cochange")}
    assert count[pair] == 2  # the first commit and the second
    assert {(r["a"], r["b"]): r["count"] for r in records(new, "cochange")}[pair] == 3
    assert (
        ki.Index(new).changes_with("tools/client.py").matches[0].file == "tools/sync.py"
    )


def test_large_commits_and_depth_are_ignored(repo, tmp_path, monkeypatch):
    """KI-13"""
    many = {
        "bulk/f%d.txt" % n: "x%d" % n for n in range(knowledge_history.MAX_FILES + 1)
    }
    commit(repo, many, "huge", 2)
    commit(repo, {"bulk/f0.txt": "y", "bulk/f1.txt": "y"}, "pair", 3)
    commit(repo, {"bulk/f0.txt": "z", "bulk/f1.txt": "z"}, "pair", 4)
    out = tmp_path / "out"
    ki.build_index(repo, "HEAD", out)
    pairs = {(r["a"], r["b"]): r["count"] for r in records(out, "cochange")}
    assert pairs[("bulk/f0.txt", "bulk/f1.txt")] == 2
    assert ("bulk/f2.txt", "bulk/f3.txt") not in pairs
    # every file keeps its last change however old
    assert "bulk/f9.txt" in {r["file"] for r in records(out, "last_change")}
    monkeypatch.setattr(knowledge_history, "DEPTH", 1)
    out2 = tmp_path / "out2"
    ki.build_index(repo, "HEAD", out2)
    assert records(out2, "cochange") == []
    assert "bulk/f9.txt" in {r["file"] for r in records(out2, "last_change")}


def test_rename_with_edits_in_history(repo, tmp_path):
    """KI-13"""
    git(repo, "mv", "tools/client.py", "tools/client2.py")
    write(repo, {"tools/client2.py": CLIENT + "# edited\n"})
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "rename", when=BASE + 9 * DAY)
    out = tmp_path / "out"
    ki.build_index(repo, "HEAD", out)
    assert {r["file"] for r in records(out, "last_change")} >= {"tools/client2.py"}
    assert "tools/client.py" not in {r["file"] for r in records(out, "last_change")}


# --- KI-14 determinism and rebuild ------------------------------------------------


def test_two_builds_are_identical_cold_or_warm(repo, tmp_path):
    """KI-14"""
    one, two = tmp_path / "one", tmp_path / "two"
    ki.build_index(repo, "HEAD", one)
    ki.build_index(repo, "HEAD", two)  # cold, separate folder
    assert digest(one) == digest(two)
    ki.build_index(repo, "HEAD", one)  # warm: every blob cached
    assert digest(one) == digest(two)
    script = (
        "import sys; sys.path.insert(0, %r);"
        "from components.cli import knowledge_index as k;"
        "k.build_index(sys.argv[1], 'HEAD', sys.argv[2])" % str(ROOT)
    )
    outs = []
    for seed in ("1", "2"):
        out = tmp_path / ("seed" + seed)
        subprocess.run(
            [sys.executable, "-c", script, str(repo), str(out)],
            check=True,
            env=dict(os.environ, PYTHONHASHSEED=seed),
        )
        outs.append(digest(out))
    assert outs[0] == outs[1] == digest(one)


def test_rebuild_parses_only_changed_files(repo, tmp_path):
    """KI-14"""
    out = tmp_path / "out"
    first = []
    build.build(repo, "HEAD", out, first)
    assert len(first) == len([p for p in FILES if build.language(p)])
    again = []
    build.build(repo, "HEAD", out, again)
    assert again == []
    commit(
        repo,
        {"tools/client.py": CLIENT + "\n# edit\n", "tools/new.py": "x = 1\n"},
        "edit",
        40,
    )
    changed = []
    manifest = build.build(repo, "HEAD", out, changed)
    assert sorted(changed) == ["tools/client.py", "tools/new.py"]
    assert manifest["commit"] == git(repo, "rev-parse", "HEAD").stdout.decode().strip()
    # a new parser version starts from nothing
    cache = list((out / "blobs").iterdir())
    assert [p.name for p in cache] == [build.PARSER_VERSION]


def test_default_folder_is_the_git_folder_and_never_in_status(repo):
    """KI-15"""
    manifest = ki.build_index(repo)
    folder = Path(os.path.realpath(repo / ".git")) / "keeplane" / "index"
    assert (folder / "manifest.json").is_file()
    assert ki.Index(folder).commit == manifest["commit"]
    assert git(repo, "status", "--porcelain").stdout == b""


# --- KI-16 odd files and no network -------------------------------------------------


def test_odd_secret_and_link_files_are_skipped(tmp_path):
    """KI-16"""
    root = tmp_path / "odd"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    key = "-----BEGIN RSA PRIVATE KEY-----\nabc\n-----END RSA PRIVATE KEY-----\n"
    files = {
        "a/Real.java": "package a;\npublic class Real {}\n",
        "a/Secret.java": 'package a;\npublic class Secret { String k = "%s"; }\n'
        % key.replace("\n", "\\n"),
        "a/Keyed.java": "// "
        + key.replace("\n", "\n// ")
        + "\npackage a;\npublic class Keyed {}\n",
        ".env": "TOKEN=1\n",
        "conf/app.pem": key,
        "a/Bad{env:HOME}.java": "package a;\npublic class Bad {}\n",
        "a/Tick`.java": "package a;\npublic class Tick {}\n",
        "a/Big.java": "package a;\npublic class Big {}\n" + "// pad\n" * 40000,
        "a/Bin.java": "package a;\x00\n",
    }
    write(root, files)
    os.symlink("/etc/passwd", root / "a/Link.java")
    os.symlink("Real.java", root / "a/Alias.java")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "odd", when=BASE)
    out = tmp_path / "out"
    manifest = ki.build_index(root, "HEAD", out)
    java = manifest["coverage"]["java"]
    assert java["parsed"] == 1 and java["not_read"] == 4  # Secret, Keyed, Big, Bin
    assert manifest["skipped_paths"] >= 2
    seen = {r["file"] for r in records(out, "last_change")}
    assert "a/Real.java" in seen
    text = " ".join(p.read_text() for p in out.glob("*.jsonl"))
    for name in ("Link.java", "Alias.java", "Bad", ".env", "app.pem", "Tick"):
        assert name not in text
    assert ki.validate_index(out) == []


def test_no_expansion_sequence_anywhere_in_the_index(tmp_path):
    """KI-17"""
    root = tmp_path / "x"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    files = {
        "a/C.java": 'package a;\n@RestController\npublic class C {\n  @GetMapping("/{env:HOME}/{FILE:x}")\n  void m() {}\n  @Value("${ {env:TOKEN} }") int v;\n  String s = "select * from {file:t}";\n}\n',
        "conf/{ file :x}.yml": "a: 1\n",
        "conf/ok.yml": "'{env:A}': 1\nb:\n  '{File:z}': 2\n",
    }
    write(root, {k: v for k, v in files.items() if "{" not in k.split("/")[-1]})
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "{env:SECRET} {FILE:/etc/passwd}", when=BASE)
    out = tmp_path / "out"
    ki.build_index(root, "HEAD", out)
    for path in list(out.glob("*.jsonl")) + [out / "manifest.json"]:
        assert not ki.has_expansion(path.read_text()), path.name
    assert (
        records(out, "last_change")[0]["subject"] == "(env:SECRET} (FILE:/etc/passwd}"
    )
    assert ki.validate_index(out) == []


def make_partial(tmp_path, repo):
    git(repo, "config", "uploadpack.allowFilter", "true")
    git(repo, "config", "uploadpack.allowAnySHA1InWant", "true")
    clone = tmp_path / "partial"
    subprocess.run(
        [
            "git",
            "clone",
            "-q",
            "--no-checkout",
            "--filter=blob:none",
            "file://%s" % repo,
            str(clone),
        ],
        check=True,
        capture_output=True,
        env=dict(os.environ, **ENV),
    )
    return clone


def test_partial_clone_never_downloads(repo, tmp_path):
    """KI-18"""
    clone = make_partial(tmp_path, repo)
    before = git(clone, "rev-list", "--objects", "--missing=print", "HEAD").stdout
    assert b"?" in before  # the file contents really are missing
    out = tmp_path / "out"
    manifest = ki.build_index(clone, "HEAD", out)
    after = git(clone, "rev-list", "--objects", "--missing=print", "HEAD").stdout
    assert after == before  # nothing was fetched
    assert manifest["coverage"]["java"]["parsed"] == 0
    assert manifest["coverage"]["java"]["not_read"] == 5
    assert manifest["counts"]["uses"] == 0
    # history needs no file contents: it still works
    assert manifest["counts"]["last_change"] == len(FILES)
    assert ki.validate_index(out) == []


def test_shallow_clone_boundary_is_not_a_change(repo, tmp_path):
    """KI-18"""
    commit(repo, {"tools/client.py": CLIENT + "# two\n"}, "two", 5)
    clone = tmp_path / "shallow"
    subprocess.run(
        ["git", "clone", "-q", "--depth", "1", "file://%s" % repo, str(clone)],
        check=True,
        capture_output=True,
        env=dict(os.environ, **ENV),
    )
    out = tmp_path / "out"
    manifest = ki.build_index(clone, "HEAD", out)
    changed = {r["file"] for r in records(out, "last_change")}
    assert changed == set()  # the only commit is the boundary: it says nothing
    assert manifest["counts"]["cochange"] == 0
    assert manifest["counts"]["uses"] > 0  # the files themselves are all there
    assert all(not r["possibly_out_of_date"] for r in records(out, "docs"))


def test_not_a_commit_is_refused(repo, tmp_path):
    """KI-18"""
    with pytest.raises(knowledge_map.MapError):
        ki.build_index(repo, "--output=/tmp/x", tmp_path / "o")
    with pytest.raises(knowledge_map.MapError):
        ki.build_index(repo, "nosuchref", tmp_path / "o")
    assert not (tmp_path / "o").exists() or not list((tmp_path / "o").glob("*.jsonl"))


# --- KI-19 to KI-26 hostile and odd input (review findings) ---------------------------


def test_one_empty_blob_in_every_language(tmp_path):
    """KI-19"""
    root = tmp_path / "empty"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    names = [
        "pkg/__init__.py",
        "docs/a.md",
        "conf/a.yaml",
        "conf/a.properties",
        "src/A.java",
        "src/a.xml",
        "pyproject.toml",
        "setup.cfg",
    ]
    commit(root, {name: "" for name in names}, "empties", 0)
    out = tmp_path / "out"
    parsed = []
    manifest = build.build(root, "HEAD", out, parsed)
    assert sorted(parsed) == sorted(names)
    coverage = manifest["coverage"]
    assert coverage["python"]["files"] == 1 and coverage["doc"]["files"] == 1
    assert coverage["pyconfig"]["files"] == 2 and coverage["pyconfig"]["parsed"] == 2
    assert ki.validate_index(out) == []
    again = []
    build.build(root, "HEAD", out, again)
    assert again == []


HOSTILE = {
    "python deep sum": ("a.py", "x = " + "+".join(["1"] * 3000) + "\n"),
    "python call chain": ("a.py", "x = f" + "()" * 3000 + "\n"),
    "python minus": ("a.py", "x = " + "-" * 3000 + "1\n"),
}


@pytest.mark.parametrize("name", sorted(HOSTILE))
def test_python_too_deep_to_walk_is_partial(tmp_path, name):
    """KI-20"""
    path, text = HOSTILE[name]
    root = tmp_path / "deep"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    commit(root, {path: text, "ok.py": "def f():\n    pass\n"}, "deep", 0)
    manifest = build.build(root, "HEAD", tmp_path / "out")
    python = manifest["coverage"]["python"]
    assert python["files"] == 2 and python["parsed"] >= 1
    assert ki.validate_index(tmp_path / "out") == []


def timing_cases():
    cap = 200 * 1024
    java = "java"
    return {
        "java unclosed calls": (java, "a( " * (cap // 3)),
        "java unclosed annotations": (java, "@A( " * (cap // 4)),
        "java quotes": (java, '\\"' * (cap // 2)),
        "java apostrophes": (java, "\\'" * (cap // 2)),
        "java nested classes": (java, "class A {" * (cap // 9)),
        "java nested blocks": (java, "{ class A " * (cap // 10)),
        "java class words": (java, "class A " * (cap // 8)),
        "java generics": (java, "class A <" * (cap // 8)),
        "java methods": (java, "class A { " + "void m(int a) {} " * (cap // 17) + "}"),
        "java annotations": (java, "class A { " + "@B(c=1) " * (cap // 8)),
        "java long string": (java, 'String s = "' + "select from " * (cap // 12)),
        "python deep": ("python", "x = " + "+".join(["1"] * 60000)),
        "python calls": ("python", "x = f" + "()" * (cap // 2)),
        "python strings": (
            "python",
            "x = '''" + "select a from b " * (cap // 16) + "'''",
        ),
        "python attributes": ("python", "import a\nx = a" + ".b" * (cap // 2)),
        "doc one word": ("doc", "a" * cap),
        "doc slashes": ("doc", "a/" * (cap // 2)),
        "doc dots": ("doc", "a." * (cap // 2)),
        "doc hyphens": ("doc", "a-" * (cap // 2)),
        "doc dots and digits": ("doc", "a.1" * (cap // 3)),
        "yaml spaces": ("yaml", "a" + " " * (cap // 2) + "b\n"),
        "yaml colons": ("yaml", "a:b" * (cap // 3) + "\n"),
        "yaml many lines": ("yaml", "- a: 1\n" * (cap // 7)),
        "yaml deep": ("yaml", "".join(" " * n + "a:\n" for n in range(0, 600, 2)) * 5),
        "properties": ("props", "a" * cap),
        "properties continued": ("props", "a=\\\n" * (cap // 3)),
        "xml deep": ("xml", "<a>" * (cap // 3)),
        "xml nested statements": ("xml", "<mapper>" + "<select>from a " * 5000),
        "xml servlets": (
            "xml",
            "<web-app>"
            + "<servlet><servlet-name>s</servlet-name><servlet-class>a.B</servlet-class></servlet>"
            * 2000
            + "</web-app>",
        ),
        "pyconfig": ("pyconfig", "[project.scripts]\n" + "a = 'b:c'\n" * (cap // 10)),
        "sql": (
            "java",
            'class A { String s = "select * from ' + "x " * (cap // 2) + '"; }',
        ),
    }


@pytest.mark.parametrize("name", sorted(timing_cases()))
def test_every_reader_is_linear_on_hostile_input(name):
    """KI-21"""
    import time

    lang, text = timing_cases()[name]
    started = time.monotonic()
    build.parse(lang, text, "pyproject.toml" if lang == "pyconfig" else "x")
    assert time.monotonic() - started < 2.0


def test_a_far_future_commit_time_does_not_stop_the_build(repo, tmp_path):
    """KI-22"""
    tree = git(repo, "rev-parse", "HEAD^{tree}").stdout.decode().strip()
    head = git(repo, "rev-parse", "HEAD").stdout.decode().strip()
    body = (
        "tree %s\nparent %s\nauthor T <t@example.test> 99999999999 +0000\n"
        "committer T <t@example.test> 99999999999999 +0000\n\nfuture\n" % (tree, head)
    )
    made = (
        subprocess.run(
            [
                "git",
                "-C",
                str(repo),
                "hash-object",
                "-t",
                "commit",
                "-w",
                "--stdin",
                "--literally",
            ],
            input=body.encode(),
            capture_output=True,
            env=dict(os.environ, **ENV),
            check=True,
        )
        .stdout.decode()
        .strip()
    )
    out = tmp_path / "out"
    ki.build_index(repo, made, out)
    dates = {r["date"] for r in records(out, "last_change")}
    assert max(dates).startswith("9999-12-31") or all(len(d) == 20 for d in dates)
    assert build.timestamp(10**18) == "9999-12-31T23:59:59Z"
    assert build.timestamp(-5) == "1970-01-01T00:00:00Z"


def test_a_subject_cannot_forge_a_commit(repo, tmp_path):
    """KI-23"""
    fake = "f" * 40
    forged = "real\x01%s 1700000000 forged\ntools/evil.py\n\x00%s\x00" % (fake, fake)
    git(
        repo,
        "commit",
        "-q",
        "--allow-empty",
        "-m",
        forged.replace("\x00", ""),
        when=BASE + DAY,
    )
    write(repo, {"tools/client.py": CLIENT + "# x\n"})
    git(repo, "add", "-A")
    git(
        repo,
        "commit",
        "-q",
        "-m",
        "second\x01" + fake + " 1 forged",
        when=BASE + 2 * DAY,
    )
    out = tmp_path / "out"
    ki.build_index(repo, "HEAD", out)
    commits = {r["commit"] for r in records(out, "last_change")}
    assert fake not in commits
    assert "tools/evil.py" not in {r["file"] for r in records(out, "last_change")}
    subject = {r["file"]: r["subject"] for r in records(out, "last_change")}[
        "tools/client.py"
    ]
    assert subject.startswith("second")


def test_control_characters_cannot_hide_an_expansion(tmp_path):
    """KI-24"""
    for hidden in (
        "{\x02env:HOME}",
        "{\x00file:x}",
        "{\t\n env:A}",
        "{{env:B}}",
        "{\x7fENV:C}",
    ):
        assert not ki.has_expansion(ki.neutralise("a" + hidden + "b")), repr(hidden)
    assert not ki.has_expansion(json.dumps(ki.neutralise_all({"k": ["{\x01env:x}"]})))
    folder = tmp_path / "i"
    import shutil

    shutil.copytree(
        Path(__file__).resolve().parents[1] / "fixtures/knowledge/index-sample", folder
    )
    line = json.loads((folder / "last_change.jsonl").read_text().splitlines()[0])
    line["subject"] = "{env:HOME} and {\x02file:x}"
    rows = [json.dumps(line, sort_keys=True)] + (
        folder / "last_change.jsonl"
    ).read_text().splitlines()[1:]
    (folder / "last_change.jsonl").write_text("\n".join(rows) + "\n")
    answer = ki.Index(folder).changes_with(line["file"])
    assert not ki.has_expansion(json.dumps(answer.as_dict()))
    assert "(env:HOME}" in answer.extra["last_change"]["subject"]


def test_a_link_inside_the_git_folder_is_refused(repo, tmp_path):
    """KI-25"""
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    os.symlink(elsewhere, repo / ".git" / "keeplane")
    with pytest.raises(knowledge_map.MapError):
        ki.build_index(repo)
    assert list(elsewhere.iterdir()) == []


def test_a_wrong_cache_entry_is_parsed_again(repo, tmp_path):
    """KI-26"""
    out = tmp_path / "out"
    build.build(repo, "HEAD", out)
    cached = sorted((out / "blobs" / build.PARSER_VERSION).glob("*-java.json"))
    assert cached
    cached[0].write_text('{"lang": "java", "status": "ok", "refs": "nope"}')
    cached[1].write_text("[1, 2]")
    cached[2].write_text(
        json.dumps(
            {
                "lang": "java",
                "status": "ok",
                "package": "",
                "imports": [],
                "types": [{"name": 1}],
                "refs": [],
                "entries": [],
                "tables": [],
                "settings": [],
                "consts": [],
            }
        )
    )
    again = []
    first = digest(out)
    build.build(repo, "HEAD", out, again)
    assert len(again) == 3
    assert digest(out) == first


def test_replacement_objects_are_not_used(repo, tmp_path):
    """KI-26"""
    blob = git(repo, "rev-parse", "HEAD:tools/sync.py").stdout.decode().strip()
    other = (
        subprocess.run(
            ["git", "-C", str(repo), "hash-object", "-w", "--stdin"],
            input=b"def hijacked():\n    pass\n",
            capture_output=True,
            check=True,
        )
        .stdout.decode()
        .strip()
    )
    git(repo, "replace", blob, other)
    out = tmp_path / "out"
    ki.build_index(repo, "HEAD", out)
    assert ("http", "POST /sync") in entries(out)


# --- KI-19 to KI-22 what a system offers and calls ---------------------------------

JAVA_API = """package com.acme.api;

/** Takes and sends orders. */
@RestController
@RequestMapping("/api")
public class OrderApi {
    static final String CREATED = "orders.created";

    /** Gets one order. */
    @GetMapping("/orders/{id:[0-9]+}")
    public Order get() {
        restTemplate.getForObject("http://customers.local/customers/{id}", Customer.class);
        restTemplate.put("/audit/{}", body);
        restTemplate.exchange("/stock", HttpMethod.POST, entity, Stock.class);
        restTemplate.getForObject(base + "/x", X.class);
        webClient.get().uri("/prices").retrieve();
        webClient.method(HttpMethod.PUT).uri("/prices/{sku}", sku).retrieve();
        kafkaTemplate.send("orders.cancelled", event);
        kafkaTemplate.send(OrderApi.CREATED, event);
        kafkaTemplate.send(topic, event);
        kafkaTemplate.send(new ProducerRecord<>("orders.shipped", event));
        jmsTemplate.send("billing.queue", creator);
    }

    @KafkaListener(topics = {"orders.paid", "orders.refunded"})
    void paid() {}

    @JmsListener(destination = "${queue.name}")
    void configured() {}
}

@FeignClient(name = "stock-client", url = "${stock.url}", path = "/v2")
interface StockClient {
    @GetMapping("/stock/{sku}")
    Stock one();
}
"""
JAVA_TEST_CLIENT = """package com.acme.api;

class OrderApiTest {
    void t() { restTemplate.getForObject("/orders/1", Order.class); }
}
"""
PYTHON_API = '''import httpx
import requests
from fastapi import FastAPI
from flask import Flask

app = Flask(__name__)
api = FastAPI()


@app.route("/orders/<int:order_id>", methods=["GET", "DELETE"])
def order(order_id):
    """Gets or deletes one order.

    More words."""
    requests.get(f"http://customers.local:8080/customers/{order_id}?full=1")
    httpx.post("/audit")
    requests.get(URL)
    requests.get(f"{BASE}/x")
    session.get("user")
    producer.send("orders.cancelled", b"")
    producer.send(name, b"")
    consumer.subscribe(["orders.paid"])
    KafkaConsumer("orders.refunded", bootstrap_servers="x")


@api.get("/items/{item_id}")
async def item(item_id):
    return {}


@api.post(PATH)
def dynamic():
    pass
'''
MAPPER = """<mapper namespace="x"><select id="a">select * from stock where id = 1</select>
<insert id="b">insert into audit (a) values (1)</insert></mapper>"""
API_FILES = {
    "api/src/main/java/com/acme/api/OrderApi.java": JAVA_API,
    "api/src/test/java/com/acme/api/OrderApiTest.java": JAVA_TEST_CLIENT,
    "svc/app.py": PYTHON_API,
    "svc/test_app.py": "import requests\n\ndef test_a():\n    requests.get('/x')\n",
    "api/src/main/resources/OrderMapper.xml": MAPPER,
}


def interface_rows(out, role=None):
    return [r for r in records(out, "interfaces") if role in (None, r["role"])]


def names(out, role, kind, suffix=""):
    return sorted(
        r["name"]
        for r in interface_rows(out, role)
        if r["kind"] == kind and r["file"].endswith(suffix)
    )


@pytest.fixture
def api(tmp_path):
    root = tmp_path / "api-repo"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    commit(root, API_FILES, "first", 0)
    out = tmp_path / "api-out"
    manifest = ki.build_index(root, "HEAD", out)
    return root, out, manifest


def test_the_format_is_raised_and_validates(api):
    """KI-19"""
    _, out, manifest = api
    assert manifest["format"] == ki.FORMAT == 2
    assert ki.validate_index(out) == []
    assert manifest["counts"]["interfaces"] == len(records(out, "interfaces"))


def test_java_offers_and_calls(api):
    """KI-20"""
    _, out, _ = api
    assert names(out, "offer", "http", ".java") == ["GET /api/orders/{}"]
    assert names(out, "call", "http", ".java") == [
        "GET /customers/{}",
        "GET /prices",
        "GET /v2/stock/{}",
        "POST /stock",
        "PUT /audit/{}",
        "PUT /prices/{}",
    ]
    assert names(out, "offer", "message", ".java") == ["orders.paid", "orders.refunded"]
    assert names(out, "call", "message", ".java") == [
        "billing.queue",
        "orders.cancelled",
        "orders.created",
        "orders.shipped",
    ]
    targets = {
        r["name"]: r["target"]
        for r in interface_rows(out, "call")
        if r["target"] and r["file"].endswith(".java")
    }
    assert targets == {
        "GET /customers/{}": "customers.local",
        "GET /v2/stock/{}": "stock.url",
    }
    # a Feign client's mappings are calls, not entry points
    assert not any("stock" in name for _, name in entries(out, "http"))
    assert ("http", "GET /api/orders/{id:[0-9]+}") in entries(out)


def test_python_offers_and_calls(api):
    """KI-20"""
    _, out, _ = api
    assert names(out, "offer", "http") == [
        "DELETE /orders/{}",
        "GET /api/orders/{}",
        "GET /items/{}",
        "GET /orders/{}",
    ]
    python_calls = [r for r in interface_rows(out, "call") if r["file"] == "svc/app.py"]
    assert sorted((r["kind"], r["name"], r["target"]) for r in python_calls) == [
        ("http", "GET /customers/{}", "customers.local"),
        ("http", "POST /audit", ""),
        ("message", "orders.cancelled", ""),
    ]
    python_offers = [
        r
        for r in interface_rows(out, "offer")
        if r["file"] == "svc/app.py" and r["kind"] == "message"
    ]
    assert sorted(r["name"] for r in python_offers) == [
        "orders.paid",
        "orders.refunded",
    ]


def test_tables_are_offers_and_calls(api):
    """KI-20"""
    _, out, _ = api
    assert sorted(
        (r["name"], r["access"]) for r in interface_rows(out) if r["kind"] == "table"
    ) == [("audit", "write"), ("stock", "read")]
    assert names(out, "offer", "table") == ["audit"]
    assert names(out, "call", "table") == ["stock"]


def test_names_that_are_not_literal_are_left_out_and_counted(api):
    """KI-21"""
    _, out, manifest = api
    everything = " ".join(r["name"] for r in interface_rows(out))
    for word in ("base", "topic", "queue.name", "URL", "BASE", "name", "PATH"):
        assert word not in everything
    # Java: base + "/x", send(topic), ${queue.name}; Python: requests.get(URL),
    # f"{BASE}/x", producer.send(name), @api.post(PATH)
    assert manifest["interfaces"] == {"not_literal": 7}


def test_tests_do_not_count_as_interfaces(api):
    """KI-21"""
    _, out, _ = api
    assert not any("test" in r["file"].lower() for r in interface_rows(out))


def test_first_comment_line_of_each_named_part(api):
    """KI-22"""
    _, out, _ = api
    found = {
        (r["file"].rsplit("/", 1)[-1], r["part"]): r["text"]
        for r in records(out, "comments")
    }
    assert found[("OrderApi.java", "OrderApi")] == "Takes and sends orders."
    assert found[("OrderApi.java", "OrderApi.get")] == "Gets one order."
    assert found[("app.py", "order")] == "Gets or deletes one order."
    assert ("app.py", "item") not in found


def test_two_builds_of_one_commit_give_one_interface_index(api, tmp_path):
    """KI-22"""
    root, out, _ = api
    again = tmp_path / "again"
    ki.build_index(root, "HEAD", again)
    ki.build_index(root, "HEAD", out)  # warm
    assert digest(out) == digest(again)
    assert records(out, "interfaces") == records(again, "interfaces")


def test_queries_answer_from_interfaces(api):
    """KI-20"""
    _, out, _ = api
    index = ki.Index(out)
    calls = index.entry_points("customers")
    assert any(m.note.startswith("calls http GET /customers/{}") for m in calls.matches)
    found = index.touches("/api/orders/{id}")
    assert any("offers http GET /api/orders/{}" in m.note for m in found.matches)
    found = index.touches("orders.cancelled")
    assert {m.note.split()[0] for m in found.matches} == {"calls"}
    assert found.total == 2  # one in Java, one in Python
    found = index.touches("orders.paid")
    assert {m.note.split()[0] for m in found.matches} == {"offers"}
    paid = index.entry_points("orders.paid")
    assert any(m.note.startswith("offers message") for m in paid.matches)


def test_http_names_are_normalised():
    """KI-20"""
    name = ki.interface_name
    assert (
        name("http", "get /orders/{id}/items/{n:\\d{2}}") == "GET /orders/{}/items/{}"
    )
    assert name("http", "GET /orders/<int:order_id>?x=1") == "GET /orders/{}"
    assert name("http", "/a//b") == "ANY /a/b"
    assert name("message", " topic ") == "topic"
    assert name("message", "  ") is None


# --- KI-24 to KI-26 constants, methods, XML and more frameworks --------------------

MORE_JAVA = """package com.acme.more;

public class Consts {
    static final String ORDERS = "http://orders.local/api/orders";
    static final String HOLE = "t.${env}";
    static final String TOPIC = "audit.topic";
}
"""
MORE_CLIENT = """package com.acme.more;

public class Client {
    void go() {
        restTemplate.getForObject(Consts.ORDERS, Order.class);
        kafkaTemplate.send(Consts.HOLE, event);
        kafkaTemplate.send(Consts.TOPIC, event);
        restTemplate.exchange("/v", HttpMethod.valueOf(m), entity, X.class);
        restTemplate.exchange("/w", HttpMethod.DELETE, entity, X.class);
        restClient.get().uri("/rc/{id}", id).retrieve();
    }
}

@FeignClient(name = "lit", url = "http://lit.host:8080/base")
interface Lit {
    @GetMapping("/q")
    X q();
}

@Path("/jx")
class Jx {
    @GET
    @Path("/items/{id}")
    public X one() { return null; }
}

class Listeners {
    @RabbitListener(queues = "rabbit.q")
    void a() {}

    @JmsListener(destination = "jms.q")
    void b() {}
}
"""
MORE_XML = """<beans xmlns:jms="j" xmlns:rabbit="r">
  <jms:listener-container>
    <jms:listener destination="xml.jms" ref="handler" method="on"/>
    <jms:listener destination="${jms.dest}" ref="handler" method="off"/>
  </jms:listener-container>
  <rabbit:listener-container>
    <rabbit:listener queue-names="xml.a, xml.b" ref="handler"/>
  </rabbit:listener-container>
  <bean id="box" class="org.springframework.kafka.listener.KafkaMessageListenerContainer">
    <property name="topics" value="xml.kafka"/>
  </bean>
  <bean class="x.Other"><property name="topics" value="not.a.container"/></bean>
</beans>
"""
MORE_PY = """import requests


def go(s, i):
    requests.get(f"/a/{i}")
    requests.get(f"/b{s}")
    requests.get(f"/c/{i}/d?x={s}")
"""


@pytest.fixture
def more(tmp_path):
    root = tmp_path / "more-repo"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    commit(
        root,
        {
            "m/Consts.java": MORE_JAVA,
            "m/Client.java": MORE_CLIENT,
            "m/listeners.xml": MORE_XML,
            "m/app.py": MORE_PY,
        },
        "first",
        0,
    )
    out = tmp_path / "more-out"
    manifest = ki.build_index(root, "HEAD", out)
    return out, manifest


def test_constants_are_checked_after_they_are_followed(more):
    """KI-24"""
    out, manifest = more
    rows = {
        (r["kind"], r["name"]): r["target"]
        for r in interface_rows(out, "call")
        if r["file"] == "m/Client.java"
    }
    assert rows[("http", "GET /api/orders")] == "orders.local"
    assert ("message", "audit.topic") in rows
    assert not any("${" in name or "env" in name for _, name in rows)


def test_exchange_needs_a_written_verb(more):
    """KI-24"""
    out, _ = more
    calls = names(out, "call", "http", "Client.java")
    assert "DELETE /w" in calls
    assert not any("/v" == name.split(" ")[1] for name in calls)
    assert not any(name.startswith("VALUEOF") for name in calls)


def test_a_feign_url_path_is_a_prefix_and_restclient_is_read(more):
    """KI-25"""
    out, _ = more
    rows = {
        r["name"]: r["target"]
        for r in interface_rows(out, "call")
        if r["file"] == "m/Client.java"
    }
    assert rows["GET /base/q"] == "lit.host"
    assert "GET /rc/{}" in rows


def test_jaxrs_rabbit_and_jms_annotations(more):
    """KI-25"""
    out, _ = more
    assert names(out, "offer", "http", "Client.java") == ["GET /jx/items/{}"]
    assert names(out, "offer", "message", "Client.java") == ["jms.q", "rabbit.q"]


def test_spring_xml_listeners_are_offers(more):
    """KI-25"""
    out, manifest = more
    xml = sorted(
        r["name"]
        for r in interface_rows(out, "offer")
        if r["file"] == "m/listeners.xml"
    )
    assert xml == ["xml.a", "xml.b", "xml.jms", "xml.kafka"]
    assert ki.validate_index(out) == []


def test_python_holes_must_be_whole_segments(more):
    """KI-26"""
    out, manifest = more
    calls = names(out, "call", "http", "app.py")
    assert calls == ["GET /a/{}", "GET /c/{}/d"]
    # not literal: Consts.HOLE, exchange(valueOf), jms ${dest}, and /b{s}
    assert manifest["interfaces"]["not_literal"] == 4
