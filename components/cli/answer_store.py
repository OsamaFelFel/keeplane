"""Stored answers for exact repeats in CI (ADR 034 section 6, task 015-05).

The relay of a CI turn (``--use-case ci`` with stored answers turned on) keeps
each successful answer in a folder the CI job keeps between runs
(``KEEPLANE_ANSWER_STORE``), under a key made of everything that decides the
answer: the project, the HEAD commit, a digest of the working tree's changes,
the model, the route and the whole request body. Any difference gives another
key, so a similar request always calls a model. On a repeat the relay replays
the stored bytes and calls no model.

The folder holds, for each key, ``<key>.body`` (the answer's bytes as they were
sent, streamed or whole) and ``<key>.json`` (its content type, whether it was
streamed, and the usage it first cost). Folders are mode 0700 and files 0600,
written whole and then renamed; an entry lasts 30 days from when it was
stored. Nothing here is sent anywhere.

The commit and the working-tree digest are those of ``repo_files`` (ADR 034
section 5), shared with the tool-result cache.
"""

import hashlib
import json
import os
import re
import time
from pathlib import Path

if __package__:
    from . import repo_files
else:
    import repo_files

ENVIRONMENT = "KEEPLANE_ANSWER_STORE"
MAX_AGE = 30 * 24 * 3600
MAX_ENTRY = 16 * 1024 * 1024
KEY = re.compile(r"[0-9a-f]{64}")
NOT_CI = "Stored answers are for the CI use case only."
NO_FOLDER = (
    "Stored answers are on, but KEEPLANE_ANSWER_STORE names no folder, so nothing "
    "was sent. Set it to a folder your CI job keeps between runs, or turn stored "
    "answers off."
)
BAD_FOLDER = (
    "KEEPLANE_ANSWER_STORE must name a folder that is not a link and that this "
    "user can write to, so nothing was sent."
)


class StoreError(ValueError):
    pass


def request_key(project_id, commit, digest, model, route, body):
    """The key of one request: SHA-256 over canonical JSON of what decides the answer.

    ``body`` is the request body as sent to the gateway (JSON bytes); None when
    it is not JSON, which has no key.
    """
    try:
        parsed = json.loads(body)
    except (ValueError, RecursionError, TypeError):
        return None
    raw = json.dumps(
        [project_id, commit, digest, model, route, parsed],
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    try:
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()
    except UnicodeEncodeError:
        return None


class Store:
    """The folder of stored answers for one project in one CI job."""

    def __init__(self, folder, project_id, repo, clock=time.time):
        self.folder = Path(folder)
        self.project_id = project_id
        self.repo = Path(repo)
        self.clock = clock
        if self.folder.is_symlink():
            raise StoreError(BAD_FOLDER)
        try:
            if not self.folder.exists():
                os.makedirs(self.folder, mode=0o700, exist_ok=True)
            if not self.folder.is_dir() or not os.access(self.folder, os.W_OK | os.X_OK):
                raise StoreError(BAD_FOLDER)
            os.chmod(self.folder, 0o700)
        except OSError:
            raise StoreError(BAD_FOLDER) from None
        self.evict()

    # --- keys -----------------------------------------------------------------

    def key_for(self, model, route, body):
        """The key for a request now, or None when the tree can't be told apart."""
        commit = repo_files.head(self.repo)
        digest = repo_files.change_digest(self.repo) if commit else None
        if commit is None or digest is None or model is None:
            return None
        return request_key(self.project_id, commit, digest, model, route, body)

    # --- entries --------------------------------------------------------------

    def _paths(self, key):
        if not isinstance(key, str) or not KEY.fullmatch(key):
            raise ValueError("Not a stored-answer key.")
        return self.folder / (key + ".body"), self.folder / (key + ".json")

    def get(self, key):
        """``(meta, body_bytes)`` of a stored answer that is still fresh, or None."""
        body_path, meta_path = self._paths(key)
        try:
            if meta_path.is_symlink() or body_path.is_symlink():
                return None
            meta_stat = meta_path.stat()
            if self.clock() - meta_stat.st_mtime > MAX_AGE:
                return None
            meta = json.loads(meta_path.read_bytes())
            body = body_path.read_bytes()
        except (OSError, ValueError, RecursionError):
            return None
        if (
            not isinstance(meta, dict)
            or not isinstance(meta.get("content_type"), str)
            or meta.get("length") != len(body)
            or type(meta.get("input_tokens")) is not int
            or type(meta.get("output_tokens")) is not int
        ):
            return None
        return meta, body

    def put(self, key, body, content_type, input_tokens, output_tokens):
        """Keep an answer: the body first, then its description (which commits it)."""
        if len(body) > MAX_ENTRY:
            return False
        body_path, meta_path = self._paths(key)
        meta = json.dumps(
            {
                "content_type": content_type,
                "length": len(body),
                "input_tokens": int(input_tokens),
                "output_tokens": int(output_tokens),
            }
        ).encode("utf-8")
        try:
            self._write(body_path, body)
            self._write(meta_path, meta)
        except OSError:
            return False
        return True

    def _write(self, target, data):
        temporary = target.with_name("." + target.name + "." + str(os.getpid()) + ".tmp")
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
        try:
            os.unlink(temporary)
        except OSError:
            pass
        handle = os.open(temporary, flags, 0o600)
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

    def evict(self):
        """Remove entries older than 30 days (by modification time), and stray temporaries."""
        now = self.clock()
        try:
            names = list(os.scandir(self.folder))
        except OSError:
            return
        for entry in names:
            try:
                if entry.is_symlink() or not entry.is_file():
                    continue
                stale = now - entry.stat().st_mtime > MAX_AGE
                if stale and (KEY.fullmatch(entry.name.split(".")[0]) or entry.name.endswith(".tmp")):
                    os.unlink(entry.path)
            except OSError:
                pass


def open_store(use_case, project_id, repo, environ=None):
    """The store for a CI turn, or an error before the turn starts.

    Stored answers are for the CI use case only; the folder comes from
    ``KEEPLANE_ANSWER_STORE`` and is required.
    """
    if use_case != "ci":
        raise StoreError(NOT_CI)
    folder = (os.environ if environ is None else environ).get(ENVIRONMENT)
    if not folder:
        raise StoreError(NO_FOLDER)
    return Store(Path(folder).expanduser(), project_id, repo)
