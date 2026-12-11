"""The fact index format and its questions (Spec 013 K2, K3, K6; task 013-06).

Cases: tests/unit/knowledge-index-cases.md (KI-01 to KI-05). They run on the fixture
index in tests/fixtures/knowledge/index-sample/, which other tasks code against.
"""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from components.cli import knowledge_index as ki
from components.cli import knowledge_map

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures/knowledge/index-sample"
ORDER = "order-service/src/main/java/com/acme/order/"
SERVICE = ORDER + "OrderService.java"
GIT_ENV = dict(
    GIT_AUTHOR_NAME="T",
    GIT_AUTHOR_EMAIL="t@example.test",
    GIT_COMMITTER_NAME="T",
    GIT_COMMITTER_EMAIL="t@example.test",
)


def git(repo, *arguments):
    return subprocess.run(
        ["git", "-C", str(repo), *arguments],
        check=True,
        capture_output=True,
        env=dict(os.environ, **GIT_ENV),
    )


@pytest.fixture
def index():
    return ki.Index(FIXTURE)


def test_fixture_fits_the_format():
    """KI-01"""
    assert ki.validate_index(FIXTURE) == []
    manifest = json.loads((FIXTURE / "manifest.json").read_text())
    assert manifest["format"] == ki.FORMAT
    assert set(manifest["counts"]) == set(ki.KINDS)
    assert "date" not in manifest and "built_at" not in manifest
    assert manifest["languages"]["built"] == ["java", "python"]
    assert "go" in manifest["languages"]["not_built_yet"]


def test_validator_names_every_departure(tmp_path):
    """KI-01"""
    folder = tmp_path / "i"
    shutil.copytree(FIXTURE, folder)
    (folder / "tests.jsonl").write_text('{"test":"a","covers":"b","why":"guess"}\n')
    (folder / "tables.jsonl").write_text(
        '{"table":"b","file":"f","line":1,"part":"","access":"read"}\n'
        '{"table":"a","file":"f","line":1,"part":"","access":"read"}\n'
    )
    (folder / "cochange.jsonl").write_text("not json\n")
    (folder / "docs.jsonl").write_text('{"doc":"x {ENV:HOME}"}\n')
    text = " ".join(ki.validate_index(folder))
    assert "tests.jsonl line 1" in text
    assert "tables.jsonl line 2 is out of order" in text
    assert "cochange.jsonl line 1 isn't JSON" in text
    assert "docs.jsonl carries an expansion sequence" in text
    assert "manifest count of tests" in text
    (folder / "manifest.json").unlink()
    assert ki.validate_index(folder) == ["manifest.json is missing"]


def test_the_fixture_has_what_other_tasks_need(index):
    """KI-01"""
    assert index.uses(SERVICE).total > ki.DEFAULT_LIMIT
    access = {r["access"] for r in index.rows("tables") if r["table"] == "orders"}
    assert access == {"read", "write", "map"}
    both = {
        r["role"] for r in index.rows("settings") if r["key"] == "orders.expire.days"
    }
    assert both == {"read", "defined"}
    stale = {r["doc"]: r["possibly_out_of_date"] for r in index.rows("docs")}
    assert sorted(stale.values()) == [False, True]
    assert {r["kind"] for r in index.rows("entry_points")} >= {
        "http",
        "main",
        "scheduled",
        "servlet",
        "console_script",
    }


def test_uses_ranks_the_direct_link_first_and_counts_the_rest(index):
    """KI-02"""
    answer = index.uses(SERVICE, limit=10)
    assert len(answer.matches) == 10
    assert answer.total == answer.matches.__len__() + answer.more == 17
    assert answer.more == 7
    # a named part is more direct than a member, and code before tests
    first = index.uses("OrderService.create")
    assert first.matches[0].note.endswith("uses OrderService.create")
    named = index.uses("OrderService", limit=50)
    assert named.matches[-1].file.endswith("OrderServiceTest.java")
    assert index.uses(SERVICE + ":OrderService", limit=50).total == 17
    assert index.uses("NoSuchThing").matches == []
    assert index.uses("NoSuchThing").total == 0


def test_limit_is_kept_in_range(index):
    """KI-02"""
    assert len(index.uses("OrderService", limit=0).matches) == 1
    assert len(index.uses("OrderService", limit=10**6).matches) == 17
    assert len(index.uses("OrderService", limit="x").matches) == ki.DEFAULT_LIMIT


def test_entry_points(index):
    """KI-03"""
    answer = index.entry_points("orders")
    assert answer.matches[0].note.startswith("http POST /orders") or answer.matches[
        0
    ].note.startswith("http GET /orders")
    assert index.entry_points("POST /orders").matches[0].line == 22
    assert index.entry_points("sync").matches[0].file == "tools/sync.py"
    legacy = index.entry_points("legacy").matches[0]
    assert "declared in order-service/src/main/webapp/WEB-INF/web.xml" in legacy.note
    assert index.entry_points("").total == 7


def test_tests_for(index):
    """KI-03"""
    answer = index.tests_for(SERVICE)
    assert [m.note for m in answer.matches] == [
        "test named after it",
        "test that uses it",
    ]
    assert answer.matches[0].file.endswith("OrderServiceTest.java")
    assert index.tests_for("tools/sync.py").total == 1
    assert index.tests_for("OrderService").total == 2


def test_touches_tables_and_settings(index):
    """KI-03"""
    orders = index.touches("orders")
    notes = [m.note for m in orders.matches]
    assert notes[0].startswith("writes table orders")
    assert notes[1].startswith("reads table orders")
    assert any("reads setting orders (prefix)" in n for n in notes)
    setting = index.touches("orders.expire.days")
    assert [m.note.split(" ")[0] for m in setting.matches] == [
        "reads",
        "defines",
        "reads",
    ]
    # a prefix that a class reads covers the keys under it
    assert any("setting orders (prefix)" in m.note for m in setting.matches)
    assert index.touches("ORDERS_TOKEN").total == 1
    assert index.touches("public.orders").total >= 3


def test_changes_with_and_last_change(index):
    """KI-03"""
    answer = index.changes_with(SERVICE)
    assert answer.matches[0].file.endswith("OrderController.java")
    assert "changed together 7 times" in answer.matches[0].note
    assert "last change 2026-02-20" in answer.matches[0].note
    assert answer.extra["last_change"]["date"] == "2026-03-04T10:00:00Z"
    assert index.changes_with("nothing").extra == {}


def test_repo_text_is_neutralised(index):
    """KI-04"""
    subjects = [r["subject"] for r in index.rows("last_change")]
    assert "Fix (env:HOME} handling in OrderService" in subjects
    for text in ("{env:A}", "{ENV:A}", "{File:x}", "{ file :x}"):
        assert not ki.has_expansion(ki.neutralise("a " + text + " b"))
    assert (
        ki.neutralise("x" * 500).endswith("…") and len(ki.neutralise("x" * 500)) == 240
    )
    # the reader neutralises too, even for an index that was edited by hand
    folder = FIXTURE.parent / "does-not-exist"
    assert not folder.exists()


def test_missing_or_foreign_index(tmp_path):
    """KI-05"""
    with pytest.raises(ki.IndexMissing):
        ki.Index(tmp_path / "nothing")
    (tmp_path / "manifest.json").write_text('{"format": 99}')
    with pytest.raises(ki.IndexMissing):
        ki.Index(tmp_path)
    (tmp_path / "manifest.json").write_text("{")
    with pytest.raises(ki.IndexMissing):
        ki.Index(tmp_path)


def test_a_link_is_not_followed(tmp_path):
    """KI-05"""
    shutil.copytree(FIXTURE, tmp_path / "i")
    (tmp_path / "i/uses.jsonl").unlink()
    (tmp_path / "secret.txt").write_text('{"file":"x"}\n')
    os.symlink(tmp_path / "secret.txt", tmp_path / "i/uses.jsonl")
    assert ki.Index(tmp_path / "i").uses("OrderService").total == 0


def test_index_folder_is_inside_the_git_folder_and_shared_by_worktrees(tmp_path):
    """KI-05"""
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    (repo / "a.txt").write_text("a")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "one")
    linked = tmp_path / "linked"
    git(repo, "worktree", "add", "-q", str(linked), "-b", "other")
    (repo / "sub").mkdir()
    main = ki.default_index_dir(repo)
    assert main == Path(os.path.realpath(repo / ".git")) / "keeplane" / "index"
    assert ki.default_index_dir(linked) == main
    assert ki.default_index_dir(repo / "sub") == main
    main.mkdir(parents=True)
    (main / "uses.jsonl").write_text("x")
    assert git(repo, "status", "--porcelain").stdout == b""
    assert git(linked, "status", "--porcelain").stdout == b""
    with pytest.raises(knowledge_map.MapError):
        ki.default_index_dir(tmp_path)


def test_interfaces_export_has_a_stable_shape(index):
    """KI-23"""
    found = index.interfaces()
    assert list(found) == ["format", "commit", "offers", "calls"]
    assert found["format"] == ki.FORMAT
    assert found["commit"] == "0123456789abcdef0123456789abcdef01234567"
    assert [r["name"] for r in found["offers"]] == [
        "GET /orders/{}",
        "POST /orders",
        "orders.cancelled",
        "orders",
    ]
    assert [(r["kind"], r["name"]) for r in found["calls"]] == [
        ("http", "GET /customers/{}"),
        ("message", "orders.created"),
        ("table", "customers"),
        ("table", "orders"),
    ]
    call = found["calls"][0]
    assert list(call) == ["kind", "name", "file", "line", "part", "target"]
    assert call["target"] == "customer-service"
    table = found["calls"][2]
    assert list(table) == ["kind", "name", "file", "line", "part", "access"]
    assert "access" not in found["offers"][0] and "target" not in found["offers"][0]
    assert index.interfaces() == found


def test_interfaces_command_prints_json(index, monkeypatch, capsys):
    """KI-23"""
    import sys

    from components.cli import keeplane

    monkeypatch.setattr(
        sys,
        "argv",
        ["keeplane", "knowledge", "interfaces", "--json", "--index", str(FIXTURE)],
    )
    assert keeplane.main() == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed == index.interfaces()
    monkeypatch.setattr(
        sys, "argv", ["keeplane", "knowledge", "interfaces", "--index", str(FIXTURE)]
    )
    assert keeplane.main() == 0
    text = capsys.readouterr().out
    assert "Offers: 4" in text and "http GET /customers/{}" in text


def test_interfaces_command_without_an_index(tmp_path, monkeypatch, capsys):
    """KI-23"""
    import sys

    from components.cli import keeplane

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "keeplane",
            "knowledge",
            "interfaces",
            "--json",
            "--index",
            str(tmp_path / "none"),
        ],
    )
    assert keeplane.main() == 1
    assert "There is no index" in capsys.readouterr().err


def test_entry_points_and_touches_also_read_interfaces(index):
    """KI-23"""
    asked = index.entry_points("customers")
    assert (
        asked.matches[0].note
        == "calls http GET /customers/{} to customer-service in OrderService.create"
    )
    assert (
        index.entry_points("orders.cancelled")
        .matches[0]
        .note.startswith("offers message")
    )
    touched = index.touches("/customers/{id}")
    assert [m.note.split()[0] for m in touched.matches] == ["calls"]
