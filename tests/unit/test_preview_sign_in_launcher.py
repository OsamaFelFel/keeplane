"""The default preview starts CLI sign-in and the guarded gateway with no flags.

Cases PSL-01 to PSL-23 in preview-sign-in-launcher-cases.md (Spec 009 ST29 and
ST30, ADR 028). Docker, Node.js and the containers are substituted; the
Compose check renders the files with `docker compose config`, which starts
nothing.
"""

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("preview_up", ROOT / "deploy/local/up.py")
up = importlib.util.module_from_spec(spec)
spec.loader.exec_module(up)


@pytest.fixture
def started(monkeypatch, tmp_path):
    """Run up.main() with every outside effect recorded instead of done."""
    f = SimpleNamespace(
        steps=[], installs=[], fail=None, probe_fails=False, cut_off=False
    )

    def prepare(port, context_size, runtime_port, real_providers):
        f.steps.append(("prepare", port, context_size, runtime_port))
        f.real_providers = real_providers
        (tmp_path / ".env").write_text(
            f"KEEPLANE_RUNTIME_DIR={tmp_path}\nKEEPLANE_PORT={port}\n"
            f"KEEPLANE_RUNTIME_PORT={runtime_port}\n"
        )

    def install(repo, runtime, models, port, *, env, wait_ready, linked):
        f.installs.append({"models": models, "port": port, "env": env})
        if f.fail:
            raise RuntimeError(f.fail)
        if env.get("KEEPLANE_APP_TLS") == "1":
            if f.probe_fails:
                raise guarded.LinkUnavailable("no answer over TLS")
            linked()
            if f.cut_off:
                raise KeyboardInterrupt
        wait_ready()
        return f"http://127.0.0.1:{port}/v1"

    guarded = ModuleType("guarded_runtime")
    guarded.install = install
    guarded.LinkUnavailable = type("LinkUnavailable", (RuntimeError,), {})
    guarded.enroller_report = lambda repo, runtime, *, env: (
        "No model is enrolled for protected access."
    )
    monkeypatch.setitem(sys.modules, "guarded_runtime", guarded)
    # The TLS link is off here; test_preview_tls_link.py covers it.
    monkeypatch.setattr(up, "app_link_step", lambda runtime, accept: False)
    monkeypatch.setattr(up, "prerequisites", lambda verbose: f.steps.append("check"))
    monkeypatch.setattr(up, "prepare", prepare)
    monkeypatch.setattr(up, "build_admin_ui", lambda verbose: f.steps.append("ui"))
    monkeypatch.setattr(up, "retire_old_preview", lambda: f.steps.append("retire"))
    monkeypatch.setattr(
        up, "run", lambda command, **kwargs: f.steps.append(tuple(command)) or ""
    )
    monkeypatch.setattr(
        up,
        "earlier_database_notices",
        lambda env, since: ["Notice: an earlier preview database was left unused."],
    )
    monkeypatch.setattr(up, "wait_preview", lambda base: f.steps.append(("wait", base)))
    monkeypatch.delenv("KEEPLANE_PORT", raising=False)
    f.main = lambda *argv: up.main(["--runtime-dir", str(tmp_path), *argv])
    return f


# RPP-12
def test_the_real_providers_flag_and_variable_reach_prepare(started, monkeypatch):
    started.main("--real-providers")
    assert started.real_providers is True
    started.main()
    assert started.real_providers is False
    monkeypatch.setenv("KEEPLANE_REAL_PROVIDERS", "1")
    started.main()
    assert started.real_providers is True
    monkeypatch.setenv("KEEPLANE_REAL_PROVIDERS", "false")
    with pytest.raises(SystemExit):
        started.main()


# PSL-01
def test_a_plain_start_turns_on_sign_in_and_the_guarded_gateway(started, capsys):
    started.main()
    assert started.real_providers is False
    out = capsys.readouterr().out
    assert started.installs == [
        {"models": [], "port": 5000, "env": started.installs[0]["env"]}
    ]
    assert started.installs[0]["env"]["KEEPLANE_RUNTIME_PORT"] == "5000"
    compose = next(step for step in started.steps if step[:2] == ("docker", "compose"))
    assert "--build" in compose and "--wait" in compose
    # The admin-only check runs first, then again once the new app is up.
    assert [step for step in started.steps if step[0] == "wait"] == [
        ("wait", "http://127.0.0.1:3000")
    ] * 2
    lines = out.splitlines()
    assert "Notice: an earlier preview database was left unused." in lines
    assert "No model is enrolled for protected access." in lines
    assert "Keeplane is ready: http://127.0.0.1:3000" in lines
    assert "Guarded model gateway for the CLI: http://127.0.0.1:5000/v1" in lines
    assert (
        "Sign in from the CLI: keeplane login --server http://127.0.0.1:3000 "
        "--profile PROFILE"
    ) in lines
    assert lines.index("Notice: an earlier preview database was left unused.") < (
        lines.index("Keeplane is ready: http://127.0.0.1:3000")
    )
    assert "First admin username: first-admin" in lines


# PSL-02
@pytest.mark.parametrize(
    "removed",
    [["--runtime-model", "model-a"], ["--runtime-app-image", "trial:local"]],
)
def test_the_old_opt_in_flags_are_gone(started, removed, capsys):
    with pytest.raises(SystemExit) as stopped:
        started.main(*removed)
    assert stopped.value.code == 2
    assert "unrecognized arguments" in capsys.readouterr().err
    assert started.installs == [] and started.steps == []


# PSL-03
def test_the_gateway_port_is_chosen_saved_and_kept_apart(started, capsys):
    started.main("--port", "3080", "--runtime-port", "5001")
    assert ("prepare", 3080, 4096, 5001) in started.steps
    assert started.installs[0]["port"] == 5001
    assert started.installs[0]["env"]["KEEPLANE_RUNTIME_PORT"] == "5001"
    assert "Guarded model gateway for the CLI: http://127.0.0.1:5001/v1" in (
        capsys.readouterr().out
    )
    with pytest.raises(SystemExit):
        started.main("--port", "3080", "--runtime-port", "3080")


# PSL-04
def test_a_failed_runtime_start_is_reported(started, capsys):
    started.fail = "Runtime setup failed; its managed gateway is stopped."
    with pytest.raises(RuntimeError, match="gateway is stopped"):
        started.main()
    assert "Keeplane is ready" not in capsys.readouterr().out


def linking(started, monkeypatch):
    monkeypatch.setattr(up, "app_link_step", lambda runtime, accept: True)
    started.marker = lambda: up.app_link_marker(up.RUNTIME).exists()
    started.value = lambda: [env["KEEPLANE_APP_TLS"] for env in (
        install["env"] for install in started.installs)]  # fmt: skip


# PSL-12
def test_a_first_link_that_gets_no_answer_starts_without_it(
    started, monkeypatch, capsys
):
    linking(started, monkeypatch)
    started.probe_fails = True
    started.main()
    assert started.value() == ["1", "0"] and not started.marker()
    assert "KEEPLANE_APP_TLS=0\n" in (up.RUNTIME / ".env").read_text()
    # The word the app shows its admin for this.
    assert "KEEPLANE_APP_TLS_OFF=no_answer\n" in (up.RUNTIME / ".env").read_text()
    assert "not encrypted" in capsys.readouterr().out


# PSL-13
def test_a_linked_preview_stops_when_the_link_gets_no_answer(started, monkeypatch):
    linking(started, monkeypatch)
    started.main()
    assert started.marker()
    started.installs.clear()
    started.probe_fails = True
    with pytest.raises(RuntimeError, match="no answer over TLS"):
        started.main()
    assert started.value() == ["1"] and started.marker()


# PSL-14
def test_a_first_start_cut_off_after_the_probe_is_already_marked(
    started, monkeypatch
):
    linking(started, monkeypatch)
    started.cut_off = True
    with pytest.raises(KeyboardInterrupt):
        started.main()
    assert started.marker()


@pytest.fixture
def closing(started, monkeypatch):
    """A linked, running preview; ``started.refusal`` is what its check says."""
    linking(started, monkeypatch)
    started.main()
    started.refusal, started.asked = None, 0

    def refusal(repo, runtime, *, env):
        started.asked += 1
        return started.refusal

    sys.modules["guarded_runtime"].closing_refusal = refusal
    started.installs.clear()
    started.steps.clear()
    started.settings = lambda: (up.RUNTIME / ".env").read_text()
    started.closed = lambda: up.app_link_closed(up.RUNTIME).exists()
    return started


def closed_values(started):
    return [i["env"].get("KEEPLANE_APP_TLS_CLOSE_PLAIN") for i in started.installs]


# PSL-15
def test_only_the_option_closes_the_port(closing, capsys):
    closing.main()
    assert closing.asked == 0 and not closing.closed()
    assert closed_values(closing) == [None]
    closing.main("--close-plain-port")
    assert closing.asked == 1 and closing.closed()
    assert closed_values(closing) == [None, "1"]
    assert "KEEPLANE_APP_TLS_CLOSE_PLAIN=1\n" in closing.settings()
    assert "Port 3000 answers none" in capsys.readouterr().out


# PSL-16
def test_a_refused_closing_changes_nothing(closing):
    before = closing.settings()
    closing.refusal = "gateway-0 still calls Keeplane over plain HTTP."
    with pytest.raises(RuntimeError, match="nothing changed. gateway-0 still"):
        closing.main("--close-plain-port")
    assert not closing.closed() and closing.installs == []
    assert closing.settings() == before and "prepare" not in str(closing.steps)


# PSL-17
@pytest.mark.parametrize("missing", ["mark", "certificates"])
def test_a_preview_without_the_link_is_not_closed(closing, monkeypatch, missing):
    if missing == "mark":
        up.app_link_marker(up.RUNTIME).unlink()
    else:
        monkeypatch.setattr(up, "app_link_step", lambda runtime, accept: False)
    with pytest.raises(RuntimeError, match="not on TLS yet"):
        closing.main("--close-plain-port")
    assert closing.asked == 0 and not closing.closed() and closing.installs == []


# PSL-17
def test_a_preview_without_its_settings_file_is_not_closed(closing, monkeypatch):
    (up.RUNTIME / ".env").unlink()
    with pytest.raises(RuntimeError, match="not running"):
        closing.main("--close-plain-port")
    assert closing.asked == 0 and not closing.closed()


# PSL-18
def test_a_closed_port_stays_closed_also_after_the_settings_are_rewritten(
    closing, capsys
):
    closing.main("--close-plain-port")
    closing.installs.clear()
    # As a start of an earlier release leaves the settings file.
    (up.RUNTIME / ".env").write_text("KEEPLANE_APP_TLS=1\n")
    closing.main()
    closing.main("--close-plain-port")
    assert closed_values(closing) == ["1", "1"] and closing.asked == 1
    assert "already closed" in capsys.readouterr().out


# PSL-21
def test_a_lost_record_is_written_again_and_the_port_stays_closed(closing, capsys):
    closing.main("--close-plain-port")
    record = up.app_link_closed(up.RUNTIME)
    record.unlink()
    closing.installs.clear()
    capsys.readouterr()
    closing.main()
    assert closed_values(closing) == ["1"]
    assert record.is_file() and not record.is_symlink()
    assert record.stat().st_mode & 0o777 == 0o600
    assert (
        f"The record that port 3000 is closed, {record}, was missing and was "
        "written again. The port stays closed."
    ) in capsys.readouterr().out.splitlines()
    closing.main()
    assert "was missing" not in capsys.readouterr().out


# PSL-22
def test_removing_a_linked_record_as_told_leaves_the_port_closed(closing):
    closing.main("--close-plain-port")
    record = up.app_link_closed(up.RUNTIME)
    record.unlink()
    record.symlink_to(up.RUNTIME / "elsewhere")
    closing.installs.clear()
    with pytest.raises(RuntimeError, match="symbolic link. Remove the link"):
        closing.main()
    assert closing.installs == [] and not (up.RUNTIME / "elsewhere").exists()
    record.unlink()
    closing.main()
    assert closed_values(closing) == ["1"]
    assert record.is_file() and not record.is_symlink()


# PSL-23
@pytest.mark.parametrize("value", ["1", "0", ""])
def test_a_closing_set_in_the_operators_environment_is_refused(
    started, monkeypatch, value
):
    monkeypatch.setenv("KEEPLANE_APP_TLS_CLOSE_PLAIN", value)
    with pytest.raises(RuntimeError, match="KEEPLANE_APP_TLS_CLOSE_PLAIN is set"):
        started.main()
    assert started.installs == [] and started.steps == []


# PSL-19
@pytest.mark.parametrize("step", ["prepare", "build_admin_ui", "start"])
def test_a_closing_cut_off_anywhere_is_finished_by_the_next_start(
    closing, monkeypatch, step
):
    def cut(*args, **kwargs):
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        if step == "start":
            patch.setattr(sys.modules["guarded_runtime"], "install", cut)
        else:
            patch.setattr(up, step, cut)
        with pytest.raises(KeyboardInterrupt):
            closing.main("--close-plain-port")
    assert closing.closed()
    closing.installs.clear()
    closing.main()
    assert closed_values(closing) == ["1"] and closing.asked == 1


# PSL-20
def test_a_closed_preview_never_starts_without_the_link(closing):
    closing.main("--close-plain-port")
    closing.installs.clear()
    # The record alone keeps the start from falling back.
    up.app_link_marker(up.RUNTIME).unlink()
    closing.probe_fails = True
    with pytest.raises(RuntimeError, match="no answer over TLS"):
        closing.main()
    assert closing.value() == ["1"] and closing.closed()


def test_prepare_saves_the_gateway_port(tmp_path, monkeypatch):
    model = tmp_path / "fixture-model.gguf"
    model.write_bytes(b"fixture model")
    monkeypatch.setattr(up, "MODEL", model)
    monkeypatch.setattr(up, "RUNTIME", tmp_path / "local")
    monkeypatch.setattr(
        up, "EXPECTED_MODEL_SHA256", up.hashlib.sha256(b"fixture model").hexdigest()
    )
    up.prepare(port=3000, context_size=4096, runtime_port=5002)
    assert "KEEPLANE_RUNTIME_PORT=5002\n" in (tmp_path / "local/.env").read_text()


def stage_chain(dockerfile, stage):
    """The stage and every stage it starts from, nearest first."""
    bases = {
        name: base
        for base, name in re.findall(r"^FROM (\S+) AS (\S+)$", dockerfile, re.MULTILINE)
    }
    chain = []
    while stage in bases:
        chain.append(stage)
        stage = bases[stage]
    return chain


def body(dockerfile, stage):
    return dockerfile.split(f" AS {stage}\n", 1)[1].split("\nFROM ", 1)[0]


# PSL-05
def test_the_default_image_target_carries_the_hash_pinned_sign_in_packages():
    dockerfile = (ROOT / "components/control-plane/Dockerfile").read_text()
    stages = re.findall(r"^FROM \S+ AS (\S+)$", dockerfile, re.MULTILINE)
    # The last stage is what `docker build` and Compose build by default.
    assert stages[-1] == "preview"
    assert "cli-auth-trial" not in stages
    for target in ("preview", "detection"):
        installs = [
            stage
            for stage in stage_chain(dockerfile, target)
            if "requirements-cli-auth.txt" in body(dockerfile, stage)
        ]
        assert installs == ["sign-in"], target
    section = body(dockerfile, "sign-in")
    assert "--only-binary=:all: --require-hashes --no-deps" in section
    assert "remove_runtime_installers.py" in section
    steps = [line for line in section.splitlines() if line and not line.startswith("#")]
    assert steps[-1] == "USER 65532:65532"
    # Nothing in the preview's chain turns sign-in on; the launcher does.
    for stage in stage_chain(dockerfile, "preview"):
        assert "KEEPLANE_CLI_OAUTH_ENABLED" not in body(dockerfile, stage)


@pytest.fixture(scope="module")
def rendered():
    if not shutil.which("docker"):
        if os.environ.get("CI"):
            pytest.fail("CI must render the preview's Compose files")
        pytest.skip("Docker Compose is not installed here")

    def render(**extra):
        environment = dict(
            os.environ,
            GATEWAY_RUNTIME_KEY_HASH="synthetic",
            GATEWAY_ADMIN_KEY_HASH="synthetic",
            **extra,
        )
        result = subprocess.run(
            [
                "docker",
                "compose",
                "-f",
                "compose.yaml",
                "-f",
                "deploy/local/runtime.yaml",
                "--profile",
                "*",
                "config",
                "--format",
                "json",
            ],
            cwd=ROOT,
            env=environment,
            capture_output=True,
            text=True,
            timeout=60,
            check=True,
        )
        return json.loads(result.stdout)["services"]

    return render


# PSL-06
def test_the_preview_app_and_its_installer_always_accept_cli_sign_in(rendered):
    for extra in ({}, {"KEEPLANE_RUNTIME_OAUTH_ENABLED": "0"}):
        services = rendered(**extra)
        for name in ("app", "runtime-install"):
            assert services[name]["environment"]["KEEPLANE_CLI_OAUTH_ENABLED"] == "1"
        assert services["gateway"]["ports"][0]["host_ip"] == "127.0.0.1"
        assert services["gateway"]["ports"][0]["published"] == "5000"
        assert services["model-enroller"]["command"][-1] == "run_model_enroller"


# PSL-07
def test_the_preview_app_gives_the_cli_its_loopback_gateway_address(rendered):
    for extra, port in (({}, "5000"), ({"KEEPLANE_RUNTIME_PORT": "5001"}, "5001")):
        services = rendered(**extra)
        assert services["gateway"]["ports"][0]["published"] == port
        assert services["app"]["environment"]["KEEPLANE_GATEWAY_PUBLIC_URL"] == (
            f"http://127.0.0.1:{port}/v1"
        )
        for name in ("runtime-install", "model-enroller"):
            assert "KEEPLANE_GATEWAY_PUBLIC_URL" not in services[name]["environment"]


# PSL-11
def test_an_earlier_preview_has_its_gateway_store_checked_before_the_start(
    started, monkeypatch
):
    record = up.run

    def run(command, **kwargs):
        record(command, **kwargs)
        if command[1] == "volume":
            return "keeplane-local_gateway-data\n"
        return "0123456789ab\n" if "ps" in command else ""

    monkeypatch.setattr(up, "run", run)
    started.main()
    compose = [step for step in started.steps if step[:2] == ("docker", "compose")]
    check = next(step for step in compose if "check_gateway_store" in step)
    start = next(step for step in compose if "--build" in step)
    assert compose.index(check) < compose.index(start)
    assert "--no-recreate" in compose[compose.index(check) - 1]

    def refuse(command, **kwargs):
        output = run(command, **kwargs)
        if "check_gateway_store" in command:
            raise RuntimeError("1 stored row would not be accepted")
        return output

    # With no gateway container there is nothing to keep working: the launcher
    # first writes the current keys, then checks.
    started.steps.clear()
    monkeypatch.setattr(
        up, "run", lambda command, **kwargs: (
            record(command, **kwargs),
            "keeplane-local_gateway-data\n" if command[1] == "volume" else "",
        )[1]
    )
    started.main()
    steps = [step[0] if step[0] != "docker" else " ".join(step) for step in started.steps]
    assert steps.index("prepare") < next(
        number for number, step in enumerate(steps) if "check_gateway_store" in step
    )
    assert any("account-volume-init" in step for step in steps)

    started.steps.clear()
    started.installs.clear()
    monkeypatch.setattr(up, "run", refuse)
    with pytest.raises(RuntimeError, match="would not be accepted"):
        started.main()
    # Nothing was changed first: not even the test certificate.
    assert not any(step[0] == "prepare" for step in started.steps)
    assert not any("--build" in step for step in started.steps)
    assert started.installs == []

