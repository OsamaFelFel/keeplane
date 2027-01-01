"""Write the hashed requirement files that some workflows install from.

Run from the repository root after changing a version in tests/requirements.txt
or a file it includes (needs uv and the public package index):

    python3 tests/hash_requirements.py

Each file lists every package, dependencies included, with the hashes of that
version's wheels. Versions already in a file are kept unless a pin requires
another one.
"""

import json
import re
import subprocess
import tempfile
import urllib.request
from pathlib import Path

TESTS = Path(__file__).resolve().parent
ALL = TESTS / "requirements-locked.txt"
PYTEST = TESTS / "requirements-locked-pytest.txt"


def resolve(source, previous, *options):
    """The name and version of every package, for Python 3.12 on Linux."""
    with tempfile.TemporaryDirectory() as folder:
        output = Path(folder) / "resolved.txt"
        if previous.exists():  # uv prefers the versions already in the output file
            pins = re.findall(r"^[\w.-]+==[\w.]+", previous.read_text(), re.MULTILINE)
            output.write_text("\n".join(pins) + "\n")
        subprocess.run(
            [
                "uv",
                "pip",
                "compile",
                str(source),
                "--python-version",
                "3.12",
                "--python-platform",
                "linux",
                "--only-binary",
                ":all:",
                "--no-header",
                "--no-annotate",
                "--quiet",
                "-o",
                str(output),
                *options,
            ],
            check=True,
        )
        return re.findall(r"^([\w.-]+)==([\w.]+)", output.read_text(), re.MULTILINE)


def write(target, packages):
    lines = [
        "# Written by tests/hash_requirements.py; do not edit by hand. Install with",
        "# --require-hashes --only-binary=:all: --no-deps.",
    ]
    for name, version in packages:
        url = f"https://pypi.org/pypi/{name}/{version}/json"
        with urllib.request.urlopen(url, timeout=60) as reply:
            files = json.load(reply)["urls"]
        hashes = sorted(
            f["digests"]["sha256"] for f in files if f["packagetype"] == "bdist_wheel"
        )
        if not hashes:
            raise SystemExit(f"{name} {version} has no wheel")
        lines.append(f"{name}=={version} \\")
        lines.append(" \\\n".join(f"    --hash=sha256:{h}" for h in hashes))
    target.write_text("\n".join(lines) + "\n")


def main():
    write(ALL, resolve(TESTS / "requirements.txt", ALL))
    # The environment that scores a task gets pytest alone, at the same versions.
    wanted = re.search(
        r"^pytest==[\w.]+", (TESTS / "requirements.txt").read_text(), re.MULTILINE
    ).group(0)
    with tempfile.TemporaryDirectory() as folder:
        source = Path(folder) / "pytest.in"
        source.write_text(wanted + "\n")
        write(PYTEST, resolve(source, PYTEST, "--constraint", str(ALL)))


if __name__ == "__main__":
    main()
