"""The gateway copies view, what Ask needs from every copy, and check cleanup.

Cases GC-01 to GC-40 in tests/integration/gateway-copies-cases.md. Every gateway
here is the in-memory one, over the copies of tests/unit/test_loaded_confirm.py;
the records are the app's own.
"""

import time
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from django.test import Client
from django.utils import timezone
from integrations.gateway.agentgateway.copies import CopyReadback
from integrations.gateway.interface import LoadedModels
from model_registry import copy_state, key_checks, use_cases, views
from model_registry.chat import (
    GATEWAY_FAILED,
    NO_ANSWER,
    NOT_READY,
    ask_model,
)
from model_registry.copy_state import ProtectedInstall, protected_install, report
from model_registry.fingerprints import fingerprint
from model_registry.key_checks import CHECK_GONE
from model_registry.models import DeveloperProviderKey, ModelApproval, ModelChange

from tests.unit.test_loaded_confirm import (
    CLOUD,
    COPY_0,
    COPY_1,
    KEY,
    NEW_KEY,
    Catalog,
    Connections,
    Install,
)

MODEL = "team-model"
UPSTREAM = "upstream-secret-marker"
ADDRESS_MARKER = "gateway-copies"


class Copies(Install):
    """Two copies whose guard carries the app's approved records."""

    def __init__(self, tmp_path, catalog):
        super().__init__(tmp_path)
        self.catalog = catalog
        self.seen = {}
        for gateway in self.copies_of.values():
            gateway.runtime_health = lambda: (
                200,
                {"configReload": {"synchronized": True, "lastError": None}},
            )

    def add(self, model_id=MODEL, key_choice="none"):
        self.store.register_models(
            [
                {
                    "id": model_id,
                    "name": model_id,
                    "provider": {"custom": {"formats": [{"type": "completions"}]}},
                    "params": {"model": UPSTREAM},
                }
            ]
        )
        rows = self.store.list_model_definitions()[1]["resources"]
        self.catalog.approve(
            model_id, [], fingerprint(model_id, rows), None,
            owned_by_keeplane=True, key_choice=key_choice,
        )

    def declaration(self, name):
        if name in self.frozen_guard:
            return self.frozen_guard[name]
        gateway = self.copies_of[name]
        if not gateway.enrolled or not gateway.readable:
            return None
        loaded = gateway.read_loaded_models()
        models = {
            row["model_id"]: {
                "fingerprint": row["gateway_fingerprint"],
                "key_choice": row["key_choice"],
            }
            for row in ModelApproval.objects.values()
            if row["model_id"] in loaded.names
        }
        return {"applied_digest": loaded.digest, "models": models} if models else None

    def install(self):
        return ProtectedInstall(list(self.copies_of.items()), self.declaration)

    def view(self, later=0):
        sleeps = []
        result = report(
            self.install(),
            None,
            now=timezone.now() + timedelta(seconds=later),
            sleep=sleeps.append,
            seen=self.seen,
        )
        self.sleeps = sleeps
        return result

    def ask(self, model_id=MODEL):
        sent = []
        answer = {"choices": [{"message": {"content": "OK"}}]}
        self.store.call_model = lambda body, **limits: (
            sent.append(body) or (200, answer)
        )
        status, body = ask_model(
            {"model": model_id, "prompt": "Hello"},
            self.catalog,
            self.store,
            None,
            self.install(),
        )
        return status, body, len(sent)


@pytest.fixture
def copies(domain_services, tmp_path):
    return Copies(tmp_path, domain_services.catalog)


def states(result):
    return {row["name"]: row["state"] for row in result["copies"]}


BOTH_UP = {COPY_0: "up_to_date", COPY_1: "up_to_date"}


def test_gc_01_ask_is_sent_when_every_copy_shows_the_model(copies):
    copies.add()

    assert copies.ask()[0::2] == (200, 1)
    assert states(copies.view()) == BOTH_UP
    assert [row["model"] for row in copies.view()["shown"]] == [MODEL]


def _behind(copies):
    copies.behind()
    copies.add()


def _cut_off_the_store(copies):
    copies.copies_of[COPY_1].current_model_definitions = lambda: (503, {})


def _unreadable(copies):
    copies.unreadable()


def _names_only(copies):
    copies.copies_of[COPY_1].enrolled = False


def _no_guard(copies):
    copies.frozen_guard[COPY_1] = None


def _old_guard(copies):
    guard = copies.declaration(COPY_1)
    copies.frozen_guard[COPY_1] = {**guard, "applied_digest": "0" * 64}


@pytest.mark.parametrize(
    "fault",
    [_behind, _cut_off_the_store, _unreadable, _names_only, _no_guard, _old_guard],
    ids=lambda fault: fault.__name__.strip("_"),
)
def test_gc_02_ask_sends_nothing_unless_every_copy_shows_it(copies, fault):
    if fault is not _behind:
        copies.add()
    fault(copies)

    assert copies.ask() == (503, {"error": NOT_READY}, 0)


def test_gc_03_no_copy_to_read_is_never_every_copy(copies, settings):
    copies.add()
    copies.copies_of.clear()

    assert copies.ask() == (503, {"error": NOT_READY}, 0)
    assert copies.view()["copies"] == [] and copies.view()["shown"] == []
    settings.GUARD_STATUS_CHECK = True
    for listed in ((), None):
        misconfigured = SimpleNamespace(copies=[], misconfigured=listed is None)
        assert protected_install("managed", copies.store, misconfigured).targets == []


def test_gc_04_customer_run_and_check_off_are_left_alone(copies, settings):
    listed = copies.copies
    settings.GUARD_STATUS_CHECK = True
    settings.RUNTIME_GUARD_MANIFEST_FILE = "/installed/manifest.json"
    assert protected_install("existing", copies.store, listed) is None
    settings.GUARD_STATUS_CHECK = False
    settings.RUNTIME_GUARD_MANIFEST_FILE = ""
    assert protected_install("managed", copies.store, listed) is None


def test_gc_05_the_preview_reads_its_one_gateway(copies, settings):
    settings.GUARD_STATUS_CHECK = False
    settings.RUNTIME_GUARD_MANIFEST_FILE = "/installed/manifest.json"

    install = protected_install(
        "managed", copies.store, SimpleNamespace(copies=[], misconfigured=False)
    )

    assert [name for name, _ in install.targets] == [None]


def test_gc_06_a_change_the_guard_does_not_carry_waits_then_is_behind(copies):
    copies.add()
    copies.frozen_guard[COPY_1] = copies.declaration(COPY_1)
    copies.add("second-model")

    early = copies.view(later=10)
    late = copies.view(later=301)

    assert states(early)[COPY_1] == "not_yet_shown"
    change = early["copies"][1]["changes"][0]
    assert (change["model"], change["kind"]) == ("second-model", "added")
    assert change["since"] and 280 < change["seconds_left"] <= 290
    assert "second-model" not in [row["model"] for row in early["shown"]]
    assert states(late) == {COPY_0: "up_to_date", COPY_1: "behind"}


def test_gc_07_a_removed_model_the_guard_still_lists(copies, domain_services):
    copies.add()
    copies.add("second-model")
    copies.frozen_guard[COPY_1] = copies.declaration(COPY_1)
    domain_services.catalog.remove("second-model")
    copies.store.remove_model("second-model")

    change = copies.view()["copies"][1]["changes"][0]

    assert (change["model"], change["kind"]) == ("second-model", "removed")


def test_gc_08_a_copy_that_has_not_loaded_a_change_is_behind_at_once(copies):
    copies.add()
    copies.behind()
    copies.add("second-model")

    row = copies.view()["copies"][1]

    assert row["state"] == "behind"
    assert {"kind": "not_loaded", "model": "second-model"} in row["problems"]


def test_gc_09_three_failed_store_reads_a_second_apart(copies):
    copies.add()
    reads = []
    copies.copies_of[COPY_1].current_model_definitions = lambda: (
        reads.append(1) or (503, {"error": "private gateway text"})
    )

    row = copies.view()["copies"][1]

    assert (row["state"], row["problems"]) == ("behind", [{"kind": "store"}])
    assert len(reads) == 3 and copies.sleeps == [1.0, 1.0]


def test_gc_10_a_store_read_that_recovers_is_not_behind(copies):
    copies.add()
    good = copies.copies_of[COPY_1].current_model_definitions
    answers = [(503, {}), (503, {})]
    copies.copies_of[COPY_1].current_model_definitions = lambda: (
        answers.pop() if answers else good()
    )

    assert states(copies.view()) == BOTH_UP


def test_gc_11_unreadable_and_failed_reload(copies, caplog):
    copies.add()
    copies.unreadable()
    assert states(copies.view())[COPY_1] == "unreadable"
    copies.copies_of[COPY_1].readable = True
    copies.copies_of[COPY_1].runtime_health = lambda: (
        200,
        {"configReload": {"synchronized": False, "lastError": "private-reload-text"}},
    )

    row = copies.view()["copies"][1]

    assert (row["state"], row["problems"]) == ("behind", [{"kind": "reload_failed"}])
    assert "private-reload-text" in caplog.text


def test_gc_12_file_models_and_models_never_enrolled(copies, domain_services):
    for gateway in copies.copies_of.values():
        gateway.loaded["llm"] = {"models": [{"name": "local-fixture"}]}
        gateway.holds = {
            "local-fixture": {"provider": "openAI", "params": {"model": "x"}}
        }
    copies.enrolled = False
    for gateway in copies.copies_of.values():
        gateway.enrolled = False

    fresh = copies.view()

    assert states(fresh) == BOTH_UP and fresh["never_enrolled"] == []

    for gateway in copies.copies_of.values():
        gateway.holds, gateway.enrolled = None, True
        gateway.loaded.pop("llm")
    copies.store.register_models(
        [{"id": "outside", "name": "outside", "provider": "bedrock", "params": {}}]
    )
    rows = copies.store.list_model_definitions()[1]["resources"]
    domain_services.catalog.approve(
        "outside", [], fingerprint("outside", rows), None, key_choice="none"
    )

    result = copies.view(later=1000)

    assert result["never_enrolled"] == ["outside"] and states(result) == BOTH_UP


def test_gc_13_the_api_is_for_admins_and_says_only_names(
    copies, domain_services, monkeypatch
):
    copies.add(key_choice="none")
    copies.copies_of[COPY_1].current_model_definitions = lambda: (
        503,
        {"error": "private-gateway-text"},
    )
    monkeypatch.setattr("common.api.IDENTITY", domain_services.identity)
    monkeypatch.setattr(views, "copies_install", copies.install)
    monkeypatch.setattr(copy_state, "STORE_PAUSE", 0)
    monkeypatch.setattr(copy_state, "_cache", {})
    client = Client()

    assert client.get("/api/gateway-copies").status_code == 401
    client.cookies["keeplane_session"] = domain_services.identity.login(
        "first-admin", "first-test-password-123"
    )
    response = client.get("/api/gateway-copies")

    assert response.status_code == 200 and response.json()["applies"] is True
    text = response.content.decode()
    fingerprints = list(
        ModelApproval.objects.values_list("gateway_fingerprint", flat=True)
    )
    for secret in [UPSTREAM, ADDRESS_MARKER, "private-gateway-text", *fingerprints]:
        assert secret not in text
    reads = copies.copies_of[COPY_0].loaded_reads
    client.get("/api/gateway-copies")
    assert copies.copies_of[COPY_0].loaded_reads == reads

    monkeypatch.setattr(views, "copies_install", lambda: None)
    assert client.get("/api/gateway-copies").json() == {"applies": False}


def check_row(number, key_path=None):
    name = f"keeplane-keycheck-{number:032x}"
    value = {"id": name, "name": name, "provider": "openAI", "params": {}}
    if key_path:
        value["auth"] = {"key": {"value": {"file": key_path}}}
    return name, value


def test_gc_14_only_unapproved_check_rows_and_their_keys_go(copies, domain_services):
    store = copies.store
    directory = copies.keys
    lonely = store.save_provider_key(directory, KEY)
    shared = store.save_provider_key(directory, NEW_KEY)
    _, gone_value = check_row(1, lonely)
    _, other_value = check_row(2, shared)
    kept, kept_value = check_row(3)
    near = "keeplane-keycheck-notes"
    store.register_models(
        [
            gone_value,
            other_value,
            kept_value,
            {"id": near, "name": near, "params": {}},
            {"id": "served", "name": "served", "params": {}, "auth": other_value["auth"]},
        ]
    )
    removed = []
    store.remove_provider_key = lambda _, path: removed.append(path) or True

    left = key_checks.remove_leftover_checks(
        [store], directory, lambda model_id: model_id == kept, sleep=lambda _: None
    )

    assert left == [] and set(store.records) == {kept, near, "served"}
    assert removed == [lonely]


def test_gc_15_a_row_that_cannot_be_removed_is_named(copies, caplog):
    name, value = check_row(4)
    copies.store.register_models([value])
    copies.store.withdraw_model = lambda _: (503, {})

    left = key_checks.remove_leftover_checks(
        [copies.store], copies.keys, lambda _: False, sleep=lambda _: None
    )

    assert left == [name] and name in caplog.text
    assert copies.view()["leftover_checks"] == [name]


def test_gc_16_a_lost_write_back_is_written_again(copies, monkeypatch):
    monkeypatch.setattr(key_checks, "ATTEMPT_WAITS", (0, 0, 0))
    mgmt = copies.management()
    persisted = []
    assert mgmt.tried(lambda: persisted.append(1) or len(persisted) == 3)
    copies.step = False
    once = []
    assert not copies.management().tried(lambda: once.append(1))
    assert (len(persisted), len(once)) == (3, 1)


@pytest.mark.parametrize("step", [True, False], ids=["protected", "check off"])
def test_gc_17_a_replacement_survives_one_lost_write(copies, monkeypatch, step):
    monkeypatch.setattr(key_checks, "ATTEMPT_WAITS", (0, 0, 0))
    copies.step = step
    body = {"name": "m", "model": "u", "source": "openai", "key_choice": "shared"}
    assert copies.management().add({**body, "shared_key": KEY})[0] == 200
    copies.copies.confirm = lambda *args: CopyReadback(2, 1)
    change, writes = copies.store.change_model, []
    copies.store.change_model = lambda model_id, value: (
        writes.append(1) or ((503, {}) if len(writes) == 2 else change(model_id, value))
    )
    withdraw, lost = copies.store.withdraw_model, []
    copies.store.withdraw_model = lambda model_id: (
        withdraw(model_id) if lost else lost.append(1) or (503, {})
    )
    before = dict(copies.store.records["m"]["value"])

    status, _ = copies.management().setup(
        "m", {"key_choice": "shared", "replace_shared_key": NEW_KEY}
    )

    assert status == 503
    restored = copies.store.records["m"]["value"] == before
    checks = [name for name in copies.store.records if key_checks.is_check_row(name)]
    # A protected install retries both writes. Elsewhere one attempt is made, as
    # before: the check model stays and the replacement stops there.
    assert (restored, checks == []) == (True, step)
    assert len(writes) == (3 if step else 0)


@pytest.mark.parametrize("step", [True, False], ids=["protected", "check off"])
def test_gc_18_a_restored_approval_then_a_lost_write_back(copies, monkeypatch, step):
    monkeypatch.setattr(key_checks, "ATTEMPT_WAITS", (0, 0, 0))
    copies.step = step
    body = {"name": "m", "model": "u", "source": "openai", "key_choice": "shared"}
    assert copies.management().add({**body, "shared_key": KEY})[0] == 200
    complete = [False]
    copies.copies.confirm = lambda *args: CopyReadback(2, 2 if complete[0] else 1)
    change, writes = copies.store.change_model, []
    # The second request's write back, the fourth write, is lost once.
    copies.store.change_model = lambda model_id, value: (
        writes.append(1) or ((503, {}) if len(writes) == 4 else change(model_id, value))
    )

    def replace():
        return copies.management().setup(
            "m", {"key_choice": "shared", "replace_shared_key": NEW_KEY}
        )

    def pinned_is_stored():
        rows = copies.store.list_model_definitions()[1]["resources"]
        approval = copies.catalog.get("m")
        return approval["gateway_fingerprint"] == fingerprint("m", rows)

    assert replace()[0] == 503 and pinned_is_stored()
    assert replace()[0] == 503
    assert pinned_is_stored() is step
    if step:
        return
    # The state without the retry, and the recovery guide's way out of it.
    assert replace()[0] == 409
    complete[0] = True
    assert copies.store.remove_model("m")[0] == 200
    assert copies.management().add({**body, "shared_key": NEW_KEY})[0] == 200
    assert pinned_is_stored()


@pytest.mark.parametrize("mode", ["existing", "managed"])
def test_gc_19_customer_run_and_check_off_routes_are_as_before(
    copies, domain_services, monkeypatch, settings, mode
):
    copies.add()
    copies.behind()
    settings.GUARD_STATUS_CHECK = mode == "existing"
    settings.RUNTIME_GUARD_MANIFEST_FILE = ""
    monkeypatch.setenv("GATEWAY_MODE", mode)
    monkeypatch.delenv("GATEWAY_FILE_CONFIG", raising=False)
    monkeypatch.setattr("common.api.IDENTITY", domain_services.identity)
    for module in (use_cases, views):
        monkeypatch.setattr(module, "MODEL_GATEWAY", copies.store)
        monkeypatch.setattr(module, "CATALOG", domain_services.catalog)
    monkeypatch.setattr(use_cases, "MODEL_GATEWAY_COPIES", copies.copies)
    monkeypatch.setattr(views, "MODEL_GATEWAY_COPIES", copies.copies, raising=False)
    answer = {"choices": [{"message": {"content": "OK"}}]}
    copies.store.call_model = lambda body, **limits: (200, answer)
    client = Client()
    client.cookies["keeplane_session"] = domain_services.identity.login(
        "first-admin", "first-test-password-123"
    )
    before = copies.reads()

    asked = client.post(
        "/api/ask",
        {"model": MODEL, "prompt": "Hello"},
        content_type="application/json",
        HTTP_X_KEEPLANE_ACTION="1",
    )

    assert (asked.status_code, asked.json()) == (200, {"model": MODEL, "answer": "OK"})
    assert "gateway_copies" not in client.get("/api/models").json()
    assert client.get("/api/gateway-copies").json() == {"applies": False}
    # The gateway connection: offered for a managed gateway only.
    offered = "gateway_link" in client.get("/api/models").json()
    assert offered is (mode == "managed")
    if mode == "existing":
        assert client.get("/api/gateway-link").json() == {"applies": False}
    assert copies.reads() == before


def test_gc_20_a_developer_cannot_read_the_view(domain_services, monkeypatch):
    identity = domain_services.identity
    monkeypatch.setattr("common.api.IDENTITY", identity)
    admin = identity.login("first-admin", "first-test-password-123")
    identity.create_user(
        {
            "username": "dev-one",
            "password": "developer-password-123",
            "role": "developer",
        },
        identity.authenticated_user(admin).pk,
    )
    client = Client()
    client.cookies["keeplane_session"] = identity.login(
        "dev-one", "developer-password-123"
    )

    assert client.get("/api/gateway-copies").status_code == 403


# -- a second replacement while the first one's check is at the provider -----


def key_path_of(copies, model_id):
    value = copies.store.records[model_id]["value"]
    return copies.store.provider_key_file(value)


def cloud_model(copies, name):
    body = {"name": name, "model": "u-" + name, "source": "openai", "key_choice": "shared"}
    assert copies.management().add({**body, "shared_key": KEY})[0] == 200


def replace_model_key(copies, name):
    return copies.management().setup(
        name, {"key_choice": "shared", "replace_shared_key": NEW_KEY}
    )


def while_the_first_check_is_answered(copies, second):
    """Run ``second`` while the next provider call is being answered."""
    real, result = copies.store.call_model, []

    def call(body, **limits):
        copies.store.call_model = real
        result.append(second())
        return real(body, **limits)

    copies.store.call_model = call
    return result


def test_gc_21_two_model_replacements_at_once(copies):
    cloud_model(copies, "first")
    cloud_model(copies, "second")
    other = while_the_first_check_is_answered(
        copies, lambda: replace_model_key(copies, "second")
    )

    status, body = replace_model_key(copies, "first")

    assert (status, other[0][0]) == (200, 200), body
    for name in ("first", "second"):
        assert copies.store.keys[key_path_of(copies, name)] == NEW_KEY


@pytest.mark.parametrize("models", [0, 1], ids=["no models", "with a model"])
def test_gc_22_a_connections_new_key_outlives_another_replacement(copies, models):
    # The connection and its models are held in memory, so the approvals are too.
    copies.catalog = Catalog()
    cloud_model(copies, "other")
    path = copies.store.save_provider_key(copies.keys, KEY)
    copies.connections = Connections(CLOUD, Path(path).name)
    if models:
        assert copies.add_on_connection()[0] == 200
    other = while_the_first_check_is_answered(
        copies, lambda: replace_model_key(copies, "other")
    )

    # With no model on the connection, a model name to test the key on.
    extra = {} if models else {"test_model": "u-test"}
    status, body = copies.change_connection(
        key="synthetic-connection-provider-key", base_url=CLOUD, **extra
    )

    assert status == 200, body
    assert other[0][0] == 200
    new_file = f"{copies.keys}/{copies.connections.row['key_name']}"
    assert new_file != path and new_file in copies.store.keys


def test_gc_23_a_check_removed_by_something_else_changes_nothing(copies):
    cloud_model(copies, "first")
    before = dict(copies.store.records["first"]["value"])
    keys = set(copies.store.keys)

    def remove_the_check():
        for name in list(copies.store.records):
            if key_checks.is_check_row(name):
                copies.store.remove_model(name)

    while_the_first_check_is_answered(copies, remove_the_check)

    assert replace_model_key(copies, "first") == (503, {"error": CHECK_GONE})
    assert copies.store.records["first"]["value"] == before
    assert set(copies.store.keys) == keys


@pytest.mark.parametrize(
    "reads,statuses,outcome",
    [
        (["row"], [200], "removed"),
        (["row", "gone"], [503], "removed"),
        (["gone"], [], "gone"),
        (["row", "gone"], [404], "gone"),
        ([None, "row"], [200], "removed"),
        (["other"], [], "left"),
    ],
)
def test_gc_24_only_its_own_delete_counts(reads, statuses, outcome):
    row = {"name": "check"}
    seen = [{"row": row, "gone": {}, "other": {"name": "x"}, None: None}[r] for r in reads]

    assert (
        key_checks.remove_own_check(
            lambda: seen.pop(0), lambda: statuses.pop(0), row, sleep=lambda _: None
        )
        == outcome
    )


def test_gc_25_a_new_key_whose_file_is_gone_is_not_saved(copies):
    copies.catalog = Catalog()
    path = copies.store.save_provider_key(copies.keys, KEY)
    copies.connections = Connections(CLOUD, Path(path).name)
    save = copies.store.save_provider_key
    lost = []
    copies.store.save_provider_key = lambda *args: (
        lost.append(save(*args)) or lost[0]
    )
    while_the_first_check_is_answered(
        copies, lambda: copies.store.keys.pop(lost[0])
    )

    status, body = copies.change_connection(
        key="synthetic-connection-provider-key", base_url=CLOUD, test_model="u-test"
    )

    assert status == 503 and "file is gone" in body["error"], body
    assert copies.connections.row["key_name"] == Path(path).name


@pytest.mark.parametrize("field", ["key_name", "pending_key_name"])
def test_gc_26_a_developers_key_file_is_kept(copies, domain_services, field):
    token = domain_services.identity.login("first-admin", "first-test-password-123")
    path = f"{copies.keys}/memory-99"
    copies.store.put_key_entry(path, KEY, 0o600)
    DeveloperProviderKey.objects.create(
        owner_id=domain_services.identity.authenticated_user(token).pk,
        model_id="own",
        **{field: "memory-99"},
    )
    copies.store.register_models([check_row(1, path)[1]])

    left = key_checks.remove_leftover_checks(
        [copies.store], copies.keys, lambda _: False, sleep=lambda _: None
    )

    assert left == [] and copies.store.records == {} and path in copies.store.keys


def test_gc_27_a_check_that_may_still_be_running_is_left(copies):
    now = int(time.time())
    young, old, ahead = (
        f"keeplane-keycheck-{stamp:08x}{number:024x}"
        for number, stamp in enumerate((now - 800, now - 1000, now + 5000))
    )
    mine = key_checks.new_check_name()
    copies.store.register_models(
        [{"id": name, "name": name, "params": {}} for name in (young, old, ahead, mine)]
    )

    def clean(**own):
        key_checks.remove_leftover_checks(
            [copies.store], copies.keys, lambda _: False, sleep=lambda _: None, **own
        )
        return set(copies.store.records)

    assert key_checks.CHECK_NAME.fullmatch(mine)
    assert clean() == {young, mine}
    assert clean(own=mine) == {young}


def test_gc_28_two_changes_close_together_count_from_the_latest(copies):
    copies.add()
    copies.add("second-model")
    copies.frozen_guard[COPY_1] = copies.declaration(COPY_1)
    copies.add("third-model")
    copies.add("fourth-model")
    ModelChange.objects.filter(pk="third-model").update(
        changed_at=timezone.now() - timedelta(seconds=171)
    )

    # More than 300 seconds after the first change, less after the second.
    row = copies.view(later=200)["copies"][1]

    assert row["state"] == "not_yet_shown"
    third, fourth = sorted(row["changes"], key=lambda item: item["model"], reverse=True)
    assert third["since"] < fourth["since"]
    assert third["seconds_left"] == fourth["seconds_left"] > 0


@pytest.mark.parametrize("upgraded", [False, True], ids=["outside", "upgrade"])
def test_gc_29_a_wait_with_no_recorded_change_is_not_late_at_once(copies, upgraded):
    copies.add()
    if upgraded:
        copies.frozen_guard[COPY_1] = None
        ModelChange.objects.all().delete()
    else:
        ModelChange.objects.all().update(
            changed_at=timezone.now() - timedelta(days=2)
        )
        guard = copies.declaration(COPY_1)
        copies.frozen_guard[COPY_1] = {**guard, "applied_digest": "0" * 64}

    first = copies.view()

    assert states(first)[COPY_1] == "not_yet_shown"
    assert first["copies"][1]["changes"][0]["since"] is None
    assert first["shown"] == []
    assert states(copies.view(later=299))[COPY_1] == "not_yet_shown"
    assert states(copies.view(later=301))[COPY_1] == "behind"


@pytest.mark.parametrize(
    "names",
    [["ok", 7], ["x" * 257], [f"m{number}" for number in range(1001)]],
    ids=["not text", "too long", "too many"],
)
def test_gc_30_names_that_cannot_be_read_make_the_copy_unreadable(copies, names):
    copies.add()
    copies.copies_of[COPY_1].read_loaded_models = lambda timeout=3: LoadedModels(
        frozenset(names)
    )

    assert states(copies.view())[COPY_1] == "unreadable"
    assert copies.ask()[0::2] == (503, 0)


def test_gc_33_a_stored_id_that_is_not_text_is_a_store_that_was_not_read(copies):
    copies.add()
    copies.copies_of[COPY_1].current_model_definitions = lambda: (
        200,
        {"resources": [{"id": 7, "value": {}}]},
    )

    row = copies.view()["copies"][1]

    assert (row["state"], row["problems"]) == ("behind", [{"kind": "store"}])
    assert copies.ask()[0::2] == (503, 0)


def test_gc_31_a_name_the_enroller_leaves_out_is_never_enrolled(
    copies, domain_services
):
    copies.add("with a space")

    result = copies.view(later=1000)

    assert result["never_enrolled"] == ["with a space"] and states(result) == BOTH_UP


def test_gc_32_a_removed_models_time_goes_once_it_is_shown_gone(copies, monkeypatch):
    monkeypatch.setattr(copy_state, "_cache", {})
    copies.add()
    copies.catalog.remove(MODEL)
    copies.store.remove_model(MODEL)
    ModelChange.objects.update(changed_at=timezone.now() - timedelta(days=2))

    copy_state.cached_report(copies.install(), None)

    assert not ModelChange.objects.exists()


def outside_change(copies, added):
    """A model added outside Keeplane, which the guard does not carry yet."""
    guard = copies.declaration(COPY_1)
    value = {"name": added, "provider": "openAI", "params": {}}
    copies.store.register_models([value])
    copies.frozen_guard[COPY_1] = guard


def settled_days_ago(copies):
    copies.add()
    ModelChange.objects.update(changed_at=timezone.now() - timedelta(days=2))


def test_gc_34_an_old_first_sight_does_not_make_a_later_wait_late(copies):
    settled_days_ago(copies)
    outside_change(copies, "first")
    assert states(copies.view())[COPY_1] == "not_yet_shown"

    # The guard catches up unread; much later another outside change waits.
    copies.catch_up()
    outside_change(copies, "second")

    assert states(copies.view(later=1000))[COPY_1] == "not_yet_shown"
    assert states(copies.view(later=1301))[COPY_1] == "behind"


def test_gc_35_a_guard_being_replaced_is_not_late_at_once(copies):
    settled_days_ago(copies)
    # The enroller clears the row before it writes the new guard.
    copies.frozen_guard[COPY_1] = None

    row = copies.view()["copies"][1]

    assert (row["state"], row["problems"]) == ("not_yet_shown", [])
    assert row["changes"][0]["model"] == MODEL and row["changes"][0]["since"]
    assert states(copies.view(later=301))[COPY_1] == "behind"


def test_gc_35_a_copy_with_no_guard_that_has_not_loaded_is_behind_at_once(copies):
    settled_days_ago(copies)
    copies.copies_of[COPY_1].holds = {}
    copies.frozen_guard[COPY_1] = None

    assert states(copies.view())[COPY_1] == "behind"


def test_gc_36_a_check_a_little_ahead_of_this_clock_is_running(copies, monkeypatch):
    now = 1_800_000_000
    monkeypatch.setattr(key_checks.time, "time", lambda: now)
    near, far = (
        f"keeplane-keycheck-{now + ahead:08x}{0:024x}" for ahead in (60, 61)
    )
    copies.store.register_models(
        [{"id": name, "name": name, "params": {}} for name in (near, far)]
    )

    key_checks.remove_leftover_checks(
        [copies.store], copies.keys, lambda _: False, sleep=lambda _: None
    )

    assert set(copies.store.records) == {near}


def asked(copies, install):
    return ask_model(
        {"model": MODEL, "prompt": "Hello"},
        copies.catalog,
        copies.store,
        None,
        install,
    )


@pytest.mark.parametrize("choices", [[], None])
def test_gc_37_an_answer_with_no_choices_says_there_is_no_answer(copies, choices):
    copies.add()
    copies.store.call_model = lambda body, **limits: (200, {"choices": choices})

    assert asked(copies, copies.install()) == (502, {"error": NO_ANSWER})


TEXT = "store error: synthetic gateway text"


def test_gc_38_a_store_read_that_answers_500_is_not_ready(copies):
    copies.add()
    copies.store.list_model_definitions = lambda: (500, TEXT)

    assert asked(copies, copies.install()) == (503, {"error": NOT_READY})


@pytest.mark.parametrize(
    "failing, status",
    [
        ("list_model_definitions", 502),
        ("call_model", 500),
        ("call_model", 404),
    ],
)
def test_gc_39_gateway_text_is_neither_passed_on_nor_logged(
    copies, caplog, failing, status
):
    copies.add()
    setattr(copies.store, failing, lambda *args, **limits: (status, TEXT))

    assert asked(copies, copies.install()) == (status, {"error": GATEWAY_FAILED})
    assert TEXT not in caplog.text
    assert f"{status} with a body of kind str, {len(TEXT)} characters" in caplog.text


@pytest.mark.parametrize("failing", ["list_model_definitions", "call_model"])
def test_gc_40_without_the_protected_install_the_answer_is_unchanged(
    copies, failing
):
    copies.add()
    setattr(copies.store, failing, lambda *args, **limits: (500, TEXT))

    assert asked(copies, None) == (500, TEXT)
