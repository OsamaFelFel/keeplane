"""Redact a start-up line of the earlier release's gateway in collected logs.

    python3 tests/support/redact_start_line.py <log file>...

The workflows run it on the pod logs they collect, before the results check.
The check then runs unchanged over what would be uploaded.
"""

import re
import sys
from pathlib import Path

LINE = re.compile(
    rb"^(\[pod/[a-z0-9-]+-gateway-[0-9]+/agentgateway\] +url: postgresql://[^:/@\s]+:)"
    rb"(?!\$\{)[^@\s]+(@)",
    re.MULTILINE,
)


def main(paths):
    for path in map(Path, paths):
        if path.is_file():
            path.write_bytes(LINE.sub(rb"\1[redacted]\2", path.read_bytes()))


if __name__ == "__main__":
    main(sys.argv[1:])
