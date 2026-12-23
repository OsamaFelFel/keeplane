"""File-backed shared provider keys for the protected local gateway trial."""

import os
from pathlib import Path
import re
import stat
import uuid


KEY_NAME = re.compile(r"key-[0-9a-f]{32}")


def save(directory, value):
    if (
        not isinstance(value, str)
        or not 12 <= len(value) <= 512
        or "\n" in value
        or "\r" in value
    ):
        raise ValueError("Enter a valid shared provider key")
    if not directory:
        raise OSError("Provider key storage is not configured")
    root = Path(directory)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = root / ("key-" + uuid.uuid4().hex)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    descriptor = os.open(path, flags, 0o600)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as secret:
            secret.write(value)
            secret.flush()
            os.fsync(secret.fileno())
            os.fchown(secret.fileno(), 65532, 65532)
        return str(path)
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def remove(directory, path):
    if not is_managed(directory, path):
        return False
    target = Path(path)
    try:
        target.unlink()
        return True
    except OSError:
        return False


def from_resource(resource):
    value = resource.get("auth", {}).get("key", {}).get("value")
    return value.get("file") if isinstance(value, dict) else None


def is_managed(directory, path):
    return bool(
        directory
        and isinstance(path, str)
        and Path(path).parent == Path(directory)
        and KEY_NAME.fullmatch(Path(path).name)
    )


def read_private(directory, name):
    """The bytes of ``name`` in ``directory``, both closed to everyone but us."""
    root = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(root)
        if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) not in (
            0o500,
            0o700,
        ):
            raise ValueError
        descriptor = os.open(
            name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=root
        )
        try:
            info = os.fstat(descriptor)
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.geteuid()
                or info.st_nlink != 1
                or stat.S_IMODE(info.st_mode) not in (0o400, 0o600)
                or not 12 <= info.st_size <= 512
            ):
                raise ValueError
            raw = os.read(descriptor, 513)
            if len(raw) != info.st_size:
                raise ValueError
            return raw
        finally:
            os.close(descriptor)
    finally:
        os.close(root)


def read_managed(directory, path):
    """Up to 2049 bytes of the key file, or None when it is not a regular file."""
    root = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        descriptor = os.open(
            Path(path).name,
            os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
            dir_fd=root,
        )
        with os.fdopen(descriptor, "rb") as source:
            if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
                return None
            # Existing storage accepts up to 512 UTF-8 characters.
            return source.read(2049)
    finally:
        os.close(root)


def discard(directory, name):
    """Delete ``name`` and make the deletion durable; a missing file is done."""
    try:
        root = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except (OSError, ValueError):
        return False
    try:
        try:
            os.unlink(name, dir_fd=root)
        except FileNotFoundError:
            pass
        except OSError:
            return False
        try:
            os.fsync(root)
        except OSError:
            return False
        return True
    finally:
        os.close(root)


def repair_permissions(directory, *, uid, gid):
    root = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        entries = []
        for name in os.listdir(root):
            if not KEY_NAME.fullmatch(name):
                continue
            try:
                info = os.stat(name, dir_fd=root, follow_symlinks=False)
            except FileNotFoundError:
                continue  # A running owner may have removed its old key.
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_nlink != 1
                or info.st_uid not in (0, uid)
            ):
                raise ValueError("Provider-key storage contains an unsafe entry")
            entries.append((name, info.st_dev, info.st_ino))
        for name, device, inode in entries:
            try:
                key = os.open(
                    name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=root
                )
            except FileNotFoundError:
                continue
            try:
                info = os.fstat(key)
                if (
                    (info.st_dev, info.st_ino) != (device, inode)
                    or not stat.S_ISREG(info.st_mode)
                    or info.st_nlink != 1
                    or info.st_uid not in (0, uid)
                ):
                    raise ValueError("Provider-key storage changed during preparation")
                os.fchown(key, uid, gid)
                os.fchmod(key, 0o600)
            finally:
                os.close(key)
        os.fchown(root, uid, gid)
        os.fchmod(root, 0o700)
    finally:
        os.close(root)
