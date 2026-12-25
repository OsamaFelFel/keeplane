"""Keep a live run's secrets out of the results CI uploads.

    python3 tests/support/result_scan.py --runtime <folder> <results>...

Run by the workflows as the step before an upload, with the system Python. It
removes session cookies, tokens and typed values from the text of the results,
then looks in every file and file name, and inside every zip and gzip, for the
secret values of this run's preview (read here from its runtime folder) and for
any cookie or token it could not remove, and for a PostgreSQL dump, which can
hold what a database stores. It exits 1 when it finds one, and the
workflow then uploads nothing. It prints file names and kinds only, never a
value.

It does not cover part of a value, a value shown in an image, or a value quoted
in an error text such as unexpected value "...".
"""

import argparse
import base64
import gzip
import io
import os
import re
import sys
import zipfile
import zlib
from pathlib import Path
from urllib.parse import quote

REMOVED = "[removed]"
SECRET_FILES = ("first-admin-password", "*-key", "*-password", "*-secret", "*.key")
# What a client's call log or a diagnostic can hold, whoever made the value.
# The group named "value" is removed; the rest stays.
SHAPES = {
    "a request header": re.compile(
        rb"- (?:cookie|set-cookie|authorization|x-csrftoken|x-api-key): "
        rb"(?!\[removed\])(?P<value>[^\"\\\r\n<]{8,})",
        re.IGNORECASE,
    ),
    # The marked text of the checks of the gateway's log (log_text.py).
    "marked text": re.compile(rb"kpmark-(?P<value>[0-9a-f]{32})"),
    "a session cookie": re.compile(
        rb"(?:keeplane_[a-z_]{1,40}|sessionid|csrftoken)="
        rb"(?P<value>[A-Za-z0-9._:~+/-]{16,})"
    ),
    "a session cookie in a field": re.compile(
        rb'"(?:keeplane_session|sessionid|csrftoken)\\*"\s*'
        rb'(?::|,\s*\\*"value\\*"\s*:)\s*\\*"(?P<value>[A-Za-z0-9._:~+/-]{16,})'
    ),
    "a bearer token": re.compile(rb"Bearer +(?P<value>[A-Za-z0-9._~+/=-]{20,})"),
    "a typed value": re.compile(
        rb"\bfill\((?P<quote>\\*\"|&quot;)(?!\[removed\])(?P<value>[^\r\n]{1,2000}?)(?P=quote)\)"
    ),
}


def _unreadable(error):
    raise error


def _walk(folder):
    """Every path below a folder; one that cannot be listed is an error."""
    for base, folders, names in os.walk(folder, onerror=_unreadable):
        links = [name for name in folders if os.path.islink(os.path.join(base, name))]
        yield from (Path(base, name) for name in sorted(links + names))


def secret_values(folders):
    """The values to look for: whole for one-line files, each line of a key."""
    values = set()
    for folder in folders:
        found = [
            path
            for path in _walk(folder)
            if any(path.match(pattern) for pattern in SECRET_FILES)
        ]
        if Path(folder, "first-admin-password") not in found:
            raise FileNotFoundError(folder)
        for path in found:
            lines = [
                line
                for line in path.read_bytes().split()
                if len(line) >= 16 and not line.startswith(b"-----")
            ]
            if not lines:
                raise ValueError(path.name)
            values.update(lines)
    return values


def forms(values):
    """Each value as it is, URL-encoded, JSON-escaped, hex, UTF-16 and in base64."""
    found = set()
    for value in values:
        found.update(
            (value, quote(value, safe="").encode(), value.replace(b"/", b"\\/"))
        )
        found.update((value.hex().encode(), value.hex().upper().encode()))
        text = value.decode("latin-1")
        found.update((text.encode("utf-16-le"), text.encode("utf-16-be")))
        for shift in range(3):
            # Only the characters that do not depend on the bytes around it.
            whole = (shift + len(value)) // 3 * 4
            coded = base64.b64encode(b"\0" * shift + value)[4 if shift else 0 : whole]
            found.update((coded, coded.replace(b"+", b"-").replace(b"/", b"_")))
    return found


def files(results):
    for result in map(Path, results):
        if result.is_dir():
            yield from _walk(result)
        elif result.is_file():
            yield result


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


def contents(data, depth=0):
    """The bytes, and those of each member when they are a zip or gzip."""
    yield data
    packed = data.startswith(b"\x1f\x8b")
    if packed or zipfile.is_zipfile(io.BytesIO(data)):
        if depth == 3:
            raise zipfile.BadZipFile
        if packed:
            yield from contents(gzip.decompress(data), depth + 1)
            return
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            for member in archive.namelist():
                yield from contents(archive.read(member), depth + 1)
    elif data.startswith(b"PK\x03\x04"):
        raise zipfile.BadZipFile  # cut short: its members cannot be listed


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


def shown(path, values):
    """The path as it may be printed: a value in a name is not printed."""
    name = os.fsencode(path)
    for value in values:
        name = name.replace(value, REMOVED.encode())
    return os.fsdecode(name)


def findings(path, values):
    found = set()
    if any(value in os.fsencode(path) for value in values):
        found.add("a secret value of this run in the file's name")
    for data in contents(path.read_bytes()):
        if any(value in data for value in values):
            found.add("a secret value of this run")
        if data.startswith(b"PGDMP"):  # pg_dump's custom format
            found.add("a PostgreSQL dump")
        found.update(name for name, shape in SHAPES.items() if shape.search(data))
    return sorted(found)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--runtime", action="append", required=True)
    parser.add_argument("results", nargs="+")
    arguments = parser.parse_args(argv)
    try:
        values = secret_values(arguments.runtime)
    except (OSError, ValueError):
        print("The runtime folder's secret values could not be read, so the results "
            "were not checked.", file=sys.stderr)
        return 1
    looked_for = forms(values)
    checked, failed = 0, False
    try:
        paths = list(files(arguments.results))
    except OSError:
        print("The results could not be listed.", file=sys.stderr)
        return 1
    for path in paths:
        checked += 1
        try:
            scrub(path)
            found = findings(path, looked_for)
        except (
            OSError,
            EOFError,
            zlib.error,
            zipfile.BadZipFile,
            RuntimeError,
            NotImplementedError,
        ):
            found = ["a file that could not be read"]
            if any(value in os.fsencode(path) for value in looked_for):
                found.append("a secret value of this run in the file's name")
        for kind in found:
            failed = True
            print(f"{shown(path, looked_for)}: {kind}", file=sys.stderr)
    print(f"Checked {checked} result files against {len(values)} values.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
