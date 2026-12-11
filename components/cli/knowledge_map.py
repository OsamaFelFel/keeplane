"""Read a repo's files from Git at one commit (Spec 013 K1, K2).

No model is used here. Everything is read from Git's objects at one commit
(``git ls-tree`` and ``git cat-file``, ``--commit REF``, default HEAD), never from
the working tree, so what is read and "tracked files only" always agree, and
nothing uncommitted is read. The reviewed knowledge's build and the index's build
both read through here.

Git is run with a fixed argument list and no shell, with the user's and the
system's Git configuration switched off and the file system monitor disabled,
because a repo's own configuration can run commands (ADR 031 section 2).
Files are never read past MAX_FILE_BYTES. A file that holds a secret is listed
but never read: one named like ``.env``, ``.env.*``, ``*.key``, ``*.pem``,
``*.p12``, ``*.pfx``, ``id_rsa*`` or ``*.kdbx``, or whose content has a
PEM private-key header anywhere. Source code about credentials is read like any other.

A file belongs to a component by one fixed rule (``component_of``), so two builds
of the same commit give the same components:

* A file at the top of the repo belongs to ``root``.
* Under a *container* folder (CONTAINERS: ``components``, ``integrations``,
  ``deploy``, ``tests``, ``packages``, ``services``, ``apps``, ``libs``,
  ``modules``, ``plugins``, ``crates`` and ``cmd``), each folder inside it is a
  component named ``<container>-<folder>``, so ``components/cli`` is
  ``components-cli`` and ``tests/unit`` is ``tests-unit``. A file directly in a
  container belongs to a component named after the container.
* Any other top-level folder is one component named after it, without a
  leading dot (``.github`` is ``github``).
* Names are lower case: letters, digits and hyphens.
"""

import ast
import os
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import PurePosixPath

CONTAINERS = (
    "components",
    "integrations",
    "deploy",
    "tests",
    "packages",
    "services",
    "apps",
    "libs",
    "modules",
    "plugins",
    "crates",
    "cmd",
)
MAX_FILE_BYTES = 200 * 1024
MAX_NAMES = 40
SYMLINK_MODE, SUBMODULE_MODE = "120000", "160000"

SECRET_SUFFIXES = (".key", ".pem", ".p12", ".pfx", ".kdbx")
PEM_PRIVATE = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY( BLOCK)?-----")

READ, SECRET, LARGE, BINARY, UNREADABLE = (
    "read",
    "secret",
    "large",
    "binary",
    "unreadable",
)
NOT_READ = {
    SECRET: "not read: holds a secret",
    LARGE: "not read: larger than %d KB" % (MAX_FILE_BYTES // 1024),
    BINARY: "not read: not text",
    UNREADABLE: "not read: not available in this clone",
}


class MapError(Exception):
    """A problem the developer can fix, worded for them."""


@dataclass
class TrackedFile:
    path: str
    blob: str
    status: str = READ
    size: int = 0
    text: str = ""
    names: list = field(default_factory=list)


def git(repo, *arguments, data=None, timeout=120):
    """Run Git for ``repo``. It never fetches: no transport is allowed, so a missing
    object in a partial clone stays missing instead of being downloaded."""
    environment = {
        name: value
        for name, value in os.environ.items()
        if name in ("PATH", "HOME", "LANG", "LC_ALL", "SYSTEMROOT")
    }
    environment.update(
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_CONFIG_NOSYSTEM="1",
        GIT_TERMINAL_PROMPT="0",
        GIT_NO_LAZY_FETCH="1",
        GIT_NO_REPLACE_OBJECTS="1",
    )
    try:
        done = subprocess.run(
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
            input=data,
            capture_output=True,
            env=environment,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise MapError(
            "Keeplane can't run Git here, so it can't read the repo's files."
        ) from None
    return done


def repo_root(directory):
    done = git(directory, "rev-parse", "--show-toplevel")
    if done.returncode:
        raise MapError("This folder isn't in a Git repo. Run the command inside one.")
    return done.stdout.decode("utf-8", "replace").strip()


def head_commit(repo):
    done = git(repo, "rev-parse", "--verify", "HEAD")
    return done.stdout.decode().strip() if not done.returncode else "none"


def resolve_commit(repo, ref):
    done = git(
        repo,
        "rev-parse",
        "--verify",
        "--quiet",
        "--end-of-options",
        str(ref) + "^{commit}",
    )
    if done.returncode:
        raise MapError("Git has no commit called %s here." % ref)
    return done.stdout.decode().strip()


def usable_path(path):
    """A path that is valid UTF-8 with no control character or backtick.

    Such a name could break the Markdown it is written into, or the prompt.
    """
    try:
        path.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return not any(ord(c) < 32 or ord(c) == 127 or c == "`" for c in path)


def tracked(repo, commit):
    """([(path, blob id, size or None)], paths skipped) for the regular files of a commit.

    Symbolic links and submodules are left out: they could point outside the repo.
    A size of None means the object isn't in this clone (a partial clone).
    """
    done = git(repo, "ls-tree", "-r", "-z", "--full-tree", commit)
    if done.returncode:
        raise MapError("Git couldn't list this repo's files.")
    found, skipped = [], 0
    for entry in done.stdout.decode("utf-8", "surrogateescape").split("\0"):
        if not entry:
            continue
        head, _, path = entry.partition("\t")
        mode, kind, blob = head.split()
        if kind != "blob" or mode in (SYMLINK_MODE, SUBMODULE_MODE):
            continue
        if not usable_path(path):
            skipped += 1
            continue
        found.append((path, blob))
    ids = sorted({blob for _, blob in found})
    sizes = {}
    if ids:
        checked = git(
            repo,
            "cat-file",
            "--batch-check",
            data=("\n".join(ids) + "\n").encode(),
            timeout=300,
        )
        for line in checked.stdout.decode("utf-8", "replace").splitlines():
            parts = line.split()
            if len(parts) == 3 and parts[1] == "blob" and parts[2].isdigit():
                sizes[parts[0]] = int(parts[2])
    return sorted({(path, blob, sizes.get(blob)) for path, blob in found}), skipped


def blobs(repo, wanted):
    """{blob id: bytes, or None if Git doesn't have it} read from Git's objects."""
    ids = sorted(set(wanted))
    if not ids:
        return {}
    done = git(
        repo, "cat-file", "--batch", data=("\n".join(ids) + "\n").encode(), timeout=300
    )
    out, data, at = {}, done.stdout, 0
    for blob in ids:
        end = data.find(b"\n", at)
        if end < 0:
            out[blob] = None
            continue
        header = data[at:end].split()
        if len(header) == 2 and header[1] == b"missing":
            out[blob] = None
            at = end + 1
            continue
        if len(header) != 3 or header[1] != b"blob":
            raise MapError("Git couldn't read a file of this repo.")
        size = int(header[2])
        out[blob] = data[end + 1 : end + 1 + size]
        at = end + 1 + size + 1
    return out


def slug(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "x"


def component_of(path):
    """The component a tracked file belongs to, by the rule at the top of this module."""
    parts = PurePosixPath(path).parts
    if len(parts) == 1:
        return "root"
    top = parts[0].lower()
    if top in CONTAINERS:
        return slug(top + "-" + parts[1]) if len(parts) > 2 else slug(top)
    return slug(top)


def secret_named(path):
    """Whether the file's name is one that holds a secret."""
    name = PurePosixPath(path).name.lower()
    return (
        name == ".env"
        or name.startswith(".env.")
        or name.endswith(SECRET_SUFFIXES)
        or name.startswith("id_rsa")
    )


def holds_private_key(text):
    """Whether a private-key header is anywhere in the text (a certificate may come first)."""
    return bool(PEM_PRIVATE.search(text))


def python_names(text):
    """Top-level classes, functions and assigned names of a Python file, in order."""
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return []
    names = []
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            names.append(("class", node.name))
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            names.append(("function", node.name))
        elif isinstance(node, ast.Assign):
            names += [("name", t.id) for t in node.targets if isinstance(t, ast.Name)]
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names.append(("name", node.target.id))
    return names[:MAX_NAMES]


def load(path, blob, size, data):
    """One file from its content in Git (``data`` is None when it wasn't fetched)."""
    entry = TrackedFile(path, blob, size=size or 0)
    if secret_named(path):
        entry.status = SECRET
    elif size is None:
        entry.status = UNREADABLE
    elif size > MAX_FILE_BYTES:
        entry.status = LARGE
    elif data is None:
        entry.status = UNREADABLE
    elif b"\0" in data[:8000]:
        entry.status = BINARY
    else:
        text = data.decode("utf-8", "replace")
        if holds_private_key(text):
            entry.status = SECRET
        else:
            entry.text = text
            if path.endswith(".py"):
                entry.names = python_names(text)
    return entry
