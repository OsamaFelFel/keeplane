"""The command line's ask for the key usage reading of a model: every refusal is None."""

import ast
import dataclasses
import json
import re
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

from components.cli import cost_reading, server_connection

ROOT = Path(__file__).resolve().parents[2]
SESSION = SimpleNamespace(issuer="https://keeplane.example.test", access_token="kpc_token-1")
GOOD = {
    "key_id": "0123456789abcdef",
    "usage_usd": "1.5",
    "limit_usd": "9",
    "taken_at": "2026-12-21T01:00:00+00:00",
}
PROJECT = "11111111-1111-4111-8111-111111111111"


def answering(monkeypatch, body=None, error=None, seen=None):
    def request(server, path, credential, **options):
        if seen is not None:
            seen.append((server, path, credential, options))
        if error is not None:
            raise error
        return body if isinstance(body, bytes) else json.dumps(body).encode()

    monkeypatch.setattr(server_connection, "request", request)


def no_network(monkeypatch):
    """Records a call to the opener (it would be the network) and fails it."""
    reached = []

    def refuse(*args, **kwargs):
        reached.append(True)
        raise OSError("no network in this test")

    monkeypatch.setattr(server_connection, "build_opener", refuse)
    return reached


def test_cr_01_a_good_answer(monkeypatch):
    seen = []
    answering(monkeypatch, GOOD, seen=seen)
    found = cost_reading.read(SESSION, "m", PROJECT)
    assert found.key_id == GOOD["key_id"]
    assert found.reading.usage_usd == Decimal("1.5") and found.reading.limit_usd == Decimal(9)
    assert found.reading.taken_at.tzinfo is not None
    assert all(type(v) is not float for v in (found.reading.usage_usd, found.reading.limit_usd))
    assert seen == [(
        SESSION.issuer, "/api/runtime/usage/reading", "kpc_token-1",
        {"query": {"model": "m", "project_id": PROJECT}},
    )]
    with pytest.raises(dataclasses.FrozenInstanceError):
        found.key_id = "x"


def test_cr_01_no_limit(monkeypatch):
    answering(monkeypatch, {**GOOD, "limit_usd": None})
    assert cost_reading.read(SESSION, "m", PROJECT).reading.limit_usd is None


@pytest.mark.parametrize(
    "error",
    [
        server_connection.ConnectionError("x", 404),
        server_connection.KeeplaneUnavailable("x", 503),
        server_connection.Unreachable("x"),
        server_connection.SignInExpired(),
        OSError("boom"),
        TimeoutError(),
        RuntimeError("anything"),
    ],
)
def test_cr_02_a_refusal_or_transport_error_is_none(monkeypatch, error):
    answering(monkeypatch, error=error)
    assert cost_reading.read(SESSION, "m", PROJECT) is None


HOSTILE = [
    b"", b"not json", b"[]", b"null", b"1", b'"x"', b"{", b"\xff\xfe",
    b"[" * 100000,
    {},
    {**GOOD, "extra": 1},
    {k: v for k, v in GOOD.items() if k != "key_id"},
    {k: v for k, v in GOOD.items() if k != "usage_usd"},
    {k: v for k, v in GOOD.items() if k != "limit_usd"},
    {k: v for k, v in GOOD.items() if k != "taken_at"},
    {**GOOD, "key_id": "short"},
    {**GOOD, "key_id": "0123456789ABCDEF"},
    {**GOOD, "key_id": "0123456789abcdeg"},
    {**GOOD, "key_id": "0123456789abcdef0"},
    {**GOOD, "key_id": 1234567890123456},
    {**GOOD, "key_id": None},
    {**GOOD, "usage_usd": 1.5},
    {**GOOD, "usage_usd": 1},
    {**GOOD, "usage_usd": True},
    {**GOOD, "usage_usd": None},
    {**GOOD, "usage_usd": "-1"},
    {**GOOD, "usage_usd": "-0"},
    {**GOOD, "usage_usd": "NaN"},
    {**GOOD, "usage_usd": "Infinity"},
    {**GOOD, "usage_usd": "-Infinity"},
    {**GOOD, "usage_usd": "1e3"},
    {**GOOD, "usage_usd": " 1"},
    {**GOOD, "usage_usd": "1 "},
    {**GOOD, "usage_usd": "1,5"},
    {**GOOD, "usage_usd": ""},
    {**GOOD, "usage_usd": "9" * 40},
    {**GOOD, "usage_usd": "\u0661"},
    {**GOOD, "limit_usd": 9},
    {**GOOD, "limit_usd": "-1"},
    {**GOOD, "limit_usd": "NaN"},
    {**GOOD, "limit_usd": ""},
    {**GOOD, "taken_at": "yesterday"},
    {**GOOD, "taken_at": "2026-12-21T01:00:00"},
    {**GOOD, "taken_at": 1766278800},
    {**GOOD, "taken_at": None},
    {**GOOD, "taken_at": "x" * 1000},
]


@pytest.mark.parametrize("body", HOSTILE, ids=range(len(HOSTILE)))
def test_cr_03_a_hostile_answer_is_none_and_never_raises(monkeypatch, body):
    answering(monkeypatch, body)
    assert cost_reading.read(SESSION, "m", PROJECT) is None


@pytest.mark.parametrize("session", [None, object(), SimpleNamespace(issuer=None, access_token=None)])
def test_cr_04_a_bad_session_is_none(session, monkeypatch):
    no_network(monkeypatch)
    assert cost_reading.read(session, "m", PROJECT) is None


def test_cr_05_a_bad_model_or_project_is_none(monkeypatch):
    reached = no_network(monkeypatch)
    # The real request refuses these before anything is sent.
    for model, project in ((None, PROJECT), ("m", None), (1, 2)):
        assert cost_reading.read(SESSION, model, project) is None
    assert reached == []
    # A long one goes as far as the opener, which here fails: still None.
    assert cost_reading.read(SESSION, "m" * 5000, PROJECT) is None
    assert reached == [True]


def test_cr_06_no_float_in_the_module():
    tree = ast.parse((ROOT / "components/cli/cost_reading.py").read_text())
    names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    assert not names & {"float", "int"}
    assert not [n for n in ast.walk(tree) if isinstance(n, ast.Constant) and type(n.value) is float]


def test_cr_07_only_the_runs_own_helpers_import_it():
    pattern = re.compile(r"^\s*(?:from|import)\s+[^\n#]*\bcost_reading\b", re.M)
    found = [
        str(path.relative_to(ROOT))
        for path in (ROOT / "components").rglob("*.py")
        if path.name != "cost_reading.py" and pattern.search(path.read_text())
    ]
    # The run's key watch and the command that asks; never the relay, which a turn runs.
    assert sorted(found) == ["components/cli/key_movement.py", "components/cli/keeplane.py"]
