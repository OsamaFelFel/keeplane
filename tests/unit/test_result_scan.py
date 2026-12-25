"""The check that keeps a live run's secrets out of uploaded results.

Cases: result-scan-cases.md.
"""

import base64
import gzip
import io
import json
import os
import re
import subprocess
import sys
import time
import zipfile
from pathlib import Path
from urllib.parse import quote

import pytest

from deploy.local import runtime_folder
from tests.support import redact_start_line, result_scan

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


def test_rs_06_a_second_folder_adds_its_values(run, tmp_path, capsys):
    (tmp_path / "second").mkdir()
    (tmp_path / "second/gateway-admin-key").write_text("second-folder-key-123456789\n")
    (tmp_path / "second/first-admin-password").write_text("another-password-987654321\n")
    (run.results / "junit.xml").write_text("second-folder-key-123456789")
    arguments = ["--runtime", str(tmp_path / "second"), "--runtime", str(run.runtime)]
    assert result_scan.main([*arguments, str(run.results)]) == 1
    assert "junit.xml: a secret value of this run" in capsys.readouterr().err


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


def refuse_listing(monkeypatch, refused):
    listing = os.scandir

    def scandir(path="."):
        if Path(path) == refused:
            raise PermissionError(13, "refused", str(path))
        return listing(path)

    monkeypatch.setattr(os, "scandir", scandir)


@pytest.mark.parametrize("fault", ["unreadable folder", "no password", "empty password"])
def test_rs_09_values_that_cannot_all_be_read_fail(run, capsys, monkeypatch, fault):
    (run.results / "junit.xml").write_text("ok")
    if fault == "unreadable folder":
        refuse_listing(monkeypatch, run.runtime / "app-link")
    elif fault == "no password":
        (run.runtime / "first-admin-password").unlink()
    else:
        (run.runtime / "first-admin-password").write_text("\n")
    assert run() == 1
    assert "were not checked" in capsys.readouterr().err


@pytest.mark.parametrize("fault", ["linked folder", "broken link", "unreadable folder"])
def test_rs_10_results_that_cannot_all_be_read_fail(
    run, tmp_path, capsys, monkeypatch, fault
):
    (run.results / "junit.xml").write_text("ok")
    (tmp_path / "elsewhere").mkdir()
    (tmp_path / "elsewhere/log.txt").write_text(PASSWORD)
    if fault == "linked folder":
        (run.results / "linked").symlink_to(tmp_path / "elsewhere")
    elif fault == "broken link":
        (run.results / "linked").symlink_to(tmp_path / "absent")
    else:
        refuse_listing(monkeypatch, run.results / "cases")
    assert run() == 1
    assert "could not be" in capsys.readouterr().err


def test_rs_11_an_unreadable_result_file_fails(run, capsys, monkeypatch):
    (run.results / "junit.xml").write_text("ok")
    reading = Path.read_bytes

    def read_bytes(path):
        if path.name == "junit.xml":
            raise PermissionError
        return reading(path)

    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    assert run() == 1
    assert "junit.xml: a file that could not be read" in capsys.readouterr().err


def zipped(name, data):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(name, data)
    return buffer.getvalue()


KEY = KEY_LINE.encode()
ENCODED = {
    **{
        f"base64 at offset {len(user) % 3}": base64.b64encode(
            f"{user}:{PASSWORD}".encode()
        )
        for user in ("ad", "adm", "admi")
    },
    "url-safe base64": base64.urlsafe_b64encode(b"\xfb\xef" + KEY),
    "url-encoded": quote(KEY_LINE, safe="").encode(),
    "escaped slashes": KEY.replace(b"/", b"\\/"),
    "hex": PASSWORD.encode().hex().encode(),
    "upper-case hex": PASSWORD.encode().hex().upper().encode(),
    "utf-16 little-endian": PASSWORD.encode("utf-16-le"),
    "utf-16 big-endian": PASSWORD.encode("utf-16-be"),
    "zip in a zip": zipped("inner.zip", zipped("log.txt", PASSWORD)),
    "gzip": gzip.compress(PASSWORD.encode()),
    "gzip in a zip": zipped("log.gz", gzip.compress(PASSWORD.encode())),
    "zip member name": zipped("inner.zip", zipped(f"{PASSWORD}.txt", "ok")),
}


@pytest.mark.parametrize("form", ENCODED)
def test_rs_12_other_forms_of_a_value_are_found(run, capsys, form):
    (run.results / "data.bin").write_bytes(b"before " + ENCODED[form] + b" after"
        if "zip" not in form else ENCODED[form])
    assert run() == 1
    assert "data.bin: a secret value of this run" in capsys.readouterr().err


CUT = zipped("log.txt", PASSWORD)[:-30]  # the end, with its list of members, lost


@pytest.mark.parametrize(
    "data",
    [
        zipped("a", zipped("b", zipped("c", zipped("d", "ok")))),
        b"\x1f\x8bbroken",
        CUT,
        zipped("inner.zip", CUT),
    ],
    ids=["too deep", "broken gzip", "zip cut short", "cut-short zip in a zip"],
)
def test_rs_13_an_archive_that_cannot_be_opened_fails(run, capsys, data):
    (run.results / "data.bin").write_bytes(data)
    assert run() == 1
    assert "could not be read" in capsys.readouterr().err


@pytest.mark.parametrize("kind", ["file", "folder"])
def test_rs_14_a_value_in_a_name_fails_and_is_not_printed(run, capsys, kind):
    if kind == "file":
        (run.results / f"{PASSWORD}.txt").write_text("ok")
    else:
        (run.results / PASSWORD).mkdir()
        (run.results / PASSWORD / "log.txt").write_text("ok")
    assert run() == 1
    said = capsys.readouterr()
    assert "in the file's name" in said.err and "[removed]" in said.err
    assert PASSWORD not in said.out + said.err


TOKEN = "Qw3rTy7uIoP9asDfGhJk"


@pytest.mark.parametrize(
    "text",
    [
        json.dumps([{"name": "keeplane_session", "value": TOKEN, "path": "/"}]),
        json.dumps({"csrftoken": TOKEN}),
        json.dumps({"log": json.dumps({"name": "sessionid", "value": TOKEN})}),
        f"<code>fill(&quot;{TOKEN}&quot;)</code>",
    ],
    ids=["cookie object", "cookie key", "escaped cookie", "typed with entities"],
)
def test_rs_15_cookie_fields_and_entity_quoted_values_are_removed(run, text):
    (run.results / "data.json").write_text(text)
    assert run() == 0
    cleaned = (run.results / "data.json").read_text()
    assert TOKEN not in cleaned and "[removed]" in cleaned
    if cleaned.startswith(("[", "{")):
        json.loads(cleaned)


@pytest.mark.parametrize("repeat", [b"keeplane_", b'fill("', b"fill(&quot;"])
def test_rs_16_long_repeats_are_scanned_in_bounded_time(repeat):
    data = repeat * (1_000_000 // len(repeat))
    started = time.monotonic()
    assert result_scan.redact(data) == data
    assert time.monotonic() - started < 30


def upload_and_check(text):
    """The paths a job uploads, and those each of its checks reads."""
    upload = text.split("- uses: actions/upload-artifact@")[1]
    block = re.search(r"path: (\|\n(?:            .+\n)+|.+\n)", upload).group(1)
    uploaded = [line for line in block.split() if line != "|" and line[0] != "!"]
    results = re.search(r"RESULTS: \$\{\{ github\.workspace \}\}/(\S+)", text)
    checks = [
        line.split('"$KEEPLANE_RUNTIME_DIR" ', 1)[1]
        for line in text.splitlines()
        if "tests/support/result_scan.py" in line
    ]
    paths = [
        [
            results.group(1) if word == '"$RESULTS"' else word
            for word in check.split()
        ]
        for check in checks
    ]
    return [path.rstrip("/") for path in uploaded], paths, checks


@pytest.mark.parametrize("workflow, job", LIVE_JOBS)
def test_rs_17_each_check_reads_what_is_uploaded_and_can_fail(workflow, job):
    uploaded, paths, checks = upload_and_check(jobs(workflow)[job])
    assert checks and all(line.startswith(("test-results", '"$RESULTS"')) for line in checks)
    for scanned in paths:
        assert sorted(scanned) == sorted(uploaded)
    text = jobs(workflow)[job]
    assert not re.search(r"result_scan\.py.*\|\|", text)
    for step in text.split("      - "):
        if "result_scan.py" in step:
            assert "continue-on-error" not in step


def test_rs_18_the_first_preview_is_checked_and_holds_the_upload():
    text = jobs("checks.yml")["local-application"]
    first = text.index("id: result_check_first")
    assert first < text.index("- name: Upgrade a preview to the gateway's TLS link")
    step = text[first:].split("      # ", 1)[0]
    assert "if: always()" in step and "tests/support/result_scan.py" in step
    assert "steps.result_check_first.outcome != 'failure'" in text.split(
        "- uses: actions/upload-artifact@"
    )[1]


@pytest.mark.parametrize(
    "config", ["tests/browser/playwright.config.ts", "tests/browser-e2e/playwright.config.ts"]
)
def test_rs_19_ci_keeps_no_recording_or_page_snapshot(config):
    text = (ROOT / config).read_text()
    assert re.search(r"trace: (process\.env\.CI \? 'off' : .+|'off'),", text)
    for workflow in ("checks.yml", "live-preview.yml"):
        for name, body in jobs(workflow).items():
            for step in body.split("      - "):
                if re.search(r"run:[^\n]*(npm test|playwright test)|\n\s+npx playwright test", step):
                    if (workflow, name) in LIVE_JOBS:
                        assert 'PLAYWRIGHT_NO_COPY_PROMPT: "1"' in step, name


def test_rs_20_the_kind_kubeconfig_is_one_of_the_secret_files():
    assert "kind-kubeconfig" in runtime_folder.SECRET_ENTRIES


@pytest.mark.parametrize("workflow, job", [
    ("kubernetes-live.yml", "kind"), ("kubernetes-live.yml", "app-link"),
    ("kubernetes-live.yml", "release-path"), ("release.yml", "build-test"),
])
def test_rs_21_the_jobs_that_hold_the_links_ca_key_check_before_upload(workflow, job):
    text = jobs(workflow)[job]
    # The last upload is the results'.
    before, upload = text.rsplit("- uses: actions/upload-artifact@", 1)
    last = before.rsplit("      - ", 1)[1]
    assert "id: result_check" in last and "if: always()" in last
    assert "run: python3 tests/support/result_scan.py " in last
    assert '--runtime "$KEEPLANE_RUNTIME_DIR" "$RESULTS"' in last
    assert "if: always() && steps.result_check.outcome == 'success'" in upload
    assert "continue-on-error" not in last and "||" not in last
    results = re.search(r"RESULTS: (\S+)",
                        (ROOT / ".github/workflows" / workflow).read_text()
                        if workflow == "release.yml" else text).group(1)
    assert f"path: {results}/" in upload


def test_rs_21_a_signing_secret_file_is_looked_for(run, capsys):
    value = "planted-signing-value-0123456789abcdef"
    (run.runtime / "kind-protected").mkdir()
    (run.runtime / "kind-protected/signing-secret").write_text(value)
    (run.results / "logs.txt").write_text(value)
    assert run() == 1
    said = capsys.readouterr()
    assert "logs.txt: a secret value of this run" in said.err
    assert value not in said.out + said.err


@pytest.mark.parametrize("name, pack", [
    ("gateway.dump", bytes), ("gateway.dump.gz", gzip.compress),
])
def test_rs_22_a_database_dump_is_found(run, capsys, name, pack):
    (run.results / name).write_bytes(pack(b"PGDMP\x01\x10\x00 rows"))
    assert run() == 1
    assert f"{name}: a PostgreSQL dump" in capsys.readouterr().err


def test_rs_23_one_line_of_a_gateway_log_is_redacted(run):
    value = "planted-gateway-value-0123456789abcdef"
    (run.runtime / "kind-protected").mkdir()
    (run.runtime / "kind-protected/gateway-db-password").write_text(value)
    log = run.results / "logs.txt"
    start = "[pod/keeplane-gateway-0/agentgateway]     url: postgresql://keeplane:"
    other = (start + "${KEEPLANE_DB_PASSWORD}@postgres:5432/keeplane\n"
             "[pod/keeplane-app-1/app] url: postgresql://keeplane:kept@postgres\n")
    # Nothing after the value changes, a later "@" on the line included.
    rest = "@postgres:5432/keeplane?application_name=a@b"
    log.write_text(f"{start}{value}{rest}\n{other}")
    redact_start_line.main([log, run.results / "missing.txt"])
    assert log.read_text() == f"{start}[redacted]{rest}\n{other}"
    assert run() == 0


@pytest.mark.parametrize("workflow, job", [
    ("kubernetes-live.yml", "release-path"), ("release.yml", "build-test"),
    ("kubernetes-live.yml", "app-link"),
])
def test_rs_23_the_collected_logs_are_redacted_before_the_check(workflow, job):
    text = jobs(workflow)[job]
    said = text.index("tests/support/redact_start_line.py")
    assert text.index("name: Record the cluster state") < said
    assert said < text.index("id: result_check")


def test_rs_24_a_marked_text_is_removed_or_holds_the_upload(run, capsys):
    text = "kpmark-" + "0123456789abcdef" * 2
    report = run.results / "junit.xml"
    report.write_text(f"<failure>{text}</failure>")
    assert run() == 0
    assert report.read_text() == "<failure>kpmark-[removed]</failure>"
    with zipfile.ZipFile(run.results / "trace.zip", "w") as archive:
        archive.writestr("log.txt", text)
    assert run() == 1
    said = capsys.readouterr()
    assert "trace.zip: marked text" in said.err and text not in said.out + said.err
