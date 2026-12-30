"""Native checks for explicitly supplied packaged runtime images."""

import json
import os
import subprocess
from pathlib import Path

import pytest

SOURCES = (
    Path(__file__).resolve().parents[2]
    / "components/control-plane/licenses/runtime-sources.json"
)


@pytest.mark.parametrize("variant", ["preview", "postgres"])
def test_runtime_image(variant):
    image = os.environ.get(f"KEEPLANE_RUNTIME_{variant.upper()}_IMAGE")
    if not image:
        pytest.skip(f"Set KEEPLANE_RUNTIME_{variant.upper()}_IMAGE to a packaged image")
    probe = Path(__file__).resolve().parents[1] / "fixtures/runtime_image_probe.py"
    result = subprocess.run(
        [
            "docker",
            "run",
            "--rm",
            "--network",
            "none",
            "--read-only",
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges",
            "--tmpfs",
            "/state:uid=65532,gid=65532,mode=0700",
            "--tmpfs",
            "/tmp:uid=65532,gid=65532,mode=0700",
            "-e",
            "PYTHONDONTWRITEBYTECODE=1",
            "-v",
            f"{probe}:/probe.py:ro",
            "--entrypoint",
            "python",
            image,
            "/probe.py",
            variant,
        ],
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("variant", ["preview", "postgres"])
def test_system_packages_are_recorded(variant):
    """Each system package in the image is built from the recipe the record names."""
    image = os.environ.get(f"KEEPLANE_RUNTIME_{variant.upper()}_IMAGE")
    if not image:
        pytest.skip(f"Set KEEPLANE_RUNTIME_{variant.upper()}_IMAGE to a packaged image")
    database = subprocess.run(
        ["docker", "run", "--rm", "--network", "none", "--entrypoint", "cat",
         image, "/lib/apk/db/installed"],
        check=True, capture_output=True, text=True, timeout=120,
    ).stdout
    installed, versions = {}, {}
    for block in database.split("\n\n"):
        fields = dict(
            line.split(":", 1) for line in block.splitlines() if ":" in line
        )
        if "o" in fields:  # a virtual package has no origin
            installed.setdefault(fields["o"], set()).add(fields["c"])
            versions[fields["o"]] = fields["V"]
    record = json.loads(SOURCES.read_text())
    recorded = {
        recipe["origin"]: recipe["url"].split("/aports/")[1].split("/")[0]
        for recipe in record["recipes"]
    }
    if variant == "preview":
        del recorded["postgresql18"]  # only the PostgreSQL package has libpq
    stale = {
        origin: f"{versions.get(origin, 'not installed')}: "
        f"{sorted(installed.get(origin, ()))}"
        for origin in installed.keys() | recorded.keys()
        if installed.get(origin) != {recorded.get(origin)}
    }
    assert not stale, f"Update {SOURCES.name} (origin: version, commit): {stale}"


pytestmark = [pytest.mark.live, pytest.mark.infrastructure]
