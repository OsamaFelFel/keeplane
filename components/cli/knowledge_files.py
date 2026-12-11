"""Read and write the knowledge folder without following links (Spec 013, ADR 031).

The folder is part of a repo, so its content is whatever the repo holds: a file
in it may be a link to a file elsewhere. Every file is opened relative to a
directory handle with O_NOFOLLOW, and only a regular file is read, written,
replaced or removed. A folder that is a link, or a part of the path inside the
repo that is a link, is refused.
"""

import errno
import os
import stat
from pathlib import Path

NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
DIRECTORY = getattr(os, "O_DIRECTORY", 0)


class UnsafeFolder(Exception):
    """A link or other non-regular file where the knowledge base needs a real one."""


class Files:
    def __init__(self, folder, repo=None):
        folder = Path(os.path.abspath(os.path.expanduser(str(folder))))
        checked = [folder]
        if repo is not None:
            # The repo's own path may go through a link (such as /tmp on macOS):
            # resolve what is above the repo root, then check each part below it.
            lexical = Path(os.path.abspath(str(repo)))
            root = Path(os.path.realpath(str(lexical)))
            if lexical in folder.parents:
                below = folder.relative_to(lexical)
                folder = root / below
                checked = [folder] + [
                    root.joinpath(*below.parts[:n]) for n in range(1, len(below.parts))
                ]
        for part in checked:
            if os.path.islink(part):
                raise UnsafeFolder(
                    "%s is a link, so Keeplane won't write there." % part
                )
        folder.mkdir(parents=True, exist_ok=True)
        self.folder = folder

    def directory(self, parts, create=False):
        """A handle on a folder inside the knowledge folder; the caller closes it."""
        fd = self.open_directory(str(self.folder), None)
        try:
            for part in parts:
                try:
                    child = self.open_directory(part, fd)
                except FileNotFoundError:
                    if not create:
                        raise
                    os.mkdir(part, 0o777, dir_fd=fd)
                    child = self.open_directory(part, fd)
                os.close(fd)
                fd = child
        except BaseException:
            os.close(fd)
            raise
        return fd

    @staticmethod
    def open_directory(name, dir_fd):
        try:
            return os.open(name, os.O_RDONLY | DIRECTORY | NOFOLLOW, dir_fd=dir_fd)
        except OSError as error:
            if error.errno in (errno.ELOOP, errno.ENOTDIR):
                raise UnsafeFolder(
                    "%s is a link or not a folder, so Keeplane won't use it." % name
                ) from None
            raise

    @staticmethod
    def split(relative):
        *parts, name = relative.split("/")
        return parts, name

    def regular(self, relative):
        """Whether the path is a regular file (a link is not)."""
        parts, name = self.split(relative)
        try:
            fd = self.directory(parts)
        except (FileNotFoundError, UnsafeFolder):
            return False
        try:
            return stat.S_ISREG(os.stat(name, dir_fd=fd, follow_symlinks=False).st_mode)
        except OSError:
            return False
        finally:
            os.close(fd)

    def exists(self, relative):
        return self.regular(relative)

    def read(self, relative):
        """The text of a regular file, or None when it is missing, a link or not regular."""
        parts, name = self.split(relative)
        try:
            fd = self.directory(parts)
        except (FileNotFoundError, UnsafeFolder):
            return None
        try:
            handle = os.open(name, os.O_RDONLY | NOFOLLOW, dir_fd=fd)
        except OSError:
            return None
        finally:
            os.close(fd)
        with os.fdopen(handle, "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                return None
            return stream.read(8 * 1024 * 1024).decode("utf-8", "replace")

    def write(self, relative, text):
        """Write a regular file, replacing a regular one; refuse a link."""
        parts, name = self.split(relative)
        fd = self.directory(parts, create=True)
        temporary = ".%s.keeplane-%d" % (name, os.getpid())
        try:
            try:
                if not stat.S_ISREG(
                    os.stat(name, dir_fd=fd, follow_symlinks=False).st_mode
                ):
                    raise UnsafeFolder(
                        "%s isn't a regular file, so Keeplane won't "
                        "replace it." % relative
                    )
            except FileNotFoundError:
                pass
            handle = os.open(
                temporary,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | NOFOLLOW,
                0o666,
                dir_fd=fd,
            )
            try:
                with os.fdopen(handle, "wb") as stream:
                    stream.write(text.encode("utf-8"))
                os.rename(temporary, name, src_dir_fd=fd, dst_dir_fd=fd)
            except BaseException:
                try:
                    os.unlink(temporary, dir_fd=fd)
                except OSError:
                    pass
                raise
        finally:
            os.close(fd)

    def remove(self, relative):
        """Remove a regular file; leave a link or anything else alone."""
        parts, name = self.split(relative)
        try:
            fd = self.directory(parts)
        except (FileNotFoundError, UnsafeFolder):
            return
        try:
            if stat.S_ISREG(os.stat(name, dir_fd=fd, follow_symlinks=False).st_mode):
                os.unlink(name, dir_fd=fd)
        except OSError:
            pass
        finally:
            os.close(fd)


def read_regular(path, limit=8 * 1024 * 1024):
    """The text of one regular file by its path, never through a link; None otherwise."""
    try:
        handle = os.open(str(path), os.O_RDONLY | NOFOLLOW)
    except OSError:
        return None
    with os.fdopen(handle, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            return None
        return stream.read(limit).decode("utf-8", "replace")
