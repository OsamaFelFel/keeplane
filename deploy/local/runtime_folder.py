"""The check of the folder that holds a local install's credentials.

Shared by up.py, ask.py, kind-up.sh and kind_protected.py. The rule:

- the folder is a real directory (not a symbolic link), owned by the user who
  runs the command, with no access for group or others;
- every directory above it, and every link on the way, belongs to that user or
  to root;
- a directory above it that others can write to has the sticky bit, so only an
  entry's owner can rename or remove it. On Linux, a user's own private group
  (the same name as the user, the user list showing exactly this user in it, and
  no access list on the directory) does not count as others;
- the credential files in the folder belong to the user and are not links.

Together these mean no other user (short of root) can replace the folder.
"""

import os
import stat
import sys
from pathlib import Path

NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
# The entries that hold credentials or lead to them, parents before children.
SECRET_ENTRIES = (
    ".env",
    "first-admin-password",
    "*-key",
    "*-key-hash",
    "*-password",
    "kind-kubeconfig",
    "*-tls",
    "*-tls/*",
    "app-link",
    "app-link/*",
    "app-link/*/*",
    "app-link-*",
    "kind-protected",
    "kind-protected/*",
    "kind-protected/*/*",
)
OTHER_FOLDER = (
    "Use a folder of your own: set KEEPLANE_RUNTIME_DIR (or up.py's --runtime-dir)."
)


class RuntimeFolderError(RuntimeError):
    """What failed and the step to take. Holds paths only, never file contents."""


def _own_group_only(gid):
    """Whether only the user running this belongs to the group."""
    import grp
    import pwd

    try:
        me = pwd.getpwuid(os.geteuid())
        group = grp.getgrgid(gid)
    except KeyError:
        return False
    return (
        gid == me.pw_gid
        and group.gr_name == me.pw_name
        and set(group.gr_mem) <= {me.pw_name}
        and {u.pw_uid for u in pwd.getpwall() if u.pw_gid == gid} == {me.pw_uid}
    )


def _has_acl(path):
    """An access list can let others write; the mode bits do not say who.

    Yes when the lists cannot be read, as outside Linux.
    """
    try:
        names = os.listxattr(path)
    except (AttributeError, OSError):
        return True
    return any(n in ("system.posix_acl_access", "system.nfs4_acl") for n in names)


def _check_parent(path, info):
    if not stat.S_ISDIR(info.st_mode):
        raise RuntimeFolderError(f"{path} is not a directory. {OTHER_FOLDER}")
    if info.st_uid not in (0, os.geteuid()):
        raise RuntimeFolderError(
            f"{path}, above the runtime folder, belongs to another user. {OTHER_FOLDER}"
        )
    mode = info.st_mode
    writable = mode & stat.S_IWOTH or (
        mode & stat.S_IWGRP
        and (_has_acl(path) or not _own_group_only(info.st_gid))
    )
    if writable and not mode & stat.S_ISVTX:
        raise RuntimeFolderError(
            f"{path}, above the runtime folder, can be written by others and has no "
            f"sticky bit. If it is yours, run: chmod go-w '{path}'. Otherwise: "
            f"{OTHER_FOLDER}"
        )


def _walk(path, create):
    """Check everything above the folder; return the folder's path without links."""
    pending = list(Path(os.path.join(os.getcwd(), os.fspath(path))).parts)
    current = Path(pending.pop(0))
    _check_parent(current, os.lstat(current))
    links = 0
    while len(pending) > 1:
        name = pending.pop(0)
        if name == "..":
            current = current.parent
            continue
        child = current / name
        try:
            info = os.lstat(child)
        except FileNotFoundError:
            if not create:
                raise
            try:
                os.mkdir(child, 0o755)
            except FileExistsError:
                pass
            info = os.lstat(child)
        if stat.S_ISLNK(info.st_mode):
            links += 1
            if info.st_uid not in (0, os.geteuid()) or links > 40:
                raise RuntimeFolderError(
                    f"The link {child}, on the way to the runtime folder, cannot be "
                    f"used. {OTHER_FOLDER}"
                )
            target = Path(os.readlink(child))
            parts = list(target.parts)
            if target.is_absolute():
                current = Path(parts.pop(0))
            pending = parts + pending
            continue
        _check_parent(child, info)
        current = child
    if not pending or pending[0] == "..":
        raise RuntimeFolderError(f"{path} does not name a folder. {OTHER_FOLDER}")
    return current / pending[0]


def _check_folder(folder, info):
    if stat.S_ISLNK(info.st_mode):
        raise RuntimeFolderError(
            f"The runtime folder {folder} is a symbolic link. Name the real folder, "
            "or remove the link."
        )
    if not stat.S_ISDIR(info.st_mode):
        raise RuntimeFolderError(
            f"The runtime folder {folder} is not a directory. Move that file away."
        )
    if info.st_uid != os.geteuid():
        raise RuntimeFolderError(
            f"The runtime folder {folder} belongs to another user. {OTHER_FOLDER}"
        )


def _check_file(path, info):
    if stat.S_ISLNK(info.st_mode):
        raise RuntimeFolderError(
            f"{path} is a symbolic link. Remove the link; if you need its file, "
            "put the file itself there."
        )
    if info.st_uid != os.geteuid():
        raise RuntimeFolderError(
            f"{path} belongs to another user. If you made it (for example with "
            f"sudo), run: sudo chown \"$(id -un)\" '{path}'. Otherwise remove it."
        )


def check(path, *, create=False, tighten=False):
    """Check the runtime folder before anything in it is read or written.

    Returns its path without links. ``create`` makes a missing folder;
    ``tighten`` closes a folder of the user's own that others can only read.
    """
    if not hasattr(os, "geteuid"):  # Windows has neither owners nor these modes.
        if create:
            Path(path).mkdir(parents=True, exist_ok=True)
        return Path(path).resolve()
    try:
        folder = _walk(path, create)
        if create:
            try:
                os.mkdir(folder, 0o700)  # fails if anything is already there
            except FileExistsError:
                pass
        _check_folder(folder, os.lstat(folder))
        descriptor = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | NOFOLLOW)
        try:
            info = os.fstat(descriptor)
            _check_folder(folder, info)
            mode = stat.S_IMODE(info.st_mode)
            if mode & 0o077:
                repair = f"run: chmod 700 '{folder}'"
                if mode & 0o022:
                    raise RuntimeFolderError(
                        f"The runtime folder {folder} can be written by group or "
                        f"others. Check that its files are yours, then {repair}"
                    )
                if not tighten:
                    raise RuntimeFolderError(
                        f"The runtime folder {folder} is open to group or others. "
                        f"To close it, {repair}"
                    )
                os.fchmod(descriptor, 0o700)
                print(
                    f"The runtime folder {folder} was open to group or others. Its "
                    "mode is now 0700.",
                    flush=True,
                )
        finally:
            os.close(descriptor)
        for pattern in SECRET_ENTRIES:
            for entry in sorted(folder.glob(pattern)):
                _check_file(entry, os.lstat(entry))
    except FileNotFoundError:
        raise RuntimeFolderError(
            f"There is no runtime folder at {path}. Start the preview first."
        ) from None
    except OSError:
        raise RuntimeFolderError(
            f"The runtime folder {path} could not be checked. {OTHER_FOLDER}"
        ) from None
    return folder


def _open(path, flags, mode=0o600):
    try:
        return os.open(path, flags | NOFOLLOW, mode)
    except OSError:
        if os.path.islink(path):
            raise RuntimeFolderError(
                f"{path} is a symbolic link. Remove the link and start again."
            ) from None
        raise


def read_private(path):
    """Read a credential file of the user's own, never through a link."""
    if not hasattr(os, "geteuid"):
        return Path(path).read_text()
    with os.fdopen(_open(path, os.O_RDONLY)) as stream:
        _check_file(path, os.fstat(stream.fileno()))
        return stream.read()


def write_private(path, content, mode=0o600):
    """Write in place (containers mount these single files), never through a link."""
    data = content.encode() if isinstance(content, str) else content
    with os.fdopen(_open(path, os.O_WRONLY | os.O_CREAT, mode), "wb") as stream:
        if hasattr(os, "fchmod"):
            os.fchmod(stream.fileno(), mode)
        stream.truncate(0)
        stream.write(data)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: runtime_folder.py <folder>")
    try:
        check(sys.argv[1], create=True, tighten=True)
    except RuntimeFolderError as error:
        sys.exit(str(error))
