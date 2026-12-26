"""The protected kind release's setup: cases KPS-01 to KPS-06, KPS-08 and KPS-12.

See kind-protected-setup-cases.md. KPS-01 to KPS-05 check
deploy/local/kind_protected.py's own steps and KPS-06 the launcher's settings
check. KPS-07, the rendered release, is in
tests/integration/test_kind_protected_values.py.
"""

import importlib.util
import os
import re
import shutil
import subprocess
import sys
import threading
import urllib.error
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location(
    "kind_protected", ROOT / "deploy/local/kind_protected.py"
)
setup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(setup)

# kind's default cluster DNS settings (kindest/node v1.37.0).
KIND_COREFILE = """.:53 {
    errors
    health {
       lameduck 5s
    }
    ready
    kubernetes cluster.local in-addr.arpa ip6.arpa {
       pods insecure
       fallthrough in-addr.arpa ip6.arpa
       ttl 30
    }
    prometheus :9153
    forward . /etc/resolv.conf {
       max_concurrent 1000
    }
    cache 30
    loop
    reload
    loadbalance
}
"""
PASSWORDS = {
    "app": "a" * 43,
    "migration": "m" * 43,
    "enroller": "e" * 43,
    "status-0": "s" * 43,
    "status-1": "t" * 43,
}


def test_kps_01_the_provider_name_points_to_the_fixture_once():
    changed = setup.with_provider_host(KIND_COREFILE, "10.96.0.50")
    assert "        10.96.0.50 api.openai.com\n        fallthrough\n    }" in changed
    # Right after `ready`, and everything else is kept as it was.
    assert (
        changed.index("ready") < changed.index("hosts {") < changed.index("kubernetes")
    )
    assert (
        changed.replace(
            changed[
                changed.index("    " + setup.MARK) : changed.index(
                    "    }\n    kubernetes"
                )
                + 6
            ],
            "",
        )
        == KIND_COREFILE
    )
    # A later start replaces the entry instead of adding a second one.
    again = setup.with_provider_host(changed, "10.96.0.51")
    assert again.count("hosts {") == 1
    assert "10.96.0.51 api.openai.com" in again and "10.96.0.50" not in again


@pytest.mark.parametrize(
    ("corefile", "address", "problem"),
    [
        (KIND_COREFILE.replace("    ready\n", "    ready\n    hosts {\n    }\n"),
         "10.96.0.50", "already has a hosts block"),
        (KIND_COREFILE.replace("    ready\n", ""), "10.96.0.50", "not kind's defaults"),
        (KIND_COREFILE, "", "no cluster address"),
        (KIND_COREFILE, "cloud-provider", "no cluster address"),
    ],
    ids=["installer-hosts", "not-kind", "no-address", "a-name"],
)  # fmt: skip
def test_kps_02_other_dns_settings_are_left_alone(corefile, address, problem):
    with pytest.raises(ValueError, match=problem):
        setup.with_provider_host(corefile, address)


def test_kps_03_the_roles_follow_the_roles_guide():
    sql = setup.roles_sql(PASSWORDS)
    created = re.findall(
        r"CREATE ROLE (\w+) LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT", sql
    )
    assert created == [
        "keeplane_migrate", "keeplane_app", "keeplane_enroller",
        "keeplane_status_0", "keeplane_status_1",
    ]  # fmt: skip
    # The enroller and each status role are read-only by default.
    assert re.findall(r"ALTER ROLE (\w+) SET default_transaction_read_only = on;", sql) == [
        "keeplane_enroller", "keeplane_status_0", "keeplane_status_1",
    ]  # fmt: skip
    assert "CREATE DATABASE keeplane OWNER keeplane_migrate;" in sql
    assert (
        "GRANT CONNECT ON DATABASE keeplane TO keeplane_app, keeplane_enroller, "
        "keeplane_status_0, keeplane_status_1;" in sql
    )
    for unsafe in ("SUPERUSER ", "BYPASSRLS", " CREATEROLE", "GRANT keeplane_"):
        assert unsafe not in sql.replace("NOSUPERUSER", "").replace("NOCREATEROLE", "")
    # Only the app role gets table access; the migration Job sets the rest.
    assert "TO keeplane_app;" in setup.SCHEMA_SQL
    assert "keeplane_enroller" not in setup.SCHEMA_SQL
    # The status roles match the chart values, one per gateway copy.
    assert setup.STATUS_ROLES == ("keeplane_status_0", "keeplane_status_1")


def test_kps_04_a_password_that_could_change_the_sql_is_refused():
    with pytest.raises(ValueError, match="URL-safe"):
        setup.roles_sql({**PASSWORDS, "app": "x' SUPERUSER; --" + "a" * 32})


def test_kps_05_the_public_name_must_point_to_this_computer():
    assert setup.resolves_here("localhost")
    assert not setup.resolves_here("keeplane-unknown.invalid")
    assert "127.0.0.1 keeplane.kind.test" in setup.HOSTS_MISSING


def launcher(tmp_path, protected):
    """Run kind-up.sh with stub tools, stopping before any build or cluster work."""
    root = tmp_path / "repo"
    (root / "deploy/local").mkdir(parents=True)
    for name in ("kind-up.sh", "kind_protected.py", "runtime_folder.py"):
        shutil.copy(ROOT / "deploy/local" / name, root / "deploy/local" / name)
    commands = tmp_path / "bin"
    commands.mkdir()
    for tool in ("dirname", "mkdir", "chmod"):
        (commands / tool).symlink_to(shutil.which(tool))
    (commands / "python3").symlink_to(sys.executable)
    for name in (
        "node",
        "npm",
        "docker",
        "kind",
        "kubectl",
        "helm",
        "shasum",
        "openssl",
    ):
        content = {"node": 'printf "v22.12.0\\n"\n', "docker": "exit 0\n"}.get(
            name, "exit 1\n"
        )
        (commands / name).write_text("#!/bin/sh\n" + content)
        (commands / name).chmod(0o755)
    runtime = tmp_path / "runtime"
    result = subprocess.run(
        ["/bin/sh", str(root / "deploy/local/kind-up.sh")],
        check=False, cwd=tmp_path, capture_output=True, text=True, timeout=30,
        env={**os.environ, "PATH": str(commands), "KEEPLANE_RUNTIME_DIR": str(runtime),
             "KEEPLANE_KIND_QWEN": "off", "KEEPLANE_KIND_PROTECTED": protected,
             "KEEPLANE_KUBECONFIG": str(tmp_path / "kubeconfig")},
    )  # fmt: skip
    return result, runtime


@pytest.mark.parametrize(
    ("protected", "message"),
    [
        ("maybe", "KEEPLANE_KIND_PROTECTED must be on or off."),
        # The sandbox has no /etc/hosts line for the public name.
        ("on", "127.0.0.1 keeplane.kind.test"),
    ],
)
def test_kps_06_the_launcher_checks_the_protected_setting_before_state_work(
    tmp_path, protected, message
):
    if protected == "on" and setup.resolves_here():
        pytest.skip("keeplane.kind.test points to this computer here")
    result, runtime = launcher(tmp_path, protected)
    assert result.returncode == 1
    assert message in result.stderr
    assert "Traceback" not in result.stderr
    assert not runtime.exists()


def test_kps_08_only_the_local_kind_cluster_is_changed(tmp_path, monkeypatch):
    assert setup.context_refusal("kind-keeplane") is None
    for other in ("prod-eu", "kind-keeplane-isolated", "kind-keeplane-netpol", ""):
        assert "Refusing Kubernetes context" in setup.context_refusal(other)
    # install() stops at the context check: no credential, build or kubectl change.
    calls = []

    def run(*command, **options):
        calls.append(command)
        return subprocess.CompletedProcess(command, 0, b"prod-eu\n", b"")

    installer = setup.Installer(
        str(tmp_path / "kubeconfig"), tmp_path / "runtime", "helm"
    )
    monkeypatch.setattr(installer, "run", run)
    with pytest.raises(SystemExit, match="Refusing Kubernetes context 'prod-eu'"):
        installer.install()
    assert calls == [
        (
            "kubectl",
            "--kubeconfig",
            str(tmp_path / "kubeconfig"),
            "config",
            "current-context",
        )
    ]
    assert not (tmp_path / "runtime").exists()


isolated_spec = importlib.util.spec_from_file_location(
    "isolated_protected", ROOT / "tests/fixtures/isolated-network/protected.py"
)
isolated = importlib.util.module_from_spec(isolated_spec)
isolated_spec.loader.exec_module(isolated)


def test_kps_09_the_isolated_run_reuses_the_steps_on_its_own_cluster(
    tmp_path, monkeypatch
):
    installer = isolated.IsolatedInstaller(
        str(tmp_path / "kubeconfig"), tmp_path / "runtime", "helm", ""
    )
    # Only the isolated run's cluster is accepted, and the local one is refused.
    assert setup.context_refusal("kind-keeplane-isolated", installer.context) is None
    for other in ("kind-keeplane", "prod-eu", ""):
        assert "Refusing Kubernetes context" in setup.context_refusal(
            other, installer.context
        )
    calls = []

    def run(*command, **options):
        calls.append(command)
        return subprocess.CompletedProcess(command, 0, b"kind-keeplane\n", b"")

    monkeypatch.setattr(installer, "run", run)
    with pytest.raises(SystemExit, match="Refusing Kubernetes context 'kind-keeplane'"):
        installer.install()
    assert [command[3:] for command in calls] == [("config", "current-context")]
    assert not (tmp_path / "runtime").exists()
    # The app image must be the internal registry's, by digest.
    digest = "sha256:" + "a" * 64
    assert (
        isolated.image_refusal(f"172.30.0.200:5000/keeplane/protected@{digest}") is None
    )
    for image in (
        "",
        "172.30.0.200:5000/keeplane/protected:latest",
        f"docker.io/library/keeplane-protected@{digest}",
        f"172.30.0.200:5000/keeplane/protected@{digest} --set x=y",
    ):
        assert "internal registry by digest" in isolated.image_refusal(image)
    # The provider is the runner outside the cluster, by its address on the
    # network; the address and both values files are the isolated run's.
    assert installer.provider_address() == "172.30.0.1"
    assert installer.public_url == "https://keeplane-protected.isolated.test"
    assert installer.values == (
        "deploy/local/protected-values.yaml",
        "tests/fixtures/isolated-network/protected-values.yaml",
    )
    assert set(isolated.CERTIFICATES) == {"db", "public", "provider"}
    assert isolated.CERTIFICATES["provider"] == ("DNS:api.openai.com", "IP:172.30.0.1")
    # No provider runs in the namespace: only the CA the release trusts is made.
    made = []
    installer.tls = {"ca.pem": b"CA"}
    monkeypatch.setattr(installer, "configmap", lambda *a: made.append(("cm", *a)))
    monkeypatch.setattr(installer, "secret", lambda *a, **k: made.append(("s", *a)))
    monkeypatch.setattr(installer, "kube", lambda *a, **k: made.append(("kube", *a)))
    installer.provider_fixture()
    assert made == [("cm", "cloud-provider-ca", {"ca.crt": "CA"})]


def test_kps_11_a_release_check_installs_from_a_registry(tmp_path, monkeypatch):
    runtime = tmp_path / "runtime"
    setup.prepare_runtime(runtime)
    names = {path.name for path in runtime.iterdir()}
    assert names == {
        "first-admin-password",
        "gateway-runtime-key",
        "gateway-admin-key",
        "gateway-runtime-key-hash",
        "gateway-admin-key-hash",
        "cloud-provider-key",
        "gateway-db-password",
    }
    assert all(path.stat().st_mode & 0o777 == 0o600 for path in runtime.iterdir())
    before = {path.name: path.read_text() for path in runtime.iterdir()}
    setup.prepare_runtime(runtime)
    assert before == {path.name: path.read_text() for path in runtime.iterdir()}
    # The gateway puts this file's text inside its database URL: no newline.
    password = (runtime / "gateway-db-password").read_bytes()
    assert password and password == password.strip()
    key = (runtime / "gateway-admin-key").read_text().strip()
    assert (runtime / "gateway-admin-key-hash").read_text().strip() == (
        "sha256:" + __import__("hashlib").sha256(key.encode()).hexdigest()
    )
    # The image is used by digest with no build; a tag is refused.
    installer = setup.Installer("kubeconfig", runtime, "helm")
    monkeypatch.setattr(installer, "run", lambda *a, **k: pytest.fail("built"))
    digest = "sha256:" + "a" * 64
    monkeypatch.setenv("KEEPLANE_KIND_APP_IMAGE", f"registry.test/keeplane@{digest}")
    installer.image()
    assert installer.pinned == f"registry.test/keeplane@{digest}"
    monkeypatch.setenv("KEEPLANE_KIND_APP_IMAGE", "registry.test/keeplane:0.1.0")
    with pytest.raises(SystemExit):
        installer.image()


@contextmanager
def outside(*statuses):
    """A local server that answers these statuses in turn, the last one for
    every later request. Yields its address and the requests it took."""
    asked = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            status = statuses[min(len(asked), len(statuses) - 1)]
            asked.append(self.path)
            self.send_response(status)
            self.send_header("Content-Length", "8")
            self.end_headers()
            self.wfile.write(b"manifest")

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/deploy.yaml", asked
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture
def waits(monkeypatch):
    """The waits between tries, recorded instead of slept."""
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    taken = []
    monkeypatch.setattr(setup.time, "sleep", taken.append)
    return taken


def test_kps_12_a_server_error_is_tried_again(waits):
    with outside(503, 503, 200) as (url, asked):
        assert setup.fetch(url, 100) == b"manifest"
    assert len(asked) == 3 and waits == [5, 5]


def test_kps_12_a_refusal_fails_at_once(waits):
    with outside(404) as (url, asked):
        with pytest.raises(urllib.error.HTTPError) as error:
            setup.fetch(url, 100)
    assert error.value.code == 404 and len(asked) == 1 and not waits


def test_kps_12_five_tries_then_the_error(waits):
    with outside(503) as (url, asked):
        with pytest.raises(urllib.error.HTTPError) as error:
            setup.fetch(url, 100)
    assert error.value.code == 503 and len(asked) == 5 and waits == [5] * 4
