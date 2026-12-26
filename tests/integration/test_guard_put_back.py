"""The enroller puts back a guard file that differs from the one it wrote.

Cases GPB-01 to GPB-12 in guard-put-back-cases.md. The gateway is the fake of
test_model_enroller. The differing file is the same guard with one extra line
break, or no file.
"""

import base64
import hashlib
import json
import logging

import pytest
from integrations.gateway.interface import RuntimeInstallationUnavailable
from model_registry import guard_keeper, model_enroller
from model_registry.models import ModelApproval
from model_registry.runtime_installation import (
    CONFIRMED_GUARD,
    KEPT_GUARD,
    keep_guard,
)

from tests.integration.test_model_enroller import (  # noqa: F401 - a fixture
    approve,
    declaration,
    finish_wake,
    gateway,
    model,
)


def guard(f):
    return f.directory / "gateway.json"


def served(f):
    return json.loads((f.directory / "served.json").read_text())


def kept(f):
    return json.loads((f.directory / KEPT_GUARD).read_text())


def add_line_break(f):
    guard(f).write_bytes(guard(f).read_bytes() + b"\n")


@pytest.fixture
def enrolled(gateway):  # noqa: F811
    finish_wake(gateway)
    gateway.writes.clear()
    return gateway


@pytest.fixture
def writes(enrolled, monkeypatch):
    """The times at which the kept guard was written back."""
    times = []
    original = guard_keeper.atomic_private_bytes

    def recording(path, content):
        times.append(enrolled.clock)
        original(path, content)

    monkeypatch.setattr(guard_keeper, "atomic_private_bytes", recording)
    return times


def not_shown(f):
    """The gateway goes on showing no listener and policy of the guard.

    Returns what makes it show its own state again.
    """
    read = f.enroller.installation.read_applied

    def stale():
        return {**read(), "binds": []}

    f.enroller.installation.read_applied = stale

    def show():
        f.enroller.installation.read_applied = read

    return show


def passes(f, count, step=2.0):
    states = []
    for _ in range(count):
        states.append(f.enroller.reconcile().state)
        f.clock += step
    return states


def test_gpb_01_a_differing_file_is_put_back(enrolled, caplog):
    f = enrolled
    caplog.set_level(logging.WARNING, "model_registry.guard_keeper")
    before = guard(f).read_bytes()
    state = declaration(f), (f.directory / "served.json").read_bytes()
    add_line_break(f)
    assert f.enroller.reconcile().state == "restoring"
    assert guard(f).read_bytes() == before
    f.clock += 2
    assert f.enroller.reconcile().state == "unchanged"
    assert guard(f).read_bytes() == before
    assert (declaration(f), (f.directory / "served.json").read_bytes()) == state
    assert set(f.writes) == {KEPT_GUARD}
    assert caplog.messages == [guard_keeper.PUT_BACK]
    assert (f.directory / KEPT_GUARD).stat().st_mode & 0o077 == 0


def test_gpb_02_it_is_put_back_while_the_store_cannot_be_read(enrolled, writes):
    f = enrolled
    before = guard(f).read_bytes()
    state = declaration(f), served(f)
    f.refused = True
    add_line_break(f)
    assert f.enroller.reconcile().state == "restoring"
    assert guard(f).read_bytes() == before
    for _ in range(3):
        f.clock += 2
        with pytest.raises(RuntimeInstallationUnavailable):
            f.enroller.reconcile()
    # Shown in the next pass, so written once although the store is refused.
    assert len(writes) == 1
    assert (declaration(f), served(f)) == state


def test_gpb_03_it_is_put_back_after_the_enroller_restarted(enrolled):
    f = enrolled
    before = guard(f).read_bytes()
    add_line_break(f)
    f.enroller = restarted(f)
    assert f.enroller.reconcile().state == "restoring"
    assert guard(f).read_bytes() == before
    f.clock += 2
    assert f.enroller.reconcile().state == "unchanged"


def restarted(f):
    old = f.enroller
    return model_enroller.DjangoModelEnroller(
        old.installation, deadline=0.5, sleep=old.sleep, now=old.now
    )


def waiting(f):
    """A change to the served model, waiting with little time left."""
    f.resources[0] = model("demo", revision=2)
    approve("demo", f.resources)
    assert f.enroller.reconcile().state == "held"
    f.clock += model_enroller.HOLD_SECONDS - 10
    return served(f)


def test_gpb_04_a_waiting_change_waits_again_once_the_guard_is_shown(enrolled, writes):
    f = enrolled
    before = guard(f).read_bytes()
    record, enabled = waiting(f), declaration(f)
    add_line_break(f)
    show = not_shown(f)
    # Longer than the wait had left: it cannot end while the guard is not shown.
    assert set(passes(f, 40)) == {"restoring"}
    assert guard(f).read_bytes() == before
    assert (served(f), declaration(f)) == (record, enabled)
    # Not shown across a restart of the enroller either.
    f.enroller = restarted(f)
    assert set(passes(f, 3)) == {"restoring"}
    show()
    shown_at = f.clock
    assert f.enroller.reconcile().state == "held"
    assert served(f) == {
        **record,
        "pending": {**record["pending"], "since": shown_at},
    }
    count = len(writes)
    f.clock = shown_at + model_enroller.HOLD_SECONDS - 1
    assert f.enroller.reconcile().state == "held"
    assert guard(f).read_bytes() == before and declaration(f) == enabled
    f.clock += 1
    assert f.enroller.reconcile().state == "enrolled"
    # No put-back write after the guard was shown.
    assert len(writes) == count
    assert guard(f).read_bytes() != before


def test_gpb_05_a_missing_file_is_put_back(enrolled):
    f = enrolled
    before = guard(f).read_bytes()
    guard(f).unlink()
    assert f.enroller.reconcile().state == "restoring"
    assert guard(f).read_bytes() == before
    assert guard(f).stat().st_mode & 0o077 == 0


def test_gpb_07_nothing_is_written_while_nothing_differs(enrolled, writes):
    f = enrolled
    inode = guard(f).stat().st_ino
    assert set(passes(f, 20)) == {"unchanged"}
    assert writes == [] and f.writes == []
    assert guard(f).stat().st_ino == inode


def test_gpb_07_writes_are_spaced_while_the_guard_is_not_shown(
    enrolled, writes, caplog
):
    f = enrolled
    caplog.set_level(logging.WARNING, "model_registry.guard_keeper")
    add_line_break(f)
    show = not_shown(f)
    passes(f, 400, step=0.5)
    gaps = [later - earlier for earlier, later in zip(writes, writes[1:])]
    assert gaps[:4] == [1.0] * 4
    assert gaps[4:] and set(gaps[4:]) == {30.0}
    assert caplog.messages == [
        guard_keeper.PUT_BACK,
        guard_keeper.RESTART % (5, 30),
    ]
    show()
    f.clock += 2
    count = len(writes)
    assert set(passes(f, 40)) == {"unchanged"}
    assert len(writes) == count


def test_gpb_07_the_copys_start_up_settings_must_be_shown_too(enrolled, caplog):
    f = enrolled
    caplog.set_level(logging.WARNING, "model_registry.guard_keeper")
    state = declaration(f), served(f)
    add_line_break(f)
    read = f.enroller.installation.read_applied
    f.enroller.installation.read_applied = lambda: {
        **read(),
        "config": {"synthetic": True},
    }
    assert set(passes(f, 10)) == {"restoring"}
    assert caplog.messages == [
        guard_keeper.PUT_BACK,
        guard_keeper.RESTART % (5, 30),
    ]
    assert (declaration(f), served(f)) == state
    f.enroller.installation.read_applied = read
    assert f.enroller.reconcile().state == "unchanged"


def test_gpb_07_an_unreadable_applied_state_fails_the_pass_and_writes_go_on(
    enrolled, writes
):
    f = enrolled
    add_line_break(f)

    def lost():
        raise RuntimeInstallationUnavailable("synthetic")

    f.enroller.installation.read_applied = lost
    assert f.enroller.reconcile().state == "restoring"
    for _ in range(3):
        f.clock += 2
        with pytest.raises(RuntimeInstallationUnavailable):
            f.enroller.reconcile()
    assert len(writes) == 4


def test_gpb_07_with_nothing_confirmed_the_guard_is_written_three_times(
    enrolled, writes
):
    f = enrolled
    (f.directory / CONFIRMED_GUARD).unlink()
    add_line_break(f)
    assert passes(f, 8) == ["restoring"] * 3 + ["unchanged"] * 5
    assert len(writes) == 3


def wrong_digest(f, key):
    value = kept(f)
    value[key] = "0" * 64
    (f.directory / KEPT_GUARD).write_text(json.dumps(value))


@pytest.mark.parametrize("fault", ["digest", "base", "content", "another file"])
def test_gpb_08_a_kept_copy_that_cannot_be_trusted_never_replaces_a_good_guard(
    enrolled, writes, fault
):
    f = enrolled
    good = guard(f).read_bytes()
    if fault == "another file":
        # Its own digests match, but the enabled declaration names other bytes.
        keep_guard(f.directory, good + b"\n", f.base)
    elif fault == "content":
        value = kept(f)
        value["content"] = base64.b64encode(good + b"\n").decode()
        (f.directory / KEPT_GUARD).write_text(json.dumps(value))
    else:
        wrong_digest(f, fault)
    assert f.enroller.reconcile().state == "unchanged"
    assert guard(f).read_bytes() == good and writes == []
    # The good file is kept again.
    assert base64.b64decode(kept(f)["content"]) == good


def test_gpb_08_the_base_is_not_written_over_a_guard_the_gateway_runs(enrolled):
    f = enrolled
    before = waiting(f)
    add_line_break(f)
    differing = guard(f).read_bytes()
    wrong_digest(f, "digest")
    inode = guard(f).stat().st_ino
    f.clock += 2
    assert f.enroller.reconcile().state == "held"
    assert guard(f).read_bytes() == differing and served(f) == before
    assert guard(f).stat().st_ino == inode


def test_gpb_08_the_base_is_not_written_while_a_change_waits(enrolled):
    f = enrolled
    before = waiting(f)
    add_line_break(f)
    differing = guard(f).read_bytes()
    (f.directory / KEPT_GUARD).unlink()
    read = f.enroller.installation.read_applied
    f.enroller.installation.read_applied = lambda: {
        **read(),
        "policies": [{"key": "synthetic"}],
    }
    f.clock += 2
    assert f.enroller.reconcile().state == "held"
    assert guard(f).read_bytes() == differing and served(f) == before


@pytest.mark.parametrize("shown", ["no protected port", "not the confirmed guard"])
def test_gpb_12_with_nothing_kept_the_base_is_written_and_enrolled(gateway, shown):  # noqa: F811
    f = gateway
    finish_wake(f)
    good = guard(f).read_bytes()
    (f.directory / KEPT_GUARD).unlink()
    add_line_break(f)
    read = f.enroller.installation.read_applied

    def first_read():
        f.enroller.installation.read_applied = read
        value = read()
        if shown == "no protected port":
            return {**value, "binds": []}
        return {**value, "policies": [{"key": "synthetic"}]}

    f.enroller.installation.read_applied = first_read
    swaps = len(f.swaps)
    assert f.enroller.reconcile().state == "enrolled"
    assert len(f.swaps) == swaps + 1 and guard(f).read_bytes() == good
    assert f.gate.require_installed("demo")


def assert_named_by_the_declaration(f):
    content = guard(f).read_bytes()
    assert hashlib.sha256(content).hexdigest() == declaration(f)["file_digest"]
    assert base64.b64decode(kept(f)["content"]) == content


def test_gpb_09_every_guard_write_is_named_by_the_declaration_and_kept(gateway):  # noqa: F811
    f = gateway
    f.enroller.reconcile()
    assert_named_by_the_declaration(f)
    f.clock += 2
    f.resources.append(model("second"))
    approve("second", f.resources)
    assert f.enroller.reconcile().state == "enrolled"
    assert_named_by_the_declaration(f)
    # The base, when no model is left, is kept too and put back like a guard.
    ModelApproval.objects.all().delete()
    f.resources.clear()
    f.clock += 2
    assert f.enroller.reconcile().state == "held"
    f.clock += model_enroller.HOLD_SECONDS
    assert f.enroller.reconcile().state == "withdrawn"
    base = guard(f).read_bytes()
    assert base64.b64decode(kept(f)["content"]) == base
    f.clock += 2
    add_line_break(f)
    assert f.enroller.reconcile().state == "restoring"
    assert guard(f).read_bytes() == base


def test_gpb_10_writes_stop_during_a_wait_once_the_guard_is_shown(enrolled, writes):
    f = enrolled
    waiting(f)
    f.clock -= 100
    add_line_break(f)
    assert f.enroller.reconcile().state == "restoring"
    f.clock += 2
    assert set(passes(f, 20)) == {"held"}
    assert len(writes) == 1
