"""The code map of a repo: tracked files, grouped into components (Spec 013 K1, K2).

No model is used here. Everything is read from Git's objects at one commit
(``git ls-tree`` and ``git cat-file``, ``--commit REF``, default HEAD), never from
the working tree, so the text sent to a model, the hash of a component and
"tracked files only" always agree, and nothing uncommitted is read.

Git is run with a fixed argument list and no shell, with the user's and the
system's Git configuration switched off and the file system monitor disabled,
because a repo's own configuration can run commands (ADR 031 section 3).
Files are never read past MAX_FILE_BYTES. A file that holds a secret is listed
but never read: one named like ``.env``, ``.env.*``, ``*.key``, ``*.pem``,
``*.p12``, ``*.pfx``, ``id_rsa*`` or ``*.kdbx``, or whose content has a
PEM private-key header anywhere. Source code about credentials is read like any other.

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
* A component whose text would not fit in one model request (more than
  INPUT_CAP characters, files shortened to FILE_CAP) is split by its next folder
  level, into ``<name>-<folder>`` components, with the files directly in it as
  ``<name>-root``; a part that is still too big is split again, up to two
  extra levels. A split that would give one part is not made.
* Names are lower case: letters, digits and hyphens.
"""

import ast
import hashlib
import os
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import PurePosixPath

RULE_VERSION = "components-v2"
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
INPUT_CAP = 60_000
FILE_CAP = 12_000
LISTING_CAP = 8_000
SPLIT_LEVELS = 2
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


@dataclass
class Component:
    name: str
    files: list
    prefix: tuple = None  # folder parts the component starts at; None for root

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
    skipped_paths: int = 0  # names with control characters, backticks or bad UTF-8
    missing: int = 0  # files whose object isn't in this clone
    repo: str = ""

    @property
    def file_count(self):
        return sum(len(c.files) for c in self.components.values())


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


def demand(component):
    """About how many characters one request for the component would need, uncapped."""
    listing = sum(len(f.path) + 25 for f in component.files)
    content = sum(
        len(f.path) + 12 + min(len(f.text), FILE_CAP)
        for f in component.files
        if f.status == READ and f.text.strip()
    )
    return 300 + min(LISTING_CAP, listing) + content


def split(component, levels=SPLIT_LEVELS):
    """The component, or its parts when it is too big for one request (see the top)."""
    if levels == 0 or component.prefix is None or demand(component) <= INPUT_CAP:
        return [component]
    depth = len(component.prefix)
    groups = {}
    for entry in component.files:
        parts = PurePosixPath(entry.path).parts
        key = "root" if len(parts) == depth + 1 else slug(parts[depth])
        groups.setdefault(key, []).append(entry)
    if len(groups) < 2:
        return [component]
    parts = []
    for key, files in sorted(groups.items()):
        prefix = (
            None
            if key == "root"
            else component.prefix + (PurePosixPath(files[0].path).parts[depth],)
        )
        child = Component(component.name + "-" + key, files, prefix)
        parts += split(child, levels - 1) if prefix else [child]
    return parts


def scan(directory, exclude=None, ref="HEAD"):
    """Group the repo's files at one commit into components.

    ``exclude`` is a folder inside the repo (the knowledge base itself): its
    files are not part of the system, so a build never changes its own input.
    """
    repo = repo_root(directory)
    commit = resolve_commit(repo, ref)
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
    found, skipped_paths = tracked(repo, commit)
    rows = [row for row in found if not (prefix and row[0].startswith(prefix))]
    fetched = blobs(
        repo,
        [
            blob
            for path, blob, size in rows
            if size is not None and size <= MAX_FILE_BYTES and not secret_named(path)
        ],
    )
    groups = {}
    for path, blob, size in rows:
        groups.setdefault(component_of(path), []).append(
            load(path, blob, size, fetched.get(blob))
        )
    components = {}
    for name, files in sorted(groups.items()):
        parts = PurePosixPath(files[0].path).parts
        top = parts[0].lower()
        folder = (
            (parts[:2] if top in CONTAINERS and len(parts) > 2 else parts[:1])
            if len(parts) > 1
            else None
        )
        base = Component(name, files, tuple(folder) if folder else None)
        for part in split(base):
            components[part.name] = part
    components = dict(sorted(components.items()))
    skipped = sum(1 for c in components.values() for f in c.files if f.status == SECRET)
    missing = sum(
        1 for c in components.values() for f in c.files if f.status == UNREADABLE
    )
    return Scan(commit, components, skipped, skipped_paths, missing, repo)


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
        "%d files in %d components." % (result.file_count, len(result.components))
        + (
            " %d paths with unusable names (control characters, backticks or "
            "bad UTF-8) are left out." % result.skipped_paths
            if result.skipped_paths
            else ""
        ),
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
