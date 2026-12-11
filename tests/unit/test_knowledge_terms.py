"""Locating by a requirement's words (Spec 013 K3, ADR 031 section 8).

Cases KNS-23 and KNS-24 in tests/unit/knowledge-serve-cases.md. No Git, no model.
"""

import json
import random
import shutil
from pathlib import Path

from components.cli import knowledge_index as ki
from components.cli import knowledge_index_build as build
from components.cli import knowledge_terms as terms

INDEX = Path(__file__).resolve().parents[1] / "fixtures/knowledge/index-sample"


def table(parts, subjects=None, covering=None):
    files = set(parts) | set(subjects or ())
    return terms.Table(terms.rows_of(parts, subjects or {}, covering or {}, files))


# KNS-23 The fixed word rules.
def test_kns_23_words_are_split_and_filtered():
    assert terms.words("OrderService.cancelOrder") == [
        "order",
        "service",
        "cancel",
        "order",
    ]
    assert terms.words("read_the_token HTTPServer v2 to an of") == [
        "read",
        "token",
        "http",
        "server",
    ]
    assert terms.words("Add a fix for the src/main/java path") == ["path"]


def test_kns_23_suffix_fold_is_longest_first_and_keeps_three_letters():
    assert terms.fold("ordering") == "order"
    assert terms.fold("expiration") == "expirat"
    assert terms.fold("orders") == "order"
    assert terms.fold("matches") == "match"
    assert terms.fold("expired") == "expir"
    assert terms.fold("cancels") == "cancel"
    # Fewer than three letters would remain: the word is kept.
    assert terms.fold("ing") == "ing"
    assert terms.fold("uses") == "use"
    assert terms.fold("bees") == "bee"
    assert terms.fold("less") == "les"
    assert terms.fold("sing") == "sing"
    assert terms.fold("shed") == "shed"


# KNS-23 A named part beats a comment beats history, other things equal.
def test_kns_23_a_name_beats_a_comment_beats_history():
    found = table(
        {
            "a/Named.java": [("Named.expire", 3, "")],
            "b/Said.java": [("Said.other", 4, "expire soon")],
            "c/Past.java": [("Past.thing", 5, "")],
        },
        subjects={"c/Past.java": ["expire"]},
        covering={},
    )
    shown, total, _ = found.locate("expire", 10)
    assert total == 3
    assert [(f, p, w) for f, p, _, w in shown] == [
        ("a/Named.java", "Named.expire", ["names"]),
        ("b/Said.java", "Said.other", ["comments"]),
        ("c/Past.java", "Past.thing", ["history"]),
    ]


def test_kns_23_docs_come_last_and_are_shared_by_the_component():
    found = table(
        {"order-service/a/One.java": [("One.run", 1, "")]},
        covering={"order-service": ["docs/expiry.md"]},
    )
    shown, total, _ = found.locate("expiry", 10)
    assert [(f, p, w) for f, p, _, w in shown] == [
        ("order-service/a/One.java", "One.run", ["docs"])
    ]


def test_kns_23_a_file_with_no_parts_is_one_unit_and_a_file_with_parts_is_not():
    found = table(
        {"x/Order.java": [("Order", 2, ""), ("Order.run", 5, "")], "x/orders.xml": []}
    )
    shown, total, _ = found.locate("order", 10)
    units = [(f, p) for f, p, _, _ in shown]
    assert ("x/orders.xml", "") in units and ("x/Order.java", "") not in units
    assert ("x/Order.java", "Order") in units and ("x/Order.java", "Order.run") in units


def test_kns_23_folded_words_meet_on_both_sides():
    found = table({"x/Orders.java": [("Orders.cancelling", 1, "")]})
    for query in ("order", "orders", "ordering", "cancelling", "cancelled"):
        assert found.locate(query, 10)[1] == 1, query


def test_kns_23_ties_break_by_path_and_scores_round_to_six_decimals():
    parts = {
        "z/Alike.java": [("Alike.go", 1, "")],
        "a/Alike.java": [("Alike.go", 1, "")],
        "m/Alike.java": [("Alike.go", 1, "")],
    }
    shown, total, _ = table(parts).locate("alike", 10)
    assert [f for f, *_ in shown] == ["a/Alike.java", "m/Alike.java", "z/Alike.java"]
    assert total == 3


def test_kns_23_at_most_the_limit_is_shown_and_the_total_is_kept():
    parts = {"d%02d/Item.java" % n: [("Item.run", 1, "")] for n in range(25)}
    shown, total, _ = table(parts).locate("item", 10)
    assert len(shown) == 10 and total == 25
    assert [f for f, *_ in shown] == sorted(f for f, *_ in shown)


# KNS-23 The same answers every time, whatever order the rows come in.
def test_kns_23_same_words_same_list_whatever_the_row_order():
    parts = {
        "p/%s.java" % name: [(name + ".go", 1, "route the " + name)]
        for name in ("Alpha", "Beta", "Gamma", "Delta")
    }
    rows = terms.rows_of(
        parts, {"p/Beta.java": ["route beta"]}, {"p": ["docs/r.md"]}, set(parts)
    )
    first = terms.Table(rows).locate("route beta", 10)
    for seed in range(5):
        shuffled = list(rows)
        random.Random(seed).shuffle(shuffled)
        assert terms.Table(shuffled).locate("route beta", 10) == first


def test_kns_23_the_index_reader_answers_and_neutralises(tmp_path):
    folder = tmp_path / "index"
    shutil.copytree(INDEX, folder)
    result = ki.Index(folder).locate("expire orders", 3)
    assert result.total == 9 and len(result.matches) == 3 and result.more == 6
    assert result.matches[0].note.startswith("OrderService.expire matched names")
    assert result.matches[0].line == 44
    assert ki.Index(folder).locate("expire orders", 3).as_dict() == result.as_dict()
    manifest = json.loads((folder / "manifest.json").read_text())
    del manifest["counts"]["terms"]
    (folder / "manifest.json").write_text(json.dumps(manifest))
    assert ki.Index(folder).locate("orders") is None


# KNS-24 The term table is built from the parsers' facts, the history and the documents.
FACTS = {
    "svc/OrderService.java": {
        "status": "ok",
        "types": [
            {
                "name": "OrderService",
                "line": 5,
                "kind": "type",
                "comment": "Order rules",
            },
            {"name": "OrderService.cancelOrder", "line": 9, "kind": "method"},
        ],
    },
    "tools/client.py": {
        "status": "ok",
        "defs": {"fetch_token": 3, "Client": 8},
    },
    "docs/svc.md": {"status": "ok", "tokens": []},
    "svc/secret.pem": {"skip": "secret"},
}
FILES = {
    "svc/OrderService.java": "java",
    "tools/client.py": "python",
    "docs/svc.md": "doc",
    "svc/secret.pem": None,
    ".env": None,
}


COMMENTS = [
    {
        "file": "svc/OrderService.java",
        "part": "OrderService",
        "line": 5,
        "text": "Order rules",
    },
    {
        "file": "tools/client.py",
        "part": "fetch_token",
        "line": 3,
        "text": "Read the token from the environment",
    },
]


def made():
    return build.term_table(
        FILES,
        FACTS,
        COMMENTS,
        {"svc/OrderService.java": ["Cancel orders after a day", "Fix cancelling"]},
        [
            {
                "doc": "docs/svc.md",
                "component": "svc",
                "possibly_out_of_date": False,
                "via": "mention",
            }
        ],
    )


def test_kns_24_term_table_holds_the_four_fields():
    rows = made()
    by = {(r["file"], r["part"], r["field"]): r for r in rows}
    assert by[("svc/OrderService.java", "", "names")]["words"] == "svc order service"
    assert (
        by[("svc/OrderService.java", "OrderService.cancelOrder", "names")]["words"]
        == "order service cancel"
    )
    assert (
        by[("svc/OrderService.java", "OrderService", "comments")]["words"]
        == "order rules"
    )
    assert by[("tools/client.py", "fetch_token", "comments")]["words"] == (
        "read token environment"
    )
    assert by[("svc/OrderService.java", "", "history")]["words"].split()[0] == "cancel"
    assert by[("", "svc", "docs")]["words"] == "svc"
    assert not [r for r in rows if r["file"] in (".env", "svc/secret.pem")]
    assert all(len(r["words"]) <= 230 and "{" not in r["words"] for r in rows)


def test_kns_24_two_builds_give_the_same_table_and_it_fits_the_schema():
    assert made() == made()
    for row in made():
        assert ki.check_record("terms", row) is None
    text, count = ki.render("terms", made())
    assert (
        count == len(made()) and text == ki.render("terms", list(reversed(made())))[0]
    )
