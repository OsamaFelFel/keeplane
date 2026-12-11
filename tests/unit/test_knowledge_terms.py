"""Locating by a requirement's words (Spec 013 K3, ADR 031 section 8).

Cases KNS-23 and KNS-24 in tests/unit/knowledge-serve-cases.md. No Git, no model.
"""

import json
import random
from math import log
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
    assert terms.words("Add a fix for the src/main/java path") == [
        "add",
        "fix",
        "src",
        "main",
        "java",
        "path",
    ]
    # Only ordinary English words are stop words: code words are kept.
    for word in ("add", "fix", "use", "get", "set", "new", "test", "docs", "main"):
        assert word not in terms.STOP_WORDS
    assert {"the", "and", "with", "would"} <= terms.STOP_WORDS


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
        covering={"order-service": ["Expiry How orders expire"]},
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


DOC = b"# Order service\n\nHow orders are placed.\nMore text that is not read.\n"
ROWS = [("docs/svc.md", "b1", len(DOC), "doc")]


def made(monkeypatch):
    monkeypatch.setattr(build.knowledge_map, "blobs", lambda repo, ids: {"b1": DOC})
    return build.term_table(
        "repo",
        ROWS,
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


def test_kns_24_term_table_holds_the_four_fields(monkeypatch):
    rows = made(monkeypatch)
    by = {(r["file"], r["part"], r["field"]): r for r in rows}
    assert (
        by[("svc/OrderService.java", "", "names")]["words"] == "svc order service java"
    )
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
    # The documents are read by their first heading and first line, not their path.
    assert by[("", "svc", "docs")]["words"] == "order service orders placed"
    assert not [r for r in rows if r["file"] in (".env", "svc/secret.pem")]
    assert all(len(r["words"]) <= 230 and "{" not in r["words"] for r in rows)


def test_kns_24_two_builds_give_the_same_table_and_it_fits_the_schema(monkeypatch):
    assert made(monkeypatch) == made(monkeypatch)
    for row in made(monkeypatch):
        assert ki.check_record("terms", row) is None
    text, count = ki.render("terms", made(monkeypatch))
    assert (
        count == len(made(monkeypatch))
        and text == ki.render("terms", list(reversed(made(monkeypatch))))[0]
    )


# KNS-23 The ranking holds the plan's numbers. Each case is worked out by hand.
# BM25 for one word in one field: idf * tf * (k1 + 1) / (tf + k1 * norm), with
# idf = ln(1 + (N - df + 0.5) / (df + 0.5)), norm = 1 - b + b * length / average,
# k1 = 1.2 and b = 0.75; the score is that times the field's weight.
LN2 = log(2)


def score_of(found, query):
    ranked, _ = found.ranked(query)
    return {unit: (score, fields) for score, unit, fields in ranked}


def test_kns_23_numbers_names_weight_three():
    # Two units with one name word each: N = 2, df = 1, length = average = 1.
    # idf = ln(1 + (2 - 1 + 0.5) / (1 + 0.5)) = ln 2; norm = 1; tf term = 2.2 / 2.2 = 1.
    # score = 3 * ln 2 = 2.079442
    found = table({"a/b": [("Foo", 1, "")], "c/d": [("Bar", 1, "")]})
    assert score_of(found, "foo") == {("a/b", "Foo"): (2.079442, ["names"])}


def test_kns_23_numbers_length_normalisation_and_k1():
    # Unit one has names foo and bar (length 2), unit two has baz (length 1):
    # average = 1.5, norm = 1 - 0.75 + 0.75 * 2 / 1.5 = 1.25 (b = 0.75),
    # tf term = 1 * 2.2 / (1 + 1.2 * 1.25) = 2.2 / 2.5 = 0.88 (k1 = 1.2),
    # score = 3 * ln 2 * 0.88 = 1.829909
    found = table({"a/b": [("FooBar", 1, "")], "c/d": [("Baz", 1, "")]})
    assert score_of(found, "foo") == {("a/b", "FooBar"): (1.829909, ["names"])}
    assert round(3 * LN2 * 2.2 / 2.5, 6) == 1.829909


def test_kns_23_numbers_term_frequency_saturates():
    # The path adds foo to the part's own foo: names foo, foo (tf 2, length 2);
    # the other unit has baz. average = 1.5, norm = 1.25,
    # tf term = 2 * 2.2 / (2 + 1.2 * 1.25) = 4.4 / 3.5 = 1.257143 (not 2),
    # score = 3 * ln 2 * 4.4 / 3.5 = 2.614155.
    found = table({"foo/zz": [("Foo", 1, "")], "c/d": [("Baz", 1, "")]})
    assert score_of(found, "foo") == {
        ("foo/zz", "Foo"): (round(3 * LN2 * 4.4 / 3.5, 6), ["names"])
    }
    assert round(3 * LN2 * 4.4 / 3.5, 6) == 2.614155


def test_kns_23_numbers_a_word_in_more_units_weighs_less():
    # Three units, foo in two: df = 2, idf = ln(1 + (3 - 2 + 0.5) / (2 + 0.5)) = ln 1.6,
    # lengths are all 1, so score = 3 * ln 1.6 = 1.410011; baz alone: df = 1,
    # idf = ln(1 + (3 - 1 + 0.5) / 1.5) = ln(8/3), score = 3 * ln(8/3) = 2.942488
    found = table(
        {"a/b": [("Foo", 1, "")], "c/d": [("Foo", 2, "")], "e/f": [("Baz", 1, "")]}
    )
    assert score_of(found, "foo")[("a/b", "Foo")][0] == round(3 * log(1.6), 6)
    assert round(3 * log(1.6), 6) == 1.410011
    assert score_of(found, "baz")[("e/f", "Baz")][0] == round(3 * log(8 / 3), 6)
    assert round(3 * log(8 / 3), 6) == 2.942488


def test_kns_23_numbers_each_other_field_has_its_weight():
    # Comments weight 2: 2 * ln 2 = 1.386294.
    found = table({"a/b": [("Xyz", 1, "foo")], "c/d": [("Abc", 1, "bar")]})
    assert score_of(found, "foo")[("a/b", "Xyz")] == (1.386294, ["comments"])
    # History weight 1.5, one word each, shared by the file's parts: 1.5 * ln 2 = 1.039721.
    found = table(
        {"a/b": [("Xyz", 1, ""), ("Xyz.run", 2, "")], "c/d": [("Abc", 1, "")]},
        subjects={"a/b": ["foo"], "c/d": ["bar"]},
    )
    got = score_of(found, "foo")
    assert got[("a/b", "Xyz")] == (1.039721, ["history"])
    assert got[("a/b", "Xyz.run")] == (1.039721, ["history"])
    # Docs weight 1, shared by the component: ln 2 = 0.693147.
    found = table(
        {"ab/cd": [("Xyz", 1, "")], "ef/gh": [("Abc", 1, "")]},
        covering={"ab": ["foo"], "ef": ["bar"]},
    )
    assert score_of(found, "foo") == {("ab/cd", "Xyz"): (0.693147, ["docs"])}


def test_kns_23_numbers_the_fields_add_up():
    # foo in all four fields of one unit, bar in the other, every length 1, N = 2:
    # (3 + 2 + 1.5 + 1) * ln 2 = 7.5 * 0.693147 = 5.198604.
    found = table(
        {"ab/cd": [("Foo", 1, "foo")], "ef/gh": [("Bar", 1, "bar")]},
        subjects={"ab/cd": ["foo"], "ef/gh": ["bar"]},
        covering={"ab": ["foo"], "ef": ["bar"]},
    )
    assert score_of(found, "foo") == {
        ("ab/cd", "Foo"): (5.198604, ["names", "comments", "history", "docs"])
    }
    assert round(7.5 * LN2, 6) == 5.198604


def patched(monkeypatch, scores):
    """A table whose names scores are given as they would be after weighting."""
    found = table({unit[0]: [(unit[1], 1, "")] for unit in scores})
    monkeypatch.setattr(
        terms.Table,
        "field_scores",
        lambda self, field, query: (
            {unit: value / 3 for unit, value in scores.items()}
            if field == "names"
            else {}
        ),
    )
    return found


def test_kns_23_scores_differing_after_the_sixth_decimal_tie_and_path_decides(
    monkeypatch,
):
    # 1.0000004 and 1.0000001 are both 1.000000 at six decimals, so the path decides,
    # although the later path scored higher.
    found = patched(
        monkeypatch, {("z/z", "Zulu"): 1.0000004, ("a/a", "Alfa"): 1.0000001}
    )
    ranked, _ = found.ranked("zzz")
    assert [unit for _, unit, _ in ranked] == [("a/a", "Alfa"), ("z/z", "Zulu")]
    assert [score for score, _, _ in ranked] == [1.0, 1.0]


def test_kns_23_scores_differing_in_the_sixth_decimal_do_not_tie(monkeypatch):
    # 1.000002 against 1.000001 differ at six decimals: the higher score wins.
    found = patched(monkeypatch, {("z/z", "Zulu"): 1.000002, ("a/a", "Alfa"): 1.000001})
    ranked, _ = found.ranked("zzz")
    assert [unit for _, unit, _ in ranked] == [("z/z", "Zulu"), ("a/a", "Alfa")]
    assert [score for score, _, _ in ranked] == [1.000002, 1.000001]


def test_kns_23_a_document_is_read_by_its_first_heading_and_first_line():
    text = "---\ntitle: x\n---\n\n# Order expiry\n\n```\ncode\n```\nHow an order expires.\nMore.\n"
    assert terms.heads(text) == "Order expiry How an order expires."
    assert terms.heads("Plain first line\nsecond") == "Plain first line"
    assert terms.heads("") == ""
