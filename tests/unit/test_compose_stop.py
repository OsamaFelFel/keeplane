"""A stopped service is waited for until Compose stops listing it as running.

See compose-stop-cases.md. The compose call and the clock are stand-ins.
"""

from types import SimpleNamespace

import pytest

from tests.fixtures.sign_in_outage import Stack
from tests.support import compose_stop


@pytest.fixture
def clock(monkeypatch):
    now = SimpleNamespace(seconds=0.0)

    def sleep(seconds):
        now.seconds += seconds

    monkeypatch.setattr(
        compose_stop,
        "time",
        SimpleNamespace(monotonic=lambda: now.seconds, sleep=sleep),
    )
    return now


def stack(listings):
    """A Stack whose compose call is a stand-in: what ``ps`` lists, in turn."""
    calls = []

    def compose(*args):
        calls.append(args)
        return listings() if args[0] == "ps" else ""

    fake = Stack.__new__(Stack)
    fake.compose = compose
    return fake, calls


def test_cs_01_stop_returns_once_the_service_is_no_longer_listed(clock):
    listed = iter(["abc123", "abc123", ""])
    fake, calls = stack(lambda: next(listed))
    fake.stop("app")
    assert calls == [("stop", "--timeout", "10", "app")] + [
        ("ps", "-q", "--status", "running", "app")
    ] * 3


def test_cs_02_a_service_still_listed_after_the_limit_is_an_error(clock):
    fake, _ = stack(lambda: "abc123")
    with pytest.raises(RuntimeError) as failed:
        fake.stop("app")
    assert str(failed.value) == "app is still listed as running after it was stopped"
    assert 30 <= clock.seconds < 30.2
