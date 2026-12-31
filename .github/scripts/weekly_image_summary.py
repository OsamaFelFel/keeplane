"""Say in a few words why the weekly image build failed.

Reads the logs the workflow kept and prints only fixed words and the names and versions of
system packages, never a line of a log.
"""

import re
import sys
from pathlib import Path

NAME = r"[a-z0-9][a-z0-9+._-]*"
VERSION = r"[0-9A-Za-z._~-]+"
# apk's words for a version in the Dockerfile that it cannot install: `=` is an exact
# pin, `~` a pin of the version without its revision.
PIN = re.compile(rf"(?:breaks|required by): world\[({NAME})([=~])({VERSION})\]")
# apk's words when it could not read a package list: then a missing package says nothing.
UNREACHED = re.compile(r"WARNING: (?:fetching|updating|opening) ")
# The assertion of test_system_packages_are_recorded.
BEHIND = re.compile(r"Update runtime-sources\.json \(origin: version, commit\): \{(.*)\}")
ENTRY = re.compile(rf"""'({NAME})': ["']({VERSION}|not installed): \[""")

PINNED = ("- A version pinned in the Dockerfile is no longer served by Alpine: %s. Fix: update "
          "that pin in `components/control-plane/Dockerfile` to the version Alpine serves, then "
          "update the licence record.")
STALE = ("- The licence record is behind the built image for: %s. Fix: update each recipe's "
         "commit and hash in `components/control-plane/licenses/runtime-sources.json` and run "
         "`components/control-plane/collect_runtime_sources.py` to check them.")
OTHER = ("- Something else failed: neither a pin nor the licence record. Read the log of the "
         "failed step.")


def read(path):
    try:
        return path.read_text(errors="replace")
    except OSError:
        return ""


def summary(folder):
    folder = Path(folder)
    pins, behind = set(), {}
    for image in ("server", "preview"):
        build = read(folder / f"build-{image}.log")
        if "unable to select packages" in build and not UNREACHED.search(build):
            pins.update(PIN.findall(build))
        for found in BEHIND.findall(read(folder / f"record-{image}.log")):
            behind.update(ENTRY.findall(found))
    lines = ["### The weekly image build failed", ""]
    if pins:
        lines.append(PINNED % ", ".join(
            f"`{name}{operator}{version}`" for name, operator, version in sorted(pins)))
    if behind:
        lines.append(STALE % ", ".join(
            f"`{name}` (now {version})" for name, version in sorted(behind.items())))
    if not pins and not behind:
        lines.append(OTHER)
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    print(summary(sys.argv[1]), end="")
