"""When the model enroller rewrites its copy's guard file, and when it stops.

Cases EW-01 to EW-15 in enroller-wake-cases.md. The gateway copy is a fake and
the clock is set by the test; the guard file is a real file.
"""

import json
import logging
from types import SimpleNamespace

import pytest
from integrations.gateway.interface import RuntimeInstallationUnavailable
from model_registry import enroller_wake
from model_registry.management.commands import run_model_enroller as command
from model_registry.runtime_installation import atomic_private

# Not what a JSON writer would produce: the bytes must be kept as they are.
GUARD = b'{ "llm": {"models": []},\n  "note": "kept as written" }\n'


def row(identifier, revision=1, *, auth=None):
    value = {
        "id": identifier,
        "name": identifier,
        "provider": "openAI",
        "params": {"model": "fixture"},
    }
    if auth:
        value["auth"] = auth
    return {
        "id": identifier,
        "kind": "llm.model",
        "revision": revision,
        "value": value,
    }


class Copy:
    """One gateway copy: what it has loaded, and what it says of its reloads."""

    def __init__(self, directory):
        self.directory = directory
        self.path = directory / "gateway.json"
        self.path.write_bytes(GUARD)
        self.clock = 1000.0
        self.rows = [row("demo")]
        self.file_models = set()
        self.loaded = {"demo": 1}
        self.healthy = True
        self.follows = True  # a rewrite makes the copy load the stored rows
        self.rewrites = []
        self.slept = []
        self.wake = self.new_wake()

    def new_wake(self):
        return enroller_wake.GatewayWake(
            self.directory,
            self,
            self.read_applied,
            save=atomic_private,
            now=lambda: self.clock,
            sleep=self.sleep,
        )

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.clock += seconds

    # What the wake asks of the gateway facade.
    def runtime_health(self):
        return 200, {"configReload": {"synchronized": self.healthy}}

    def read_applied(self):
        return dict(self.loaded)

    def model_targets(self, applied, identifiers):
        if any(identifier not in applied for identifier in identifiers):
            raise RuntimeInstallationUnavailable("not loaded")
        return {identifier: "llm:model:" + identifier for identifier in identifiers}

    def verify_applied_models(self, applied, definitions, models, targets):
        for definition in definitions:
            if applied[definition["id"]] != definition["revision"]:
                raise RuntimeInstallationUnavailable("definition differs")

    def step(self, after=2.0):
        """One pass of the loop, ``after`` seconds on; whether it rewrote."""
        self.clock += after
        before = self.path.stat().st_ino
        self.wake.step(self.rows, self.file_models)
        assert self.path.read_bytes() == GUARD
        rewrote = self.path.stat().st_ino != before
        if rewrote:
            self.rewrites.append(self.clock)
            if self.follows:
                self.loaded = {r["id"]: r["revision"] for r in self.rows}
        return rewrote

    def kept(self):
        path = self.directory / enroller_wake.KEPT
        return json.loads(path.read_bytes())["rows"] if path.exists() else None

    def current(self):
        return enroller_wake.stored_state(self.rows)

    def finish(self):
        """Run passes until the wake is complete."""
        for _ in range(10):
            self.step()
            if self.wake.wake is None:
                del self.rewrites[:]
                return
        raise AssertionError("the wake did not complete")


@pytest.fixture
def copy(tmp_path):
    return Copy(tmp_path)


def test_ew01_the_rewrite_is_an_atomic_replacement_with_the_same_bytes(
    copy, monkeypatch
):
    seen = []
    replace = enroller_wake.os.replace

    def watched(source, target):
        # The complete bytes are in the new file before it takes the name.
        with open(source, "rb") as new:
            seen.append((new.read(), target, copy.path.read_bytes()))
        replace(source, target)

    monkeypatch.setattr(enroller_wake.os, "replace", watched)
    assert copy.step()
    assert seen == [(GUARD, copy.path, GUARD)]
    assert sorted(p.name for p in copy.directory.iterdir()) == ["gateway.json"]


@pytest.mark.parametrize("content", [b"", None])
def test_ew02_an_empty_or_missing_file_is_never_written(tmp_path, content):
    path = tmp_path / "gateway.json"
    if content is not None:
        path.write_bytes(content)
    with pytest.raises((OSError, RuntimeInstallationUnavailable)):
        enroller_wake.replace_unchanged(path)
    assert [p.read_bytes() for p in tmp_path.iterdir()] == (
        [] if content is None else [b""]
    )


def test_ew03_the_start_rewrites_twice_then_keeps_the_rows(copy):
    assert copy.step() and copy.kept() is None
    assert copy.step() and copy.kept() is None
    assert not copy.step()
    assert copy.kept() == copy.current()
    assert not any(copy.step() for _ in range(5))


@pytest.mark.parametrize(
    "rows",
    [[row("demo"), row("second")], [], [row("demo", 2)]],
    ids=["added", "removed", "changed"],
)
def test_ew04_each_change_of_the_rows_brings_two_rewrites(copy, rows):
    copy.finish()
    copy.rows = rows
    assert [copy.step() for _ in range(4)] == [True, True, False, False]
    assert copy.kept() == copy.current()


def test_ew05_rewrites_are_a_second_apart(copy):
    assert copy.step()
    assert not copy.step(after=0.5)
    assert not copy.step(after=0.4)
    assert copy.step(after=0.1)
    # The pass that completes the wake comes a second after the last rewrite.
    assert not copy.step(after=0.9) and copy.kept() is None
    copy.step(after=0.1)
    assert copy.kept() == copy.current()


def test_ew06_a_rewrite_and_a_guard_write_keep_a_second_apart(copy):
    assert copy.step()
    copy.wake.settle()
    assert copy.slept == [1.0]
    copy.wake.wrote()  # the guard write
    assert not copy.step(after=0.3)
    assert copy.step(after=0.7)
    copy.clock += 5
    copy.wake.settle()
    assert copy.slept == [1.0]


def test_ew07_a_copy_behind_is_logged_after_five_and_rewritten_every_30s(copy, caplog):
    copy.finish()
    kept = copy.kept()
    copy.rows = [row("demo"), row("second")]
    copy.follows = False
    with caplog.at_level(logging.WARNING):
        assert [copy.step() for _ in range(5)] == [True] * 5
        assert "is behind" not in caplog.text
        assert [copy.step() for _ in range(16)] == [False] * 14 + [True, False]
        assert [copy.step(after=30) for _ in range(3)] == [True] * 3
        assert caplog.text.count("is behind") == 1
        assert copy.kept() == kept
        copy.follows = True
        assert copy.step(after=30)
        assert not copy.step()
        assert "has caught up" in caplog.text
    assert copy.kept() == copy.current()


def test_ew08_a_reported_failed_reload_wakes_until_it_is_gone(copy):
    copy.finish()
    copy.healthy = False
    assert [copy.step() for _ in range(3)] == [True] * 3
    copy.healthy = True
    assert not copy.step()
    assert copy.wake.wake is None


def test_ew08_a_model_that_is_not_loaded_wakes_again(copy):
    copy.finish()
    copy.loaded = {}
    assert copy.step()
    assert copy.loaded == {"demo": 1}


def test_ew08_a_removed_model_still_loaded_keeps_the_wake_open(copy):
    copy.rows = [row("demo"), row("second")]
    copy.finish()
    kept = copy.kept()
    copy.rows = [row("demo")]
    copy.follows = False
    assert [copy.step() for _ in range(3)] == [True] * 3
    assert copy.kept() == kept


def test_ew09_no_rewrite_while_unreadable_and_a_full_wake_afterwards(copy, caplog):
    copy.finish()
    kept = copy.kept()
    with caplog.at_level(logging.WARNING):
        for _ in range(3):
            copy.wake.unreadable()
            copy.clock += 2
    assert caplog.text.count("cannot be read") == 1
    assert copy.rewrites == []
    # The rows did not differ: the failed read alone counts as a change.
    assert [copy.step() for _ in range(3)] == [True, True, False]
    assert copy.kept() == kept


def test_ew10_access_lost_during_a_wake_starts_it_again(copy):
    copy.finish()
    copy.follows = False
    copy.rows = [row("demo"), row("second")]
    for _ in range(6):
        copy.step()
    assert copy.wake.wake.behind and copy.wake.wake.count == enroller_wake.QUICK
    copy.wake.unreadable()
    copy.clock += 2
    # At once, not at the next 30 s step, and with a new count.
    assert copy.step() and copy.wake.wake.count == 1


def test_ew11_a_further_change_starts_the_count_again(copy):
    copy.finish()
    copy.rows = [row("demo", 2)]
    assert copy.step()
    copy.rows = [row("demo", 3)]
    assert copy.step() and copy.wake.wake.count == 1
    assert copy.step()
    assert not copy.step()
    assert copy.kept() == copy.current()


def test_ew12_a_restart_wakes_and_still_looks_for_a_removed_model(copy):
    copy.rows = [row("demo"), row("second")]
    copy.finish()
    # Removed while no enroller runs; the copy did not load the removal.
    copy.rows = [row("demo")]
    copy.follows = False
    copy.wake = copy.new_wake()
    assert [copy.step() for _ in range(3)] == [True] * 3
    copy.follows = True
    assert copy.step()
    assert not copy.step()
    assert copy.kept() == copy.current()
    # Restarted with nothing changed, it wakes once more all the same.
    copy.wake = copy.new_wake()
    assert [copy.step() for _ in range(3)] == [True, True, False]


def test_ew13_a_file_owned_or_unsupported_model_does_not_hold_the_wake_open(copy):
    copy.file_models = {"from-file"}
    other = row("other")
    other["value"]["provider"] = {"bedrock": {"region": "fixture"}}
    copy.rows = [row("demo"), row("from-file")]
    copy.finish()
    copy.rows = [other]
    copy.loaded = {"other": 9, "from-file": 1}
    copy.follows = False
    assert [copy.step() for _ in range(3)] == [True, True, False]


def test_ew14_the_log_names_no_row_or_address(copy, caplog):
    secret = "https://user:sentinel@sentinel.invalid/sentinel"
    copy.rows = [row("sentinel-model", auth={"key": {"value": {"file": secret}}})]
    copy.follows, copy.healthy = False, False
    with caplog.at_level(logging.DEBUG):
        for _ in range(8):
            copy.step(after=31)
        copy.wake.unreadable()
    assert "is behind" in caplog.text and "cannot be read" in caplog.text
    assert "sentinel" not in caplog.text


def test_ew15_a_failed_pass_drops_both_database_connections(monkeypatch):
    closed = []

    def connection(name, fails=False):
        def close():
            closed.append(name)
            if fails:
                raise command.Error("broken")

        return SimpleNamespace(close=close)

    monkeypatch.setattr(
        command,
        "connections",
        SimpleNamespace(
            all=lambda initialized_only: [
                connection("default", fails=True),
                connection("guard_status"),
            ]
        ),
    )
    command.drop_database_connections()
    assert closed == ["default", "guard_status"]
