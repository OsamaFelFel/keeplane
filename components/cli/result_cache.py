"""The developer's tool-result cache, on local disk (ADR 034 section 5).

Two kinds of entry, both whole files written by a temporary file and a rename:

* ``recall/<id>``: a trimmed tool output (the relay writes it, ``keeplane_recall``
  reads it), as JSON with its text, the tool's name, the path argument of its call
  and that file's content hash at the time;
* ``answers/<key>``: the text of an answer of ``keeplane_read``, ``keeplane_search``
  or one of Keeplane's own question tools, under a key that holds the commit and
  what was read (``answer_key``).

Folders are mode 0700 and files 0600. An entry lasts 7 days from its last use (a
read sets its modification time) and the folder is capped at 256 MiB; ``evict``
removes the oldest first. The folder is one developer's, on their own machine; it
is never sent anywhere. Nothing here is a secret by design, but it holds tool
output, so it is private to the user.
"""

import hashlib
import json
import os
import re
import stat
import tempfile
import time
from pathlib import Path

ENVIRONMENT = "KEEPLANE_RESULT_CACHE"
MAX_AGE = 7 * 24 * 3600
MAX_BYTES = 256 * 1024 * 1024
MAX_ENTRY = 8 * 1024 * 1024  # one entry is not stored or read above this
NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
RECALL, ANSWERS = "recall", "answers"
ID = re.compile(r"[0-9a-f]{16}")
KEY = re.compile(r"[0-9a-f]{64}")
PROJECT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
STATS = "turn-stats.jsonl"
MAX_STATS = 256 * 1024

_evicted = set()


def text_id(text):
    """The id of a tool output: the first 16 hex characters of the SHA-256 of its text."""
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()[:16]


def folder_for(project_id, environ=None):
    """The cache folder: ``KEEPLANE_RESULT_CACHE`` when set (the backtest puts it
    beside its checkout), else ``$XDG_CACHE_HOME/keeplane/results/<project id>``
    (default ``~/.cache``)."""
    environ = os.environ if environ is None else environ
    given = environ.get(ENVIRONMENT)
    if given:
        return Path(os.path.abspath(os.path.expanduser(given)))
    base = environ.get("XDG_CACHE_HOME")
    base = Path(base) if base and os.path.isabs(base) else Path.home() / ".cache"
    name = project_id if isinstance(project_id, str) and PROJECT.fullmatch(project_id) else "local"
    return base / "keeplane" / "results" / name


def answer_key(tool, arguments, head, *parts):
    """SHA-256 over the tool name, its normalised arguments, the HEAD commit and the
    given parts (a file's content hash, or an index hash and a change digest)."""
    normal = {
        name: " ".join(value.split()) if isinstance(value, str) else value
        for name, value in sorted(arguments.items())
    }
    raw = json.dumps([tool, normal, head, *parts], separators=(",", ":"), sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def private_folder(path):
    """Create ``path`` and its missing parents with mode 0700; refuse a link."""
    path = Path(path)
    missing = []
    while not path.exists() and not path.is_symlink():
        missing.append(path)
        path = path.parent
    for folder in reversed(missing):
        try:
            os.mkdir(folder, 0o700)
        except FileExistsError:
            pass
    return missing


class Cache:
    def __init__(self, folder, clock=time.time):
        self.folder = Path(folder)
        self.clock = clock
        if self.folder.is_symlink():
            raise OSError("The result cache folder is a link.")
        private_folder(self.folder)
        for kind in (RECALL, ANSWERS):
            (self.folder / kind).mkdir(mode=0o700, exist_ok=True)
        # Owner only, whatever the umask or an earlier folder's mode, and never a
        # folder that belongs to someone else.
        for path in (self.folder, self.folder / RECALL, self.folder / ANSWERS):
            info = os.lstat(path)
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid():
                raise OSError("The result cache folder is not yours.")
            os.chmod(path, 0o700)

    def path(self, kind, name):
        pattern = ID if kind == RECALL else KEY
        if not isinstance(name, str) or not pattern.fullmatch(name):
            raise ValueError("Not a cache name.")
        return self.folder / kind / name

    def write(self, kind, name, data):
        """Write whole, then rename; the file is created 0600."""
        target = self.path(kind, name)
        if len(data) > MAX_ENTRY:
            raise OSError("Too large to keep.")
        handle, temporary = tempfile.mkstemp(
            dir=target.parent, prefix="." + name + ".", suffix=".tmp"
        )  # created 0600, a name nobody can guess or pre-place
        try:
            with os.fdopen(handle, "wb") as stream:
                stream.write(data)
            os.replace(temporary, target)
        except BaseException:
            try:
                os.unlink(temporary)
            except OSError:
                pass
            raise

    def read(self, kind, name):
        """The entry's bytes, or None. A hit sets its last-use time."""
        target = self.path(kind, name)
        try:
            handle = os.open(target, os.O_RDONLY | NOFOLLOW | getattr(os, "O_NONBLOCK", 0))
            try:
                if not stat.S_ISREG(os.fstat(handle).st_mode):
                    return None
                data = os.read(handle, MAX_ENTRY + 1)
            finally:
                os.close(handle)
        except OSError:
            return None
        if len(data) > MAX_ENTRY:
            return None
        self.touch(target)
        return data

    def touch(self, target):
        now = self.clock()
        try:
            os.utime(target, (now, now))
        except OSError:
            pass

    # Recall entries

    def put_recall(self, text, tool=None, path=None, file_hash=None, head=None):
        """Store a trimmed output under its id and return the id. Written once: an
        existing entry is only touched."""
        name = text_id(text)
        target = self.path(RECALL, name)
        if target.is_file() and not target.is_symlink():
            self.touch(target)
            return name
        entry = {"text": text, "tool": tool, "path": path, "file_sha256": file_hash, "head": head}
        self.write(RECALL, name, json.dumps(entry, ensure_ascii=False).encode("utf-8"))
        return name

    def has_recall(self, name):
        target = self.path(RECALL, name)
        return target.is_file() and not target.is_symlink()

    def get_recall(self, name):
        data = self.read(RECALL, name)
        if data is None:
            return None
        try:
            entry = json.loads(data)
        except (ValueError, RecursionError):
            return None
        return entry if isinstance(entry, dict) and isinstance(entry.get("text"), str) else None

    # Stored answers

    def get_answer(self, key):
        data = self.read(ANSWERS, key)
        return None if data is None else data.decode("utf-8", "replace")

    def put_answer(self, key, text):
        self.write(ANSWERS, key, text.encode("utf-8"))

    def evict(self, max_age=MAX_AGE, max_bytes=MAX_BYTES):
        """Remove entries unused for ``max_age`` seconds, then the least recently
        used until the folder is within ``max_bytes``. Returns the number removed."""
        now = self.clock()
        rows = []
        for kind in (RECALL, ANSWERS):
            try:
                names = os.listdir(self.folder / kind)
            except OSError:
                continue
            for name in names:
                path = self.folder / kind / name
                try:
                    info = os.lstat(path)
                except OSError:
                    continue
                if not stat.S_ISREG(info.st_mode):
                    continue
                rows.append((info.st_mtime, info.st_size, path, name.endswith(".tmp")))
        removed = 0
        keep = []
        for row in rows:
            if now - row[0] > max_age or (row[3] and now - row[0] > 3600):
                removed += self.remove(row[2])
            else:
                keep.append(row)
        total = sum(row[1] for row in keep)
        for row in sorted(keep, key=lambda item: (item[0], str(item[2]))):
            if total <= max_bytes:
                break
            removed += self.remove(row[2])
            total -= row[1]
        return removed

    def remove(self, path):
        try:
            os.unlink(path)
            return 1
        except OSError:
            return 0

    def evict_once(self):
        """``evict``, at most once for this folder in this process."""
        key = str(self.folder)
        if key in _evicted:
            return 0
        _evicted.add(key)
        return self.evict()


# The turn's counts of recalls and cache hits and misses, one JSON line each,
# in the cache folder (there may be no index folder to keep them in).


def stats_path(folder):
    return Path(folder) / STATS


def clear_stats(folder):
    try:
        os.unlink(stats_path(folder))
    except OSError:
        pass


def add_stat(folder, event, tool):
    """Append one count; never raises."""
    try:
        line = json.dumps({"event": event, "tool": tool}) + "\n"
        handle = os.open(
            stats_path(folder), os.O_WRONLY | os.O_APPEND | os.O_CREAT | NOFOLLOW, 0o600
        )
        try:
            if os.fstat(handle).st_size < MAX_STATS:
                os.write(handle, line.encode("utf-8"))
        finally:
            os.close(handle)
    except (OSError, ValueError, TypeError):
        pass


def read_stats(folder, strict=False):
    """``{"recalls": n, "cache_hits": {tool: n}, "cache_misses": {tool: n}}``.

    With ``strict`` a file that can't be read gives None, not zeros: no file at all
    is zero events, but an unreadable one says nothing (ADR 034 section 10).
    """
    counts = {"recalls": 0, "cache_hits": {}, "cache_misses": {}}
    try:
        handle = os.open(
            stats_path(folder), os.O_RDONLY | NOFOLLOW | getattr(os, "O_NONBLOCK", 0)
        )
        with os.fdopen(handle, "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                return None if strict else counts
            raw = stream.read(MAX_STATS + 1024)
    except FileNotFoundError:
        return counts
    except (OSError, ValueError):
        return None if strict else counts
    for line in raw.decode("utf-8", "replace").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if not isinstance(row, dict) or not isinstance(row.get("tool"), str):
            continue
        event, tool = row.get("event"), row["tool"][:64]
        if event == "recall":
            counts["recalls"] += 1
        elif event in ("hit", "miss"):
            side = counts["cache_hits" if event == "hit" else "cache_misses"]
            side[tool] = side.get(tool, 0) + 1
    return counts
