"""The private model enroller re-enrols a running managed gateway (ADR 027).

The gateway here is a fake that loads the private guard file when its applied
state is read, the way the native gateway watches its file. Native acceptance
on the real gateway image is a separate, live check.
"""

import json
import os
import sqlite3
import subprocess
import sys
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest
from common.errors import StorageUnavailable
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import OperationalError
from integrations.gateway.agentgateway.runtime_config import (
    RuntimeInstallationUnavailable,
)
from integrations.gateway.agentgateway.runtime_readback import require_applied_models
from integrations.gateway.agentgateway import strategy
from integrations.gateway.interface import AppliedStateUnavailable, AppTls
from integrations.gateway.selection import configured_gateway
from model_registry import installed_runtime, model_enroller, runtime_installation
from model_registry.authorization import ModelAccessDenied
from model_registry.fingerprints import fingerprint
from model_registry.management.commands import run_model_enroller as command
from model_registry.installed_runtime import ModelPolicyUnavailable, digest
from model_registry.models import ModelApproval

BASE = {
    "config": {
        "sensitiveHeaders": [
            "authorization",
            "x-api-key",
            "x-keeplane-gateway-credential",
        ]
    },
    "gateways": {"default": {"port": 4000}},
    "llm": {
        "models": [],
        "policies": {
            "apiKey": {"mode": "strict", "keys": [{"keyHash": "sha256:" + "a" * 64}]}
        },
    },
}


def model(identifier, revision=1, base_url=None):
    params = {"model": "fixture"}
    if base_url:
        params["baseUrl"] = base_url
    return {
        "id": identifier,
        "kind": "llm.model",
        "revision": revision,
        "value": {
            "id": identifier,
            "name": identifier,
            "provider": "openAI",
            "params": params,
        },
    }


def approve(identifier, resources, key_choice="none"):
    ModelApproval.objects.update_or_create(
        model_id=identifier,
        defaults={
            "key_choice": key_choice,
            "gateway_fingerprint": fingerprint(identifier, resources),
        },
    )


def selected_fingerprints(config):
    """The definition fingerprint each model's final check carries."""
    result = {}
    for row in config.get("policies", []):
        callback = row["policy"].get("extAuthz")
        if not callback:
            continue
        target = row["target"]["backend"]["backend"]["name"]
        body = callback["protocol"]["http"]["body"]
        result[target.rsplit(":", 1)[1]] = body.split('"definition_fingerprint": "')[1][
            :64
        ]
    return result


@pytest.fixture
def gateway(db, tmp_path, monkeypatch):
    directory = tmp_path / "installed"
    directory.mkdir(mode=0o700)
    # The base an install enrols carries the gateway's admin limit.
    base = configured_gateway({}).limit_admin_writes(BASE, key_directory=str(directory))
    trusted = directory / "trusted.json"
    raw = json.dumps(base, sort_keys=True, separators=(",", ":")).encode()
    trusted.write_bytes(raw)
    (directory / "gateway.json").write_bytes(raw)
    (directory / "manifest.json").write_text('{"version":2,"enabled":false}')
    resources = [model("demo")]
    approve("demo", resources)
    f = SimpleNamespace(
        directory=directory,
        resources=resources,
        base=base,
        loaded=deepcopy(base),
        apply=True,
        swaps=[],
        writes=[],
        during=None,
        # A copy that is behind: models it has not loaded, until its guard
        # file is replaced while it can read the store.
        missed=set(),
        refused=False,
        # Only the reads of the running configuration are refused.
        unreadable=False,
        seen=None,
    )
    f.file = lambda: json.loads((directory / "gateway.json").read_text())

    def dump():
        # The native gateway applies its watched file; the fake does so on read.
        guard = directory / "gateway.json"
        # An unfit file leaves what was loaded in place.
        try:
            if f.apply:
                f.loaded = f.file()
        except (OSError, ValueError):
            pass
        replaced = guard.stat().st_ino if guard.exists() else f.seen
        if replaced != f.seen and not f.refused:
            f.seen = replaced
            f.missed.clear()
        return {
            "workloads": [],
            "services": [],
            "binds": [
                {"key": f"bind/{row['port']}"} for row in f.loaded.get("binds", [])
            ],
            "routes": {},
            "policies": [],
            "backends": [
                {
                    "backend": {
                        "llmRouter": {
                            "name": "llm:router",
                            "namespace": "",
                            "target": {
                                "models": [
                                    {
                                        "name": row["id"],
                                        "created": 1797840621,
                                        "backend": {
                                            "backend": "/llm:model:" + row["id"]
                                        },
                                        "headerMatches": [],
                                    }
                                    for row in f.resources
                                    if row["id"] not in f.missed
                                ],
                                "virtualModels": [],
                            },
                        }
                    }
                }
            ],
            "models": [],
            "version": {"file": digest(f.loaded)},
            "config": {},
        }

    def request(path, *, timeout, connection_retries=None):
        if path == "/api/runtime":
            return 200, {"configReload": {"synchronized": True}}
        assert connection_retries == 0
        if f.refused or (f.unreadable and path.startswith("/api/config")
                         and "resources" not in path):
            return 503, None
        if path == "/api/config":
            return 200, deepcopy(f.loaded)
        if path == "/api/config/effective":
            value = deepcopy(f.loaded)
            value["llm"]["models"].extend(deepcopy([r["value"] for r in f.resources]))
            return 200, value
        return 200, {"resources": deepcopy(f.resources)}

    def readback(applied, generated, models, targets):
        if applied["version"]["file"] != digest(generated):
            raise RuntimeInstallationUnavailable("Not applied yet")
        enabled = json.loads((directory / "manifest.json").read_text())
        if enabled["enabled"]:
            # A wait confirms the guard in place again; it does not move.
            assert enabled["file_digest"] == digest(generated)
            return
        # Nothing may be served while the guard moves.
        assert enabled == {"version": 2, "enabled": False}
        f.swaps.append(selected_fingerprints(generated))
        if f.during:
            f.during()

    original = runtime_installation.atomic_private

    def recording(path, value):
        f.writes.append(path.name)
        original(path, value)

    for module in (runtime_installation, model_enroller):
        monkeypatch.setattr(module, "atomic_private", recording)
    monkeypatch.setattr(
        "integrations.gateway.agentgateway.strategy.require_applied_overlay", readback
    )
    monkeypatch.setattr(
        "integrations.gateway.agentgateway.strategy.require_applied_models",
        lambda *args: None,
    )
    monkeypatch.setattr(
        "integrations.gateway.agentgateway.applied.read_applied", lambda gateway: dump()
    )
    f.gateway = SimpleNamespace(base_url="http://127.0.0.1:4000", request=request)
    f.gate = installed_runtime.DjangoInstalledRuntimeGate(
        f.gateway, str(directory / "manifest.json"), str(directory)
    )
    f.enroller = model_enroller.DjangoModelEnroller(
        runtime_installation.DjangoRuntimeInstallation(
            f.gateway, directory, trusted, str(directory), read_applied=dump
        ),
        deadline=0.5,
        sleep=lambda seconds: None,
        now=lambda: f.clock,
    )
    f.clock = 1000.0
    return f


def declaration(f):
    return json.loads((f.directory / "manifest.json").read_text())


def held(f):
    """A change that alters a served guard waits and leaves the guard file.

    The declaration may come to list fewer models, never another or a changed one.
    """
    guard, before = (f.directory / "gateway.json").read_bytes(), declaration(f)
    assert f.enroller.reconcile() == model_enroller.Enrolment("held", ())
    f.clock += model_enroller.HOLD_SECONDS - 1
    assert f.enroller.reconcile() == model_enroller.Enrolment("held", ())
    assert (f.directory / "gateway.json").read_bytes() == guard
    assert declaration(f)["models"].items() <= before["models"].items()
    f.clock += 1


def test_the_hold_outlasts_every_retry_of_a_request():
    # Three attempts, each up to 60 seconds to the provider's headers.
    assert model_enroller.HOLD_SECONDS > 3 * 60 + 1


def test_enrols_a_running_gateway_from_saved_approvals(gateway):
    f = gateway
    result = f.enroller.reconcile()
    assert result == model_enroller.Enrolment("enrolled", ("demo",))
    assert set(declaration(f)["models"]) == {"demo"}
    assert f.gate.require_installed("demo")["fingerprint"] == fingerprint(
        "demo", f.resources
    )
    assert (f.directory / "manifest.json").stat().st_mode & 0o077 == 0


def test_a_second_run_with_nothing_changed_writes_nothing(gateway):
    f = gateway
    f.enroller.reconcile()
    before = (f.directory / "gateway.json").read_bytes(), declaration(f)
    f.writes.clear()
    assert f.enroller.reconcile().state == "unchanged"
    assert f.writes == []
    assert ((f.directory / "gateway.json").read_bytes(), declaration(f)) == before


def missed(f, identifier):
    """A second model that this copy has not loaded when the enroller looks."""
    f.enroller.reconcile()
    f.seen = (f.directory / "gateway.json").stat().st_ino
    f.resources.append(model(identifier))
    approve(identifier, f.resources)
    f.missed.add(identifier)


def test_a_copy_that_missed_an_add_is_woken_before_the_guard_moves(gateway):
    f = gateway
    missed(f, "second")
    f.clock += 2
    waits = []
    f.enroller.sleep = waits.append
    assert f.enroller.reconcile().models == ("demo", "second")
    assert f.gate.require_installed("second")
    # The guard was written a second after the rewrite, not with it.
    assert waits == [1.0]


def test_a_copy_that_stays_behind_keeps_its_declaration(gateway):
    f = gateway
    f.enroller.reconcile()
    before = (f.directory / "gateway.json").read_bytes(), declaration(f)
    stale = f.enroller.installation.read_applied()
    missed(f, "second")
    # The rewrite does not help: this copy goes on showing what it had.
    f.enroller.installation.read_applied = lambda: stale
    ino = (f.directory / "gateway.json").stat().st_ino
    f.clock += 2
    with pytest.raises(RuntimeInstallationUnavailable):
        f.enroller.reconcile()
    assert ((f.directory / "gateway.json").read_bytes(), declaration(f)) == before
    assert (f.directory / "gateway.json").stat().st_ino != ino


def test_the_wake_does_not_depend_on_keeplanes_database(gateway, monkeypatch):
    f = gateway
    f.enroller.reconcile()
    f.clock += 2
    ino = (f.directory / "gateway.json").stat().st_ino

    def lost(*args, **kwargs):
        raise OperationalError("the connection is closed")

    monkeypatch.setattr(ModelApproval.objects, "order_by", lost)
    with pytest.raises(StorageUnavailable):
        f.enroller.reconcile()
    assert (f.directory / "gateway.json").stat().st_ino != ino


def test_nothing_is_rewritten_while_the_store_cannot_be_read(gateway):
    f = gateway
    f.enroller.reconcile()
    guard = f.directory / "gateway.json"
    before = guard.stat().st_ino, guard.read_bytes(), declaration(f)
    f.refused = True
    for _ in range(3):
        f.clock += 2
        with pytest.raises(RuntimeInstallationUnavailable):
            f.enroller.reconcile()
    assert (guard.stat().st_ino, guard.read_bytes(), declaration(f)) == before
    f.refused = False
    f.clock += 2
    assert f.enroller.reconcile().state == "unchanged"
    assert guard.stat().st_ino != before[0]
    assert guard.read_bytes() == before[1]


def test_a_completed_wake_is_kept_and_then_nothing_is_written(gateway):
    f = gateway
    for _ in range(4):
        f.enroller.reconcile()
        f.clock += 2
    kept = json.loads((f.directory / "woken.json").read_text())["rows"]
    assert kept == {"llm.model/demo": [1, digest(f.resources[0])]}
    guard = f.directory / "gateway.json"
    before = guard.stat().st_ino
    f.writes.clear()
    for _ in range(3):
        assert f.enroller.reconcile().state == "unchanged"
        f.clock += 2
    assert f.writes == [] and guard.stat().st_ino == before


def finish_wake(f):
    for _ in range(6):
        f.enroller.reconcile()
        f.clock += 2
        if f.enroller.wake.wake is None:
            return
    raise AssertionError("the wake did not complete")


@pytest.mark.parametrize("content", [None, b"", b'{"llm":', b"{}"])
@pytest.mark.parametrize("when", ["at start", "between passes"])
def test_an_unfit_guard_file_is_written_again_and_then_woken(gateway, when, content):
    f = gateway
    guard = f.directory / "gateway.json"
    f.resources.append(model("unapproved"))
    if when == "between passes":
        finish_wake(f)
    kept, enabled, swaps = guard.read_bytes(), None, len(f.swaps)
    if when == "between passes":
        enabled = declaration(f)
    if content is None:
        guard.unlink()
    else:
        guard.write_bytes(content)
    if when == "at start":
        # Nothing is enabled yet, so calls are refused.
        with pytest.raises(ModelPolicyUnavailable):
            f.gate.require_installed("demo")
        # The same pass goes on to the normal check and writes a good file.
        assert f.enroller.reconcile().state == "enrolled"
    else:
        # The kept bytes are put back: no new guard and no new declaration.
        assert f.enroller.reconcile().state == "restoring"
        assert guard.read_bytes() == kept and declaration(f) == enabled
        f.clock += 2
        assert f.enroller.reconcile().state == "unchanged"
        assert len(f.swaps) == swaps
    assert f.swaps[-1] == {"demo": fingerprint("demo", f.resources)}
    assert f.gate.require_installed("demo")
    assert set(declaration(f)["models"]) == {"demo"}
    with pytest.raises(ModelAccessDenied):
        f.gate.require_installed("unapproved")
    written = guard.read_bytes()
    inodes = [guard.stat().st_ino]
    for _ in range(4):
        f.clock += 2
        assert f.enroller.reconcile().state == "unchanged"
        inodes.append(guard.stat().st_ino)
    rewrites = sum(a != b for a, b in zip(inodes, inodes[1:]))
    if when == "at start":
        # Two rewrites of exactly those bytes, then the wake is complete.
        assert rewrites == 2
    assert guard.read_bytes() == written and f.enroller.wake.wake is None


def test_a_missing_file_is_put_back_while_the_store_cannot_be_read(gateway):
    # The native gateway's admin interface may not answer without its file.
    f = gateway
    finish_wake(f)
    guard = f.directory / "gateway.json"
    kept = guard.read_bytes()
    guard.unlink()
    f.refused = True
    assert f.enroller.reconcile().state == "restoring"
    assert guard.read_bytes() == kept
    f.clock += 2
    with pytest.raises(RuntimeInstallationUnavailable):
        f.enroller.reconcile()
    assert guard.read_bytes() == kept


def test_a_file_removed_during_a_wake_is_put_back_and_the_wake_completes(gateway):
    f = gateway
    guard = f.directory / "gateway.json"
    f.enroller.reconcile()  # enrolled, one of the two rewrites done
    assert f.enroller.wake.wake.count == 1
    written = guard.read_bytes()
    guard.unlink()
    f.clock += 2
    assert f.enroller.reconcile().state == "restoring"
    assert guard.read_bytes() == written
    inode = guard.stat().st_ino
    f.clock += 2
    finish_wake(f)
    assert guard.stat().st_ino != inode and guard.read_bytes() == written


def test_the_wake_counts_a_publish_as_a_guard_write(gateway):
    f = gateway
    guard = f.directory / "gateway.json"

    def later():
        # The guard is written well after the pass's own rewrite.
        f.clock += 5

    f.during = later
    assert f.enroller.reconcile().state == "enrolled"
    f.during = None
    assert_spaced_from_now(f, guard)


def test_the_wake_counts_a_withdrawal_as_a_guard_write(gateway, monkeypatch):
    f = gateway
    guard = f.directory / "gateway.json"
    finish_wake(f)
    ModelApproval.objects.filter(pk="demo").delete()
    assert f.enroller.reconcile().state == "held"
    f.clock += model_enroller.HOLD_SECONDS
    # A changed row starts a wake in the pass that withdraws.
    f.resources[0]["revision"] += 1
    original = model_enroller.atomic_private

    def later(path, value):
        if path == guard:
            f.clock += 5
        original(path, value)

    monkeypatch.setattr(model_enroller, "atomic_private", later)
    assert f.enroller.reconcile().state == "withdrawn"
    assert_spaced_from_now(f, guard)


def assert_spaced_from_now(f, guard):
    """The next rewrite comes no sooner than a second after the guard write."""
    written = guard.stat().st_ino
    f.clock += 0.5
    f.enroller.reconcile()
    assert guard.stat().st_ino == written
    f.clock += 1
    f.enroller.reconcile()
    assert guard.stat().st_ino != written


def test_a_fit_file_is_left_while_a_saved_model_is_not_loaded(gateway, monkeypatch):
    f = gateway
    guard = f.directory / "gateway.json"
    finish_wake(f)
    f.resources.append(model("added"))
    approve("added", f.resources)
    f.missed.add("added")
    held = guard.read_bytes()
    enabled = declaration(f)
    # No rewrite is counted as a reload: the copy stays without the model.
    monkeypatch.setattr(f.enroller.wake, "step", lambda rows, base: None)
    with pytest.raises(RuntimeInstallationUnavailable):
        f.enroller.reconcile()
    assert guard.read_bytes() == held and declaration(f) == enabled


def test_a_store_read_that_fails_brings_a_wake_once_it_succeeds(gateway):
    f = gateway
    finish_wake(f)
    guard = f.directory / "gateway.json"
    before = guard.stat().st_ino
    f.refused = True
    with pytest.raises(RuntimeInstallationUnavailable):
        f.enroller.reconcile()
    f.refused = False
    f.clock += 2
    f.enroller.reconcile()
    # Nothing differs: the failed read alone rewrites the file.
    assert guard.stat().st_ino != before


def test_a_loaded_definition_that_differs_wakes_the_copy(gateway, monkeypatch):
    f = gateway
    finish_wake(f)
    monkeypatch.setattr(
        "integrations.gateway.agentgateway.strategy.require_applied_models",
        require_applied_models,
    )
    read = f.enroller.installation.read_applied
    loaded = {"model": "fixture"}

    def with_provider():
        applied = read()
        endpoint = {
            "name": "demo",
            "provider": {"openAI": {"model": loaded["model"]}},
            "hostOverride": None,
            "pathOverride": None,
            "pathPrefix": None,
            "tokenize": False,
        }
        group = {"active": {"demo": {"endpoint": endpoint, "capacity": 1}}}
        group["rejected"] = {}
        backend = {"name": "llm:model:demo", "target": {"providers": [group]}}
        applied["backends"].append(
            {"backend": {"ai": backend}, "inlinePolicies": [{"ai": {}}]}
        )
        return applied

    f.enroller.installation.read_applied = with_provider
    guard = f.directory / "gateway.json"
    before = guard.stat().st_ino
    f.enroller.reconcile()
    assert guard.stat().st_ino == before
    loaded["model"] = "an-older-one"
    f.clock += 2
    f.enroller.reconcile()
    assert guard.stat().st_ino != before


class Stop(Exception):
    pass


def test_a_failed_pass_drops_the_database_connections(db, settings, monkeypatch):
    settings.RUNTIME_GUARD_MANIFEST_FILE = "/installed/manifest.json"
    settings.RUNTIME_AUTHORIZER_KEY_FILE = "/installed/callback-key"
    events = []

    def failing(self):
        events.append("pass")
        raise StorageUnavailable("synthetic")

    def stop(_seconds):
        raise Stop

    connection = SimpleNamespace(close=lambda: events.append("closed"))
    monkeypatch.setattr(model_enroller.DjangoModelEnroller, "reconcile", failing)
    monkeypatch.setattr(command, "guard_status_recorder", lambda: (None, None))
    monkeypatch.setattr(command.Command, "_admin_readable", lambda self, e: True)
    monkeypatch.setattr(
        command,
        "connections",
        SimpleNamespace(all=lambda initialized_only: [connection]),
    )
    monkeypatch.setattr(command.time, "sleep", stop)
    with pytest.raises(Stop):
        call_command("run_model_enroller")
    assert events == ["pass", "closed"]


def test_adding_a_model_keeps_serving_the_others_without_a_restart(gateway):
    f = gateway
    f.enroller.reconcile()
    f.resources.append(model("second"))
    approve("second", f.resources)
    # A new store entry changes the gateway's effective state: the old guard
    # is refused until the enroller confirms the new one.
    with pytest.raises(ModelPolicyUnavailable):
        f.gate.require_installed("demo")
    assert f.enroller.reconcile() == model_enroller.Enrolment(
        "enrolled", ("demo", "second")
    )
    assert f.gate.require_installed("demo") and f.gate.require_installed("second")


def test_a_removed_model_is_dropped_and_the_protected_port_closes(gateway):
    f = gateway
    f.enroller.reconcile()
    ModelApproval.objects.filter(pk="demo").delete()
    f.resources.clear()
    held(f)
    assert f.enroller.reconcile() == model_enroller.Enrolment("withdrawn", ())
    assert declaration(f) == {"version": 2, "enabled": False}
    assert f.file() == f.base and "binds" not in f.loaded
    assert f.enroller.reconcile().state == "unchanged"


def test_withdrawing_one_of_two_models_keeps_the_other(gateway):
    f = gateway
    f.resources.append(model("second"))
    approve("second", f.resources)
    f.enroller.reconcile()
    ModelApproval.objects.filter(pk="second").delete()
    # The removal is refused as soon as the app saves it.
    with pytest.raises(ModelPolicyUnavailable):
        f.gate.require_installed("second")
    del f.resources[1]
    held(f)
    assert f.enroller.reconcile().models == ("demo",)
    with pytest.raises(installed_runtime.ModelAccessDenied):
        f.gate.require_installed("second")
    assert f.gate.require_installed("demo")


@pytest.mark.parametrize("fault", ["stale-approval", "unsupported", "missing-key"])
def test_a_model_that_cannot_be_enrolled_is_left_out_alone(gateway, fault):
    f = gateway
    f.resources.append(model("second"))
    approve("second", f.resources)
    if fault == "stale-approval":
        # The gateway moved on but no saved approval matches it yet.
        f.resources[1]["revision"] = 2
    elif fault == "unsupported":
        f.resources[1]["value"]["provider"] = "bedrock"
        approve("second", f.resources)
    else:
        key = str(f.directory / ("key-" + "c" * 32))
        f.resources[1]["value"]["auth"] = {"key": {"value": {"file": key}}}
        approve("second", f.resources, key_choice="shared")
    assert f.enroller.reconcile().models == ("demo",)
    with pytest.raises(installed_runtime.ModelAccessDenied):
        f.gate.require_installed("second")


def test_a_guard_that_never_reads_back_leaves_everything_refused(gateway, monkeypatch):
    f = gateway
    f.enroller.reconcile()
    f.resources.append(model("second"))
    approve("second", f.resources)
    f.apply = False  # The gateway never loads the new file.
    ticks = iter([0, 16])
    monkeypatch.setattr(
        runtime_installation,
        "time",
        SimpleNamespace(monotonic=lambda: next(ticks), sleep=lambda seconds: None),
    )
    with pytest.raises(RuntimeInstallationUnavailable):
        f.enroller.reconcile()
    assert declaration(f) == {"version": 2, "enabled": False}
    with pytest.raises(ModelPolicyUnavailable):
        f.gate.require_installed("demo")


def test_an_approval_change_during_enrolment_is_not_enabled(gateway):
    f = gateway
    f.during = lambda: ModelApproval.objects.filter(pk="demo").delete()
    with pytest.raises(ModelPolicyUnavailable):
        f.enroller.reconcile()
    assert declaration(f) == {"version": 2, "enabled": False}


def test_a_request_in_flight_cannot_pair_an_old_destination_with_a_new_approval(
    gateway,
):
    f = gateway
    f.enroller.reconcile()
    old = fingerprint("demo", f.resources)
    # An admin points the model at a new destination; the app saves the new
    # approval once every copy reads the new definition back (#179).
    f.resources[0] = model("demo", revision=2, base_url="https://new.example")
    approve("demo", f.resources)
    new = fingerprint("demo", f.resources)
    assert old != new
    # A request that entered under the old guard still carries the old
    # destination's fingerprint into its final check: refused before, during
    # and after the guard moves.
    with pytest.raises(ModelPolicyUnavailable):
        f.gate.require_installed("demo", old)
    # The old guard stays in place, refusing both, until any request that kept
    # the old destination has passed its last final check. Only then can a
    # final check that carries the new fingerprint be reached at all.
    for supplied in (old, new):
        with pytest.raises(ModelPolicyUnavailable):
            f.gate.require_installed("demo", supplied)
    assert old in (f.directory / "gateway.json").read_text()
    held(f)
    seen = []

    def in_flight():
        for supplied in (old, new):
            try:
                f.gate.require_installed("demo", supplied)
            except ModelPolicyUnavailable:
                seen.append(supplied)

    f.during = in_flight
    f.enroller.reconcile()
    assert seen == [old, new]  # Nothing is served while the guard moves.
    assert f.swaps[-1] == {"demo": new}
    with pytest.raises(ModelPolicyUnavailable):
        f.gate.require_installed("demo", old)
    assert f.gate.require_installed("demo", new)["fingerprint"] == new
    assert old not in (f.directory / "gateway.json").read_text()


def test_a_further_change_during_the_hold_starts_it_again(gateway):
    f = gateway
    f.enroller.reconcile()
    f.resources[0] = model("demo", revision=2)
    approve("demo", f.resources)
    assert f.enroller.reconcile().state == "held"
    f.clock += model_enroller.HOLD_SECONDS - 5
    f.resources[0] = model("demo", revision=3)
    approve("demo", f.resources)
    assert f.enroller.reconcile().state == "held"
    f.clock += 10
    assert f.enroller.reconcile().state == "held"
    f.clock += model_enroller.HOLD_SECONDS
    assert f.enroller.reconcile().state == "enrolled"
    assert json.loads((f.directory / "served.json").read_text()) == {
        "served": {"demo": fingerprint("demo", f.resources)},
        "pending": None,
    }


def test_a_hold_that_starts_in_the_future_starts_again(gateway):
    # The monotonic clock restarts with the host; a stored start can then be
    # ahead of it. That start is not trusted.
    f = gateway
    f.enroller.reconcile()
    f.resources[0] = model("demo", revision=2)
    approve("demo", f.resources)
    assert f.enroller.reconcile().state == "held"
    f.clock = 5.0
    assert f.enroller.reconcile().state == "held"
    record = json.loads((f.directory / "served.json").read_text())
    assert record["pending"]["since"] == 5.0
    f.clock += model_enroller.HOLD_SECONDS - 1
    assert f.enroller.reconcile().state == "held"
    f.clock += 1
    assert f.enroller.reconcile().state == "enrolled"


@pytest.mark.parametrize("record", ["missing-after-install", "unreadable"])
def test_the_served_record_is_never_guessed(gateway, record):
    f = gateway
    f.enroller.reconcile()
    path = f.directory / "served.json"
    if record == "unreadable":
        path.write_text("{")
        f.resources.append(model("second"))
        approve("second", f.resources)
        # Which guards are served is unknown, so even an add waits.
        assert f.enroller.reconcile().state == "held"
        f.clock += model_enroller.HOLD_SECONDS
        assert f.enroller.reconcile().models == ("demo", "second")
    else:
        # An operator installation leaves no record; the enabled declaration
        # shows what is served, and an unchanged guard is kept.
        path.unlink()
        f.writes.clear()
        assert f.enroller.reconcile().state == "unchanged"
        assert f.writes == ["served.json"]


def test_only_the_managed_loopback_gateway_is_enrolled(gateway):
    f = gateway
    f.enroller.installation.gateway_mode = "existing"
    guard = (f.directory / "gateway.json").stat().st_ino
    with pytest.raises(RuntimeInstallationUnavailable):
        f.enroller.reconcile()
    assert f.writes == []
    # Nothing is rewritten on a gateway the enroller does not serve.
    assert (f.directory / "gateway.json").stat().st_ino == guard


def test_the_command_refuses_an_unconfigured_volume(db, settings):
    settings.RUNTIME_GUARD_MANIFEST_FILE = "/elsewhere/manifest.json"
    with pytest.raises(CommandError, match="private managed installation volume"):
        call_command("run_model_enroller", "--once")


def test_the_command_reports_failure_without_details(db, settings, monkeypatch):
    settings.RUNTIME_GUARD_MANIFEST_FILE = "/installed/manifest.json"
    settings.RUNTIME_AUTHORIZER_KEY_FILE = "/installed/callback-key"

    def unavailable(self):
        raise RuntimeInstallationUnavailable("synthetic detail")

    monkeypatch.setattr(model_enroller.DjangoModelEnroller, "reconcile", unavailable)
    with pytest.raises(CommandError) as error:
        call_command("run_model_enroller", "--once")
    assert "synthetic" not in str(error.value)
    assert "stays refused" in str(error.value)


PROBE = """
import django
from django.db import connection

django.setup()
with connection.cursor() as cursor:
    cursor.execute("SELECT count(*) FROM approvals")
    print(cursor.fetchone()[0])
    try:
        cursor.execute("INSERT INTO approvals VALUES ('widened')")
    except Exception as error:
        print(type(error).__name__)
"""


def settings_process(probe, **values):
    environment = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("KEEPLANE_DATABASE", "KEEPLANE_SQLITE", "DJANGO_"))
    }
    environment.update(
        DJANGO_SETTINGS_MODULE="config.settings",
        KEEPLANE_DATABASE_READ_ONLY="1",
        PYTHONPATH=str(
            Path(__file__).resolve().parents[2] / "components/control-plane"
        ),
        **values,
    )
    return subprocess.run(
        [sys.executable, "-c", probe],
        env=environment,
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )


def test_the_enroller_database_connection_cannot_write(tmp_path):
    # URI characters in the path must not end the path or add parameters.
    folder = tmp_path / "state ?mode=rwc#x"
    folder.mkdir()
    database = folder / "keeplane.sqlite3"
    connection = sqlite3.connect(database)
    connection.execute("CREATE TABLE approvals (model_id TEXT)")
    connection.execute("INSERT INTO approvals VALUES ('demo')")
    connection.commit()
    connection.close()
    result = settings_process(PROBE, KEEPLANE_SQLITE_PATH=str(database))
    assert result.stdout.split() == ["1", "OperationalError"]
    connection = sqlite3.connect(database)
    try:
        assert connection.execute("SELECT count(*) FROM approvals").fetchone() == (1,)
    finally:
        connection.close()


def test_the_enroller_postgresql_connection_is_read_only(tmp_path):
    """Settings only: no PostgreSQL server runs in these checks. The live
    PostgreSQL suites cover connections; the role must be read-only as well."""
    password = tmp_path / "password"
    password.write_text("synthetic-database-value")
    secret = tmp_path / "secret"
    secret.write_text("s" * 48)
    result = settings_process(
        "import json\nfrom django.conf import settings\n"
        "print(json.dumps(settings.DATABASES['default']['OPTIONS']))",
        KEEPLANE_DATABASE_HOST="db.invalid",
        KEEPLANE_DATABASE_NAME="keeplane",
        KEEPLANE_DATABASE_USER="enroller",
        KEEPLANE_DATABASE_PASSWORD_FILE=str(password),
        DJANGO_SECRET_KEY_FILE=str(secret),
    )
    options = json.loads(result.stdout)
    assert options["options"] == "-c default_transaction_read_only=on"
    assert options["sslmode"] == "verify-full"


def test_with_the_tls_settings_the_guard_and_its_read_back_are_tls(
    gateway, tmp_path, monkeypatch
):
    f = gateway
    app = AppTls("app", "app", str(tmp_path / "ca.pem"))
    f.enroller.installation.tls = {"app_tls": app}
    read_back = strategy.require_applied_overlay
    given = []

    def recording(*args, app_tls=None):
        given.append(app_tls)
        read_back(*args)

    monkeypatch.setattr(strategy, "require_applied_overlay", recording)
    assert f.enroller.reconcile().state == "enrolled"
    assert given == [app]
    guard = (f.directory / "gateway.json").read_text()
    assert "app:3443" in guard and "app:3000" not in guard


# --- The unchanged models during a wait (ADR 027) ---------------------------


def serving(f, *others):
    """``demo`` and the named models enrolled, with the copy woken."""
    for identifier in others:
        f.resources.append(model(identifier))
        approve(identifier, f.resources)
    f.enroller.reconcile()
    finish_wake(f)


def remove(f, identifier):
    ModelApproval.objects.filter(pk=identifier).delete()
    f.resources[:] = [row for row in f.resources if row["id"] != identifier]


def move(f, identifier):
    """The model's address changes and is approved again."""
    f.resources[:] = [row for row in f.resources if row["id"] != identifier]
    f.resources.append(model(identifier, 2, "https://moved.example"))
    approve(identifier, f.resources)


def held_passes(f, count=4):
    for _ in range(count):
        assert f.enroller.reconcile() == model_enroller.Enrolment("held", ())
        f.clock += 2


def guard_bytes(f):
    return (f.directory / "gateway.json").read_bytes()


def refused_every_way(f, identifier, *fingerprints):
    for selected in (None, *fingerprints):
        with pytest.raises((ModelAccessDenied, ModelPolicyUnavailable)):
            f.gate.require_installed(identifier, selected)


@pytest.mark.parametrize("record_lost", [False, True])
def test_a_model_added_back_waits_the_full_time_again(gateway, record_lost):
    f = gateway
    serving(f, "second")
    old = fingerprint("second", f.resources)
    guard = guard_bytes(f)
    remove(f, "second")
    held_passes(f)
    assert set(declaration(f)["models"]) == {"demo"}
    if record_lost:
        (f.directory / "served.json").unlink()
        held_passes(f)
    f.resources.append(model("second", 2, "https://moved.example"))
    approve("second", f.resources)
    new = fingerprint("second", f.resources)
    changed = f.clock
    held_passes(f)
    assert guard_bytes(f) == guard
    assert selected_fingerprints(f.file())["second"] == old != new
    refused_every_way(f, "second", old, new)
    f.clock = changed + model_enroller.HOLD_SECONDS - 1
    assert f.enroller.reconcile().state == "held"
    assert guard_bytes(f) == guard
    f.clock += 1
    assert f.enroller.reconcile().state == "enrolled"
    assert selected_fingerprints(f.file())["second"] == new


def test_an_unchanged_model_is_answered_during_a_wait(gateway):
    f = gateway
    serving(f, "second")
    kept = fingerprint("demo", f.resources)
    old = fingerprint("second", f.resources)
    move(f, "second")
    new = fingerprint("second", f.resources)
    # The gateway's state moved, so nothing matches the old confirmation.
    refused_every_way(f, "demo", kept)
    held_passes(f)
    assert f.gate.require_installed("demo", kept)
    refused_every_way(f, "second", old, new)


def test_a_wait_keeps_its_guard_file_and_its_length(gateway):
    f = gateway
    serving(f, "second")
    guard = guard_bytes(f)
    remove(f, "second")
    began = f.clock
    held_passes(f)
    assert set(declaration(f)["models"]) == {"demo"}
    f.clock = began + model_enroller.HOLD_SECONDS - 1
    assert f.enroller.reconcile().state == "held"
    assert guard_bytes(f) == guard
    f.clock += 1
    assert f.enroller.reconcile() == model_enroller.Enrolment("enrolled", ("demo",))
    assert guard_bytes(f) != guard


def test_a_model_added_during_a_wait_is_not_listed(gateway):
    f = gateway
    serving(f, "second")
    guard = guard_bytes(f)
    remove(f, "second")
    held_passes(f)
    f.resources.append(model("third"))
    approve("third", f.resources)
    held_passes(f)
    assert set(declaration(f)["models"]) == {"demo"}
    assert f.gate.require_installed("demo")
    refused_every_way(f, "third")
    assert guard_bytes(f) == guard


def test_a_model_whose_entry_changed_is_not_listed(gateway):
    f = gateway
    serving(f, "second", "third")
    remove(f, "third")
    # The same definition with another key choice: the fingerprint is the same.
    approve("second", f.resources, "personal")
    held_passes(f)
    assert set(declaration(f)["models"]) == {"demo"}


def test_a_second_change_drops_that_model_and_restarts_the_wait(gateway):
    f = gateway
    serving(f, "second", "third")
    remove(f, "second")
    began = f.clock
    held_passes(f)
    assert set(declaration(f)["models"]) == {"demo", "third"}
    move(f, "third")
    changed = f.clock
    held_passes(f)
    assert set(declaration(f)["models"]) == {"demo"}
    assert f.gate.require_installed("demo")
    refused_every_way(f, "third")
    f.clock = began + model_enroller.HOLD_SECONDS
    assert f.enroller.reconcile().state == "held"
    f.clock = changed + model_enroller.HOLD_SECONDS
    assert f.enroller.reconcile().state == "enrolled"


@pytest.mark.parametrize(
    "fault",
    ["guard file", "loaded file", "running state", "applied state", "admin limit"],
)
def test_a_wait_confirms_nothing_that_does_not_read_back(gateway, monkeypatch, fault):
    f = gateway
    serving(f, "second")
    before, guard = declaration(f), guard_bytes(f)
    loaded, source = deepcopy(f.loaded), f.enroller.wake.source
    limit = f.enroller.installation.require_admin_limit
    applied = f.enroller.installation.read_applied
    if fault == "guard file":
        # As if nothing had put the written bytes back before the pass.
        monkeypatch.setattr(f.enroller.keeper, "step", lambda *a, **k: None)
        edited = f.file()
        edited["config"]["edited"] = True
        content = json.dumps(edited).encode()
        monkeypatch.setattr(f.enroller.wake, "source", lambda: content)
        (f.directory / "gateway.json").write_bytes(content)
    elif fault == "loaded file":
        f.apply = False
        f.loaded["config"]["edited"] = True
    elif fault == "admin limit":

        def missing(base):
            raise runtime_installation.AdminLimitMissing("no limit")

        monkeypatch.setattr(f.enroller.installation, "require_admin_limit", missing)
    elif fault == "applied state":

        def unreadable():
            raise AppliedStateUnavailable("unreadable")

        monkeypatch.setattr(f.enroller.installation, "read_applied", unreadable)
    else:
        f.unreadable = True
    remove(f, "second")
    held_passes(f)
    assert declaration(f) == before
    refused_every_way(f, "demo")
    refused_every_way(f, "second")
    # Once it reads back, a later pass confirms the unchanged model.
    monkeypatch.setattr(f.enroller.wake, "source", source)
    monkeypatch.setattr(f.enroller.installation, "require_admin_limit", limit)
    monkeypatch.setattr(f.enroller.installation, "read_applied", applied)
    (f.directory / "gateway.json").write_bytes(guard)
    f.apply, f.loaded, f.unreadable = True, loaded, False
    held_passes(f)
    assert set(declaration(f)["models"]) == {"demo"}
    assert f.gate.require_installed("demo")


def test_a_wait_confirms_nothing_beside_a_disabled_declaration(gateway):
    f = gateway
    serving(f, "second")
    (f.directory / "manifest.json").write_text('{"version":2,"enabled":false}')
    remove(f, "second")
    held_passes(f)
    assert declaration(f) == {"version": 2, "enabled": False}


def test_a_copy_still_being_woken_is_not_confirmed(gateway):
    f = gateway
    serving(f, "second")
    before = declaration(f)
    remove(f, "second")
    held_passes(f, 1)
    assert f.enroller.wake.wake is not None and declaration(f) == before


def test_without_a_record_or_a_readable_guard_everything_waits(gateway, monkeypatch):
    f = gateway
    serving(f, "second")
    before = declaration(f)
    (f.directory / "served.json").unlink()
    monkeypatch.setattr(
        "integrations.gateway.agentgateway.runtime_config.checked_models",
        lambda config: None,
    )
    held_passes(f)
    assert declaration(f) == before
    assert json.loads((f.directory / "served.json").read_text())["unknown"] is True


@pytest.mark.parametrize("check", ["verify_applied_config", "verify_applied_models"])
def test_a_wait_confirms_nothing_without_each_applied_check(gateway, monkeypatch, check):
    f = gateway
    serving(f, "second")
    before = declaration(f)
    remove(f, "second")

    def refused(*args, **options):
        raise RuntimeInstallationUnavailable("Not applied")

    # The copy counts as woken, so only the wait's own read-back is tested.
    monkeypatch.setattr(f.enroller.wake, "step", lambda *args: None)
    with monkeypatch.context() as patch:
        patch.setattr(type(f.enroller.facade), check, refused)
        held_passes(f)
        assert declaration(f) == before
    held_passes(f)
    assert set(declaration(f)["models"]) == {"demo"}


def test_a_wait_with_an_unknown_record_confirms_nothing(gateway, monkeypatch):
    f = gateway
    serving(f, "second")
    before = declaration(f)
    remove(f, "second")
    monkeypatch.setattr(f.enroller.wake, "step", lambda *args: None)
    (f.directory / "served.json").write_text("{")
    # The pass that starts the wait, then the passes during it.
    held_passes(f, 1)
    assert declaration(f) == before
    held_passes(f)
    assert declaration(f) == before
    assert json.loads((f.directory / "served.json").read_text())["unknown"] is True


def test_a_wait_with_no_unchanged_model_keeps_the_declaration(gateway):
    f = gateway
    serving(f)
    before = declaration(f)
    move(f, "demo")
    held_passes(f, 6)
    assert f.enroller.wake.wake is None and declaration(f) == before
