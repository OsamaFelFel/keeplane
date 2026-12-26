"""Keep one gateway copy's loaded models in step with the stored ones.

Each copy loads the stored rows when it is told they changed, and reads them
again whenever its configuration file is replaced. The model enroller therefore
replaces that file with exactly the bytes it already holds: after every change
of the stored rows, and again while the copy's loaded state does not match them
or the copy reports a failed reload.

The rules:

- Only the enroller's one loop calls this, under the lock of a guard write.
- A change brings at least two rewrites, ``SPACING`` apart, and a guard write
  keeps the same distance from a rewrite. There is at most one rewrite a pass.
- After ``QUICK`` rewrites without the expected state the log says the copy is
  behind, and rewrites go on every ``SLOW`` seconds.
- Only bytes that keep everything the trusted base sets are written: the ones
  its ``source`` names, which for the enroller are the kept guard's (see
  guard_keeper). Without such bytes nothing is written.
- While the stored rows cannot be read through the copy, nothing is rewritten.
  The first read that succeeds again counts as a change.
- A wake is complete when, in a later pass than its last rewrite, the rows
  were read, no reload is reported as failed and the loaded state matches.
  Only then are the rows it was started for kept, beside the served record.

What can be compared: every stored model is loaded, a model no longer stored is
not, and a definition of a supported format has the stored provider, address,
model name and kind of key. Which shared key is loaded cannot be read.

No database of Keeplane's is read here, and the log names no row or address.
"""

import json
import logging
import os
import tempfile
from pathlib import Path

from integrations.gateway.interface import RuntimeInstallationUnavailable

from .installed_runtime import digest

KEPT = "woken.json"
SPACING = 1.0
QUICK = 5
SLOW = 30.0
UNREADABLE_READS = (OSError, ValueError, KeyError, TypeError, StopIteration)
NOT_AS_EXPECTED = (*UNREADABLE_READS, RuntimeInstallationUnavailable)

UNREADABLE = (
    "The stored models cannot be read through this gateway copy. Its "
    "configuration is not rewritten until they can."
)
WOKEN = (
    "This gateway copy's configuration is being rewritten, unchanged, so that "
    "it loads the stored models again: %s."
)
BEHIND = (
    "This gateway copy is behind: %d rewrites have not shown the stored models "
    "on it. Rewrites continue every %d seconds."
)
UNFIT = (
    "This gateway copy's guard file is missing or is not one the enroller "
    "wrote; it is not rewritten. Only a guard write replaces it."
)
CAUGHT_UP = "This gateway copy has caught up with the stored models."

log = logging.getLogger(__name__)


def _keeps(value, base):
    """Whether ``value`` still holds everything ``base`` sets.

    A guard is the trusted base with entries added: more keys in a mapping and
    more items after a list's own.
    """
    if isinstance(base, dict):
        return isinstance(value, dict) and all(
            key in value and _keeps(value[key], item) for key, item in base.items()
        )
    if isinstance(base, list):
        return (
            isinstance(value, list)
            and len(value) >= len(base)
            and all(map(_keeps, value, base))
        )
    return type(value) is type(base) and value == base


def file_content(path):
    """The file's bytes, or None without one."""
    try:
        return Path(path).read_bytes()
    except FileNotFoundError:
        return None


def fit_content(content, base):
    """``content`` when it keeps ``base``, else None."""
    try:
        if content is not None and _keeps(json.loads(content), base):
            return content
    except (ValueError, RecursionError):
        pass
    return None


def replace_unchanged(path, base, source=None):
    """Replace a guard file atomically with exactly the bytes ``source`` gives.

    Without ``source``, the bytes the file holds now. Returns False, writing
    nothing, when there are none that keep ``base``.
    """
    path = Path(path)
    content = fit_content(source() if source else file_content(path), base)
    if content is None:
        return False
    descriptor, temporary = tempfile.mkstemp(prefix=".guard-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as output:
            output.write(content)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        Path(temporary).unlink(missing_ok=True)
    return True


def stored_state(rows):
    """Each stored row's revision and digest, by kind and id."""
    return {
        f"{row.get('kind')}/{row.get('id')}": [row.get("revision"), digest(row)]
        for row in rows
    }


def _model_ids(state):
    return {key.split("/", 1)[1] for key in state if key.startswith("llm.model/")}


def _key_choice(value):
    """ "shared" or "none" for a definition of a supported format, else None."""
    params = value.get("params")
    if (
        not isinstance(params, dict)
        or set(params) - {"model", "baseUrl"}
        or not isinstance(params.get("model"), str)
        or value.get("provider")
        not in (
            "openAI",
            "anthropic",
            {"custom": {"formats": [{"type": "completions"}]}},
        )
    ):
        return None
    auth = value.get("auth")
    if not auth:
        return "none"
    try:
        shared = set(auth) == {"key"} and isinstance(auth["key"]["value"]["file"], str)
    except (KeyError, TypeError):
        return None
    return "shared" if shared else None


class _Wake:
    def __init__(self, rows, gone, behind):
        self.rows, self.gone, self.behind = rows, gone, behind
        self.count, self.last = 0, None


class GatewayWake:
    """The wake of one gateway copy. It lives as long as its enroller."""

    def __init__(
        self, directory, facade, read_applied, *, save, now, sleep, source=None
    ):
        self.directory = Path(directory)
        # The bytes to write; the file's own when not given.
        self.source = source or (lambda: file_content(self.directory / "gateway.json"))
        self.facade, self.read_applied, self.save = facade, read_applied, save
        self.now, self.sleep = now, sleep
        self.wake = None
        self.started = False
        self.read_failed = False
        self.unfit = False
        self.base = None
        # When the guard file was last replaced, by a rewrite or a guard write.
        self.written_at = None

    def unreadable(self):
        """The stored rows could not be read through this copy."""
        if not self.read_failed:
            log.warning(UNREADABLE)
        self.read_failed = True

    def settle(self):
        """Wait until the guard file may be replaced again."""
        if self.written_at is not None:
            left = self.written_at + SPACING - self.now()
            if left > 0:
                self.sleep(min(left, SPACING))

    def wrote(self):
        self.written_at = self.now()

    def step(self, rows, base):
        """One pass, after the stored rows were read through this copy."""
        self.base = base
        file_models = {row["name"] for row in base.get("llm", {}).get("models", [])}
        state = stored_state(rows)
        previous = self.wake.rows if self.wake else self._kept()
        reason = None
        if not self.started:
            reason = "the enroller started"
        elif self.read_failed:
            reason = "they can be read again"
        elif state != previous:
            reason = "they changed"
        elif self.wake is None:
            if self._as_expected(rows, file_models, ()):
                return
            reason = "the copy does not show them, or reports a failed reload"
        if reason:
            gone = self.wake.gone if self.wake else set()
            gone = (gone | _model_ids(previous or {})) - _model_ids(state)
            behind = self.wake is not None and self.wake.behind
            self.wake = _Wake(state, gone - set(file_models), behind)
            # An unfit file is not rewritten; only that is logged, below.
            if fit_content(self.source(), base) is not None:
                log.warning(WOKEN, reason)
        self.started, self.read_failed = True, False
        self._advance(rows, file_models)

    def _advance(self, rows, file_models):
        wake, now = self.wake, self.now()
        if wake.count and now - wake.last < SPACING:
            return
        if wake.count >= 2:
            if self._as_expected(rows, file_models, wake.gone):
                self.save(self.directory / KEPT, {"rows": wake.rows})
                if wake.behind:
                    log.warning(CAUGHT_UP)
                self.wake = None
                return
            if wake.count >= QUICK:
                if not wake.behind:
                    log.warning(BEHIND, wake.count, int(SLOW))
                    wake.behind = True
                if now - wake.last < SLOW:
                    return
        if self.written_at is not None and now - self.written_at < SPACING:
            return
        guard = self.directory / "gateway.json"
        if not replace_unchanged(guard, self.base, self.source):
            if not self.unfit:
                log.warning(UNFIT)
            self.unfit = True
            return
        self.unfit = False
        self.wrote()
        wake.count, wake.last = wake.count + 1, self.written_at

    def _kept(self):
        """The rows of the last completed wake; None when there is none to read."""
        try:
            value = json.loads((self.directory / KEPT).read_bytes())["rows"]
        except (OSError, ValueError, KeyError, TypeError, RecursionError):
            return None
        return value if isinstance(value, dict) else None

    def _as_expected(self, rows, file_models, gone):
        """No failed reload, and the loaded state matches as far as it reads."""
        try:
            status, health = self.facade.runtime_health()
            if status != 200 or health["configReload"]["synchronized"] is not True:
                return False
            applied = self.read_applied()
            for row in rows:
                if row.get("kind") != "llm.model" or row.get("source") == "file":
                    continue
                identifier, value = row["id"], row["value"]
                if value.get("name") != identifier:
                    continue
                targets = self.facade.model_targets(applied, [identifier])
                key_choice = _key_choice(value)
                if key_choice:
                    self.facade.verify_applied_models(
                        applied,
                        [row],
                        {identifier: {"key_choice": key_choice}},
                        targets,
                    )
        except NOT_AS_EXPECTED:
            return False
        return not any(self._loaded(applied, identifier) for identifier in gone)

    def _loaded(self, applied, identifier):
        try:
            self.facade.model_targets(applied, [identifier])
        except NOT_AS_EXPECTED:
            return False
        return True
