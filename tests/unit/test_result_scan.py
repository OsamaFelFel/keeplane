"""The check that keeps a live run's secrets out of uploaded results.

Cases: result-scan-cases.md.
"""

import json
import re
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from tests.support import result_scan

ROOT = Path(__file__).resolve().parents[2]
PASSWORD = "planted-password-0123456789abcdef"
KEY_LINE = "PLANTEDKEYLINE0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJ+/AB"


@pytest.fixture
def run(tmp_path):
    runtime = tmp_path / "runtime"
    (runtime / "app-link/ca-key").mkdir(parents=True)
    (runtime / "first-admin-password").write_text(PASSWORD + "\n")
    (runtime / "app-link/ca-key/ca.key").write_text(
        f"-----BEGIN PRIVATE KEY-----\n{KEY_LINE}\n-----END PRIVATE KEY-----\n"
    )
    (tmp_path / "results/cases").mkdir(parents=True)

    def scan():
        return result_scan.main(
            ["--runtime", str(runtime), str(tmp_path / "results")]
        )

    scan.results = tmp_path / "results"
    scan.runtime = runtime
    return scan


@pytest.mark.parametrize("value", [PASSWORD, KEY_LINE])
@pytest.mark.parametrize("place", ["junit.xml", "cases/report.json", "trace.zip"])
def test_rs_01_a_planted_value_fails_the_check_and_is_never_printed(
    run, capsys, value, place
):
    path = run.results / place
    if place.endswith(".zip"):
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("trace.network", f"sent {value} once")
    else:
        path.write_text(f"<failure>it was {value}</failure>")
    assert run() == 1
    said = capsys.readouterr()
    assert Path(place).name in said.err and "secret value" in said.err
    assert value not in said.out + said.err


def test_rs_02_results_without_a_secret_pass(run, capsys):
    (run.results / "junit.xml").write_text(
        "password file: /x/first-admin-password; KEEPLANE_RUNTIME_DIR=/home/x/local"
    )
    assert run() == 0
    assert "Checked 1 result files" in capsys.readouterr().out


LOG = (
    "Call log:\n  - POST http://127.0.0.1:3000/api/x\n"
    "  - cookie: keeplane_session=abcdefghijklmnop1234; other=1\n"
    "  - x-csrftoken: ZYXWVUTSRQPONMLK9876\n"
    '  - fill("typed-by-the-test-123")\n'
    "Authorization: Bearer abcdefghij.klmnopqrst.uvwxyz0123\n"
    "Set keeplane_session=zyxwvutsrqponmlk4321 in the browser\n"
)
VALUES = (
    "abcdefghijklmnop1234",
    "ZYXWVUTSRQPONMLK9876",
    "typed-by-the-test-123",
    "abcdefghij.klmnopqrst.uvwxyz0123",
    "zyxwvutsrqponmlk4321",
)


def test_rs_03_cookies_tokens_and_typed_values_are_removed(run):
    report = run.results / "browser-results.json"
    report.write_text(json.dumps({"errors": [{"message": LOG}]}))
    assert run() == 0
    message = json.loads(report.read_text())["errors"][0]["message"]
    assert not [value for value in VALUES if value in message]
    assert "POST http://127.0.0.1:3000/api/x" in message


def test_rs_04_what_cannot_be_removed_fails_the_check(run, capsys, monkeypatch):
    (run.results / "command-junit.xml").write_text(LOG)

    def refuse(path, data):
        raise PermissionError

    monkeypatch.setattr(Path, "write_bytes", refuse)
    assert run() == 1
    said = capsys.readouterr()
    assert "a session cookie" in said.err and "a bearer token" in said.err
    assert not [value for value in VALUES if value in said.out + said.err]


@pytest.mark.parametrize("folder", ["empty", "absent"])
def test_rs_05_nothing_to_look_for_fails(run, tmp_path, capsys, folder):
    (tmp_path / "empty").mkdir()
    (run.results / "junit.xml").write_text("ok")
    arguments = ["--runtime", str(tmp_path / folder), str(run.results)]
    assert result_scan.main(arguments) == 1
    assert "were not checked" in capsys.readouterr().err


def test_rs_06_a_second_folder_adds_its_values(run, tmp_path):
    (tmp_path / "second").mkdir()
    (tmp_path / "second/gateway-admin-key").write_text("second-folder-key-123456789\n")
    (run.results / "junit.xml").write_text("second-folder-key-123456789")
    arguments = ["--runtime", str(tmp_path / "second"), "--runtime", str(run.runtime)]
    assert result_scan.main([*arguments, str(run.results)]) == 1


def test_rs_07_the_script_runs_on_its_own(run):
    (run.results / "junit.xml").write_text(PASSWORD)
    result = subprocess.run(
        [
            sys.executable,
            "-I",
            str(ROOT / "tests/support/result_scan.py"),
            "--runtime",
            str(run.runtime),
            str(run.results),
        ],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 1
    assert PASSWORD not in result.stdout + result.stderr


def jobs(workflow):
    text = (ROOT / ".github/workflows" / workflow).read_text()
    body = text.split("\njobs:\n", 1)[1]
    parts = re.split(r"(?m)^  ([a-z0-9-]+):\n", body)[1:]
    return dict(zip(parts[::2], parts[1::2]))


LIVE_JOBS = [
    ("checks.yml", "local-application"),
    *(("live-preview.yml", name) for name in jobs("live-preview.yml")),
]


@pytest.mark.parametrize("workflow, job", LIVE_JOBS)
def test_rs_08_each_live_job_checks_before_it_uploads(workflow, job):
    text = jobs(workflow)[job]
    before, upload = text.split("- uses: actions/upload-artifact@")
    last = before.rsplit("      - ", 1)[1]
    assert "id: result_check" in last and "if: always()" in last
    assert "tests/support/result_scan.py" in last
    assert "if: always() && steps.result_check.outcome == 'success'" in upload
    assert "PYTEST_ADDOPTS: --tb=short --assert=plain" in before.split("steps:")[0]
    # Every test container gets the same options.
    assert before.count("-e PYTEST_ADDOPTS") == before.count("docker run --rm")
