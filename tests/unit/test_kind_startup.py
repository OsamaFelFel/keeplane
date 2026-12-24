"""Run the real shell launcher with isolated commands; never start a cluster."""

import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.parametrize(
    ("missing", "node_version", "docker_ready", "message", "calls"),
    [
        ("custom-helm", "v22.12.0", True, "Missing tool: custom-helm", []),
        (None, "v22.11.0", True, "Node.js 22.12 or newer is required", ["node"]),
        (None, "invalid-version", True, "Node.js 22.12 or newer is required", ["node"]),
        (None, "v22.12.0", False, "Docker is unavailable", ["node", "docker"]),
        (None, "v24.0.0", True, "Missing models/", ["node", "docker"]),
    ],
    ids=["missing-helm", "old-node", "invalid-node", "stopped-docker", "prerequisites-pass"],
)
def test_kind_startup_checks_prerequisites_before_model_or_state_work(
    tmp_path, missing, node_version, docker_ready, message, calls
):
    root = tmp_path / "repo"
    launcher = root / "deploy/local/kind-up.sh"
    launcher.parent.mkdir(parents=True)
    source = Path(__file__).resolve().parents[2] / "deploy/local/kind-up.sh"
    runtime = tmp_path / "runtime"
    launcher.write_text(source.read_text())
    shutil.copy(source.parent / "runtime_folder.py", launcher.parent)
    commands = tmp_path / "bin"
    commands.mkdir()
    (commands / "dirname").symlink_to(shutil.which("dirname"))
    (commands / "python3").symlink_to(sys.executable)
    log = tmp_path / "commands.txt"
    for name in ("node", "npm", "docker", "kind", "kubectl", "custom-helm", "rg", "shasum", "openssl"):
        if name == missing:
            continue
        script = commands / name
        content = '#!/bin/sh\nprintf "%s\\n" ' + shlex.quote(name) + ' >> "$KEEPLANE_CHECK_CALLS"\n'
        if name == "node":
            content += 'printf "%s\\n" ' + shlex.quote(node_version) + "\n"
        elif name == "docker" and docker_ready:
            content += "exit 0\n"
        else:
            content += "exit 1\n"
        script.write_text(content)
        script.chmod(0o755)
    result = subprocess.run(
        ["/bin/sh", str(launcher)],
        check=False, cwd=tmp_path, capture_output=True, text=True, timeout=30,
        env={**os.environ, "PATH": str(commands), "KEEPLANE_HELM_BIN": "custom-helm",
             "KEEPLANE_CHECK_CALLS": str(log), "KEEPLANE_RUNTIME_DIR": str(runtime),
             "KEEPLANE_KUBECONFIG": str(tmp_path / "kubeconfig")},
    )
    assert result.returncode == 1
    assert message in result.stderr
    assert "Traceback" not in result.stderr
    if message != "Missing models/":
        assert "Missing models/" not in result.stderr
    assert (log.read_text().splitlines() if log.exists() else []) == calls
    assert not runtime.exists()
    assert sorted(str(path.relative_to(root)) for path in root.rglob("*") if path.is_file()) == [
        "deploy/local/kind-up.sh", "deploy/local/runtime_folder.py",
    ]


def run_launcher_without_qwen(tmp_path, qwen):
    """Pass the prerequisites with stubs; stop at the first dependency build."""
    root = tmp_path / "repo"
    launcher = root / "deploy/local/kind-up.sh"
    launcher.parent.mkdir(parents=True)
    source = Path(__file__).resolve().parents[2] / "deploy/local/kind-up.sh"
    launcher.write_text(source.read_text())
    shutil.copy(source.parent / "runtime_folder.py", launcher.parent)
    commands = tmp_path / "bin"
    commands.mkdir()
    for tool in ("dirname", "mkdir", "chmod"):
        (commands / tool).symlink_to(shutil.which(tool))
    (commands / "python3").symlink_to(sys.executable)
    log = tmp_path / "commands.txt"
    for name in ("node", "npm", "docker", "kind", "kubectl", "helm", "shasum", "openssl"):
        content = '#!/bin/sh\nprintf "%s\\n" ' + shlex.quote(name) + ' >> "$KEEPLANE_CHECK_CALLS"\n'
        content += {"node": 'printf "v22.12.0\\n"\n', "docker": "exit 0\n"}.get(name, "exit 1\n")
        (commands / name).write_text(content)
        (commands / name).chmod(0o755)
    runtime = tmp_path / "runtime"
    result = subprocess.run(
        ["/bin/sh", str(launcher)],
        check=False, cwd=tmp_path, capture_output=True, text=True, timeout=30,
        env={**os.environ, "PATH": str(commands), "KEEPLANE_CHECK_CALLS": str(log),
             "KEEPLANE_RUNTIME_DIR": str(runtime), "KEEPLANE_KIND_QWEN": qwen,
             "KEEPLANE_KUBECONFIG": str(tmp_path / "kubeconfig")},
    )
    return result, runtime, log


def test_kind_startup_without_qwen_skips_the_model_file_and_uses_the_runtime_folder(tmp_path):
    result, runtime, log = run_launcher_without_qwen(tmp_path, "off")
    assert result.returncode != 0
    assert "Missing models/" not in result.stderr
    assert "Traceback" not in result.stderr
    # Credentials go to KEEPLANE_RUNTIME_DIR, then setup stops at the UI build.
    assert (runtime / "first-admin-password").is_file()
    assert oct(runtime.stat().st_mode & 0o777) == "0o700"
    assert log.read_text().splitlines() == ["node", "docker"]
    assert not (tmp_path / "kubeconfig").exists()


def test_kind_startup_refuses_an_unknown_qwen_setting_before_state_work(tmp_path):
    result, runtime, _ = run_launcher_without_qwen(tmp_path, "maybe")
    assert result.returncode == 1
    assert "KEEPLANE_KIND_QWEN must be on or off." in result.stderr
    assert not runtime.exists()


def test_kind_startup_refuses_a_linked_runtime_folder(tmp_path):
    (tmp_path / "elsewhere").mkdir(mode=0o700)
    (tmp_path / "runtime").symlink_to(tmp_path / "elsewhere")
    result, _, log = run_launcher_without_qwen(tmp_path, "off")
    assert result.returncode == 1
    assert "symbolic link" in result.stderr and "Traceback" not in result.stderr
    assert list((tmp_path / "elsewhere").iterdir()) == []
    assert log.read_text().splitlines() == ["node", "docker"]


def test_kind_startup_makes_its_secret_files_private_from_the_start(
    tmp_path, monkeypatch
):
    # With later mode changes turned off and an open umask, only the mode a
    # file is made with is left to see.
    hook = tmp_path / "hook"
    hook.mkdir()
    (hook / "sitecustomize.py").write_text(
        "import os, pathlib\n"
        "os.chmod = pathlib.Path.chmod = lambda *args, **kwargs: None\n"
    )
    monkeypatch.setenv("PYTHONPATH", str(hook))
    previous = os.umask(0)
    try:
        _, runtime, _ = run_launcher_without_qwen(tmp_path, "off")
    finally:
        os.umask(previous)
    modes = {path.name: path.stat().st_mode & 0o777 for path in runtime.iterdir()}
    assert "first-admin-password" in modes and "cloud-provider-key" in modes
    assert set(modes.values()) == {0o600}


def test_kind_startup_keeps_its_kubeconfig_in_the_runtime_folder():
    script = (Path(__file__).resolve().parents[2] / "deploy/local/kind-up.sh").read_text()
    assert "KUBECONFIG_PATH=${KEEPLANE_KUBECONFIG:-$RUNTIME_DIR/kind-kubeconfig}" in script
    assert "The kubeconfig an earlier run left at %s is not used." in script
    for command in ("kind export kubeconfig", "kind create cluster"):
        assert "(umask 077 && " + command in script


@pytest.mark.parametrize("named", ["a link", "open to others", "another user's"])
def test_kind_startup_refuses_a_named_kubeconfig_others_can_reach(
    tmp_path, monkeypatch, named
):
    path = tmp_path / "kubeconfig"
    path.write_text("kept")
    path.chmod(0o640 if named == "open to others" else 0o600)
    if named == "a link":
        path.rename(tmp_path / "target")
        path.symlink_to(tmp_path / "target")
    if named == "another user's":
        hook = tmp_path / "hook"
        hook.mkdir()
        (hook / "sitecustomize.py").write_text(
            "import os\n"
            "_lstat = os.lstat\n"
            "def lstat(path, *a, **k):\n"
            "    info = _lstat(path, *a, **k)\n"
            f"    if os.fspath(path) == {str(path)!r}:\n"
            "        fields = list(info)\n"
            "        fields[4] = info.st_uid + 1\n"
            "        return os.stat_result(fields)\n"
            "    return info\n"
            "os.lstat = lstat\n"
        )
        monkeypatch.setenv("PYTHONPATH", str(hook))
    result, _, log = run_launcher_without_qwen(tmp_path, "off")
    assert result.returncode == 1
    assert "must be a file of your own" in result.stderr
    assert "Traceback" not in result.stderr
    assert path.read_text() == "kept"
    assert log.read_text().splitlines() == ["node", "docker"]


def test_kind_startup_accepts_a_named_private_kubeconfig(tmp_path):
    (tmp_path / "kubeconfig").write_text("kept")
    (tmp_path / "kubeconfig").chmod(0o600)
    result, runtime, _ = run_launcher_without_qwen(tmp_path, "off")
    assert "must be a file of your own" not in result.stderr
    assert (runtime / "first-admin-password").is_file()
