"""Put back a guard file that differs from the one the enroller wrote.

Every guard write first keeps its bytes beside the guard file, tied to the
trusted base (see runtime_installation). Each enroller pass compares the guard
file with those bytes before anything else, under the lock of a guard write,
and replaces a different or missing file with them.

A gateway can miss a replacement, so the same bytes are written again until the
copy's applied listeners, policies and start-up settings are those shown when
the guard was confirmed: a few quick writes, then one every ``SLOW`` seconds.
With nothing confirmed for those bytes, they are written ``UNRECORDED_WRITES``
times. No declaration and no status row is written here.
"""

import base64
import hashlib
import json
import logging
from pathlib import Path

from integrations.gateway.interface import MAX_CONFIG_BYTES

from .enroller_wake import NOT_AS_EXPECTED, QUICK, SLOW, SPACING
from .installed_runtime import ModelPolicyUnavailable, digest, manifest
from .runtime_installation import (
    CONFIRMED_GUARD,
    KEPT_GUARD,
    atomic_private_bytes,
    keep_guard,
    private_bytes,
)

UNRECORDED_WRITES = 3
# Base64 of the largest configuration, and room for the rest.
MAX_KEPT_BYTES = 2 * MAX_CONFIG_BYTES
PUT_BACK = (
    "This gateway copy's guard file differed from the one the enroller wrote, or "
    "was missing; it is put back."
)
RESTART = (
    "This gateway copy must be restarted: %d writes have not shown its guard on "
    "it. Writes continue every %d seconds."
)
BASE_WRITTEN = (
    "This gateway copy's guard file is not one the enroller wrote and no copy of "
    "that is kept; the trusted base is written."
)

log = logging.getLogger(__name__)


def _content(path, limit):
    """The file's bytes (at most ``limit`` and one more), or None without one."""
    try:
        with Path(path).open("rb") as source:
            return source.read(limit + 1)
    except FileNotFoundError:
        return None


class GuardKeeper:
    """The kept guard of one gateway copy. It lives as long as its enroller."""

    def __init__(self, directory, facade, read_applied, *, wake, now, write_base):
        self.directory = Path(directory)
        self.facade, self.read_applied = facade, read_applied
        # The wake holds when the guard file was last replaced.
        self.wake, self.now, self.write_base = wake, now, write_base
        self.count, self.last, self.told = 0, None, False

    @property
    def guard(self):
        return self.directory / "gateway.json"

    def step(self, base, trusted_bytes, *, settled):
        """One pass, first thing.

        Returns "restoring" while the gateway is not shown to have taken a
        guard that was put back, "shown" once it is (the caller then calls
        ``done``), and None otherwise. ``settled`` says that no change waits.
        """
        kept = self._kept(base)
        if kept is None:
            self._reset()
            self._without_kept(base, trusted_bytes, settled)
            return None
        content, putting_back = kept
        if _content(self.guard, MAX_CONFIG_BYTES) != content:
            if not putting_back:
                self._reset()
                keep_guard(self.directory, content, base, putting_back=True)
            self._write(content)
            log.warning(PUT_BACK)
            return "restoring"
        if not putting_back:
            self._reset()
            return None
        if self.last is not None and self.now() - self.last < SPACING:
            return "restoring"
        expected, unread = self._confirmed(content), None
        if expected is None:
            shown = self.count >= UNRECORDED_WRITES
        else:
            try:
                applied = self.read_applied()
                shown = self.facade.applied_guard_digest(applied) == expected
            except NOT_AS_EXPECTED as error:
                shown, unread = False, error
        if shown:
            return "shown"
        if self.count >= QUICK and not self.told:
            log.warning(RESTART, self.count, int(SLOW))
            self.told = True
        if self.count < QUICK or self.now() - self.last >= SLOW:
            self._write(content)
        if unread is not None:
            raise unread
        return "restoring"

    def done(self, base):
        """The put-back guard is shown; keep it as any other."""
        kept = self._kept(base)
        if kept is not None:
            keep_guard(self.directory, kept[0], base)
        self._reset()

    def content(self, base):
        """The kept guard's bytes when they can be trusted, else None."""
        kept = self._kept(base)
        return None if kept is None else kept[0]

    def _reset(self):
        self.count, self.last, self.told = 0, None, False

    def _write(self, content):
        self.wake.settle()
        atomic_private_bytes(self.guard, content)
        self.wake.wrote()
        self.count, self.last = self.count + 1, self.now()

    def _declaration(self):
        try:
            return manifest(self.directory / "manifest.json")
        except ModelPolicyUnavailable:
            return None

    def _kept(self, base):
        """``(bytes, putting back)`` of a kept guard that can be trusted.

        Its own digest and the trusted base's must match, and an enabled
        declaration must name those bytes.
        """
        try:
            raw = _content(self.directory / KEPT_GUARD, MAX_KEPT_BYTES)
            if raw is None or len(raw) > MAX_KEPT_BYTES:
                return None
            value = json.loads(raw)
            content = base64.b64decode(value["content"], validate=True)
            own = hashlib.sha256(content).hexdigest()
            if value["digest"] != own or value["base"] != digest(base):
                return None
        except (OSError, ValueError, KeyError, TypeError, RecursionError):
            return None
        declaration = self._declaration()
        if declaration is not None and declaration["file_digest"] != own:
            return None
        return content, value.get("putting_back") is True

    def _record(self):
        try:
            value = json.loads((self.directory / CONFIRMED_GUARD).read_bytes())
            return value["file"], value["applied"]
        except (OSError, ValueError, KeyError, TypeError, RecursionError):
            return None, None

    def _confirmed(self, content):
        file, applied = self._record()
        return applied if file == hashlib.sha256(content).hexdigest() else None

    def _without_kept(self, base, trusted_bytes, settled):
        """Nothing kept can be trusted: keep a known file, or write the base.

        The base is written only over a copy that serves no protected model,
        or that shows something else than its confirmed guard with no change
        waiting. Otherwise nothing is put back and the pass goes on.
        """
        content = _content(self.guard, MAX_CONFIG_BYTES)
        declaration = self._declaration()
        if content is not None:
            if declaration is None:
                known = content == trusted_bytes
            else:
                known = (
                    hashlib.sha256(content).hexdigest() == declaration["file_digest"]
                )
            if known:
                keep_guard(self.directory, content, base)
                return
        if content == private_bytes(base):
            return
        try:
            applied = self.read_applied()
            unprotected = not self.facade.serves_protected(applied)
            differs = False
            if not unprotected and declaration is not None and settled:
                file, shown = self._record()
                differs = (
                    file == declaration["file_digest"]
                    and self.facade.applied_guard_digest(applied) != shown
                )
        except NOT_AS_EXPECTED:
            return
        if unprotected or differs:
            log.warning(BASE_WRITTEN)
            self.write_base(base)
