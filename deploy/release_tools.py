"""Small checks and edits the release workflow runs, so pull requests run them too.

    python3 deploy/release_tools.py check-version [--expect X.Y.Z]
    python3 deploy/release_tools.py stamp-chart --image REPO@sha256:DIGEST --output DIR
    python3 deploy/release_tools.py chart-image CHART.tgz
    python3 deploy/release_tools.py previous-version X.Y.Z TAG...
    python3 deploy/release_tools.py published-digest REFERENCE

check-version reads the version from pyproject.toml, the one place that states
it, and refuses when the chart, the chart's app version or the component
manifest name another one. stamp-chart copies the chart and writes the app
image, by digest, into the copy's default values. The committed chart is
never edited. published-digest asks the registry (with crane) for the digest
of a tag: it prints the digest, prints "absent" only when the registry says
the tag or repository does not exist, and fails on any other error, so a
network or permission problem never reads as "not published". Works on Python
3.9 and up.
"""

import argparse
import json
import re
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERSION = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")
IMAGE = re.compile(r"[a-z0-9][a-z0-9._/-]*(:[0-9]+)?[a-z0-9._/-]*@sha256:[0-9a-f]{64}")
APP_IMAGE_LINE = re.compile(r"^(  image:\s*)(\S+)\s*$", re.MULTILINE)


def toml_version(text):
    match = re.search(r'^version\s*=\s*"([^"]+)"', text, re.MULTILINE)
    if not match:
        raise ValueError("pyproject.toml states no version")
    return match.group(1)


def chart_fields(text):
    found = {}
    for line in text.splitlines():
        match = re.match(r"(version|appVersion):\s*(.*?)\s*$", line)
        if match and match.group(1) not in found:
            found[match.group(1)] = match.group(2).strip("\"'")
    return found


def disagreements(root=ROOT, expect=None):
    """Return a list of places that do not state the wheel's version."""
    version = toml_version((root / "pyproject.toml").read_text())
    problems = []
    if not VERSION.fullmatch(version):
        problems.append(f"pyproject.toml version {version!r} is not X.Y.Z")
    if expect is not None and expect != version:
        problems.append(f"requested {expect} but pyproject.toml states {version}")
    chart = chart_fields((root / "deploy/helm/keeplane/Chart.yaml").read_text())
    manifest = json.loads((root / "deploy/component-manifest.json").read_text())
    places = {
        "Chart.yaml version": chart.get("version"),
        "Chart.yaml appVersion": chart.get("appVersion"),
        "component manifest chart.version": manifest["chart"]["version"],
        "component manifest chart.app_version": manifest["chart"]["app_version"],
        "component manifest components.cli.version": manifest["components"]["cli"][
            "version"
        ],
    }
    for name, value in places.items():
        if value != version:
            problems.append(f"{name} is {value}, not {version}")
    return problems


def stamp_values(text, image):
    """Return values.yaml text with app.image set to a digest-pinned reference."""
    if not IMAGE.fullmatch(image or ""):
        raise ValueError("The app image must be repository@sha256:<digest>, not a tag")
    start = re.search(r"^app:\s*$", text, re.MULTILINE)
    if not start:
        raise ValueError("values.yaml has no app section")
    match = APP_IMAGE_LINE.search(text, start.end())
    following = re.search(r"^\S", text[start.end() :], re.MULTILINE)
    if not match or (following and match.start() > start.end() + following.start()):
        raise ValueError("values.yaml has no app.image line")
    return text[: match.start(2)] + image + text[match.end(2) :]


def stamp_chart(source, image, output):
    output = Path(output)
    if output.exists():
        raise ValueError(f"{output} already exists")
    shutil.copytree(source, output)
    values = output / "values.yaml"
    values.write_text(stamp_values(values.read_text(), image))
    return output


def chart_image(package):
    """The default app.image inside a packaged chart."""
    with tarfile.open(package, "r:gz") as bundle:
        member = next(
            (
                m
                for m in bundle.getmembers()
                if m.name.count("/") == 1 and m.name.endswith("/values.yaml")
            ),
            None,
        )
        if member is None:
            raise ValueError(f"{package} holds no values.yaml")
        text = bundle.extractfile(member).read().decode()
    start = re.search(r"^app:\s*$", text, re.MULTILINE)
    match = APP_IMAGE_LINE.search(text, start.end()) if start else None
    if not match:
        raise ValueError(f"{package} has no app.image default")
    return match.group(2)


def previous_version(version, tags):
    """The highest published vX.Y.Z tag below version, or None."""
    wanted = tuple(int(part) for part in version.split("."))
    found = []
    for tag in tags:
        match = re.fullmatch(r"v(\d+)\.(\d+)\.(\d+)", tag)
        if match:
            number = tuple(int(part) for part in match.groups())
            if number < wanted:
                found.append(number)
    return ".".join(map(str, max(found))) if found else None


NOT_FOUND = re.compile(
    r"MANIFEST_UNKNOWN|NAME_UNKNOWN|\b404\b|manifest unknown|name unknown",
    re.IGNORECASE,
)
DENIED = re.compile(r"\bDENIED\b", re.IGNORECASE)
SHA = re.compile(r"sha256:[0-9a-f]{64}")


def final_error(stderr):
    """The last line of stderr that starts with Error:, or an empty string."""
    lines = [line.strip() for line in stderr.splitlines() if line.strip()]
    errors = [line for line in lines if line.startswith("Error:")]
    return errors[-1] if errors else ""


def run_crane(crane, *args):
    try:
        return subprocess.run(
            (crane, *args),
            check=False,
            capture_output=True,
            text=True,
            timeout=120,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise ValueError(f"Could not ask the registry ({' '.join(args)})") from error


def published_digest(reference, crane="crane"):
    """The digest a registry holds for reference, or None when it is not there.

    None only when the registry reports the tag or repository as unknown. Any
    other failure (no network, denied, server error) raises ValueError. Only the
    final "Error:" line of crane's output is read. DENIED is absent only when a
    follow-up tag list of the repository reports it as unknown.
    """
    result = run_crane(crane, "digest", reference)
    output = result.stdout.strip()
    if result.returncode == 0:
        if not SHA.fullmatch(output):
            raise ValueError(f"The registry gave no digest for {reference}")
        return output
    error = final_error(result.stderr)
    if NOT_FOUND.search(error):
        return None
    if DENIED.search(error):
        # A registry may answer DENIED for a package that does not exist yet.
        # It counts as absent only when an authenticated tag list of the
        # repository then says the repository is unknown.
        repository = re.split(r"[:@]", reference.rsplit("/", 1)[-1])[0]
        repository = reference.rsplit("/", 1)[0] + "/" + repository
        listing = run_crane(crane, "ls", repository)
        if listing.returncode != 0 and NOT_FOUND.search(final_error(listing.stderr)):
            return None
    raise ValueError(
        f"Could not tell whether {reference} is published: "
        + (result.stderr.strip()[-300:] or f"exit code {result.returncode}")
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="action", required=True)
    check = sub.add_parser("check-version")
    check.add_argument("--expect")
    stamp = sub.add_parser("stamp-chart")
    stamp.add_argument("--image", required=True)
    stamp.add_argument("--output", required=True)
    package = sub.add_parser("chart-image")
    package.add_argument("package")
    previous = sub.add_parser("previous-version")
    previous.add_argument("version")
    previous.add_argument("tags", nargs="*")
    digest = sub.add_parser("published-digest")
    digest.add_argument("reference")
    digest.add_argument("--crane", default="crane", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    try:
        if args.action == "check-version":
            problems = disagreements(expect=args.expect)
            if problems:
                print("\n".join(problems), file=sys.stderr)
                return 1
            print(toml_version((ROOT / "pyproject.toml").read_text()))
        elif args.action == "stamp-chart":
            stamp_chart(ROOT / "deploy/helm/keeplane", args.image, args.output)
        elif args.action == "chart-image":
            print(chart_image(args.package))
        elif args.action == "published-digest":
            print(published_digest(args.reference, args.crane) or "absent")
        else:
            print(previous_version(args.version, args.tags) or "")
    except (ValueError, OSError, tarfile.TarError) as error:
        print(str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
