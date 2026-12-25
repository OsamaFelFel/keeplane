"""The gateway behind one facade (ADR 038 decision 8).

Cases GWF-02 to GWF-11 in tests/unit/gateway-facade-cases.md; GWF-01 is in
test_gateway_bytes.py.
"""

import ast
import io
import json
import os
import re
import stat
import subprocess
import sys
from pathlib import Path
from urllib.error import HTTPError

import pytest
from integrations.gateway.agentgateway import adapter, keys, strategy
from integrations.gateway.interface import ROWS, Gateway
from integrations.gateway.selection import as_gateway, gateway_product
from model_registry.chat import ask_model
from model_registry.fingerprints import fingerprint
from model_registry.removal import remove_model_setup

from tests.support.memory_gateway import MemoryGateway
from tests.support.outbound import CALL_SITES

REPO = Path(__file__).resolve().parents[2]
SERVER = REPO / "components" / "control-plane"
PACKAGE = SERVER / "integrations" / "gateway"


# GWF-02


def test_gwf_02_every_method_belongs_to_one_feature_and_is_documented():
    named = [name for methods in ROWS.values() for name in methods]
    assert sorted(named) == sorted(Gateway.__abstractmethods__)
    for name in named:
        assert getattr(Gateway, name).__doc__, name


def readme_rows():
    """``(feature, method, called)`` for each row of the README's table."""
    for line in (PACKAGE / "README.md").read_text().splitlines():
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) == 3 and re.fullmatch(r"`\w+`", cells[1]):
            yield cells[0], cells[1].strip("`"), cells[2]


def test_gwf_02_the_readme_table_matches_the_interface():
    table = {}
    for feature, method, _ in readme_rows():
        table.setdefault(feature, []).append(method)
    assert {feature: tuple(methods) for feature, methods in table.items()} == ROWS


def facade_calls():
    """The facade methods the server outside the package takes from a gateway."""
    used = set()
    for path in SERVER.rglob("*.py"):
        if path.is_relative_to(PACKAGE):
            continue
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Attribute) and is_gateway(node.value):
                used.add(node.attr)
    return used & Gateway.__abstractmethods__


def test_gwf_02_the_readme_says_which_methods_the_server_calls():
    used = facade_calls()
    stated = {method: called for _, method, called in readme_rows()}
    assert stated == {
        method: "yes" if method in used else "not yet"
        for method in Gateway.__abstractmethods__
    }


# GWF-03 to GWF-05: the same behaviour from both implementations.


class Answer(io.BytesIO):
    def __init__(self, status, body):
        super().__init__(json.dumps(body).encode())
        self.status = status


class AgentgatewayHttp:
    """agentgateway's routes, answered in memory in place of ``urlopen``."""

    def __init__(self):
        self.store = MemoryGateway()

    def __call__(self, request, timeout, **_):
        status, body = self.answer(
            request.get_method(),
            request.full_url.split("://", 1)[1].split("/", 1)[1],
            json.loads(request.data) if request.data else None,
        )
        if status != 200:
            payload = io.BytesIO(json.dumps(body).encode())
            raise HTTPError(request.full_url, status, "refused", {}, payload)
        return Answer(status, body)

    def answer(self, method, path, body):
        store, definitions = self.store, "api/config/resources/llm.model"
        if path == "v1/models":
            assert method == "GET", method
            return store.served_models()
        if path in ("api/config", "api/config/effective"):
            assert method == "GET", method
            read = store.loaded_config if path == "api/config" else store.effective_config
            return read()
        if path == "api/config/resources":
            assert method == "GET", method
            return store.list_stored_rows()
        if path == "api/runtime":
            assert method == "GET", method
            return store.runtime_health()
        if path == "v1/chat/completions":
            assert method == "POST", method
            return store.call_model(body)
        if path == definitions and method == "GET":
            return store.list_model_definitions()
        if path == definitions and method == "PUT":
            return store.register_models([row["value"] for row in body["resources"]])
        model_id = path.removeprefix(definitions + "/")
        assert model_id != path, path
        if method == "PUT":
            return store.change_model(model_id, body["value"])
        assert method == "DELETE", method
        return store.remove_model(model_id)


@pytest.fixture(params=["agentgateway", "memory"])
def backend(request, monkeypatch):
    """A gateway, and what holds its state: the config it loaded and its store."""
    monkeypatch.delenv("KEEPLANE_GATEWAY_CA_FILE", raising=False)
    if request.param == "memory":
        memory = MemoryGateway()
        return memory, memory
    http = AgentgatewayHttp()
    http.store.loaded = {
        "config": {"adminAddr": "127.0.0.1:15000"},
        "gateways": {},
        "binds": [],
        "policies": [],
    }
    monkeypatch.setattr(adapter, "urlopen", http)
    monkeypatch.setattr(keys.os, "fchown", lambda *args: None, raising=False)
    return strategy.configured({}), http.store


@pytest.fixture
def gateway(backend):
    return backend[0]


def definition(model_id, upstream="first"):
    return {
        "id": model_id,
        "name": model_id,
        "provider": {"custom": {"formats": [{"type": "completions"}]}},
        "params": {"model": upstream, "baseUrl": "http://runner.invalid/v1"},
    }


def stored(gateway):
    status, registry = gateway.list_model_definitions()
    assert status == 200
    return {row["id"]: row for row in registry["resources"]}


def served(gateway):
    status, listing = gateway.served_models()
    assert status == 200
    return {row["id"] for row in listing["data"]}


def chat(gateway, model_id):
    body = {"model": model_id, "messages": [{"role": "user", "content": "Hi"}]}
    return gateway.call_model(body, timeout=5, connection_retries=0)


def test_gwf_03_a_model_lives_the_same_life_on_both(gateway):
    assert gateway.register_models([definition("one"), definition("two")])[0] == 200
    assert served(gateway) == {"one", "two"}
    assert stored(gateway)["one"]["value"] == definition("one")
    assert gateway.poll_model_definitions() == gateway.list_model_definitions()
    assert gateway.current_model_definitions() == gateway.list_model_definitions()
    status, answer = chat(gateway, "one")
    assert (status, answer["choices"][0]["message"]["content"]) == (200, "OK")

    before = stored(gateway)["one"]["revision"]
    assert gateway.change_model("one", definition("one", "second"))[0] == 200
    assert stored(gateway)["one"]["revision"] != before
    assert stored(gateway)["one"]["value"]["params"]["model"] == "second"

    assert gateway.remove_model("one")[0] == 200
    assert served(gateway) == {"two"}
    status, answer = chat(gateway, "one")
    assert (status, answer["error"]["code"]) == (404, "model_not_found")
    assert gateway.write_back_model(definition("one"))[0] == 200
    assert served(gateway) == {"one", "two"}
    assert gateway.withdraw_model("two")[0] == 200
    assert served(gateway) == {"one"}


def test_gwf_04_keys_health_address_and_copies_on_both(gateway, tmp_path):
    directory = str(tmp_path / "keys")
    path = gateway.save_provider_key(directory, "not-a-real-key-000")
    assert gateway.manages_provider_key(directory, path)
    named = {"auth": {"key": {"value": {"file": path}}}}
    assert gateway.provider_key_file(named) == path
    assert gateway.provider_key_file({}) is None
    assert gateway.names_provider_key(Path(path).name)
    assert not gateway.names_provider_key("another-file")
    assert not gateway.names_provider_key("../" + Path(path).name)
    other = str(tmp_path / "another-file")
    assert not gateway.manages_provider_key(directory, other)
    assert not gateway.remove_provider_key(directory, other)
    assert gateway.remove_provider_key(directory, path)
    assert gateway.runtime_health()[0] == 200
    assert gateway.developer_address("") is None
    assert (
        gateway.developer_address("https://gateway.invalid/v1/")
        == "https://gateway.invalid/v1"
    )
    assert gateway.no_other_copies().confirm("one", None).complete


class Catalog:
    """One model Keeplane set up and owns."""

    def __init__(self, revision):
        self.approval = {
            "owned_by_keeplane": True,
            "key_choice": "none",
            "approved_classes": [],
            "gateway_fingerprint": revision,
        }

    def get(self, model_id):
        return self.approval

    def routing_uses(self, model_id):
        return {"levels": [], "persona_rules": []}

    def remove(self, model_id, actor=None, remove_from_gateway=None):
        assert remove_from_gateway()[0] == 200
        self.approval = None
        return True


def test_gwf_05_use_cases_work_on_either_gateway(gateway):
    gateway.register_models([definition("one")])
    catalog = Catalog(fingerprint("one", list(stored(gateway).values())))
    assert ask_model({"model": "one", "prompt": "Hi"}, catalog, gateway, None) == (
        200,
        {"model": "one", "answer": "OK"},
    )
    status, _ = remove_model_setup(
        "one", ("admin-id", "admin"), catalog, gateway, None, ""
    )
    assert status == 200
    assert served(gateway) == set()


def test_gwf_05_a_gateway_is_used_as_it_is_and_a_connection_is_wrapped():
    memory = MemoryGateway()
    assert as_gateway(memory) is memory
    connection = adapter.AgentgatewayModelAdapter("http://gateway.invalid", "", "")
    wrapped = as_gateway(connection)
    assert isinstance(wrapped, Gateway) and wrapped.base_url == connection.base_url


def test_gwf_09_the_admin_limit_on_both(backend, tmp_path):
    gateway, state = backend
    directory = str(tmp_path / "keys")
    install = {"PREVIEW_RUNNER_URLS": "http://runner.invalid:8080"}
    listed = ("http://runner.invalid:8080", "http://runner.invalid:8080/v1")

    assert gateway.admin_write_limit() == (
        200,
        {"limited": False, "http_addresses": None},
    )
    base = gateway.loaded_config()[1]
    with pytest.raises(ValueError):
        gateway.require_admin_limit(base, environ=install, key_directory=directory)
    limited = gateway.limit_admin_writes(
        base, environ=install, key_directory=directory
    )
    gateway.require_admin_limit(limited, environ=install, key_directory=directory)
    with pytest.raises(ValueError):
        gateway.require_admin_limit(limited, environ={}, key_directory=directory)
    with pytest.raises(ValueError):
        gateway.require_admin_limit(limited, environ=install, key_directory="/other")
    state.loaded = limited
    assert gateway.admin_write_limit() == (
        200,
        {"limited": True, "http_addresses": listed},
    )

    path = gateway.save_provider_key(directory, "not-a-real-key-000")
    good = definition("one")
    good["params"]["baseUrl"] = listed[1]
    good["auth"] = {"key": {"value": {"file": path}}}
    gateway.register_models([good])
    status, listing = gateway.list_stored_rows()
    assert status == 200
    [row] = listing["resources"]
    assert row["kind"] == "llm.model"

    def problems(row):
        return gateway.stored_row_problems(
            row, environ=install, key_directory=directory
        )

    def changed(**changes):
        return dict(row, value=dict(row["value"], **changes))

    https = {"model": "first", "baseUrl": "https://provider.invalid/v1"}
    assert problems(row) == []
    assert problems(changed(params=https)) == []
    assert problems(dict(changed(extra=True), source="file")) == []
    for refused in (
        dict(row, kind="llm.policy"),
        changed(extra=True),
        changed(name="two"),
        changed(params={"model": "first", "baseUrl": "http://other.invalid/v1"}),
        changed(auth={"key": {"value": {"file": "/elsewhere/key"}}}),
    ):
        assert problems(refused), refused


def test_gwf_10_config_reads_publication_and_checks_on_both(backend):
    gateway, state = backend
    gateway.register_models([definition("one")])
    for read in (gateway.loaded_config, gateway.effective_config):
        status, config = read()
        assert status == 200
        assert {"config", "gateways", "binds", "policies"} <= config.keys()
    loaded = gateway.loaded_config()[1]
    assert loaded == state.loaded

    gateway.require_private_admin(loaded)
    with pytest.raises(ValueError, match="admin address must stay on loopback"):
        gateway.require_private_admin({"config": {}})
    attempt_timeout, attempts, backoff = gateway.retry_policy()
    assert attempt_timeout and attempts >= 1 and backoff
    assert not gateway.is_own_loopback()
    assert gateway.server_address()
    assert gateway.next_key_answer("admin") is None
    assert gateway.next_key_answer("runtime") is None
    assert gateway.certificate_authority_file() == ""
    assert gateway.server_certificate(None, 30) is None
    assert gateway.names_copy("keeplane-gateway-0")
    for name in ("", "Keeplane", "a_b", "a.b"):
        assert not gateway.names_copy(name), name

    value = definition("one")
    published = gateway.definition_to_publish(value, "a" * 32)
    assert value == definition("one") and published != value
    assert published != gateway.definition_to_publish(value, "b" * 32)
    before = stored(gateway)["one"]["revision"]
    assert gateway.publish_definition("one", published)[0] == 200
    assert stored(gateway)["one"]["value"] == published
    assert stored(gateway)["one"]["revision"] != before


class KeyFolderOnDisk:
    """What a test does to a key folder behind the gateway's back."""

    def put(self, path, value, mode):
        Path(path).write_text(value)
        os.chmod(path, mode)

    def mode(self, path):
        return stat.S_IMODE(os.stat(path).st_mode)

    def chmod(self, path, mode):
        os.chmod(path, mode)

    def link(self, path, elsewhere):
        os.link(path, elsewhere)

    def exists(self, path):
        return Path(path).exists()


class KeyFolderInMemory:
    def __init__(self, gateway):
        self.gateway = gateway

    def put(self, path, value, mode):
        self.gateway.put_key_entry(path, value, mode)

    def mode(self, path):
        return self.gateway.modes[path]

    def chmod(self, path, mode):
        self.gateway.modes[path] = mode

    def link(self, path, elsewhere):
        self.gateway.linked.add(path)

    def exists(self, path):
        return path in self.gateway.keys


@pytest.fixture
def key_folder(backend):
    gateway, state = backend
    return KeyFolderInMemory(gateway) if gateway is state else KeyFolderOnDisk()


def test_gwf_11_key_files_on_both(gateway, tmp_path):
    directory = str(tmp_path / "keys")
    secret = "not-a-real-key-000"
    path = gateway.save_provider_key(directory, secret)
    name = Path(path).name
    assert gateway.read_managed_provider_key(directory, path) == secret.encode()
    assert gateway.read_private_provider_key(directory, name) == secret.encode()
    assert gateway.discard_provider_key(directory, name)
    assert gateway.discard_provider_key(directory, name)
    with pytest.raises(FileNotFoundError):
        gateway.read_managed_provider_key(directory, path)
    with pytest.raises(FileNotFoundError):
        gateway.read_private_provider_key(directory, name)


def repair(gateway, directory):
    gateway.repair_provider_key_permissions(
        directory, uid=os.geteuid(), gid=os.getegid()
    )


def test_gwf_11_a_wrong_mode_is_repaired_on_both(gateway, key_folder, tmp_path):
    directory = str(tmp_path / "keys")
    secret = "not-a-real-key-000"
    path = gateway.save_provider_key(directory, secret)
    name = Path(path).name
    for target, wrong, right in ((path, 0o660, 0o600), (directory, 0o770, 0o700)):
        key_folder.chmod(target, wrong)
        with pytest.raises(ValueError):
            gateway.read_private_provider_key(directory, name)
        repair(gateway, directory)
        assert key_folder.mode(target) == right
        assert gateway.read_private_provider_key(directory, name) == secret.encode()


def test_gwf_11_an_entry_keeplane_does_not_manage_on_both(
    gateway, key_folder, tmp_path
):
    directory = str(tmp_path / "keys")
    gateway.save_provider_key(directory, "not-a-real-key-000")
    notes = directory + "/operator-notes"
    key_folder.put(notes, "not a key of ours", 0o640)
    repair(gateway, directory)
    assert key_folder.mode(notes) == 0o640
    assert not gateway.remove_provider_key(directory, notes)
    assert key_folder.exists(notes)


def test_gwf_11_a_missing_key_or_folder_on_both(gateway, tmp_path):
    missing = str(tmp_path / "missing")
    assert not gateway.discard_provider_key(missing, "key-" + "0" * 32)
    with pytest.raises(FileNotFoundError):
        repair(gateway, missing)

    directory = str(tmp_path / "keys")
    path = gateway.save_provider_key(directory, "not-a-real-key-000")
    assert gateway.remove_provider_key(directory, path)
    assert not gateway.remove_provider_key(directory, path)
    assert gateway.discard_provider_key(directory, Path(path).name)
    repair(gateway, directory)


def test_gwf_11_discard_removes_only_the_named_key_on_both(
    gateway, key_folder, tmp_path
):
    directory = str(tmp_path / "keys")
    retired = gateway.save_provider_key(directory, "not-a-real-key-000")
    kept = gateway.save_provider_key(directory, "not-a-real-key-001")
    notes = directory + "/operator-notes"
    key_folder.put(notes, "not a key of ours", 0o640)
    key_folder.chmod(retired, 0o660)
    assert gateway.discard_provider_key(directory, Path(retired).name)
    assert not key_folder.exists(retired)
    assert key_folder.exists(kept) and key_folder.exists(notes)


def test_gwf_11_a_linked_key_is_not_repaired_on_both(gateway, key_folder, tmp_path):
    directory = str(tmp_path / "keys")
    path = gateway.save_provider_key(directory, "not-a-real-key-000")
    key_folder.chmod(path, 0o660)
    key_folder.link(path, str(tmp_path / "second-name"))
    with pytest.raises(ValueError):
        repair(gateway, directory)
    assert key_folder.mode(path) == 0o660


# GWF-06


def test_gwf_06_one_product_is_the_default_and_the_only_value():
    assert gateway_product(None) == gateway_product("") == "agentgateway"
    assert gateway_product("agentgateway") == "agentgateway"
    with pytest.raises(RuntimeError, match="supports no other gateway"):
        gateway_product("other")


def test_gwf_06_another_value_stops_the_start():
    started = subprocess.run(
        [sys.executable, "-c", "import config.settings"],
        cwd=SERVER,
        env=dict(os.environ, GATEWAY_PRODUCT="other"),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert started.returncode != 0
    assert "GATEWAY_PRODUCT must be agentgateway or left unset" in started.stderr


# GWF-07: only the package knows the gateway.

PRODUCT_PACKAGE = "integrations.gateway.agentgateway"
# The key names and repair of the one product, outside its package so that the
# root init script can load them alone.
KEY_FILES = "integrations.gateway.key_files"
# Paths and addresses of the gateway's own routes.
GATEWAY_TEXT = re.compile(
    r"/api/config|/api/runtime|/config_dump|/internal/keeplane/applied"
    r"|/v1/models|/v1/chat/completions|gateway:4000|127\.0\.0\.1:(?:4000|15000)"
)
GATEWAY_SETTINGS = {"GATEWAY_URL", "GATEWAY_COPY_URLS"}
# What a connection offers beyond the facade.
TRANSPORT = {
    "request",
    "_request",
    "resources",
    "models",
    "delete_model",
    "restore_model",
    "base_url",
    "runtime_key_file",
    "admin_key_file",
}
# Files with such text that reach something other than the gateway.
NOT_THE_GATEWAY = {
    "integrations/runners.py": "a local model runner serves the same /v1 paths",
    "request_records/gate.py": "asks only whether copies are listed, to keep records off",
}

def modules_imported(tree, package):
    """Every module name a file imports, relative and dynamic imports included."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            parts = package.split(".") if package else []
            base = parts[: len(parts) - node.level + 1] if node.level else []
            module = ".".join(base + ([node.module] if node.module else []))
            yield module
            yield from (f"{module}.{alias.name}" for alias in node.names)
        elif isinstance(node, ast.Call) and node.args:
            first = node.args[0]
            if isinstance(first, ast.Constant) and isinstance(first.value, str):
                yield first.value


def docstrings(tree):
    owners = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
    for node in ast.walk(tree):
        if isinstance(node, owners) and ast.get_docstring(node) is not None:
            yield node.body[0].value


TEXT, CONNECTION = "address or path", "connection"
OPENS = "opens a connection to the gateway"
PRIVATE = "reaches past the selection to a product"


def name_of(node):
    return getattr(node, "attr", getattr(node, "id", ""))


def is_gateway(node):
    """Whether an expression is, by its name, the gateway or the facade."""
    if isinstance(node, ast.Call):
        return name_of(node.func) in {"as_gateway", "configured_gateway"}
    return name_of(node).lower().endswith(("gateway", "facade"))


def names_used(tree):
    for node in ast.walk(tree):
        if isinstance(node, (ast.Name, ast.Attribute)):
            yield name_of(node)
        elif isinstance(node, ast.alias):
            yield node.name


def offences(source, package=""):
    """How a server source reaches the gateway without the facade."""
    tree = ast.parse(source)
    found = set()
    for name in modules_imported(tree, package):
        if name == PRODUCT_PACKAGE or name.startswith(PRODUCT_PACKAGE + "."):
            module = name[len(PRODUCT_PACKAGE) + 1 :].split(".")[0]
            # "from <package>.keys import save" names both the module and
            # "keys.save"; the module is what counts.
            found.add("imports " + (module or "the package"))
        elif name == KEY_FILES:
            found.add("imports key_files")
    skipped = set(map(id, docstrings(tree)))
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if id(node) not in skipped and (
                GATEWAY_TEXT.search(node.value) or node.value in GATEWAY_SETTINGS
            ):
                found.add(TEXT)
        elif isinstance(node, ast.Attribute) and node.attr in TRANSPORT:
            if is_gateway(node.value):
                found.add(CONNECTION)
    if "_agentgateway" in names_used(tree):
        found.add(PRIVATE)
    return found


def server_offences():
    result = {}
    for path in sorted(SERVER.rglob("*.py")):
        if path.is_relative_to(PACKAGE):
            continue
        name = path.relative_to(SERVER).as_posix()
        found = offences(path.read_text(), ".".join(Path(name).parts[:-1]))
        if name == "prepare_provider_volume.py":
            found.discard("imports key_files")
        # A declared outbound call site that reaches the gateway by any means.
        if name in CALL_SITES and CALL_SITES[name][1] & {"gateway", "gateway-loopback"}:
            found.add(OPENS)
        if found:
            result[name] = found
    return result


# The files still to move: the features (ROWS) each reaches the gateway for,
# and exactly how it does. The list may only shrink: move a file behind the
# facade, then drop it, or drop the way it no longer uses. The one entry left
# is explained in the package's README.
KEYS = "Shared provider keys the gateway reads"
CHECKS = "Preflight and key checks of the gateway itself"
STILL_TO_MOVE = {
    "common/certificates.py": ({CHECKS}, {OPENS}),
}


def ratchet_problems(found, listed):
    """What differs between how files reach the gateway and what is listed."""
    problems = []
    for name in sorted(set(found) | set(listed)):
        actual = found.get(name, set())
        expected = listed[name][1] if name in listed else set()
        if actual - expected:
            problems.append(
                f"{name} reaches the gateway directly ({sorted(actual - expected)}). "
                "Call the facade (integrations.gateway.selection.as_gateway)."
            )
        if expected - actual:
            problems.append(
                f"{name} no longer does this ({sorted(expected - actual)}). "
                "Drop it from STILL_TO_MOVE."
            )
    return problems


def test_gwf_07_only_the_listed_files_reach_the_gateway_outside_the_package():
    found = server_offences()
    for name in NOT_THE_GATEWAY:
        # Only ever the text: never the gateway's connection or package.
        assert found.pop(name, set()) <= {TEXT}, name
    assert ratchet_problems(found, STILL_TO_MOVE) == []


def test_gwf_07_each_listed_file_names_a_feature():
    for name, (features, _) in STILL_TO_MOVE.items():
        assert features and features <= set(ROWS), name


@pytest.mark.parametrize(
    ("found", "expected"),
    [
        ({"new.py": {TEXT}}, "new.py reaches the gateway directly"),
        (
            {"old.py": {"imports keys", CONNECTION}},
            "old.py reaches the gateway directly",
        ),
        ({}, "old.py no longer does this"),
    ],
)
def test_gwf_08_the_ratchet_fails_on_a_new_offence_and_a_finished_file(found, expected):
    listed = {"old.py": ({KEYS}, {"imports keys"})}
    assert any(
        problem.startswith(expected) for problem in ratchet_problems(found, listed)
    )


@pytest.mark.parametrize(
    ("source", "package"),
    [
        ("from integrations.gateway.agentgateway import keys", ""),
        ("from integrations.gateway.agentgateway.keys import save", ""),
        ("import integrations.gateway.agentgateway.adapter", ""),
        ("from integrations.gateway import agentgateway", ""),
        ("from integrations.gateway.key_files import KEY_NAME", ""),
        ("from integrations.gateway.key_files import repair_permissions as fix", ""),
        ("from integrations.gateway import key_files", ""),
        ("import integrations.gateway.key_files as names", ""),
        ("from .key_files import KEY_NAME", "integrations.gateway"),
        ("from .agentgateway import adapter", "integrations.gateway"),
        ("import_module('integrations.gateway.agentgateway.copies')", ""),
        ("URL = 'http://gateway:4000'", ""),
        ("opener.open('http://127.0.0.1:15000/config_dump')", ""),
        ("PATH = '/api/config/resources/llm.model'", ""),
        ("url = f'{base}/v1/chat/completions'", ""),
        ("os.environ.get('GATEWAY_URL')", ""),
        ("self.gateway.request(path)", ""),
        ("MODEL_GATEWAY.resources()", ""),
        ("address = installation.gateway.base_url", ""),
        ("self.facade.request('/api/new-prices')", ""),
        ("mgmt.facade.resources()", ""),
        ("as_gateway(connection).request(path)", ""),
        ("configured_gateway().request(path)", ""),
        ("selection.as_gateway(connection).models()", ""),
        ("self.facade._request(path)", ""),
        ("selection._agentgateway()", ""),
        ("from integrations.gateway.selection import _agentgateway", ""),
    ],
)
def test_gwf_08_an_offending_source_is_found(source, package):
    assert offences(source, package)


@pytest.mark.parametrize(
    "source",
    [
        "from integrations.gateway.selection import as_gateway",
        "as_gateway(MODEL_GATEWAY).list_model_definitions()",
        "self.facade.call_model(body, timeout=30)",
        "request.resources()",
        '''def f():\n    """Reads /v1/models on the gateway."""''',
    ],
)
def test_gwf_08_facade_use_and_prose_are_not_offences(source):
    assert not offences(source)


# Every case in the catalog has a check.
def test_every_gateway_facade_case_has_a_check():
    folder = REPO / "tests" / "unit"
    cases = (folder / "gateway-facade-cases.md").read_text()
    tests = "".join(
        (folder / name).read_text()
        for name in ("test_gateway_facade.py", "test_gateway_bytes.py")
    )
    assert set(re.findall(r"^\| (GWF-\d\d) \|", cases, re.MULTILINE)) == {
        "GWF-" + number
        for number in re.findall(r"^def test_gwf_(\d\d)_", tests, re.MULTILINE)
    }
