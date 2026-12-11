"""Keep the coding runtime from expanding `{env:NAME}` and `{file:PATH}`.

OpenCode 2.0.27 replaces these two sequences anywhere in the settings text it
is given (checked with the pinned binary; only the lower-case forms expand).
The runtime's environment holds the turn's credential and the developer's
files are readable by it, so any text from a repository or a developer that
reaches the settings is first made safe here: file text is broken up, and a
name or path that holds a sequence is refused.
"""

import json
import re

SUBSTITUTION = re.compile(r"\{(env|file):", re.IGNORECASE)

REFUSED = (
    "{what} holds {{env: or {{file:, which the coding runtime would expand, "
    "so nothing was sent. Use one without them."
)


class Refused(ValueError):
    """Text the runtime would expand was refused; the message is for the developer."""


def contains(text):
    return isinstance(text, str) and SUBSTITUTION.search(text) is not None


def neutralise(text):
    """`text` with every `{env:` and `{file:` (any case) broken by one space.

    The space is the only change, and it cannot make a new sequence: a match
    needs `{` right before the name, and the name now follows a space.
    """
    return SUBSTITUTION.sub(lambda match: "{ " + match.group(1) + ":", text)


def refuse(value, what):
    """Return `value`, or refuse it when it holds a sequence the runtime expands."""
    if contains(str(value)):
        raise Refused(REFUSED.format(what=what))
    return value


def strings(value):
    """Every key and string value in nested settings."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from strings(key)
            yield from strings(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from strings(item)


def check_settings_text(config):
    """Refuse settings that hold an expandable sequence anywhere.

    Looks at every key and value as the runtime would read them, and at the
    text as sent. The adapter's own settings hold no such sequence: the
    provider's credential is named in "env" and read from the environment.
    """
    if any(contains(text) for text in strings(config)) or contains(
        json.dumps(config, ensure_ascii=False)
    ):
        raise Refused(
            "Runtime settings hold {env: or {file:, which the coding runtime "
            "would expand, so nothing was sent."
        )
