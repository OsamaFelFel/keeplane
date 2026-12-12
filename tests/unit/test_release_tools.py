"""Version agreement and chart image stamping for a release (REL-04 to REL-08)."""

import io
import json
import runpy
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TOOLS = runpy.run_path(str(ROOT / "deploy/release_tools.py"))
DIGEST = "sha256:" + "d" * 64
IMAGE = "ghcr.io/example/keeplane-postgres-cli-auth-trial@" + DIGEST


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
