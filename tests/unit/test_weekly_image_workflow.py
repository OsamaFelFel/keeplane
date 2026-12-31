"""The weekly no-cache image build and the words it fails with.

Cases: tests/unit/weekly-image-cases.md (WI-01 to WI-07). No Docker and no network: the
workflow is read as text, and the summary is made from logs written here.
"""

import re
import runpy
import subprocess
from pathlib import Path

import pytest

from tests.integration import test_runtime_image

ROOT = Path(__file__).resolve().parents[2]
TEXT = (ROOT / ".github/workflows/weekly-image.yml").read_text()
TRIGGERS = TEXT.split("\non:\n")[1].split("\npermissions:\n")[0]
STEPS = re.split(r"^      - ", TEXT.split("\n    steps:\n")[1], flags=re.MULTILINE)[1:]
summary = runpy.run_path(str(ROOT / ".github/scripts/weekly_image_summary.py"))["summary"]


def test_wi_01_it_runs_weekly_or_by_hand_and_never_for_a_pull_request():
    assert re.findall(r"^  (\w+):", TRIGGERS, re.MULTILINE) == ["schedule", "workflow_dispatch"]
    (cron,) = re.findall(r'cron: "(.+)"', TRIGGERS)
    minute, hour, day, month, weekday = cron.split()
    assert int(minute) not in (0, 30) and hour.isdigit() and weekday.isdigit()
    assert (day, month) == ("*", "*")
    assert "\n    if: github.repository == 'OsamaFelFel/keeplane'\n" in TEXT


def test_wi_02_it_reads_the_repository_only_and_holds_no_secret():
    assert re.findall(r"^( *)permissions:\n((?:  .+\n)+)", TEXT, re.MULTILINE) == [
        ("", "  contents: read\n")]
    assert re.findall(r"^  ([\w-]+):$", TEXT.split("\njobs:\n")[1], re.MULTILINE) == [
        "weekly-image"]
    for forbidden in ("secrets.", "github.token", "GITHUB_TOKEN", "GH_TOKEN", "upload-artifact",
                      "docker login", "docker push", "git push", "gh api", "gh issue"):
        assert forbidden not in TEXT, forbidden
    assert "          ref: main\n          persist-credentials: false\n" in STEPS[0]
    # No other expression, so no secret or token in any spelling.
    assert set(re.findall(r"\$\{\{(.*?)\}\}", TEXT, re.DOTALL)) == {
        " !cancelled() ",
        " !cancelled() && steps.server.outcome == 'success' ",
        " !cancelled() && steps.preview.outcome == 'success' "}
    assert TEXT.count("permissions:") == 1
    for forbidden in ("--push", "crane", "--output", "inputs:"):
        assert forbidden not in TEXT, forbidden


def test_wi_03_every_action_is_pinned_to_a_commit():
    actions = re.findall(r"uses: (.+)", TEXT)
    assert actions
    for action in actions:
        assert re.fullmatch(r"[\w./-]+@[0-9a-f]{40} # v\d+(\.\d+)*", action), action


def test_wi_04_both_images_are_built_from_nothing_and_checked():
    for target in ("server", "preview"):
        build = TEXT.split(f"--target {target}")[0].rsplit("docker build", 1)[1]
        assert "--no-cache --pull" in build
        assert f"build-{target}.log" in TEXT and f"record-{target}.log" in TEXT
    for variant in ("postgres", "preview"):
        for test in ("test_system_packages_are_recorded", "test_runtime_image"):
            assert f"tests/integration/test_runtime_image.py::{test}[{variant}]" in TEXT
    # A step that writes a log still fails with the command before `tee`.
    for step in STEPS:
        if "| tee " in step:
            assert "        run: |\n          set -o pipefail\n" in step, step.splitlines()[0]
    assert "        if: failure()\n" in STEPS[-1]
    assert "continue-on-error" not in TEXT and "||" not in TEXT


def apk(*constraints):
    """BuildKit's lines when apk can't select packages."""
    lines = ["#9 0.8 ERROR: unable to select packages:"]
    for found, wanted in constraints:
        lines += [f"#9 0.8   {found}:", f"#9 0.8     breaks: world[{wanted}]"]
    return "\n".join(lines) + "\n"


def record_log(monkeypatch, variant, database):
    """What the real record test says about an image with this package database."""
    monkeypatch.setenv(f"KEEPLANE_RUNTIME_{variant.upper()}_IMAGE", "image")
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(
        a, 0, database, ""))
    with pytest.raises(AssertionError) as failed:
        test_runtime_image.test_system_packages_are_recorded(variant)
    return "E   AssertionError: " + str(failed.value).splitlines()[0] + "\n"


def test_wi_05_a_pin_alpine_no_longer_serves_is_named_with_its_fix(tmp_path):
    (tmp_path / "build-server.log").write_text(
        apk(("libpq-18.8-r0", "libpq=18.7-r0"), ("gcc-16.1.0-r0", "gcc~15.2.0")))
    text = summary(tmp_path)
    assert "no longer served by Alpine: `gcc~15.2.0`, `libpq=18.7-r0`." in text
    assert "components/control-plane/Dockerfile" in text
    assert "licence record is behind" not in text and "Something else" not in text


def test_wi_05_alpine_not_reachable_is_not_called_a_pin(tmp_path):
    (tmp_path / "build-server.log").write_text(
        "#9 0.8 WARNING: fetching https://dl-cdn.alpinelinux.org/x: DNS: transient error\n"
        "#9 0.8 ERROR: unable to select packages:\n#9 0.8   gcc (no such package):\n"
        "#9 0.8     required by: world[gcc~15.2.0]\n")
    assert "Something else failed" in summary(tmp_path)


def test_wi_07_hostile_words_are_not_printed(tmp_path):
    (tmp_path / "build-server.log").write_text(
        "unable to select packages\n breaks: world[a=<b>x</b>]\n breaks: world[a`b=1]\n")
    (tmp_path / "record-server.log").write_text(
        "Update runtime-sources.json (origin: version, commit): "
        "{'a': \"<b>x</b>: ['c']\", 'b`c': \"1: ['c']\"}\n")
    text = summary(tmp_path)
    assert "<b>" not in text and "Something else failed" in text


def test_wi_06_a_record_behind_the_image_names_the_packages(tmp_path, monkeypatch):
    database = "P:sqlite-libs\nV:9.9.9-r0\no:sqlite\nc:" + "a" * 40 + "\n"
    (tmp_path / "record-preview.log").write_text(record_log(monkeypatch, "preview", database))
    text = summary(tmp_path)
    assert "`sqlite` (now 9.9.9-r0)" in text and "`openssl` (now not installed)" in text
    assert "collect_runtime_sources.py" in text and "a" * 40 not in text
    assert "no longer served" not in text and "Something else" not in text


@pytest.mark.parametrize("log", [
    "", "#9 ERROR: fetch failed token=made-up-0000\n",
    "#9 ERROR: unable to select packages:\n#9   made-up-0000 (no such package)\n"])
def test_wi_07_anything_else_is_said_to_be_else_and_no_log_line_is_printed(tmp_path, log):
    (tmp_path / "build-server.log").write_text(log)
    text = summary(tmp_path)
    assert "Something else failed" in text and "made-up" not in text
    assert summary(tmp_path / "missing") == text
