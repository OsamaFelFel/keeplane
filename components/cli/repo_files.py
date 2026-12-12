"""Files inside a repo's working tree, read for the tool-result cache (ADR 034 sections 4 and 5).

``keeplane_read`` and ``keeplane_search`` (the tool server), the recall entries
(the relay) and the cache keys all read the working tree through this module, so
the rules live once:

* a path is resolved to a real path below the repo's real root; a path outside
  it, one that goes through a link, or one with a ``.git`` part (Git's own
  folder, or the file that stands for it in a linked work tree) is refused;
* a file is opened with ``O_NOFOLLOW``, must be a regular file, and only a
  bounded number of bytes is read;
* the search walks without following links, skips ``.git`` and binary files,
  and stops at a file, byte, match and time limit.

Git runs here only to read: the HEAD commit and the working tree's changes. It
is given no transport, no configuration of the developer's and no prompt.
"""

import fnmatch
import hashlib
import os
import re
import signal
import stat
import subprocess
import threading
import time

NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
# O_NONBLOCK: opening a named pipe must not wait for a writer. Only a regular
# file (checked on the open descriptor) is ever read.
OPEN_FLAGS = (
    os.O_RDONLY | NOFOLLOW | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_CLOEXEC", 0)
)
GIT_PART = ".git"
MAX_FILE = 4 * 1024 * 1024  # bytes of one file read whole
MAX_PATH = 1024
MAX_PATTERN = 200
MAX_LINE = 400  # characters of a matching line shown
MAX_FILES = 20000  # files looked at in one search
MAX_SEARCH_BYTES = 64 * 1024 * 1024  # bytes read in one search
MAX_SEARCH_FILE = 1024 * 1024  # a larger file is not searched
MAX_MATCHES = 50
SEARCH_SECONDS = 8
MAX_CHANGED = 2000  # changed files hashed for a digest
MAX_HASHED = 256 * 1024 * 1024  # bytes of one changed file hashed for a digest


class Refused(Exception):
    """A path or pattern that is not allowed; the message is for the model."""


def real_root(repo):
    return os.path.realpath(os.path.expanduser(str(repo)))


def resolve(repo, given):
    """The real path of ``given`` (relative to the repo, or absolute) inside it.

    Refuses a path outside the working tree, any part that is a link, and any
    part named ``.git``.
    """
    if (
        not isinstance(given, str)
        or not given.strip()
        or len(given) > MAX_PATH
        or "\0" in given
    ):
        raise Refused("Give a path inside the repo.")
    root = real_root(repo)
    full = given if os.path.isabs(given) else os.path.join(root, given)
    relative = os.path.relpath(os.path.normpath(full), root)
    parts = [] if relative == "." else relative.split(os.sep)
    if relative == ".." or (parts and parts[0] == ".."):
        raise Refused("That path is outside the repo's working tree.")
    if any(part.lower() == GIT_PART for part in parts):
        raise Refused("Git's own folder is not available.")
    current = root
    for part in parts:
        current = os.path.join(current, part)
        if os.path.islink(current):
            raise Refused("That path goes through a link, which is not followed.")
    return current


def relative(repo, path):
    return os.path.relpath(path, real_root(repo)).replace(os.sep, "/")


def read_bytes(path, limit=MAX_FILE):
    """The file's bytes, or raise Refused; a link or a non-regular file is refused."""
    try:
        handle = os.open(path, OPEN_FLAGS)
    except FileNotFoundError:
        raise Refused("There is no such file.") from None
    except OSError:
        raise Refused("That file cannot be read.") from None
    try:
        if not stat.S_ISREG(os.fstat(handle).st_mode):
            raise Refused("That is not a regular file.")
        data = os.read(handle, limit + 1)
        chunks = [data]
        total = len(data)
        while data and total <= limit:
            data = os.read(handle, min(1 << 20, limit + 1 - total))
            chunks.append(data)
            total += len(data)
    except OSError:
        raise Refused("That file cannot be read.") from None
    finally:
        os.close(handle)
    whole = b"".join(chunks)
    if len(whole) > limit:
        raise Refused("That file is larger than %d bytes." % limit)
    return whole


def is_binary(data):
    return b"\0" in data[:8192]


def file_hash(repo, given, limit=MAX_FILE):
    """SHA-256 (hex) of a file in the working tree, or None when it can't be read
    (or is larger than ``limit`` bytes)."""
    try:
        path = resolve(repo, given)
        if limit <= MAX_FILE:
            return hashlib.sha256(read_bytes(path, limit)).hexdigest()
        digest = hashlib.sha256()
        handle = os.open(path, OPEN_FLAGS)
        try:
            if not stat.S_ISREG(os.fstat(handle).st_mode):
                return None
            total = 0
            while True:
                chunk = os.read(handle, 1 << 20)
                if not chunk:
                    return digest.hexdigest()
                total += len(chunk)
                if total > limit:
                    return None
                digest.update(chunk)
        finally:
            os.close(handle)
    except (Refused, OSError):
        return None


def run_git(repo, *arguments, timeout=10):
    """Git's completed process, or None when it can't run; read-only, no transport."""
    environment = {
        name: value
        for name, value in os.environ.items()
        if name in ("PATH", "LANG", "LC_ALL", "SYSTEMROOT")
    }
    environment.update(
        HOME=os.devnull,
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_CONFIG_NOSYSTEM="1",
        GIT_TERMINAL_PROMPT="0",
        GIT_OPTIONAL_LOCKS="0",
        GIT_NO_LAZY_FETCH="1",
    )
    try:
        return subprocess.run(
            [
                "git",
                "-c",
                "core.fsmonitor=false",
                "-c",
                "protocol.allow=never",
                "-C",
                str(repo),
                *arguments,
            ],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            env=environment,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None


def git(repo, *arguments, timeout=10):
    """Git's standard output, or None when it fails."""
    done = run_git(repo, *arguments, timeout=timeout)
    return done.stdout if done is not None and done.returncode == 0 else None


def ignored(repo, rel):
    """True when Git ignores ``rel``; False when it doesn't or there is no Git to ask."""
    done = run_git(repo, "check-ignore", "-q", "--no-index", "--", rel)
    return done is not None and done.returncode == 0


def listed(repo):
    """The repo-relative paths of tracked files and of untracked ones that are not
    ignored (``git ls-files --cached --others --exclude-standard``), sorted; None
    when Git can't list them."""
    out = git(repo, "ls-files", "-z", "--cached", "--others", "--exclude-standard", timeout=30)
    if out is None:
        return None
    return sorted(set(name.decode("utf-8", "surrogateescape") for name in out.split(b"\0") if name))


def head(repo):
    """The HEAD commit, or None when Git can't say (no repo, no commit, an error)."""
    out = git(repo, "rev-parse", "--verify", "HEAD")
    return out.decode("utf-8", "replace").strip() if out else None


def change_digest(repo):
    """Digest of the working tree's changes: ``git status --porcelain=v1 -z`` and
    the content hash of each changed file. ``None`` when it can't be worked out in
    full (Git fails, more than MAX_CHANGED files changed, or a changed file can't be
    hashed), so nothing is kept under a key that would not follow the edits.
    """
    status = git(repo, "status", "--porcelain=v1", "-z", "--untracked-files=all")
    if status is None:
        return None
    digest = hashlib.sha256(status)
    entries = status.split(b"\0")
    names = []
    skip = False
    for entry in entries:
        if skip:
            skip = False  # the origin path of a rename or copy
            continue
        if len(entry) > 3:
            names.append(entry[3:].decode("utf-8", "replace"))
            if entry[:1] in (b"R", b"C"):
                skip = True
    if len(names) > MAX_CHANGED:
        return None
    for name in sorted(names):
        found = file_hash(repo, name, MAX_HASHED)
        if found is None and os.path.lexists(os.path.join(real_root(repo), name)):
            if not (os.path.isdir(os.path.join(real_root(repo), name))):
                return None  # present but unreadable: don't guess
        digest.update(b"\0" + name.encode("utf-8", "replace") + b"\0")
        digest.update((found or "missing").encode("ascii"))
    return digest.hexdigest()


def numbered(data, start, end, budget):
    """Numbered lines ``start``..``end`` of ``data`` (bytes), within ``budget`` characters.

    Returns ``(text, last_line_shown, total_lines)``.
    """
    lines = data.decode("utf-8", "replace").splitlines()
    total = len(lines)
    last = min(end if end else total, total)
    shown, used, number = [], 0, start
    while number <= last:
        row = "%d: %s" % (number, lines[number - 1])
        if used + len(row) + 1 > budget and shown:
            break
        shown.append(row[:budget])
        used += len(row) + 1
        number += 1
    return "\n".join(shown), number - 1, total


def pattern_for(pattern, regex):
    if (
        not isinstance(pattern, str)
        or not pattern
        or len(pattern) > MAX_PATTERN
        or "\0" in pattern
    ):
        raise Refused("Give a pattern of at most %d characters." % MAX_PATTERN)
    try:
        return re.compile(pattern if regex else re.escape(pattern))
    except re.error:
        raise Refused("That is not a valid regular expression.") from None


def wanted(rel, given):
    """Whether the repo-relative path ``rel`` is selected by the path filter."""
    if not given:
        return True
    if any(mark in given for mark in "*?["):
        return fnmatch.fnmatch(rel, given) or fnmatch.fnmatch(os.path.basename(rel), given)
    given = given.strip("/")
    return rel == given or rel.startswith(given + "/")


class Alarm:
    """Raise ``Refused`` in the main thread after ``seconds`` (a regular expression
    that never ends). Python's matcher checks for signals as it runs. Elsewhere than
    the main thread of a POSIX process there is no alarm, and ``available`` is False."""

    def __init__(self, seconds):
        self.seconds = seconds
        self.available = (
            hasattr(signal, "setitimer")
            and threading.current_thread() is threading.main_thread()
        )

    def __enter__(self):
        if self.available:
            self.before = signal.signal(signal.SIGALRM, self.fire)
            signal.setitimer(signal.ITIMER_REAL, self.seconds)
        return self

    def fire(self, number, frame):
        raise Refused("The search took too long; use a simpler pattern or a path.")

    def __exit__(self, *error):
        if self.available:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, self.before)
        return False


def search(repo, pattern, regex=False, where=None):
    """Matching lines as ``(rel, line_number, text)``, at most MAX_MATCHES, and the
    number of matches beyond them. Raises Refused when the limits are reached
    before a full answer; ``complete`` is False then in the third item."""
    compiled = pattern_for(pattern, regex)
    if regex and not Alarm(SEARCH_SECONDS).available:
        raise Refused("A regular expression can't be searched here; give a literal text.")
    if regex:
        with Alarm(SEARCH_SECONDS + 2):
            return scan(repo, compiled, where)
    return scan(repo, compiled, where)


def scan(repo, compiled, where):
    """Search the files Git lists (tracked, and untracked but not ignored), so an
    ignored file (an ``.env``, build output) is never read."""
    root = real_root(repo)
    names = listed(repo)
    if names is None:
        raise Refused("Search needs a Git working tree.")
    glob = None
    prefix = None
    if where:
        if any(mark in where for mark in "*?["):
            glob = where
        else:
            prefix = relative(repo, resolve(repo, where))
            prefix = None if prefix == "." else prefix
    found, more = [], 0
    files = size = 0
    deadline = time.monotonic() + SEARCH_SECONDS
    complete = True
    for rel in names:
        parts = rel.split("/")
        if any(part.lower() == GIT_PART for part in parts):
            continue
        if prefix is not None and not (rel == prefix or rel.startswith(prefix + "/")):
            continue
        if glob is not None and not wanted(rel, glob):
            continue
        if time.monotonic() > deadline or files >= MAX_FILES or size >= MAX_SEARCH_BYTES:
            complete = False
            break
        path = os.path.join(root, *parts)
        try:
            # No link anywhere on the way, and a regular file of a searchable size.
            resolve(repo, path)
            info = os.lstat(path)
            if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_SEARCH_FILE:
                continue
            data = read_bytes(path, MAX_SEARCH_FILE)
        except (OSError, Refused):
            continue
        files += 1
        size += len(data)
        if is_binary(data):
            continue
        for number, line in enumerate(data.decode("utf-8", "replace").splitlines(), 1):
            if compiled.search(line[: 4 * MAX_LINE]):
                if len(found) < MAX_MATCHES:
                    found.append((rel, number, line.strip()[:MAX_LINE]))
                else:
                    more += 1
    return found, more, complete
