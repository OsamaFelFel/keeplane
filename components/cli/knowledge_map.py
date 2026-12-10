"""The code map of a repo: tracked files, grouped into components (Spec 013 K1, K2).

No model is used here. Only files Git tracks are listed, so nothing from the
working tree that Git doesn't track, such as a preview's secrets, is read.

Git is run with a fixed argument list and no shell, with the user's and the
system's Git configuration switched off and the file system monitor disabled,
because a repo's own configuration can run commands (ADR 031 section 3).
Files are never read past MAX_FILE_BYTES, and a file whose name looks like a
secret is listed but never opened.

Components are chosen by one fixed rule, RULE_VERSION, so two builds of the same
commit give the same components (ADR 031 section 2):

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
import hashlib
import os
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import PurePosixPath

RULE_VERSION = "components-v1"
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

SECRET_SUFFIXES = (".key", ".pem", ".p12", ".pfx", ".jks", ".keystore", ".kdbx")
SECRET_WORDS = ("credential", "secret")
SECRET_NAMES = {
    "id_rsa",
    "id_dsa",
    "id_ecdsa",
    "id_ed25519",
    ".netrc",
    ".npmrc",
    ".pypirc",
    ".htpasswd",
    "token",
    "tokens",
}
SECRET_FOLDERS = {".ssh", ".aws", ".gnupg", "secrets"}

READ, SECRET, LARGE, BINARY, UNREADABLE = (
    "read",
    "secret",
    "large",
    "binary",
    "unreadable",
)
NOT_READ = {
    SECRET: "not read: the name looks like a secret",
    LARGE: "not read: larger than %d KB" % (MAX_FILE_BYTES // 1024),
    BINARY: "not read: not text",
    UNREADABLE: "not read: can't be opened",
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


@dataclass
class Component:
    name: str
    files: list

    @property
    def path(self):
        """The folder every file of the component is under ("." for the top)."""
        folders = [PurePosixPath(f.path).parent.parts for f in self.files]
        common = os.path.commonprefix(folders)
        return "/".join(common) or "."

    @property
    def digest(self):
        """A hash of the component's files, from Git's own ids for their content."""
        text = "".join("%s\0%s\n" % (f.path, f.blob) for f in self.files)
        return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass
class Scan:
    commit: str
    components: dict
    skipped_secrets: int = 0

    @property
    def file_count(self):
        return sum(len(c.files) for c in self.components.values())


def git(repo, *arguments):
    environment = {
        name: value
        for name, value in os.environ.items()
        if name in ("PATH", "HOME", "LANG", "LC_ALL", "SYSTEMROOT")
    }
    environment.update(
        GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0"
    )
    try:
        done = subprocess.run(
            ["git", "-c", "core.fsmonitor=false", "-C", str(repo), *arguments],
            capture_output=True,
            env=environment,
            timeout=120,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise MapError(
            "Keeplane can't run Git here, so it can't list the repo's files."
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


def tracked(repo):
    """(path, blob id) of each regular tracked file, sorted by path.

    Symbolic links and submodules are left out: they could point outside the repo.
    """
    done = git(repo, "ls-files", "-s", "-z")
    if done.returncode:
        raise MapError("Git couldn't list this repo's files.")
    rows = []
    for entry in done.stdout.decode("utf-8", "surrogateescape").split("\0"):
        if not entry:
            continue
        head, _, path = entry.partition("\t")
        mode, blob, stage = head.split(" ")
        if mode in (SYMLINK_MODE, SUBMODULE_MODE) or stage != "0":
            continue
        rows.append((path, blob))
    return sorted(set(rows))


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


def secret_like(path):
    parts = PurePosixPath(path).parts
    name = parts[-1].lower()
    return (
        name.startswith(".env")
        or name.endswith(SECRET_SUFFIXES)
        or name in SECRET_NAMES
        or any(word in name for word in SECRET_WORDS)
        or any(part.lower() in SECRET_FOLDERS for part in parts[:-1])
    )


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


def opened(repo, path):
    """The file's bytes (at most the cap and one byte more), or None if unsafe to open."""
    full = os.path.join(repo, path)
    try:
        if os.path.islink(full) or not os.path.isfile(full):
            return None
        root = os.path.realpath(repo)
        if os.path.commonpath([root, os.path.realpath(full)]) != root:
            return None
        with open(full, "rb") as handle:
            return handle.read(MAX_FILE_BYTES + 1)
    except (OSError, ValueError):
        return None


def load(repo, path, blob):
    entry = TrackedFile(path, blob)
    if secret_like(path):
        entry.status = SECRET
        return entry
    data = opened(repo, path)
    if data is None:
        entry.status = UNREADABLE
    elif len(data) > MAX_FILE_BYTES:
        entry.status, entry.size = LARGE, len(data)
    elif b"\0" in data[:8000]:
        entry.status, entry.size = BINARY, len(data)
    else:
        entry.size = len(data)
        entry.text = data.decode("utf-8", "replace")
        if path.endswith(".py"):
            entry.names = python_names(entry.text)
    return entry


def scan(directory, exclude=None):
    """Group the repo's tracked files into components.

    ``exclude`` is a folder inside the repo (the knowledge base itself): its
    files are not part of the system, so a build never changes its own input.
    """
    repo = repo_root(directory)
    prefix = None
    if exclude is not None:
        try:
            relative = os.path.relpath(
                os.path.realpath(exclude), os.path.realpath(repo)
            )
        except ValueError:
            relative = ".."
        if relative != "." and not relative.startswith(".."):
            prefix = PurePosixPath(*relative.split(os.sep)).as_posix() + "/"
    groups = {}
    for path, blob in tracked(repo):
        if prefix and path.startswith(prefix):
            continue
        groups.setdefault(component_of(path), []).append(load(repo, path, blob))
    components = {
        name: Component(name, files) for name, files in sorted(groups.items())
    }
    skipped = sum(1 for c in components.values() for f in c.files if f.status == SECRET)
    return Scan(head_commit(repo), components, skipped)


def names_text(names):
    out = []
    for kind, label in (
        ("class", "classes"),
        ("function", "functions"),
        ("name", "names"),
    ):
        found = [name for k, name in names if k == kind]
        if found:
            out.append(label + ": " + ", ".join(found))
    return "; ".join(out)


def map_markdown(result):
    """The content of map.md. It holds no date, so the same commit gives the same map."""
    lines = [
        "# Code map",
        "",
        "The files Git tracks, grouped into components, with the top-level names each "
        "Python file defines. Written by `keeplane knowledge build` without a model; "
        "rebuilt on every build, so don't edit it.",
        "",
        "Components are chosen by rule `%s`: see the overview." % RULE_VERSION,
        "",
        "%d files in %d components." % (result.file_count, len(result.components)),
        "",
    ]
    for name, component in result.components.items():
        total = sum(f.size for f in component.files)
        lines += [
            "## " + name,
            "",
            "Folder `%s`. %d files, %s bytes."
            % (component.path, len(component.files), format(total, ",")),
            "",
        ]
        for entry in component.files:
            line = "- `%s`" % entry.path
            if entry.status != READ:
                line += " (%s)" % NOT_READ[entry.status]
            else:
                line += " (%s bytes)" % format(entry.size, ",")
                if entry.names:
                    line += ": " + names_text(entry.names)
            lines.append(line)
        lines.append("")
    return "\n".join(lines)
