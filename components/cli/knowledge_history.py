"""History facts for the fact index: last change of each file and files that change
together (ADR 031 section 2).

Only commits reachable from the build commit are read (``git log <commit>``), so an
index built at an old commit knows nothing newer. Git runs through
``knowledge_map.git``: no network, no user or system configuration, no lazy fetch,
and ``--no-renames`` so Git never needs file contents (a partial clone has none).
In a shallow clone the boundary commits look as if they added every file; they are
read from ``<git dir>/shallow`` and left out.
"""

import re
from itertools import combinations
from pathlib import Path

if __package__:
    from . import knowledge_map
else:
    import knowledge_map

DEPTH = 2000  # commits read for files that change together
SCAN_CAP = 30000  # commits read for each file's last change
MAX_FILES = 50  # a commit touching more files says nothing about what goes together
MIN_PAIR = 2
PARTNERS = 25  # partners kept for each file
SUBJECTS = 20  # newest commit subjects kept for each file, for locating by words
SUBJECT_CHARS = 200
FORMAT = "%x00%H%x00%ct%x00%s"


def boundary(repo):
    """Commits at the edge of a shallow clone."""
    done = knowledge_map.git(repo, "rev-parse", "--git-path", "shallow")
    if done.returncode:
        return set()
    path = Path(done.stdout.decode("utf-8", "replace").strip())
    if not path.is_absolute():
        path = Path(repo) / path
    try:
        return set(path.read_text().split())
    except OSError:
        return set()


def read_log(repo, commit):
    """[(commit, epoch, subject, [paths])], newest first.

    ``-z`` separates every field with NUL, which neither a subject nor a path can
    hold, so nothing in the repo can forge a commit boundary."""
    done = knowledge_map.git(
        repo,
        "log",
        "-z",
        "--no-renames",
        "--name-only",
        "--format=" + FORMAT,
        "-n",
        str(SCAN_CAP),
        "--end-of-options",
        commit,
        timeout=900,
    )
    if done.returncode:
        raise knowledge_map.MapError("Git couldn't read this repo's history.")
    fields = done.stdout.decode("utf-8", "replace").split("\0")
    commits, i = [], 0
    while i < len(fields):
        if fields[i] != "" or i + 3 >= len(fields):
            i += 1
            continue
        sha, epoch, subject = fields[i + 1 : i + 4]
        i += 4
        paths = []
        while i < len(fields) and fields[i] != "":
            paths.append(fields[i].lstrip("\n") if not paths else fields[i])
            i += 1
        if re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", sha) and epoch.isdigit():
            commits.append((sha, int(epoch), subject, [p for p in paths if p]))
    return commits


def analyse(repo, commit, files):
    """(last, pairs, info): ``last`` is {path: (commit, epoch, subject)}; ``pairs`` is
    {(a, b): count} for paths in ``files`` (a set); ``info`` counts what was read and
    holds ``subjects``, {path: [subject]} newest first, of the commits that changed
    each file (a commit touching more than MAX_FILES files is left out)."""
    edge = boundary(repo)
    commits = read_log(repo, commit)
    last, counts, subjects = {}, {}, {}
    used = 0
    for number, (sha, epoch, subject, paths) in enumerate(commits):
        if sha in edge:
            continue
        present = sorted({p for p in paths if p in files})
        for path in present:
            if path not in last:
                last[path] = (sha, epoch, subject)
            if len(paths) <= MAX_FILES and subject.strip():
                rows = subjects.setdefault(path, [])
                if len(rows) < SUBJECTS:
                    rows.append(subject.strip()[:SUBJECT_CHARS])
        if number < DEPTH:
            used += 1
            if 2 <= len(paths) <= MAX_FILES and len(present) >= 2:
                for pair in combinations(present, 2):
                    counts[pair] = counts.get(pair, 0) + 1
    pairs = {pair: n for pair, n in counts.items() if n >= MIN_PAIR}
    return (
        last,
        trim(pairs),
        {
            "commits": len(commits),
            "paired": used,
            "subjects": subjects,
        },
    )


def trim(pairs):
    """Keep a pair only when it is among the strongest PARTNERS of one of its files."""
    by_file = {}
    for (a, b), n in pairs.items():
        by_file.setdefault(a, []).append((-n, b, (a, b)))
        by_file.setdefault(b, []).append((-n, a, (a, b)))
    keep = set()
    for rows in by_file.values():
        rows.sort()
        keep.update(pair for _, _, pair in rows[:PARTNERS])
    return {pair: pairs[pair] for pair in keep}
