"""A change is confirmed from what each gateway copy has loaded.

Cases CL-01 to CL-19 in tests/unit/loaded-confirm-cases.md. Every gateway here
is the in-memory one. The copies share its store, so the store check in
``GatewayCopies.confirm`` passes for all of them, whatever each has loaded.
"""

import ast
import contextlib
import copy
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from integrations.gateway.agentgateway import applied, strategy
from integrations.gateway.agentgateway.copies import CopyReadback
from integrations.gateway.interface import AppliedStateUnavailable, LoadedModels
from model_registry import connection_models, connections, loaded_confirm
from model_registry.connections import ConnectionManagement
from model_registry.fingerprints import fingerprint
from model_registry.loaded_confirm import Expected, LoadedConfirm, managed_step
from model_registry.registration import ModelManagement
from model_registry.removal import remove_model_setup

from tests.support.memory_gateway import MemoryGateway

REPO = Path(__file__).resolve().parents[2]
SERVER = REPO / "components" / "control-plane"
ACTOR = ("admin-id", "first-admin")
FIXTURE = "http://model:18080/v1"
CLOUD = "https://provider.invalid/v1"
KEY = "synthetic-shared-provider-key"
NEW_KEY = "synthetic-replacement-provider-key"
COPY_0, COPY_1 = "gateway-0", "gateway-1"
NOT_LOADED = "Copy gateway-1 has not shown this change. It has not loaded the model."
OLD = "Copy gateway-1 has not shown this change. It still has the old definition."
STILL = "Copy gateway-1 has not shown this change. It still has the model loaded."
UNREAD = "Copy gateway-1 has not shown this change. Keeplane can't read it."
TRY_AGAIN = "Check the gateway and try again."
SAVED_NOTHING = f"Nothing was saved. {TRY_AGAIN}"


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class Catalog:
    def __init__(self):
        self.rows = {}

    def get(self, model_id):
        return copy.deepcopy(self.rows.get(model_id))

    def approve(self, model_id, classes, revision, actor, **options):
        self.rows[model_id] = {
            "approved_classes": classes,
            "gateway_fingerprint": revision,
            "key_choice": options.get("key_choice", "none"),
            "owned_by_keeplane": options.get("owned_by_keeplane", False),
        }
        return self.get(model_id)

    def routing_uses(self, model_id):
        return {"levels": [], "persona_rules": []}

    def remove(self, model_id, actor, remove_from_gateway=None):
        if remove_from_gateway:
            assert remove_from_gateway()[0] == 200
        return self.rows.pop(model_id, None) is not None


class Connections:
    """One connection, held in memory."""

    def __init__(self, address, key_name=""):
        self.row = {
            "id": "c1",
            "name": "Team server",
            "kind": "openai_compatible" if not key_name else "openai",
            "base_url": address,
            "key_name": key_name,
            "key_fingerprint": "",
            "usage_reading": None,
        }
        self.models = []

    def get(self, connection_id):
        return copy.deepcopy(self.row)

    def models_of(self, connection_id):
        return list(self.models)

    def provider_model_used(self, connection_id, provider_model):
        return False

    def update(self, connection_id, actor, *, base_url=None, key=None):
        self.row["base_url"] = base_url
        if key:
            self.row["key_name"], self.row["key_fingerprint"] = key
        return copy.deepcopy(self.row)


class Install:
    """A managed gateway with two copies, their guards and the app's records.

    A copy follows the store until ``behind`` freezes what it has loaded. Its
    guard lists each approved model once its own loaded state is current, as
    the enroller's does; a frozen copy's guard stays as it was.
    """

    def __init__(self, tmp_path, *, names=(COPY_0, COPY_1), step=True):
        self.store, self.catalog = MemoryGateway(), Catalog()
        self.keys = str(tmp_path / "keys")
        self.names, self.step = names, step
        self.copies_of = {}
        self.declared = {}
        self.frozen_guard = {}
        for name in names:
            one = MemoryGateway()
            one.records = self.store.records
            one.base_url = f"http://{name}.gateway-copies:4000"
            self.copies_of[name] = one
        self.copies = SimpleNamespace(
            copies=list(self.copies_of.values()),
            misconfigured=False,
            confirm=lambda *args: CopyReadback(len(names), len(names)),
        )
        self.clock = Clock()
        self.connections = Connections(FIXTURE)

    # -- what a copy has ---------------------------------------------------

    def definitions(self):
        return {
            name: copy.deepcopy(row["value"])
            for name, row in self.store.records.items()
        }

    def behind(self, name=COPY_1):
        """From now on this copy loads nothing new."""
        self.frozen_guard[name] = self.declaration(name)
        self.copies_of[name].holds = self.definitions()

    def catch_up(self, name=COPY_1):
        self.copies_of[name].holds = None
        self.frozen_guard.pop(name, None)

    def unreadable(self, name=COPY_1):
        self.copies_of[name].readable = False

    def declaration(self, name):
        if name in self.frozen_guard:
            return self.frozen_guard[name]
        gateway = self.copies_of[name]
        if not gateway.enrolled or not gateway.readable:
            return None
        loaded = gateway.read_loaded_models()
        gateway.loaded_reads -= 1
        models = {
            model_id: {
                "fingerprint": row["gateway_fingerprint"],
                "key_choice": row["key_choice"],
            }
            for model_id, row in self.catalog.rows.items()
            if model_id in loaded.names
        }
        if not models:
            return None
        return {"applied_digest": loaded.digest, "models": models}

    def reads(self):
        return [gateway.loaded_reads for gateway in self.copies_of.values()]

    # -- the flows ---------------------------------------------------------

    def confirm_step(self):
        if not self.step:
            return None
        return LoadedConfirm(
            list(self.copies_of.items()),
            self.declaration,
            sleep=self.clock.sleep,
            clock=self.clock,
        )

    def management(self, mode="managed", classes_on=True):
        return ModelManagement(
            self.catalog,
            SimpleNamespace(
                enabled=lambda: classes_on,
                list=lambda: [{"name": "Public"}, {"name": "Internal"}],
            ),
            self.store,
            ACTOR,
            mode,
            None,
            self.keys,
            set(),
            {"openai": CLOUD, "anthropic": CLOUD},
            "",
            provider_probe=lambda resource: True,
            copies=self.copies,
            connections=self.connections,
            loaded=self.confirm_step(),
        )

    def add(self, name="new-model", **options):
        body = {"name": name, "model": "upstream", "source": "fixture"}
        return self.management(**options).add(body)

    def add_cloud(self, name="cloud-model", key_choice="shared", **options):
        body = {
            "name": name,
            "model": "upstream",
            "source": "openai",
            "key_choice": key_choice,
        }
        if key_choice == "shared":
            body["shared_key"] = KEY
        return self.management(**options).add(body)

    def add_on_connection(self, name="linked", **options):
        status, body = self.management(**options).add(
            {"name": name, "model": "upstream-" + name, "connection": "c1"}
        )
        if status == 200:
            self.connections.models.append(name)
        return status, body

    def setup(self, model_id, choice="none", classes=("Public",), **more):
        body = {"key_choice": choice, "approved_classes": list(classes), **more}
        return self.management().setup(model_id, body)

    def change_connection(self, **body):
        return ConnectionManagement(self.management()).change("c1", body)

    def remove(self, model_id):
        return remove_model_setup(
            model_id,
            ACTOR,
            self.catalog,
            self.store,
            None,
            self.keys,
            self.copies,
            loaded=self.confirm_step(),
        )

    def revision(self, model_id):
        return fingerprint(model_id, list(self.store.records.values()))


@pytest.fixture(autouse=True)
def no_database(monkeypatch):
    for module in (connections, connection_models):
        monkeypatch.setattr(module, "settings_change", contextlib.nullcontext)


@pytest.fixture
def install(tmp_path):
    return Install(tmp_path)


def seeded(install, name="kept"):
    """One model every copy has, approved, so that something is enrolled."""
    status, body = install.add(name)
    assert status == 200 and "unconfirmed" not in body, body
    return install


# -- with a copy behind, or unreadable: each kind of change -----------------


def add_local(install):
    return lambda: install.add()


def add_cloud_shared(install):
    return lambda: install.add_cloud()


def add_on_connection(install):
    return lambda: install.add_on_connection()


@pytest.mark.parametrize("unread", [False, True], ids=["behind", "unreadable"])
@pytest.mark.parametrize(
    "flow,name,title",
    [
        (add_local, "new-model", "new-model wasn't added"),
        (add_cloud_shared, "cloud-model", "cloud-model wasn't added"),
        (add_on_connection, "linked", "linked wasn't added"),
    ],
    ids=["local", "cloud-shared-key", "connection"],
)
def test_cl_01_an_add_one_copy_cannot_show_saves_nothing(
    install, flow, name, title, unread
):
    seeded(install)
    act = flow(install)
    install.unreadable() if unread else install.behind()

    status, body = act()

    reason = UNREAD if unread else NOT_LOADED
    assert (status, body["title"]) == (503, title)
    assert body["error"] == f"{reason} {SAVED_NOTHING}"
    assert body["copies"] == [
        {"name": COPY_1, "reason": "cannot be read" if unread else "not loaded"}
    ]
    assert install.catalog.get(name) is None
    assert name not in install.store.records
    assert not any(path for path in install.store.keys)


def changed_outside(install, name="kept", upstream="second"):
    """The stored definition changes; the model then needs approving again."""
    value = install.definitions()[name]
    value["params"]["model"] = upstream
    install.store.change_model(name, value)


@pytest.mark.parametrize("unread", [False, True], ids=["behind", "unreadable"])
def test_cl_02_a_changed_definition_is_not_approved_while_a_copy_has_the_old_one(
    install, unread
):
    seeded(install)
    before = install.catalog.get("kept")
    install.unreadable() if unread else install.behind()
    changed_outside(install)

    status, body = install.setup("kept")

    reason = UNREAD if unread else OLD
    assert (status, body["title"]) == (503, "kept wasn't changed")
    assert body["error"] == (
        f"{reason} Nothing was saved, and its earlier setup stays. {TRY_AGAIN}"
    )
    assert install.catalog.get("kept") == before


@pytest.mark.parametrize("unread", [False, True], ids=["behind", "unreadable"])
def test_cl_03_a_widening_needs_every_copy_to_hold_the_model(install, unread):
    seeded(install)
    before = install.catalog.get("kept")
    if unread:
        install.unreadable()
    else:
        # The copy missed the model's current definition.
        install.behind()
        install.copies_of[COPY_1].holds = {}

    status, body = install.setup("kept", classes=("Public", "Internal"))

    assert (status, body["title"]) == (503, "kept wasn't changed")
    assert (UNREAD if unread else NOT_LOADED) in body["error"]
    assert install.catalog.get("kept") == before


def test_cl_03_a_widening_every_copy_holds_is_confirmed(install):
    seeded(install)
    status, body = install.setup("kept", classes=("Public", "Internal"))
    assert status == 200 and "unconfirmed" not in body
    assert body["approved_classes"] == ["Public", "Internal"]


def keyed(install):
    status, _ = install.add_cloud()
    assert status == 200
    return install.definitions()["cloud-model"]


@pytest.mark.parametrize("unread", [False, True], ids=["behind", "unreadable"])
def test_cl_04_a_replaced_key_a_copy_contradicts_is_undone(install, unread):
    seeded(install)
    before = keyed(install)
    approval = install.catalog.get("cloud-model")
    if unread:
        install.unreadable()
    else:
        install.behind()
        del install.copies_of[COPY_1].holds["cloud-model"]

    status, body = install.setup("cloud-model", "shared", replace_shared_key=NEW_KEY)

    assert (status, body["title"]) == (503, "cloud-model wasn't changed")
    reason = UNREAD if unread else NOT_LOADED
    assert body["error"] == (
        f"{reason} Nothing was saved, and the earlier key stays. {TRY_AGAIN}"
    )
    assert install.definitions()["cloud-model"] == before
    assert list(install.store.keys.values()) == [KEY]
    kept = install.catalog.get("cloud-model")
    assert kept["approved_classes"] == approval["approved_classes"]


@pytest.mark.parametrize("behind", [True, False], ids=["behind", "healthy"])
def test_cl_05_a_replaced_key_is_stored_and_never_confirmed_at_once(install, behind):
    seeded(install)
    keyed(install)
    if behind:
        # The dump of a copy behind on a key shows no difference.
        install.behind()

    status, body = install.setup("cloud-model", "shared", replace_shared_key=NEW_KEY)

    assert status == 200
    notice = body["unconfirmed"]
    assert notice["title"] == "cloud-model: new key saved, not yet confirmed"
    assert notice["detail"].startswith(
        "Stored; confirmed on each copy when its fingerprint moves."
    )
    # No copy's guard can carry the new fingerprint before the approval.
    assert "Copy gateway-1 has not shown this change." in notice["detail"]
    assert [row["name"] for row in notice["copies"]] == [COPY_0, COPY_1]
    assert install.catalog.get("cloud-model")["gateway_fingerprint"] == (
        install.revision("cloud-model")
    )


@pytest.mark.parametrize("narrow", [True, False], ids=["narrower", "wider"])
def test_cl_06_developers_own_keys_wait_for_each_copys_guard(install, narrow):
    status, _ = install.add_cloud(key_choice="none", name="cloud-model")
    assert status == 200
    install.behind()
    classes = () if narrow else ("Public", "Internal")

    status, body = install.setup("cloud-model", "personal", classes=classes)

    assert status == 200 and body["key_choice"] == "personal"
    notice = body["unconfirmed"]
    assert notice["title"] == "cloud-model was saved, not yet confirmed"
    assert "Copy gateway-1 has not shown this change." in notice["detail"]
    assert "developers' own keys setting" in notice["detail"]
    assert "Developers are refused on a copy until" in notice["detail"]
    assert {"name": COPY_1, "reason": "not yet shown"} in notice["copies"]


@pytest.mark.parametrize("narrow", [True, False], ids=["narrower", "wider"])
def test_cl_06_own_keys_with_a_copy_unreadable(install, narrow):
    status, _ = install.add_cloud(key_choice="none", name="cloud-model")
    assert status == 200
    before = install.catalog.get("cloud-model")
    install.unreadable()
    classes = () if narrow else ("Public", "Internal")

    status, body = install.setup("cloud-model", "personal", classes=classes)

    if narrow:
        # Withdrawn access is saved at once, as before, and the copy named.
        assert status == 200
        assert {"name": COPY_1, "reason": "cannot be read"} in (
            body["unconfirmed"]["copies"]
        )
    else:
        assert status == 503 and UNREAD in body["error"]
        assert install.catalog.get("cloud-model") == before


def connected(install, address=FIXTURE, key_name=""):
    seeded(install)
    status, _ = install.add_on_connection()
    assert status == 200
    return install


@pytest.mark.parametrize("unread", [False, True], ids=["behind", "unreadable"])
def test_cl_07_a_connections_new_address_is_put_back(install, unread, monkeypatch):
    connected(install)
    monkeypatch.setattr(connections, "check_address", lambda value, *_: value)
    before = install.definitions()
    install.unreadable() if unread else install.behind()

    status, body = install.change_connection(base_url="http://other:18080/v1")

    assert (status, body["title"]) == (503, "Team server wasn't changed")
    assert body["error"] == (
        f"{UNREAD if unread else OLD} Nothing was changed. {TRY_AGAIN}"
    )
    assert install.definitions() == before
    assert install.connections.row["base_url"] == FIXTURE


def test_cl_07_a_connections_new_address_every_copy_holds(install, monkeypatch):
    connected(install)
    monkeypatch.setattr(connections, "check_address", lambda value, *_: value)
    status, body = install.change_connection(base_url="http://other:18080/v1")
    assert status == 200 and "unconfirmed" not in body


@pytest.mark.parametrize("behind", [True, False], ids=["behind", "healthy"])
def test_cl_08_a_connections_new_key_is_stored_not_confirmed(install, behind):
    seeded(install)
    path = install.store.save_provider_key(install.keys, KEY)
    install.connections = Connections(CLOUD, Path(path).name)
    assert install.add_on_connection()[0] == 200
    if behind:
        install.behind()

    status, body = install.change_connection(key=NEW_KEY, base_url=CLOUD)

    assert status == 200
    notice = body["unconfirmed"]
    assert notice["title"] == "Team server: new key saved, not yet confirmed"
    assert [row["name"] for row in notice["copies"]] == [COPY_0, COPY_1]


@pytest.mark.parametrize("unread", [False, True], ids=["behind", "unreadable"])
def test_cl_09_a_removal_stands_and_names_the_copy_that_kept_the_model(
    install, unread
):
    seeded(install)
    keyed(install)
    install.unreadable() if unread else install.behind()

    status, body = install.remove("cloud-model")

    assert (status, body["title"]) == (503, "cloud-model was removed")
    reason = UNREAD if unread else STILL
    assert body["error"] == f"Developers can't use it, but {reason} Check the gateway."
    assert install.catalog.get("cloud-model") is None
    assert "cloud-model" not in install.store.records
    assert not install.store.keys


def test_cl_09_a_removal_no_copy_lists_is_confirmed(install):
    seeded(install)
    assert install.add()[0] == 200
    assert install.remove("new-model")[0] == 200


# -- nothing enrolled, and a name that comes back ---------------------------


def test_cl_10_the_first_add_with_nothing_enrolled(install):
    """Only names can be read, then each copy's guard shows the model."""
    for gateway in install.copies_of.values():
        gateway.enrolled = False

    status, body = install.add()

    assert status == 200
    assert install.catalog.get("new-model")
    notice = body["unconfirmed"]
    assert notice["title"] == "new-model was saved, not yet confirmed"
    assert "Still to be shown: the model." in notice["detail"]
    assert [row["name"] for row in notice["copies"]] == [COPY_0, COPY_1]


def test_cl_10_the_first_add_is_confirmed_once_the_guards_show_it(install):
    def enrol(seconds):
        # The enrollers enrol the approved model a moment after the approval.
        install.clock.now += seconds
        if install.catalog.rows:
            for gateway in install.copies_of.values():
                gateway.enrolled = True

    for gateway in install.copies_of.values():
        gateway.enrolled = False
    install.clock.sleep = enrol

    status, body = install.add()

    assert status == 200 and "unconfirmed" not in body


def test_cl_10_the_first_add_a_copy_lacks_is_refused(install):
    for gateway in install.copies_of.values():
        gateway.enrolled = False
    install.behind()

    status, body = install.add()

    assert status == 503 and NOT_LOADED in body["error"]
    assert install.catalog.get("new-model") is None


def test_cl_11_the_removal_of_the_last_model_is_read_by_name(install):
    seeded(install)
    install.behind()
    # Nothing enrolled afterwards: a cleared guard is no proof either way.
    install.copies_of[COPY_0].enrolled = False

    status, body = install.remove("kept")

    assert status == 503 and STILL in body["error"]
    assert [row["name"] for row in body["copies"]] == [COPY_1]

    install.catch_up()
    install.copies_of[COPY_1].enrolled = False
    assert not install.confirm_step().check(
        [Expected("kept", removed=True)]
    ).behind


@pytest.mark.parametrize("enrolled", [True, False])
def test_cl_12_a_name_removed_and_added_again_that_a_copy_missed(install, enrolled):
    """The copy lists the name and still has the earlier definition."""
    seeded(install)
    assert install.add()[0] == 200
    install.behind()
    install.copies_of[COPY_1].enrolled = enrolled
    if not enrolled:
        # With nothing enrolled the guard has been cleared.
        install.frozen_guard[COPY_1] = None
    assert install.remove("new-model")[0] == 503
    body = {"name": "new-model", "model": "another", "source": "fixture"}

    status, answer = install.management().add(body)

    if enrolled:
        assert status == 503 and OLD in answer["error"]
        assert install.catalog.get("new-model") is None
    else:
        # A name alone proves nothing about an add.
        assert status == 200
        assert {"name": COPY_1, "reason": "not yet shown"} in (
            answer["unconfirmed"]["copies"]
        )


def test_cl_13_a_copy_that_catches_up_in_time_is_confirmed(install):
    seeded(install)
    install.behind()

    def wake(seconds):
        install.clock.now += seconds
        install.catch_up()

    install.clock.sleep = wake
    status, body = install.add()
    assert status == 200 and "unconfirmed" not in body


def test_cl_14_every_flow_reads_every_copy_before_it_says_confirmed(
    install, monkeypatch
):
    """No success without a notice unless each copy was read for it."""
    monkeypatch.setattr(connections, "check_address", lambda value, *_: value)
    flows = [
        lambda: install.add("kept"),
        lambda: install.add_cloud(),
        lambda: install.add_on_connection(),
        lambda: install.setup("kept", classes=("Public", "Internal")),
        lambda: install.setup("cloud-model", "shared", replace_shared_key=NEW_KEY),
        lambda: install.change_connection(base_url="http://other:18080/v1"),
        lambda: install.remove("linked"),
    ]
    for number, flow in enumerate(flows):
        before = install.reads()
        status, body = flow()
        assert status == 200, (number, body)
        read = [after - was for after, was in zip(install.reads(), before)]
        assert all(read), (number, read)


def test_cl_14_no_copy_read_is_never_confirmed():
    step = LoadedConfirm([], lambda name: None)
    assert not step.check([Expected("m", removed=True)]).confirmed


def test_cl_14_every_use_of_the_store_check_also_reads_the_copies():
    """A new flow that uses the copy check has to use this step too."""
    step = {"loaded_shows", "check"}
    found = []
    for path in (SERVER / "model_registry").glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if not isinstance(node, ast.FunctionDef):
                continue
            called = {
                call.func.attr
                for call in ast.walk(node)
                if isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
            }
            if node.name == "every_copy_reads":
                continue
            if called & {"every_copy_reads", "confirm"} and (
                path.name in ("registration.py", "connection_models.py")
                or path.name in ("connections.py", "removal.py")
            ):
                found.append((path.name, node.name))
                assert called & step, (path.name, node.name)
    assert sorted({name for name, _ in found}) == [
        "connection_models.py",
        "connections.py",
        "registration.py",
        "removal.py",
    ]


# -- where the step runs ----------------------------------------------------


def listed(*names):
    return SimpleNamespace(
        copies=[
            SimpleNamespace(base_url=f"http://{name}.gateway-copies:4000")
            for name in names
        ],
        misconfigured=False,
    )


def test_cl_15_the_step_never_runs_in_customer_run_mode_or_without_a_guard(
    settings,
):
    gateway = MemoryGateway()
    for check in (True, False):
        for manifest in ("", "/installed/manifest.json"):
            settings.GUARD_STATUS_CHECK = check
            settings.RUNTIME_GUARD_MANIFEST_FILE = manifest
            for copies in (listed(), listed(COPY_0, COPY_1)):
                assert managed_step("existing", gateway, copies) is None
    settings.GUARD_STATUS_CHECK = False
    settings.RUNTIME_GUARD_MANIFEST_FILE = ""
    assert managed_step("managed", gateway, listed()) is None
    assert managed_step("managed", gateway, listed(COPY_0)) is None
    settings.RUNTIME_GUARD_MANIFEST_FILE = "/installed/manifest.json"
    assert managed_step("managed", gateway, listed(COPY_0)) is None


def test_cl_15_the_app_builds_the_step_from_the_gateway_mode(settings, monkeypatch):
    from model_registry import use_cases

    settings.GUARD_STATUS_CHECK = True
    user = {"id": "admin-id", "username": "first-admin"}
    monkeypatch.setenv("GATEWAY_MODE", "existing")
    assert use_cases.model_management(user).loaded is None
    monkeypatch.setenv("GATEWAY_MODE", "managed")
    assert isinstance(use_cases.model_management(user).loaded, LoadedConfirm)


def test_cl_16_copies_are_named_and_never_addressed(settings):
    settings.GUARD_STATUS_CHECK = True
    copies = listed(COPY_0, COPY_1)
    copies.copies.append(SimpleNamespace(base_url="http://10.0.0.7:4000"))
    step = managed_step("managed", MemoryGateway(), copies)
    assert [name for name, _ in step.targets] == [COPY_0, COPY_1, "3"]


def test_cl_17_the_preview_reads_its_one_copy(settings, tmp_path, monkeypatch):
    settings.GUARD_STATUS_CHECK = False
    settings.RUNTIME_GUARD_MANIFEST_FILE = str(tmp_path / "manifest.json")
    install = Install(tmp_path, names=())
    install.copies.confirm = lambda *args: CopyReadback(0, 0)
    install.confirm_step = lambda: managed_step("managed", install.store, listed())
    # The preview's guard is a file; none is enabled yet.
    assert install.confirm_step().targets == [(None, install.store)]

    status, body = install.add()

    assert status == 200 and "unconfirmed" not in body
    assert install.store.loaded_reads

    install.store.holds = install.definitions()
    status, body = install.add("second")
    assert status == 503
    assert body["error"] == (
        "The gateway has not shown this change. It has not loaded the model. "
        "Nothing was saved. Check the gateway and try again."
    )
    assert install.catalog.get("second") is None


# -- customer-run mode is as before ------------------------------------------

# Recorded from the code before this step existed: the answers of the same
# calls, with every copy passing the store check.
CUSTOMER_RUN = [
    (200, {"name": "kept", "approved_classes": []}),
    (
        200,
        {"name": "cloud-model", "key_choice": "none", "approved_classes": []},
    ),
    (
        200,
        {
            "name": "linked",
            "connection": "c1",
            "key_choice": "none",
            "approved_classes": [],
        },
    ),
    (200, ["Public", "Internal"]),
    (200, ["http://other:18080/v1", ["linked"]]),
    (200, {"removed_from_keeplane": True, "gateway_model_preserved": False}),
]


def customer_run(install, monkeypatch):
    monkeypatch.setattr(connections, "check_address", lambda value, *_: value)
    existing = {"mode": "existing"}
    answers = [
        install.add("kept", classes_on=False, **existing),
        install.add_cloud(key_choice="none", **existing),
        install.add_on_connection(**existing),
    ]
    status, body = install.management("existing").setup(
        "kept", {"key_choice": "none", "approved_classes": ["Public", "Internal"]}
    )
    answers.append((status, body["approved_classes"]))
    status, body = ConnectionManagement(install.management("existing")).change(
        "c1", {"base_url": "http://other:18080/v1"}
    )
    answers.append((status, [body["base_url"], body["models"]]))
    answers.append(install.remove("linked"))
    return answers


def test_cl_18_customer_run_answers_are_unchanged(tmp_path, monkeypatch, settings):
    settings.GUARD_STATUS_CHECK = False
    install = Install(tmp_path, step=False)
    install.confirm_step = lambda: managed_step(
        "existing", install.store, install.copies
    )
    # A copy that is behind changes no answer: this mode reads the store only.
    install.behind()

    assert customer_run(install, monkeypatch) == CUSTOMER_RUN
    assert install.reads() == [0, 0]


# -- the gateway's own read ---------------------------------------------------

LOCAL = {
    "id": "m",
    "name": "m",
    "provider": {"custom": {"formats": [{"type": "completions"}]}},
    "params": {"model": "up", "baseUrl": "http://runner:8080/v1"},
}


def dump(value=LOCAL):
    model = value["name"]
    endpoint = {
        "name": model,
        "provider": {
            "custom": {
                "model": value["params"]["model"],
                "formats": [{"type": "completions", "path": None}],
            }
        },
        "hostOverride": "runner:8080",
        "pathOverride": None,
        "pathPrefix": "/v1",
        "tokenize": False,
    }
    return {
        "backends": [
            {
                "backend": {
                    "llmRouter": {
                        "name": "llm:router",
                        "namespace": "",
                        "target": {
                            "models": [
                                {
                                    "id": model,
                                    "name": model,
                                    "headerMatches": [],
                                    "backend": {"backend": "/llm:model:" + model},
                                }
                            ]
                        },
                    }
                }
            },
            {
                "backend": {
                    "ai": {
                        "name": "llm:model:" + model,
                        "target": {
                            "providers": [
                                {
                                    "active": {
                                        model: {"endpoint": endpoint, "capacity": 1}
                                    },
                                    "rejected": {},
                                }
                            ]
                        },
                    }
                },
                "inlinePolicies": [{"ai": {}}],
            },
        ]
    }


def reading(monkeypatch, listing, served):
    gateway = strategy.AgentgatewayGateway("http://gateway-0:4000", "", "")
    monkeypatch.setattr(gateway, "request", lambda path, **_: listing)

    def read(_):
        if isinstance(served, Exception):
            raise served
        return served

    monkeypatch.setattr(applied, "read_applied", read)
    monkeypatch.setattr(
        applied,
        "applied_fingerprint",
        lambda value: hashlib.sha256(json.dumps(value).encode()).hexdigest(),
    )
    return gateway


NAMES = (200, {"data": [{"id": "m"}]})


def test_cl_19_the_gateway_reads_names_and_definitions_from_one_copy(monkeypatch):
    gateway = reading(monkeypatch, NAMES, dump())
    loaded = gateway.read_loaded_models()
    assert loaded.names == {"m"} and len(loaded.digest) == 64
    assert gateway.loaded_definition_matches(loaded, LOCAL) is True
    moved = copy.deepcopy(LOCAL)
    moved["params"]["model"] = "other"
    assert gateway.loaded_definition_matches(loaded, moved) is False
    absent = dict(LOCAL, id="n", name="n")
    assert gateway.loaded_definition_matches(loaded, absent) is False
    keyed_value = dict(LOCAL, auth={"key": {"value": {"file": "/k"}}})
    assert gateway.loaded_definition_matches(loaded, keyed_value) is False
    unknown = dict(LOCAL, params={"model": "up", "extra": 1})
    assert gateway.loaded_definition_matches(loaded, unknown) is None


def test_cl_19_without_an_applied_route_only_names_are_known(monkeypatch):
    absent = applied.AppliedRouteAbsent("none enrolled")
    gateway = reading(monkeypatch, NAMES, absent)
    loaded = gateway.read_loaded_models()
    assert loaded == LoadedModels(frozenset({"m"}))
    assert gateway.loaded_definition_matches(loaded, LOCAL) is None


@pytest.mark.parametrize(
    "listing,served",
    [
        ((503, {"error": "Gateway unavailable"}), dump()),
        ((200, {"data": "no"}), dump()),
        (NAMES, AppliedStateUnavailable("timed out")),
    ],
    ids=["no-list", "bad-list", "applied-read-fails"],
)
def test_cl_19_anything_else_is_cannot_be_read(monkeypatch, listing, served):
    gateway = reading(monkeypatch, listing, served)
    with pytest.raises(AppliedStateUnavailable):
        gateway.read_loaded_models()


def test_cl_19_a_confirmed_guard_without_an_applied_read_is_cannot_be_read():
    gateway = MemoryGateway()
    gateway.enrolled = False
    step = LoadedConfirm([(COPY_0, gateway)], lambda name: {"models": {}})
    shown = step.check([Expected("m", removed=True)], wait_for_copies=False)
    assert shown.behind == ((COPY_0, loaded_confirm.UNREADABLE),)


# -- a change to an existing model while a copy shows names only -----------


def names_only_beside_an_applied_one(install):
    """Copy 1 lists its models, has the old definitions and no applied route."""
    install.behind()
    install.copies_of[COPY_1].enrolled = False
    install.frozen_guard[COPY_1] = None


def changed_definition(install, monkeypatch):
    changed_outside(install)
    return lambda: install.setup("kept")


def changed_address(install, monkeypatch):
    monkeypatch.setattr(connections, "check_address", lambda value, *_: value)
    assert install.add_on_connection()[0] == 200
    return lambda: install.change_connection(base_url="http://other:18080/v1")


def changed_classes(install, monkeypatch):
    return lambda: install.setup("kept", classes=("Public", "Internal"))


@pytest.mark.parametrize(
    "change", [changed_definition, changed_address, changed_classes]
)
def test_cl_21_a_change_is_not_taken_on_names_while_another_copy_shows_more(
    install, monkeypatch, change
):
    seeded(install)
    act = change(install, monkeypatch)
    names_only_beside_an_applied_one(install)
    before = install.definitions()
    classes = {k: v["approved_classes"] for k, v in install.catalog.rows.items()}

    status, body = act()

    assert status == 503 and UNREAD in body["error"], body
    # The earlier definitions and classes stay.
    assert install.definitions() == before
    assert classes == {
        k: v["approved_classes"] for k, v in install.catalog.rows.items()
    }


def approved_again(install):
    changed_outside(install)
    return lambda: install.setup("kept")


def first_set_up(install):
    value = install.definitions()["kept"]
    install.store.change_model("outside", {**value, "id": "outside", "name": "outside"})
    return lambda: install.setup("outside")


def class_edit(install):
    return lambda: install.setup("kept", classes=("Public", "Internal"))


@pytest.mark.parametrize(
    "change,still",
    [
        (approved_again, "the change"),
        (first_set_up, "the model"),
        (class_edit, "the new classes"),
    ],
)
def test_cl_22_with_nothing_enrolled_anywhere_a_change_is_saved(install, change, still):
    seeded(install)
    act = change(install)
    for gateway in install.copies_of.values():
        gateway.enrolled = False

    status, body = act()

    assert status == 200, body
    assert f"Still to be shown: {still}." in body["unconfirmed"]["detail"]


@pytest.mark.parametrize(
    "key_choice,still",
    [
        ("shared", "the model's key"),
        ("personal", "the developers' own keys setting"),
    ],
)
def test_cl_23_the_notice_names_what_changed(install, key_choice, still):
    seeded(install)
    for name in (COPY_0, COPY_1):
        install.frozen_guard[name] = install.declaration(name)

    status, body = install.add_cloud(key_choice=key_choice)

    assert status == 200
    assert f"Still to be shown: {still}." in body["unconfirmed"]["detail"]
    if key_choice == "shared":
        status, body = install.setup("cloud-model", "shared", ("Public", "Internal"))
        assert status == 200
        assert "Still to be shown: the new classes." in body["unconfirmed"]["detail"]
        assert "key" not in body["unconfirmed"]["detail"]


def test_cl_24_a_guard_row_for_an_earlier_applied_state_confirms_nothing():
    gateway = MemoryGateway()
    gateway.records = {"m": {"value": {"name": "m", "provider": "p", "params": {}}}}
    expected = Expected("m", fingerprint="f", key_choice="shared", definition={
        "name": "m", "provider": "p", "params": {},
    })  # fmt: skip
    digest = gateway.read_loaded_models().digest

    def shown(applied_digest):
        row = {"fingerprint": "f", "key_choice": "shared"}
        declaration = {"applied_digest": applied_digest, "models": {"m": row}}
        step = LoadedConfirm([(COPY_0, gateway)], lambda name: declaration)
        return step.check([expected], wait_for_copies=False)

    assert shown(digest).confirmed
    assert shown("earlier").pending == ((COPY_0, loaded_confirm.NOT_YET),)


def no_list(served):
    served["backends"] = 7


def odd_router(served):
    served["backends"][0]["backend"]["llmRouter"]["target"] = 7


def odd_provider_row(served):
    for row in served["backends"]:
        if "ai" in row["backend"]:
            row["backend"] = 7


@pytest.mark.parametrize("reshape", [no_list, odd_router, odd_provider_row])
def test_cl_25_an_applied_read_in_an_unexpected_shape_is_cannot_be_read(
    monkeypatch, reshape
):
    gateway = reading(monkeypatch, NAMES, dump())
    loaded = gateway.read_loaded_models()
    altered = copy.deepcopy(loaded.applied)
    reshape(altered)
    broken = LoadedModels(loaded.names, altered, loaded.digest)
    with pytest.raises(AppliedStateUnavailable):
        gateway.loaded_definition_matches(broken, LOCAL)
    gateway.read_loaded_models = lambda timeout=3: broken
    step = LoadedConfirm([(COPY_0, gateway)], lambda name: None)
    shown = step.check([Expected("m", LOCAL, added=True)], wait_for_copies=False)
    assert shown.behind == ((COPY_0, loaded_confirm.UNREADABLE),)
