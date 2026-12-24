"""The preview's TLS link from the gateway to the app: certificates and order.

Cases PTL-01 to PTL-22 in preview-tls-link-cases.md. Certificates are made with
openssl in a temporary folder; Docker is a stand-in.
"""

import importlib.util
import json
import logging
import re
import shutil
import stat
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from integrations.gateway.agentgateway.runtime_config import overlay
from integrations.gateway.interface import AppTls, RuntimeInstallationUnavailable
from model_registry import enroller_wake, runtime_installation
from model_registry.management.commands import (
    install_runtime_guard,
    run_model_enroller,
)
from model_registry.runtime_installation import gateway_app_tls

from tests.unit import test_gateway_bytes as bytes_pin

REPO = Path(__file__).resolve().parents[2]
LOCAL = REPO / "deploy/local"


def load(name):
    spec = importlib.util.spec_from_file_location("ptl_" + name, LOCAL / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


app_link = load("app_link")
guarded_runtime = load("guarded_runtime")
NOW = datetime.now(timezone.utc)


def files(runtime):
    base = runtime / "app-link"
    return {
        str(path.relative_to(base)): path.read_bytes()
        for path in sorted(base.rglob("*"))
        if path.is_file()
    }


@pytest.fixture(scope="module")
def made(tmp_path_factory):
    runtime = tmp_path_factory.mktemp("made")
    app_link.ensure(runtime)
    return runtime


@pytest.fixture
def runtime(made, tmp_path):
    shutil.copytree(made / "app-link", tmp_path / "app-link")
    return tmp_path


def test_ptl_01_first_start_makes_a_ca_and_a_pair_and_later_starts_keep_them(runtime):
    first = files(runtime)
    assert sorted(first) == ["ca-key/ca.key", "ca/ca.pem", "server/tls.crt",
                             "server/tls.key"]  # fmt: skip
    modes = {
        name: stat.S_IMODE((runtime / "app-link" / name).stat().st_mode)
        for name in first
    }
    assert modes["ca-key/ca.key"] == modes["server/tls.key"] == 0o600
    assert app_link.ensure(runtime)["status"] == "valid"
    assert files(runtime) == first
    text = subprocess.run(
        ["openssl", "x509", "-noout", "-text", "-in",
         str(runtime / "app-link/server/tls.crt")],
        capture_output=True, text=True, check=True,
    ).stdout  # fmt: skip
    for part in ("DNS:app", "Subject Key Identifier", "Authority Key Identifier"):
        assert part in text


def test_ptl_02_a_certificate_close_to_its_end_is_renewed_under_the_same_ca(runtime):
    app_link.make_server(runtime, days=10)
    before = files(runtime)
    assert app_link.ensure(runtime)["status"] == "valid"
    after = files(runtime)
    assert after["ca/ca.pem"] == before["ca/ca.pem"]
    assert after["server/tls.crt"] != before["server/tls.crt"]
    assert after["server/tls.key"] != before["server/tls.key"]


def other_ca(runtime, tmp_path):
    app_link.ensure(tmp_path / "other")
    shutil.copy(tmp_path / "other/app-link/ca/ca.pem", runtime / "app-link/ca/ca.pem")


def other_key(runtime, tmp_path):
    app_link.ensure(tmp_path / "other")
    shutil.copy(
        tmp_path / "other/app-link/server/tls.key",
        runtime / "app-link/server/tls.key",
    )


BROKEN = {
    "another name": (
        lambda runtime, _: app_link.make_server(runtime, name="gateway"),
        "does not pass against the CA",
    ),
    "another CA": (other_ca, "does not pass against the CA"),
    "expired certificate": (
        lambda runtime, _: app_link.make_server(runtime, days=-1),
        "certificate expired",
    ),
    "another key": (other_key, "do not match"),
    "no CA": (
        lambda runtime, _: (runtime / "app-link/ca/ca.pem").unlink(),
        "CA certificate is missing",
    ),
    "unreadable certificate": (
        lambda runtime, _: (runtime / "app-link/server/tls.crt").write_text("no"),
        "cannot be read",
    ),
}


@pytest.mark.parametrize("broken", BROKEN)
def test_ptl_03_a_pair_the_gateway_could_not_use_is_refused_as_found(
    runtime, tmp_path, broken
):
    breaks, says = BROKEN[broken]
    breaks(runtime, tmp_path)
    before = files(runtime)
    with pytest.raises(app_link.LinkProblem, match=says) as refused:
        app_link.ensure(runtime)
    assert "up.py" in str(refused.value) and "PRIVATE" not in str(refused.value)
    assert files(runtime) == before


def test_ptl_04_an_expired_ca_is_accepted_only_when_asked(runtime):
    later = NOW + timedelta(days=app_link.CA_DAYS + 1)
    app_link.make_server(runtime, days=app_link.CA_DAYS + 100)
    with pytest.raises(app_link.LinkProblem, match="--accept-expired-ca"):
        app_link.check(runtime, now=later)
    assert app_link.check(runtime, now=later, accept_expired_ca=True)


def test_ptl_05_removing_the_certificate_or_the_folder_repairs(runtime):
    app_link.make_server(runtime, days=-1)
    ca = files(runtime)["ca/ca.pem"]
    shutil.rmtree(runtime / "app-link/server")
    app_link.ensure(runtime)
    assert files(runtime)["ca/ca.pem"] == ca
    shutil.rmtree(runtime / "app-link")
    app_link.ensure(runtime)
    assert files(runtime)["ca/ca.pem"] != ca


# The order in up.py and the guarded start.


class Docker:
    """Answers the guarded start's Compose commands and records them."""

    def __init__(self, fail=""):
        self.calls, self.fail, self.gateway = [], fail, 0

    def __call__(self, command, **options):
        words = command[command.index("-f") + 4 :]
        step = " ".join(words)
        self.calls.append(step)
        failed = bool(self.fail) and self.fail in step
        out = ""
        if words[:2] == ["ps", "-q"]:
            self.gateway += 1
            out = f"container-{self.gateway}"
        said = "row llm.model/x names it"
        if "check_plain_port_closing" in step:
            # As Django prints a refused command, after Compose's own lines.
            said = (
                " Container p-gateway-1  Running\nCommandError: gateway-1 still "
                "calls Keeplane over plain HTTP.\n"
            )
        return SimpleNamespace(returncode=int(failed), stdout=out, stderr=said)

    def steps(self):
        names = (
            ("stop model-enroller gateway app", "stop"),
            ("check_gateway_store", "check"),
            ("socket.create_connection", "probe"),
            ("--force-recreate gateway", "gateway"),
            ("--force-recreate app", "app"),
            ("--force-recreate model-enroller", "enroller"),
            ("stop model-enroller gateway", "halt"),
        )
        found = []
        for call in self.calls:
            for part, name in names:
                if part in call:
                    found.append(name)
                    break
        return found


def start(monkeypatch, on, fail="", ready=lambda: None):
    docker = Docker(fail)
    monkeypatch.setattr(guarded_runtime.subprocess, "run", docker)

    def waited():
        docker.calls.append("ready")
        ready()

    env = {"KEEPLANE_APP_TLS": "1"} if on else {}
    result = SimpleNamespace(docker=docker, error=None)
    try:
        guarded_runtime.install(REPO, REPO, [], 5000, env=env, wait_ready=waited)
    except RuntimeError as error:
        result.error = error
    return result


def test_ptl_06_the_store_is_looked_at_before_the_listener_and_tls_before_callbacks(
    monkeypatch,
):
    ran = start(monkeypatch, on=True)
    assert ran.error is None
    assert ran.docker.steps() == [
        "stop", "gateway", "check", "app", "probe", "enroller",
    ]  # fmt: skip
    plain = start(monkeypatch, on=False)
    assert plain.docker.steps() == ["stop", "gateway", "app", "enroller"]


def test_ptl_07_a_named_row_stops_before_the_listener_is_on(monkeypatch):
    ran = start(monkeypatch, on=True, fail="check_gateway_store")
    assert isinstance(ran.error, guarded_runtime.Stopped)
    assert "llm.model/x" in str(ran.error)
    crashed = guarded_runtime.shown_check("Traceback (most recent call last):\n x")
    assert crashed == ""
    noise = " Container p-gateway-1  Running\nllm.model x: reason"
    assert guarded_runtime.shown_check(noise) == "llm.model x: reason"
    assert ran.docker.steps() == ["stop", "gateway", "check", "halt"]


def test_ptl_08_no_answer_over_tls_stops_before_any_callback(monkeypatch):
    ran = start(monkeypatch, on=True, fail="socket.create_connection")
    assert isinstance(ran.error, guarded_runtime.LinkUnavailable)
    assert ran.docker.steps() == ["stop", "gateway", "check", "app", "probe", "halt"]


@pytest.fixture
def launcher(monkeypatch, tmp_path):
    up = load("up")
    monkeypatch.setattr(up, "RUNTIME", tmp_path)
    # app_link_step imports app_link by name.
    monkeypatch.setattr(sys, "path", [str(LOCAL), *sys.path])
    return up


def test_ptl_09_a_problem_leaves_a_preview_without_the_link_off_and_stops_one_with_it(
    launcher, tmp_path, capsys
):
    assert launcher.app_link_step(tmp_path) is True
    (tmp_path / "app-link/ca/ca.pem").unlink()
    assert launcher.app_link_step(tmp_path) is False
    said = capsys.readouterr().out
    assert "not encrypted" in said and "up.py" in said
    launcher.app_link_marker(tmp_path).touch()
    assert tmp_path / "app-link" not in launcher.app_link_marker(tmp_path).parents
    with pytest.raises(RuntimeError, match="CA certificate is missing"):
        launcher.app_link_step(tmp_path)


def test_ptl_10_the_one_value_is_written_to_the_settings_file(launcher, tmp_path):
    (tmp_path / ".env").write_text("KEEPLANE_PORT=3000\nKEEPLANE_APP_TLS=1\n")
    launcher.set_app_link(False)
    off = "KEEPLANE_PORT=3000\nKEEPLANE_APP_TLS=0\nKEEPLANE_APP_TLS_OFF="
    assert (tmp_path / ".env").read_text() == off + "certificates\n"
    launcher.set_app_link(False, "no_answer")
    assert (tmp_path / ".env").read_text() == off + "no_answer\n"
    launcher.set_app_link(True)
    assert (tmp_path / ".env").read_text() == "KEEPLANE_PORT=3000\nKEEPLANE_APP_TLS=1\n"
    for name in launcher.APP_LINK_NAMES:
        with pytest.raises(RuntimeError, match=name):
            launcher.refuse_host_overrides({name: "1"})


def test_ptl_11_the_callbacks_follow_the_one_value_and_the_wake_keeps_the_guard(
    tmp_path, caplog
):
    for off in ({}, {"KEEPLANE_APP_TLS": "0"}):
        assert gateway_app_tls(off, "app:3000") is None
    environ = {"KEEPLANE_APP_TLS": "1", "KEEPLANE_APP_TLS_CA_FILE": "/ca.pem"}
    assert gateway_app_tls(environ, "app:3000") == AppTls("app", "app", "/ca.pem")
    for wrong in ({"KEEPLANE_APP_TLS": "yes"}, environ):
        with pytest.raises(RuntimeInstallationUnavailable):
            gateway_app_tls(wrong, "my_app:3000" if wrong is environ else "app:3000")

    ca = tmp_path / "ca.pem"
    app_link.ensure(tmp_path / "runtime")
    shutil.copy(tmp_path / "runtime/app-link/ca/ca.pem", ca)
    base = json.loads((LOCAL / "runtime-base.json").read_text())
    targets = {model_id: "llm:model:" + model_id for model_id in bytes_pin.MODELS}
    guard = overlay(
        json.loads(json.dumps(base)),
        bytes_pin.MODELS,
        targets,
        **bytes_pin.OPTIONS,
        app_tls=AppTls("app", "app", str(ca)),
    )
    path = tmp_path / "gateway.json"
    path.write_text(json.dumps(guard))
    with caplog.at_level(logging.WARNING):
        assert enroller_wake.replace_unchanged(path, base) is True
    assert json.loads(path.read_text()) == guard and "not rewritten" not in caplog.text


def services(path):
    """Each service's short-form mounts in a Compose file, by service name."""
    body = path.read_text().split("\nservices:\n", 1)[1].split("\nvolumes:\n", 1)[0]
    parts = re.split(r"(?m)^  ([\w-]+):\n", body)[1:]
    return {
        name: re.findall(r"(?m)^      - ([^\s#][^\n]*:[^\n]*)$", text)
        for name, text in zip(parts[::2], parts[1::2])
    }


def test_ptl_12_each_container_reads_only_its_part():
    paths = (REPO / "compose.yaml", LOCAL / "runtime.yaml")
    compose = [services(path) for path in paths]
    assert not any("ca-key" in path.read_text() for path in paths)

    def reading(volume):
        return sorted(
            {
                name
                for document in compose
                for name, mounts in document.items()
                if any(mount.startswith(volume + ":") for mount in mounts)
            }
        )

    # The app reads the CA certificate and cannot change it.
    assert "app-link-ca:/run/app-link-ca:ro" in compose[1]["app"]
    assert reading("app-link-key") == ["account-volume-init", "app"]
    assert reading("app-link-ca") == [
        "account-volume-init", "app", "gateway", "model-enroller", "runtime-install",
    ]  # fmt: skip
    # The step that copies them sees single files and folders, not the runtime
    # folder, which holds the CA's key.
    sources = [
        mount.rsplit(":/", 1)[0]
        for mount in compose[0]["account-volume-init"]
    ]
    assert not [x for x in sources if x.endswith(("trial}", "/app-link"))]


def test_ptl_12_the_copy_step_gives_the_app_its_key_and_others_the_certificate(
    monkeypatch, tmp_path, made
):
    prepare = load("prepare_volumes")
    owned = []
    monkeypatch.setattr(prepare.os, "chown", lambda path, *ids: owned.append(str(path)))
    real = prepare.Path

    def moved(text, *parts):
        if str(text).startswith("/"):
            return real(tmp_path, str(text)[1:], *parts)
        return real(text, *parts)

    shutil.copytree(made / "app-link/ca", tmp_path / "host-link/ca")
    shutil.copytree(made / "app-link/server", tmp_path / "host-link/server")
    for name in ("app-link-ca", "app-link-key"):
        (tmp_path / name).mkdir()
    monkeypatch.setattr(prepare, "Path", moved)
    prepare.copy_app_link()
    got = {
        str(path.relative_to(tmp_path)): stat.S_IMODE(path.stat().st_mode)
        for name in ("app-link-ca", "app-link-key")
        for path in (tmp_path / name).iterdir()
    }
    assert got == {
        "app-link-ca/ca.pem": 0o444,
        "app-link-key/tls.crt": 0o400,
        "app-link-key/tls.key": 0o400,
    }


def certificate_text(runtime):
    return subprocess.run(
        ["openssl", "x509", "-noout", "-text", "-in",
         str(runtime / "app-link/ca/ca.pem")],
        capture_output=True, text=True, check=True,
    ).stdout  # fmt: skip


def test_ptl_13_the_ca_signs_certificates_for_the_app_only_and_names_its_key(runtime):
    text = certificate_text(runtime)
    for part in ("CA:TRUE, pathlen:0", "Name Constraints", "DNS:app",
                 "Subject Key Identifier", "Authority Key Identifier"):  # fmt: skip
        assert part in text


@pytest.mark.parametrize("extra", ["a private key", "a second certificate", "text"])
def test_ptl_14_a_ca_file_holding_anything_else_is_refused(runtime, extra):
    base = runtime / "app-link"
    added = {
        "a private key": (base / "server/tls.key").read_bytes(),
        "a second certificate": (base / "ca/ca.pem").read_bytes(),
        "text": b"notes\n",
    }[extra]
    (base / "ca/ca.pem").write_bytes((base / "ca/ca.pem").read_bytes() + added)
    before = files(runtime)
    with pytest.raises(app_link.LinkProblem, match="cannot be read. Remove"):
        app_link.ensure(runtime)
    assert files(runtime) == before


def test_ptl_15_the_step_for_another_cas_file_leads_to_a_start(runtime, tmp_path):
    other_ca(runtime, tmp_path)
    base = runtime / "app-link"
    with pytest.raises(app_link.LinkProblem) as refused:
        app_link.ensure(runtime)
    assert f"Remove {base} and run up.py" in str(refused.value)
    # The smaller step, tried instead, also ends with that one.
    shutil.rmtree(base / "server")
    with pytest.raises(app_link.LinkProblem) as refused:
        app_link.ensure(runtime)
    assert f"Remove {base} and run up.py" in str(refused.value)
    shutil.rmtree(base)
    assert app_link.ensure(runtime)["status"] == "valid"


def test_ptl_16_without_the_cas_key_a_working_pair_is_kept_and_said(
    runtime, launcher, capsys
):
    app_link.make_server(runtime, days=10)
    (runtime / "app-link/ca-key/ca.key").unlink()
    before = files(runtime)
    assert launcher.app_link_step(runtime) is True
    assert files(runtime) == before
    assert "cannot be renewed" in capsys.readouterr().out


def test_ptl_17_the_preview_is_marked_linked_after_the_probe_and_before_callbacks(
    monkeypatch,
):
    for on, fail, marked in (
        (True, "", True),
        (True, "--force-recreate model-enroller", True),
        (True, "socket.create_connection", False),
        (False, "", False),
    ):
        docker = Docker(fail)
        monkeypatch.setattr(guarded_runtime.subprocess, "run", docker)
        env = {"KEEPLANE_APP_TLS": "1"} if on else {}
        try:
            guarded_runtime.install(
                REPO, REPO, [], 5000, env=env, wait_ready=lambda: None,
                linked=lambda: docker.calls.append("MARK"),
            )  # fmt: skip
        except RuntimeError:
            assert fail
        assert ("MARK" in docker.calls) is marked
        if marked:
            enroller = [c for c in docker.calls if "recreate model-enroller" in c][0]
            assert docker.calls.index("MARK") < docker.calls.index(enroller)


def test_ptl_18_the_installer_and_the_read_back_get_the_tls_settings(
    monkeypatch, tmp_path, settings
):
    settings.RUNTIME_GUARD_MANIFEST_FILE = "/installed/manifest.json"
    settings.RUNTIME_AUTHORIZER_KEY_FILE = "/installed/callback-key"
    app = AppTls("app", "app", "/ca.pem")
    service = runtime_installation.DjangoRuntimeInstallation(
        SimpleNamespace(), tmp_path, tmp_path / "trusted", str(tmp_path), app_tls=app
    )
    assert service.tls == {"app_tls": app}
    for command in (run_model_enroller, install_runtime_guard):
        given = []

        def installation(*args, **options):
            given.append(options["app_tls"])
            raise SystemExit(0)

        monkeypatch.setattr(command, "DjangoRuntimeInstallation", installation)
        monkeypatch.setattr(command, "gateway_app_tls", lambda environ, host: app)
        if command is run_model_enroller:
            monkeypatch.setattr(
                command, "guard_status_recorder", lambda: (None, None)
            )
        options = {"callback_host": "app:3000", "once": True, "interval": 2.0,
                   "model": ["demo"], "directory": "/installed",
                   "trusted_file": "/installed/trusted.json",
                   "key_directory": "/provider-keys"}  # fmt: skip
        with pytest.raises(SystemExit):
            command.Command().handle(**options)
        assert given == [app]


def test_ptl_19_each_start_warns_about_an_authority_near_or_past_its_end(
    launcher, tmp_path, capsys
):
    app_link.make_folders(tmp_path)
    app_link.make_ca(tmp_path, days=20)
    app_link.make_server(tmp_path, days=20)
    (tmp_path / "app-link/ca-key/ca.key").unlink()

    assert launcher.app_link_step(tmp_path) is True

    said = capsys.readouterr().out
    assert "certificate authority" in said and "expires on" in said
    later = NOW + timedelta(days=21)
    assert "expired on" in app_link.authority_warning(tmp_path, now=later)
    assert app_link.authority_warning(tmp_path, now=NOW - timedelta(days=20)) is None


def test_ptl_20_a_closed_preview_with_a_certificate_problem_stops(launcher, tmp_path):
    assert launcher.app_link_step(tmp_path) is True
    (tmp_path / "app-link/ca/ca.pem").unlink()
    launcher.app_link_closed(tmp_path).touch()
    with pytest.raises(RuntimeError, match="CA certificate is missing"):
        launcher.app_link_step(tmp_path)


def test_ptl_21_the_closing_check_asks_the_running_preview_and_changes_nothing(
    monkeypatch,
):
    def ask(fail=""):
        docker = Docker(fail)
        monkeypatch.setattr(guarded_runtime.subprocess, "run", docker)
        said = guarded_runtime.closing_refusal(REPO, REPO, env={})
        for call in docker.calls:
            assert call.startswith(("ps ", "run --rm --no-deps runtime-install"))
        return said, docker.calls

    said, calls = ask()
    assert said is None and len(calls) == 3
    assert "socket.create_connection" in calls[1]
    assert calls[2].endswith("manage.py check_plain_port_closing")
    assert "not running" in ask("ps -q --status running gateway")[0]
    said, calls = ask("socket.create_connection")
    assert "does not answer over TLS" in said and len(calls) == 2
    assert ask("check_plain_port_closing")[0] == (
        "gateway-1 still calls Keeplane over plain HTTP."
    )


def test_ptl_22_the_app_and_the_key_step_get_the_closing_and_no_other():
    text = (LOCAL / "runtime.yaml").read_text().split("\nvolumes:\n")[0]
    parts = re.split(r"(?m)^  ([\w-]+):\n", text)[1:]
    compose = dict(zip(parts[::2], parts[1::2]))
    setting = "KEEPLANE_APP_TLS_CLOSE_PLAIN: ${KEEPLANE_APP_TLS_CLOSE_PLAIN:-0}"
    assert sorted(n for n, text in compose.items() if setting in text) == [
        "app",
        "runtime-init",
    ]
