"""Copy a run's results into a fresh folder the artifact uploader can read.

The run's container writes as root, and some files (the benchmark's reports are
made with a temporary file) are readable by root only, so the runner's uploader
fails on them. This script runs as root after the run and copies only what an
artifact may hold: regular files (no links, sockets or pipes) from the top of the
results folder with a .json or .md name, and the files under ``logs/``. A file
that holds a key or a header is never copied. Every name is cut down to
``[a-z0-9.-]`` and every file is made world-readable.

    sudo python3 tests/real_tasks/collect.py --src RESULTS --dest NEW_FOLDER
"""

import argparse
import os
import re
import shutil
import stat
import sys
from pathlib import Path

TOP_SUFFIXES = (".json", ".md")
SECRET_PARTS = ("key", "header", "pem", "env", "secret", "token")
MAX_FILE = 20 * 1024 * 1024
MAX_TOTAL = 200 * 1024 * 1024
SKIPPED = "skipped.txt"


def slug(name):
    """A file or folder name made only of ``[a-z0-9.-]``, never hidden or empty."""
    text = re.sub(r"[^a-z0-9.-]+", "-", str(name).lower()).strip(".-")
    return text or "file"


def is_secret(name):
    """A name with a dot-separated part ``key``, ``header``, ``pem``, ``env``, ``secret`` or ``token``."""
    return any(part in SECRET_PARTS for part in name.lower().split("."))


def regular_files(folder):
    """The regular files in ``folder`` (and below), sorted; links are never followed."""
    found = []
    for root, dirs, files in os.walk(folder, followlinks=False):
        dirs.sort()
        for name in sorted(files):
            path = Path(root) / name
            try:
                mode = path.lstat().st_mode
            except OSError:
                continue
            if stat.S_ISREG(mode):
                found.append(path)
    return found


def chosen(src):
    """(source file, relative parts) pairs, in a fixed order."""
    src = Path(src)
    pairs = []
    for path in regular_files(src):
        relative = path.relative_to(src)
        if is_secret(path.name) or any(part.startswith(".") for part in relative.parts):
            continue
        if len(relative.parts) == 1:
            if not path.name.lower().endswith(TOP_SUFFIXES):
                continue
        elif relative.parts[0] != "logs":
            continue
        pairs.append((path, relative.parts))
    return pairs


class Names:
    """Safe, unique names: a file and a folder never share one."""

    def __init__(self):
        self.owner = {}

    def take(self, parent, part, owner, folder):
        base = slug(part)
        stem, dot, suffix = base.rpartition(".")
        if folder or not dot or not stem:
            stem, suffix = base, ""
        else:
            suffix = "." + suffix
        number = 1
        name = base
        while True:
            target = parent / name
            if self.owner.setdefault(target, owner) == owner:
                return target
            number += 1
            name = f"{stem}-{number}{suffix}"


def collect(src, dest):
    """Copy the chosen files into ``dest``, which must not exist. Returns the count."""
    dest = Path(dest)
    dest.mkdir(parents=True, mode=0o755)
    os.chmod(dest, 0o755)
    names = Names()
    copied, total, skipped = 0, 0, []
    for path, parts in chosen(src):
        parent = Path()
        for part in parts[:-1]:
            parent = names.take(parent, part, ("dir", parent, part), True)
        target = names.take(parent, parts[-1], ("file", str(path)), False)
        size = path.stat().st_size
        if size > MAX_FILE:
            skipped.append(f"{target}: larger than {MAX_FILE // (1024 * 1024)} MB")
            continue
        if total + size > MAX_TOTAL:
            skipped.append(f"{target}: the upload would pass {MAX_TOTAL // (1024 * 1024)} MB")
            continue
        full = dest / target
        full.parent.mkdir(parents=True, exist_ok=True)
        for folder in [full.parent, *full.parent.parents]:
            if folder == dest.parent:
                break
            os.chmod(folder, 0o755)
        shutil.copyfile(path, full)
        os.chmod(full, 0o644)
        total += size
        copied += 1
    if skipped:
        (dest / SKIPPED).write_text("\n".join(skipped) + "\n")
        os.chmod(dest / SKIPPED, 0o644)
    return copied


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--src", required=True)
    parser.add_argument("--dest", required=True)
    options = parser.parse_args(argv)
    if not Path(options.src).is_dir():
        print("The results folder is missing.", file=sys.stderr)
        return 1
    if os.path.lexists(options.dest):
        print("The upload folder must not exist yet.", file=sys.stderr)
        return 1
    print("Collected %d files." % collect(options.src, options.dest))
    return 0


if __name__ == "__main__":
    sys.exit(main())
