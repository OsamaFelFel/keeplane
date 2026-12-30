"""The files that try a release in a codespace, read as text.

Cases CSP-01 to CSP-06: codespaces-test-install-cases.md.
"""

import importlib.util
import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
FOLDER = ROOT / ".devcontainer"
CONFIG = json.loads((FOLDER / "devcontainer.json").read_text())
TOOLS = (FOLDER / "install-tools.sh").read_text()
WORKFLOW = (ROOT / ".github/workflows/kubernetes-live.yml").read_text()
DIGEST = r"@sha256:[0-9a-f]{64}"

_spec = importlib.util.spec_from_file_location("keeplane_codespace", FOLDER / "keeplane.py")
keeplane = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(keeplane)


def pinned(name):
    """The one value the kind jobs give a setting."""
    values = set(re.findall(rf"(?m)^\s+{name}:\s+(\S+)$", WORKFLOW))
    assert len(values) == 1, name
    return values.pop()


# CSP-01
def test_the_container_is_pinned():
    assert re.fullmatch(r"mcr\.microsoft\.com/devcontainers/base:[\w.-]+" + DIGEST, CONFIG["image"])
    assert all(re.search(DIGEST + "$", feature) for feature in CONFIG["features"])
    assert any("docker-in-docker" in feature for feature in CONFIG["features"])
    assert CONFIG["hostRequirements"] == {"cpus": 4, "memory": "16gb"}
    assert CONFIG["runArgs"] == ["--tmpfs", "/run"]
    assert CONFIG["postCreateCommand"] == "bash .devcontainer/install-tools.sh"
    for install in ("python3 .devcontainer", "kind create", "helm install", "helm upgrade"):
        assert install not in TOOLS


# CSP-02
def test_only_one_private_port_is_forwarded():
    assert CONFIG["forwardPorts"] == [keeplane.PORT]
    assert list(CONFIG["portsAttributes"]) == [str(keeplane.PORT)]
    # Whole value: a visibility, or any other setting, is a change.
    assert CONFIG["portsAttributes"] == {
        "3000": {"label": "Keeplane", "onAutoForward": "notify"}
    }
    assert "visibility" not in json.dumps(CONFIG).lower()
    assert CONFIG["otherPortsAttributes"] == {"onAutoForward": "ignore"}
    assert "public" not in json.dumps(CONFIG).lower()
    cluster = (FOLDER / "cluster.yaml").read_text()
    assert re.findall(r"hostPort: (\d+)", cluster) == [str(keeplane.PORT)]
    assert re.findall(r"listenAddress: (\S+)", cluster) == ["127.0.0.1"]


# CSP-06
def test_nothing_else_runs_or_is_asked_for():
    # No other create or start command, no Codespaces secret, no prebuild
    # setting: each would need a key that is not listed here.
    assert set(CONFIG) == {
        "name", "image", "features", "runArgs", "hostRequirements", "forwardPorts",
        "portsAttributes", "otherPortsAttributes", "postCreateCommand",
    }
    assert CONFIG["postCreateCommand"] == "bash .devcontainer/install-tools.sh"


# CSP-03
@pytest.mark.parametrize(
    "name",
    ["KIND_VERSION", "KIND_SHA256", "KUBECTL_VERSION", "KUBECTL_SHA256",
     "HELM_VERSION", "HELM_SHA256"],
)
def test_tools_are_those_of_the_kind_jobs(name):
    assert re.findall(rf"(?m)^{name}=(\S+)$", TOOLS) == [pinned(name)]


def test_the_node_image_and_the_downloads():
    assert keeplane.NODE_IMAGE == pinned("KIND_NODE_IMAGE")
    assert "--retry 5 --retry-delay 5 --retry-all-errors" in TOOLS
    assert 'echo "$3  $1" | sha256sum --check' in TOOLS
    assert TOOLS.count("curl ") == 1
    for tool in ("KIND", "KUBECTL", "HELM"):
        assert re.search(rf'(?m)^fetch \S+ "https://\S+" "\${tool}_SHA256"$', TOOLS), tool


# CSP-04
def test_the_forwarded_address():
    environment = {
        "CODESPACE_NAME": "fuzzy-space-Ab12",
        "GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN": "app.github.dev",
    }
    assert keeplane.public_origin(environment) == "https://fuzzy-space-ab12-3000.app.github.dev"
    for wrong in ({}, {**environment, "CODESPACE_NAME": "a/b"},
                  {**environment, "GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN": "x y"}):
        with pytest.raises(SystemExit):
            keeplane.public_origin(wrong)


# CSP-05
def test_no_secret_value_is_in_the_folder():
    value = re.compile(r"(?i)(password|secret|token|key)\w*[\"']?\s*[:=]\s*[\"']?[A-Za-z0-9+/_-]{32,}")
    for path in FOLDER.iterdir():
        if path.is_file():
            text = path.read_text()
            assert not value.search(text), path.name
            assert "PRIVATE KEY" not in text, path.name
