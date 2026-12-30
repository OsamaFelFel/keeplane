"""Keeplane refuses to start a turn beside machine-wide runtime settings.

Cases: tests/unit/cli-runtime-settings-cases.md (MACH-01 to MACH-06).
"""

import os
import subprocess
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

from components.cli import coding, opencode_adapter
from tests.unit.test_cli_project_profile import code, connected, runtime  # noqa: F401

CONTENT = "synthetic-content-that-must-not-be-printed"


def places(monkeypatch, *paths):
    monkeypatch.setattr(opencode_adapter, "machine_settings_paths", lambda: paths)


def message(path):
    return opencode_adapter.MACHINE_SETTINGS_REFUSED.format(path=path)


def refused(path):
    with pytest.raises(opencode_adapter.MachineSettings) as error:
        opencode_adapter.refuse_machine_settings()
    assert str(error.value) == message(path) and CONTENT not in str(error.value)


# MACH-01 The paths are the runtime's own, per platform, whatever the environment says.
def test_mach_01_paths(monkeypatch):
    monkeypatch.setenv("USER", "someone-else")
    monkeypatch.setattr(opencode_adapter.sys, "platform", "linux")
    assert opencode_adapter.machine_settings_paths() == (Path("/etc/opencode"),)
    monkeypatch.setattr(opencode_adapter.sys, "platform", "darwin")
    monkeypatch.setattr(opencode_adapter.pwd, "getpwuid",
                        lambda uid: SimpleNamespace(pw_name="dev"))
    assert opencode_adapter.machine_settings_paths() == (
        Path("/Library/Application Support/opencode"),
        Path("/Library/Managed Preferences/dev/ai.opencode.managed.plist"),
        Path("/Library/Managed Preferences/unknown/ai.opencode.managed.plist"),
        Path("/Library/Managed Preferences/ai.opencode.managed.plist"),
    )


# MACH-02 Anything at any of the paths refuses: a folder, a file, a dangling link.
@pytest.mark.parametrize("index", [0, 1, 2])
@pytest.mark.parametrize("kind", ["folder", "file", "dangling link"])
def test_mach_02_present_refuses(tmp_path, monkeypatch, index, kind):
    paths = [tmp_path / name for name in ("folder", "user.plist", "all.plist")]
    places(monkeypatch, *paths)
    if kind == "folder":
        paths[index].mkdir()
        (paths[index] / "opencode.json").write_text(CONTENT)
    elif kind == "file":
        paths[index].write_text(CONTENT)
    else:
        paths[index].symlink_to(tmp_path / "nowhere")
    refused(paths[index])


# MACH-03 A path that can't be looked at counts as there.
def test_mach_03_unreadable_refuses(tmp_path, monkeypatch):
    def denied(path):
        raise PermissionError(13, "denied")

    places(monkeypatch, tmp_path / "locked")
    monkeypatch.setattr(opencode_adapter.os, "lstat", denied)
    refused(tmp_path / "locked")


# MACH-04 With none there, also below a file, the check passes.
def test_mach_04_none_goes_on(tmp_path, monkeypatch):
    (tmp_path / "file").write_text("x")
    places(monkeypatch, tmp_path / "missing", tmp_path / "file" / "below")
    opencode_adapter.refuse_machine_settings()


# MACH-05 The adapter starts no process.
def test_mach_05_adapter_starts_nothing(tmp_path, monkeypatch):
    places(monkeypatch, tmp_path)

    def started(*args, **kwargs):
        raise AssertionError("a process was started")

    monkeypatch.setattr(subprocess, "run", started)
    monkeypatch.setattr(subprocess, "Popen", started)
    with pytest.raises(opencode_adapter.MachineSettings):
        opencode_adapter.run(str(tmp_path / "runtime"), tmp_path, "http://127.0.0.1:1/v1",
                             "coder", "Fix it.", "synthetic-grant")


# MACH-06 `keeplane code` exits 1 with the message, asks the server nothing and
# starts no runtime.
def test_mach_06_keeplane_code(
    connected,  # noqa: F811
    runtime,  # noqa: F811
    monkeypatch,
    tmp_path,
    capsys,
):
    def asked(*args, **kwargs):
        raise AssertionError("the server was asked")

    managed = tmp_path / "managed"
    managed.mkdir()
    places(monkeypatch, managed)
    monkeypatch.setattr(coding, "account", asked)
    monkeypatch.setattr(coding, "register", asked)
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path) == 1
    assert runtime[1] == [] and connected.calls == []
    assert capsys.readouterr().err == message(managed) + "\n"
    assert os.listdir(managed) == []
