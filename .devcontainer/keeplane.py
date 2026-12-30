#!/usr/bin/env python3
"""Run a released Keeplane on a small cluster inside a codespace, for testing.

    python3 .devcontainer/keeplane.py                   # the newest release
    python3 .devcontainer/keeplane.py --version 0.2.0
    python3 .devcontainer/keeplane.py --remove

The first run makes a one-node kind cluster and installs the published chart
with values.yaml, the Secrets and the test databases, using the steps of
deploy/local/kind_protected.py. A later run starts the same cluster again, with
its accounts and settings. Passwords and keys are made here, kept in mode 0600
files in ~/.keeplane-test and in the cluster, and never printed.
See docs/guide/codespaces.md.
"""

import argparse
import http.client
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HERE = ROOT / ".devcontainer"
CHART = "oci://ghcr.io/osamafelfel/charts/keeplane"
NODE_IMAGE = (
    "kindest/node:v1.37.0"
    "@sha256:a1ed56cfb0e7b93589bdf97c8cd566405a265939e3620fc4f5de89adff580ae5"
)
NAMESPACE = "keeplane"
# cluster.yaml publishes the app here, and devcontainer.json forwards it.
PORT = 3000
STATE = Path.home() / ".keeplane-test"
VERSION = re.compile(r"\d+\.\d+\.\d+(?:-[0-9A-Za-z.]+)?")

_spec = importlib.util.spec_from_file_location(
    "kind_protected", ROOT / "deploy/local/kind_protected.py"
)
kind_protected = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(kind_protected)
kind_protected.NAMESPACE = NAMESPACE


def say(text):
    print(text, flush=True)


def public_origin(environment):
    """The address the codespace forwards the app's port to."""
    name = environment.get("CODESPACE_NAME", "")
    domain = environment.get("GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN", "")
    if not re.fullmatch(r"[A-Za-z0-9-]+", name) or not re.fullmatch(
        r"[a-z0-9.-]+", domain
    ):
        raise SystemExit("Run this in the terminal of a GitHub codespace.")
    return f"https://{name}-{PORT}.{domain}".lower()


def run(*command, timeout=600, check=True):
    result = subprocess.run(command, capture_output=True, timeout=timeout, check=False)
    if check and result.returncode:
        # These commands are given no password or key.
        lines = result.stderr.decode(errors="replace").strip().splitlines()
        raise SystemExit(f"{command[0]} {command[1]} failed:\n" + "\n".join(lines[-15:]))
    return result


def wait_for_docker():
    for _ in range(60):
        if run("docker", "info", check=False).returncode == 0:
            return
        time.sleep(2)
    raise SystemExit("Docker is not running. Stop the codespace, start it and retry.")


def release_version(wanted):
    """The release to install; without a version Helm picks the newest."""
    option = ("--version", wanted) if wanted else ()
    shown = run("helm", "show", "chart", CHART, *option).stdout.decode()
    found = re.search(r"(?m)^version: *[\"']?([^\"'\s]+)", shown)
    if not found:
        raise SystemExit("The published chart names no version.")
    return found.group(1)


class CodespaceInstaller(kind_protected.Installer):
    # A codespace can be used for longer than the local trial's 30 days.
    certificate_days = "825"

    def __init__(self, origin, version):
        super().__init__(str(STATE / "kubeconfig"), STATE / "runtime", "helm")
        self.origin, self.version = origin, version

    def chart(self):
        settings = ["--set", "app.postgres.publicOrigin=" + self.origin]
        no_ipv6 = run(
            "docker", "exec", kind_protected.NODE,
            "test", "-e", "/proc/net/if_inet6", check=False,
        ).returncode  # fmt: skip
        if no_ipv6:
            # "A gateway copy that exits at start on a host without IPv6".
            entry = "agentgateway-standalone.extraEnv[3]."
            settings += ["--set-string", entry + "name=IPV6_ENABLED"]
            settings += ["--set-string", entry + "value=false"]
        self.run(
            self.helm, "upgrade", "--install", kind_protected.RELEASE, CHART,
            "--version", self.version, "--kubeconfig", self.kubeconfig,
            "--namespace", NAMESPACE, "-f", str(HERE / "values.yaml"), *settings,
            "--wait", "--timeout", "900s", timeout=960,
        )  # fmt: skip

    def install(self):
        self.own_cluster()
        self.credentials()
        self.certificates()
        self.fresh_namespace()
        say("Starting the databases...")
        self.release_fixtures()
        for deployment in ("db", "postgres"):
            self.kube(
                "rollout", "status", f"deployment/{deployment}", "--timeout=600s",
                timeout=620,
            )  # fmt: skip
        self.roles()
        say(f"Installing Keeplane {self.version}...")
        self.chart()


def wait_ready(seconds=600, times=1):
    """Whether Keeplane answers its health check, so many times in a row."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    deadline = time.monotonic() + seconds
    answered = 0
    while time.monotonic() < deadline:
        try:
            url = f"http://127.0.0.1:{PORT}/health/ready"
            with opener.open(url, timeout=10) as response:
                answered = answered + 1 if response.status == 200 else 0
        except (http.client.HTTPException, OSError):
            answered = 0
        if answered >= times:
            return True
        time.sleep(3)
    return False


def installed():
    """What a finished install recorded, or None."""
    try:
        return json.loads((STATE / "installed.json").read_text())
    except (OSError, ValueError):
        return None


def cluster_exists():
    names = run("kind", "get", "clusters").stdout.decode().split()
    return kind_protected.CLUSTER in names


def remove():
    if cluster_exists():
        run("kind", "delete", "cluster", "--name", kind_protected.CLUSTER)
    shutil.rmtree(STATE, ignore_errors=True)


def start_node():
    """Start the stopped cluster, or say at once that it can't be started."""
    node = kind_protected.NODE
    # "docker start" does nothing when the node already runs, and Docker can
    # list a node as running when nothing of it runs: "exec" tells them apart.
    if (
        run("docker", "start", node, check=False).returncode
        or run("docker", "exec", node, "true", check=False).returncode
    ):
        raise SystemExit(
            "The cluster could not be started again. Run this with --remove, then "
            "again (accounts and settings are lost)."
        )


def ready_message(record):
    password = STATE / "runtime" / "first-admin-password"
    say(
        f"\nKeeplane {record['version']} is ready.\n\n"
        f"Open it: in the Ports tab, on the row 'Keeplane' (port {PORT}), choose "
        f"the globe. The address is\n  {record['origin']}\n\n"
        "Sign in the first time as first-admin. To see the password, run\n"
        f"  cat {password}\n"
    )


def install(wanted, origin):
    record = installed()
    exists = cluster_exists()
    if record and exists:
        if wanted and wanted != record["version"]:
            raise SystemExit(
                f"Keeplane {record['version']} is installed. To test {wanted}, run "
                "this with --remove first (accounts and settings are deleted)."
            )
        say(f"Starting the installed Keeplane {record['version']} again...")
        start_node()
        # Just after a start, pods can still restart while the cluster
        # comes up: wait for half a minute of answers.
        if not wait_ready(times=10):
            raise SystemExit(
                "Keeplane did not become ready. Run this with --remove, then again."
            )
        ready_message(record)
        return
    if exists or STATE.exists():
        say("Clearing an install that did not finish...")
        remove()
    version = release_version(wanted)
    STATE.mkdir(mode=0o700)
    kind_protected.prepare_runtime(STATE / "runtime")
    # Made for the local trial's fixture provider, which is not installed here.
    (STATE / "runtime" / "cloud-provider-key").unlink()
    say("Creating the cluster...")
    run(
        "kind", "create", "cluster", "--name", kind_protected.CLUSTER,
        "--config", str(HERE / "cluster.yaml"), "--image", NODE_IMAGE,
        "--kubeconfig", str(STATE / "kubeconfig"), "--wait", "300s", timeout=900,
    )  # fmt: skip
    CodespaceInstaller(origin, version).install()
    if not wait_ready():
        raise SystemExit("Keeplane was installed but did not become ready.")
    record = {"version": version, "origin": origin}
    (STATE / "installed.json").write_text(json.dumps(record))
    ready_message(record)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--version", help="a released version; the newest by default")
    parser.add_argument("--remove", action="store_true", help="delete everything")
    arguments = parser.parse_args(argv)
    if arguments.version and not VERSION.fullmatch(arguments.version):
        parser.error("--version takes a version such as 0.2.0")
    origin = public_origin(os.environ)
    wait_for_docker()
    if arguments.remove:
        remove()
        run("docker", "image", "rm", NODE_IMAGE, check=False)
        say("Removed the cluster, its data and the passwords.")
    else:
        install(arguments.version, origin)
    return 0


if __name__ == "__main__":
    sys.exit(main())
