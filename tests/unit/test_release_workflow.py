"""Structure of the release workflow (REL-10 to REL-12)."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TEXT = (ROOT / ".github/workflows/release.yml").read_text()


def job(name):
    jobs = TEXT[TEXT.index("\njobs:\n") :]
    match = re.search(
        rf"^  {name}:\n(.*?)(?=^  [a-z][a-z-]*:\n|\Z)", jobs, re.MULTILINE | re.DOTALL
    )
    assert match, f"no job {name}"
    return match.group(1)


def permissions(block):
    match = re.search(r"^    permissions:\n((?:      .*\n)+)", block, re.MULTILINE)
    assert match, "the job states no permissions"
    return dict(
        line.strip().split(": ") for line in match.group(1).splitlines() if line.strip()
    )


def test_rel_10_write_access_is_only_in_the_publish_job():
    assert re.search(r"^permissions:\n  contents: read\n", TEXT, re.MULTILINE)
    assert permissions(job("build-test")) == {"contents": "read", "packages": "read"}
    assert permissions(job("publish")) == {"contents": "write", "packages": "write"}
    assert re.search(r"^    needs: build-test$", job("publish"), re.MULTILINE)
    assert "write" not in permissions(job("build-test")).values()
    assert re.search(r"^on:\n  workflow_dispatch:", TEXT, re.MULTILINE)
    assert "pull_request" not in TEXT.split("jobs:")[0].split("\non:")[1]


def test_rel_11_the_publish_job_builds_nothing():
    publish = job("publish")
    for forbidden in (
        "docker build",
        "npm ",
        "pip ",
        "pytest",
        "kind ",
        "helm package",
        "stamp-chart",
        "setup-node",
        "wheel",
    ):
        assert forbidden not in publish.replace("-whl", ""), forbidden
    assert "actions/download-artifact@" in publish
    assert "name: release-handoff" in publish
    build = job("build-test")
    assert "name: release-handoff" in build and "actions/upload-artifact@" in build
    for forbidden in (
        "crane push",
        "helm push",
        "gh release",
    ):
        assert forbidden not in build, forbidden
    # The one login in build-test is the read-only one that fetches the
    # previous release: token on stdin, never in an argument, logged out after.
    step = build.split("- name: Fetch the previous release")[1].split("- name:")[0]
    logins = re.findall(r"^.*(?:auth|registry) login.*$", build, re.MULTILINE)
    assert len(logins) == 2
    for line in logins:
        assert line.lstrip().startswith("printf '%s' \"$GITHUB_TOKEN\" |")
        assert line.endswith("--password-stdin")
        assert line in step
    assert "crane auth logout ghcr.io" in step
    assert "helm registry logout ghcr.io" in step
    assert "--password " not in build


def test_rel_12_the_existing_version_check_fails_closed_and_can_resume():
    publish = job("publish")
    assert publish.count("release_tools.py published-digest") == 2
    # No error-swallowing test of the registry.
    assert not re.search(r"crane digest[^\n]*(\|\||>\s*/dev/null|2>&1)", publish)
    assert not re.search(r"helm show chart[^\n]*(\|\||2>&1)", publish)
    check = publish.index("Check the hand-over")
    push_image = publish.index("name: Push the image")
    verify = publish.index("Check the pushed image is the tested one")
    push_chart = publish.index("name: Push the chart")
    release = publish.index("gh release create")
    assert check < push_image < verify < push_chart < release
    # An image or chart with other content refuses; the tested content skips.
    assert '"$image_state" != "$digest"' in publish
    assert "PUSH_IMAGE" in publish and "PUSH_CHART" in publish
    assert (
        'test "$(crane digest "ghcr.io/$OWNER/$IMAGE_NAME:$VERSION")" = "$DIGEST"'
        in publish
    )
    assert "delete that package version" in publish
    # The hand-over must hold exactly the tested manifest before it is pushed.
    assert publish.index('["manifests"]') < publish.index("crane push")
    assert 'print(m[0]["digest"])' in publish and '= "$DIGEST"' in publish


def test_rel_14_helm_pull_destinations_exist_first():
    # helm pull does not create its destination folder.
    for name in ("build-test", "publish"):
        block = job(name)
        for pull in re.findall(r"helm pull .*--destination \"([^\"]+)\"", block):
            assert f'mkdir -p "{pull}"' in block, pull
    assert 'mkdir -p "$RUNNER_TEMP/previous"' in job("build-test")
