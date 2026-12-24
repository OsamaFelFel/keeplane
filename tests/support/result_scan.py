"""Keep a live run's secrets out of the results CI uploads.

    python3 tests/support/result_scan.py --runtime <folder> <results>...

Run by the workflows as the step before an upload, with the system Python. It
removes session cookies, tokens and typed values from the text of the results,
then looks in every file, and inside every zip file, for the secret values of
this run's preview (read here from its runtime folder) and for any cookie or
token it could not remove. It exits 1 when it finds one, and the workflow then
uploads nothing. It prints file names and kinds only, never a value.
"""

import argparse
import re
import sys
import zipfile
from pathlib import Path

REMOVED = "[removed]"
SECRET_FILES = ("first-admin-password", "*-key", "*-password", "*.key")
# What a client's call log or a diagnostic can hold, whoever made the value.
# The group named "value" is removed; the rest stays.
SHAPES = {
    "a request header": re.compile(
        rb"- (?:cookie|set-cookie|authorization|x-csrftoken|x-api-key): "
        rb"(?!\[removed\])(?P<value>[^\"\\\r\n<]{8,})",
        re.IGNORECASE,
    ),
    "a session cookie": re.compile(
        rb"(?:keeplane_[a-z_]+|sessionid|csrftoken)="
        rb"(?P<value>[A-Za-z0-9._:~+/-]{16,})"
    ),
    "a bearer token": re.compile(rb"Bearer +(?P<value>[A-Za-z0-9._~+/=-]{20,})"),
    "a typed value": re.compile(
        rb"\bfill\((?P<quote>\\*\")(?!\[removed\])(?P<value>[^\r\n]+?)(?P=quote)\)"
    ),
}


def secret_values(folders):
    """The values to look for: whole for one-line files, each line of a key."""
    values = set()
    for folder in folders:
        for pattern in SECRET_FILES:
            for path in Path(folder).rglob(pattern):
                if path.is_file():
                    lines = path.read_bytes().split()
                    values.update(
                        line
                        for line in lines
                        if len(line) >= 16 and not line.startswith(b"-----")
                    )
    return values


def files(results):
    for result in map(Path, results):
        if result.is_file():
            yield result
        elif result.is_dir():
            yield from sorted(p for p in result.rglob("*") if p.is_file())


def _remove(match):
    start, end = match.span("value")
    whole = match.group(0)
    return (
        whole[: start - match.start()]
        + REMOVED.encode()
        + whole[end - match.start() :]
    )


def redact(data):
    for shape in SHAPES.values():
        data = shape.sub(_remove, data)
    return data


def contents(path):
    """The file's bytes, and those of each member when it is a zip file."""
    yield path.read_bytes()
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as archive:
            for member in archive.namelist():
                yield archive.read(member)


def scrub(path):
    """Remove the shapes from a text file, where this user may rewrite it."""
    data = path.read_bytes()
    if b"\0" in data:
        return
    clean = redact(data)
    if clean != data:
        try:
            path.write_bytes(clean)
        except PermissionError:
            pass  # a container's own file: the scan below still finds it


def findings(path, values):
    found = set()
    for data in contents(path):
        if any(value in data for value in values):
            found.add("a secret value of this run")
        found.update(name for name, shape in SHAPES.items() if shape.search(data))
    return sorted(found)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--runtime", action="append", required=True)
    parser.add_argument("results", nargs="+")
    arguments = parser.parse_args(argv)
    try:
        values = secret_values(arguments.runtime)
    except OSError:
        print("The runtime folder could not be read.", file=sys.stderr)
        return 1
    if not values:
        print(
            "No secret values were found in the runtime folder, so the results "
            "were not checked.",
            file=sys.stderr,
        )
        return 1
    checked, failed = 0, False
    for path in files(arguments.results):
        checked += 1
        try:
            scrub(path)
            found = findings(path, values)
        except (OSError, zipfile.BadZipFile, RuntimeError, NotImplementedError):
            found = ["a file that could not be read"]
        for kind in found:
            failed = True
            print(f"{path}: {kind}", file=sys.stderr)
    print(f"Checked {checked} result files against {len(values)} values.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
