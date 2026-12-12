"""Version agreement and chart image stamping for a release (REL-04 to REL-09)."""

import io
import json
import runpy
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TOOLS = runpy.run_path(str(ROOT / "deploy/release_tools.py"))
DIGEST = "sha256:" + "d" * 64
IMAGE = "ghcr.io/example/keeplane-server@" + DIGEST


def test_rel_04_every_place_states_the_wheel_version():
    assert TOOLS["disagreements"]() == []


def make_tree(tmp_path, wheel="0.2.0", chart="0.2.0", app="0.2.0"):
    (tmp_path / "deploy/helm/keeplane").mkdir(parents=True)
    (tmp_path / "pyproject.toml").write_text(f'[project]\nversion = "{wheel}"\n')
    (tmp_path / "deploy/helm/keeplane/Chart.yaml").write_text(
        f'name: keeplane\nversion: {chart}\nappVersion: "{app}"\n'
    )
    manifest = {
        "chart": {"version": "0.2.0", "app_version": "0.2.0"},
        "components": {"cli": {"version": "0.2.0"}},
    }
    (tmp_path / "deploy/component-manifest.json").write_text(json.dumps(manifest))
    return tmp_path


def test_rel_05_a_disagreeing_place_is_named(tmp_path):
    root = make_tree(tmp_path, chart="0.2.1", app="0.1.0")
    problems = TOOLS["disagreements"](root)
    assert any("Chart.yaml version is 0.2.1" in item for item in problems)
    assert any("Chart.yaml appVersion is 0.1.0" in item for item in problems)
    assert TOOLS["disagreements"](make_tree(tmp_path / "ok")) == []


def test_rel_05_a_requested_version_must_match(tmp_path):
    root = make_tree(tmp_path)
    assert TOOLS["disagreements"](root, expect="0.2.0") == []
    assert TOOLS["disagreements"](root, expect="0.3.0")


def test_rel_06_stamping_sets_only_the_app_image():
    text = (ROOT / "deploy/helm/keeplane/values.yaml").read_text()
    stamped = TOOLS["stamp_values"](text, IMAGE)
    changed = [
        (old, new)
        for old, new in zip(text.splitlines(), stamped.splitlines())
        if old != new
    ]
    assert len(changed) == 1 and changed[0][1] == "  image: " + IMAGE
    assert len(text.splitlines()) == len(stamped.splitlines())


@pytest.mark.parametrize(
    "image",
    ["ghcr.io/example/keeplane:0.1.0", "keeplane@sha256:abc", "", None, IMAGE + "x"],
)
def test_rel_06_stamping_refuses_a_tag_or_a_short_digest(image):
    text = (ROOT / "deploy/helm/keeplane/values.yaml").read_text()
    with pytest.raises(ValueError):
        TOOLS["stamp_values"](text, image)


def test_rel_06_the_copy_leaves_the_committed_chart_alone(tmp_path):
    before = (ROOT / "deploy/helm/keeplane/values.yaml").read_text()
    out = tmp_path / "chart"
    TOOLS["stamp_chart"](ROOT / "deploy/helm/keeplane", IMAGE, out)
    assert (out / "values.yaml").read_text() != before
    assert (ROOT / "deploy/helm/keeplane/values.yaml").read_text() == before
    with pytest.raises(ValueError):
        TOOLS["stamp_chart"](ROOT / "deploy/helm/keeplane", IMAGE, out)


def test_rel_07_the_default_image_is_read_back_from_a_package(tmp_path):
    values = TOOLS["stamp_values"](
        (ROOT / "deploy/helm/keeplane/values.yaml").read_text(), IMAGE
    )
    package = tmp_path / "keeplane-0.2.0.tgz"
    with tarfile.open(package, "w:gz") as bundle:
        data = values.encode()
        info = tarfile.TarInfo("keeplane/values.yaml")
        info.size = len(data)
        bundle.addfile(info, io.BytesIO(data))
    assert TOOLS["chart_image"](package) == IMAGE


def test_rel_08_the_previous_release_is_the_highest_lower_version():
    previous = TOOLS["previous_version"]
    tags = ["v0.1.0", "v0.1.1", "v0.2.0", "v0.10.0", "nightly", "v1.0.0-rc1", "0.1.5"]
    assert previous("0.2.0", tags) == "0.1.1"
    assert previous("0.10.1", tags) == "0.10.0"
    assert previous("0.1.0", tags) is None
    assert previous("0.1.0", []) is None


def fake_crane(tmp_path, *, code, out="", err=""):
    script = tmp_path / "crane"
    script.write_text(
        f"#!/bin/sh\nprintf '%s' '{out}'\nprintf '%s' '{err}' >&2\nexit {code}\n"
    )
    script.chmod(0o755)
    return str(script)


def test_rel_09_a_registry_digest_is_read_when_the_tag_exists(tmp_path):
    crane = fake_crane(tmp_path, code=0, out=DIGEST)
    assert TOOLS["published_digest"]("ghcr.io/x/y:1.0.0", crane) == DIGEST


@pytest.mark.parametrize(
    "error",
    [
        "Error: GET https://ghcr.io/v2/x/y/manifests/1.0.0: MANIFEST_UNKNOWN",
        "Error: GET https://ghcr.io/v2/x/y/manifests/1.0.0: NAME_UNKNOWN: not found",
        "Error: unexpected status code 404 Not Found",
    ],
)
def test_rel_09_only_a_not_found_answer_means_absent(tmp_path, error):
    crane = fake_crane(tmp_path, code=1, err=error)
    assert TOOLS["published_digest"]("ghcr.io/x/y:1.0.0", crane) is None


@pytest.mark.parametrize(
    "error",
    [
        "Error: GET https://ghcr.io/v2/: UNAUTHORIZED: authentication required",
        "Error: DENIED: permission_denied",
        "Error: dial tcp: lookup ghcr.io: no such host",
        "Error: unexpected status code 500 Internal Server Error",
        "",
    ],
)
def test_rel_09_any_other_failure_is_an_error_not_absent(tmp_path, error):
    crane = fake_crane(tmp_path, code=1, err=error)
    with pytest.raises(ValueError, match="Could not tell"):
        TOOLS["published_digest"]("ghcr.io/x/y:1.0.0", crane)


def test_rel_09_a_missing_crane_or_a_garbled_answer_is_an_error(tmp_path):
    with pytest.raises(ValueError, match="Could not ask"):
        TOOLS["published_digest"]("ghcr.io/x/y:1.0.0", str(tmp_path / "none"))
    crane = fake_crane(tmp_path, code=0, out="not a digest")
    with pytest.raises(ValueError, match="no digest"):
        TOOLS["published_digest"]("ghcr.io/x/y:1.0.0", crane)


def test_rel_09_the_command_prints_absent_or_fails(tmp_path, capsys):
    absent = fake_crane(tmp_path, code=1, err="Error: MANIFEST_UNKNOWN")
    assert TOOLS["main"](["published-digest", "r/x:1", "--crane", absent]) == 0
    assert capsys.readouterr().out.strip() == "absent"
    broken = fake_crane(tmp_path, code=1, err="Error: connection reset")
    assert TOOLS["main"](["published-digest", "r/x:1", "--crane", broken]) == 1


def fake_crane_script(tmp_path, body):
    script = tmp_path / "crane"
    script.write_text("#!/bin/sh\n" + body)
    script.chmod(0o755)
    return str(script)


def test_rel_09_only_the_final_error_line_is_read(tmp_path):
    crane = fake_crane_script(
        tmp_path,
        "echo 'note: tag 404 is a number, MANIFEST_UNKNOWN in a log' >&2\n"
        "echo 'Error: dial tcp: connection reset' >&2\nexit 1\n",
    )
    with pytest.raises(ValueError, match="Could not tell"):
        TOOLS["published_digest"]("ghcr.io/x/y:1.0.0", crane)
    crane = fake_crane_script(
        tmp_path,
        "echo 'Error: first try failed' >&2\n"
        "echo 'Error: GET manifests: MANIFEST_UNKNOWN' >&2\nexit 1\n",
    )
    assert TOOLS["published_digest"]("ghcr.io/x/y:1.0.0", crane) is None


def denied_crane(tmp_path, listing_error):
    return fake_crane_script(
        tmp_path,
        'if [ "$1" = digest ]; then echo "Error: DENIED: denied" >&2; exit 1; fi\n'
        f'echo "{listing_error}" >&2\nexit 1\n',
    )


def test_rel_09_denied_is_absent_only_when_the_tag_list_says_unknown(tmp_path):
    unknown = denied_crane(tmp_path, "Error: GET tags/list: NAME_UNKNOWN: not found")
    assert TOOLS["published_digest"]("ghcr.io/x/y:1.0.0", unknown) is None
    for error in ("Error: DENIED: denied", "Error: unauthorized", "Error: timeout"):
        crane = denied_crane(tmp_path, error)
        with pytest.raises(ValueError, match="Could not tell"):
            TOOLS["published_digest"]("ghcr.io/x/y:1.0.0", crane)
