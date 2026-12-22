"""The gateway behind one facade (ADR 038 decision 8).

Cases GWF-02 to GWF-08 in tests/unit/gateway-facade-cases.md; GWF-01 is in
test_gateway_bytes.py.
"""

import ast
import io
import json
import os
import re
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

REPO = Path(__file__).resolve().parents[2]
SERVER = REPO / "components" / "control-plane"
PACKAGE = SERVER / "integrations" / "gateway"


# GWF-02


def test_gwf_02_every_method_belongs_to_one_feature_and_is_documented():
    named = [name for methods in ROWS.values() for name in methods]
    assert sorted(named) == sorted(Gateway.__abstractmethods__)
    for name in named:
        assert getattr(Gateway, name).__doc__, name


def test_gwf_02_the_readme_table_matches_the_interface():
    table = {}
    for line in (PACKAGE / "README.md").read_text().splitlines():
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) == 2 and "`" in cells[1] and cells[0] != "Gateway feature":
            assert cells[0] not in table, cells[0]
            table[cells[0]] = tuple(re.findall(r"`(\w+)`", cells[1]))
    assert table == ROWS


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
            return store.served_models()
        if path == "api/runtime":
            return store.runtime_health()
        if path == "v1/chat/completions":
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
def gateway(request, monkeypatch):
    if request.param == "memory":
        return MemoryGateway()
    monkeypatch.setattr(adapter, "urlopen", AgentgatewayHttp())
    monkeypatch.setattr(keys.os, "fchown", lambda *args: None, raising=False)
    return strategy.configured({})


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
# Paths and addresses of the gateway's own routes.
GATEWAY_TEXT = re.compile(
    r"/api/config|/api/runtime|/config_dump|/internal/keeplane/applied"
    r"|/v1/models|/v1/chat/completions|gateway:4000|127\.0\.0\.1:(?:4000|15000)"
)
GATEWAY_SETTINGS = {"GATEWAY_URL", "GATEWAY_COPY_URLS"}
# What a connection offers beyond the facade.
TRANSPORT = {
    "request",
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


def offences(source, package=""):
    """How a server source reaches the gateway without the facade."""
    tree = ast.parse(source)
    found = set()
    if any(
        name == PRODUCT_PACKAGE or name.startswith(PRODUCT_PACKAGE + ".")
        for name in modules_imported(tree, package)
    ):
        found.add("imports the product's package")
    skipped = set(map(id, docstrings(tree)))
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if id(node) not in skipped and (
                GATEWAY_TEXT.search(node.value) or node.value in GATEWAY_SETTINGS
            ):
                found.add("names a gateway address or path")
        elif isinstance(node, ast.Attribute) and node.attr in TRANSPORT:
            owner = node.value
            name = getattr(owner, "attr", getattr(owner, "id", ""))
            if name.lower().endswith("gateway"):
                found.add("uses the gateway's connection")
    return found


def server_offences():
    result = {}
    for path in sorted(SERVER.rglob("*.py")):
        if path.is_relative_to(PACKAGE):
            continue
        name = path.relative_to(SERVER).as_posix()
        found = offences(path.read_text(), ".".join(Path(name).parts[:-1]))
        if found:
            result[name] = found
    return result


# The files still to move, each under the feature (ROWS) it reaches the gateway
# for. The list may only shrink: move a file behind the facade, then drop it.
KEYS = "Shared provider keys the gateway reads"
CONFIG = "Generated config"
ENTRY = "The entry check the gateway calls"
EXCHANGE = "The developer-key exchange the gateway calls"
READBACK = "Read-back of the applied config"
CHECKS = "Preflight and key checks of the gateway itself"
COPIES = "Gateway copies and guard status"
PUBLISHING = "Publishing a changed model definition, and reading how a model is served"
STILL_TO_MOVE = {
    "common/credential_check.py": {CHECKS},
    "gateway_publications/factory.py": {PUBLISHING},
    "gateway_publications/publication.py": {PUBLISHING},
    "model_registry/connection_models.py": {KEYS},
    "model_registry/connections.py": {KEYS},
    "model_registry/developer_keys.py": {EXCHANGE},
    "model_registry/guard_status.py": {COPIES},
    "model_registry/installed_runtime.py": {ENTRY, READBACK},
    "model_registry/key_cleanup.py": {KEYS},
    "model_registry/management/commands/configure_guard_status_access.py": {COPIES},
    "model_registry/model_enroller.py": {CONFIG, READBACK},
    "model_registry/provider_keys.py": {KEYS},
    "model_registry/registration.py": {KEYS},
    "model_registry/removal.py": {KEYS},
    "model_registry/resolved_keys.py": {EXCHANGE},
    "model_registry/runtime_installation.py": {CONFIG, READBACK},
    "prepare_enroller_files.py": {CONFIG},
}


def test_gwf_07_only_the_listed_files_reach_the_gateway_outside_the_package():
    found = server_offences()
    for name in NOT_THE_GATEWAY:
        # Still only the text, never the gateway's connection or package.
        assert found.pop(name) == {"names a gateway address or path"}, name
    new = sorted(set(found) - set(STILL_TO_MOVE))
    assert not new, (
        f"{new} reach the gateway directly: {[found[name] for name in new]}. "
        "Call the facade (integrations.gateway.selection.as_gateway) instead."
    )
    done = sorted(set(STILL_TO_MOVE) - set(found))
    assert not done, f"Drop {done} from STILL_TO_MOVE: nothing there to move"


def test_gwf_07_each_listed_file_names_a_feature():
    for name, features in STILL_TO_MOVE.items():
        assert features and features <= set(ROWS), name


@pytest.mark.parametrize(
    ("source", "package"),
    [
        ("from integrations.gateway.agentgateway import keys", ""),
        ("from integrations.gateway.agentgateway.keys import save", ""),
        ("import integrations.gateway.agentgateway.adapter", ""),
        ("from integrations.gateway import agentgateway", ""),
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
