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
SECRET_SUFFIXES = (".key", ".header", ".pem", ".env")


def slug(name):
    """A file or folder name made only of ``[a-z0-9.-]``, never hidden or empty."""
    text = re.sub(r"[^a-z0-9.-]+", "-", str(name).lower()).strip(".-")
    return text or "file"


def is_secret(name):
    lowered = name.lower()
    return lowered.endswith(SECRET_SUFFIXES) or lowered in ("secret", "token")


def regular_files(folder):
    """The regular files in ``folder`` (and below), sorted; links and others skipped."""
    found = []
    for path in sorted(Path(folder).rglob("*")):
        try:
            mode = path.lstat().st_mode
        except OSError:
            continue
        if stat.S_ISREG(mode):
            found.append(path)
    return found


def chosen(src):
    """(source file, safe relative name) pairs, in a fixed order."""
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
        pairs.append((path, Path(*[slug(part) for part in relative.parts])))
    return pairs


def collect(src, dest):
    """Copy the chosen files into ``dest``, which must not exist. Returns the count."""
    dest = Path(dest)
    dest.mkdir(parents=True, mode=0o755)
    os.chmod(dest, 0o755)
    used = set()
    for path, name in chosen(src):
        target = name
        number = 1
        while target in used:
            number += 1
            target = name.with_name(f"{name.stem}-{number}{name.suffix}")
        used.add(target)
        full = dest / target
        full.parent.mkdir(parents=True, exist_ok=True)
        os.chmod(full.parent, 0o755)
        shutil.copyfile(path, full)
        os.chmod(full, 0o644)
    return len(used)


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
