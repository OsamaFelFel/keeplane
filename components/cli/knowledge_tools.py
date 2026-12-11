"""Extra question tools that an installed package can add to the knowledge tools.

A package installed beside Keeplane registers them under the entry-point group
`keeplane.knowledge_tools`. Each entry point loads an object with `name`,
`description`, `argument` (the property name), `argument_description` and
`handler(knowledge_dir, index_dir, value) -> str`.

An installed extension is trusted code: it is loaded in the CLI process (to
write the note) and in the tool server (to answer). The rules here only keep a
broken or careless registration from harming the rest:

- the name matches `^kb_[a-z0-9_]{1,40}$` and is not a built-in tool's;
- the description, once neutralised, is at most 200 characters;
- at most five extension tools are kept (in the order of their entry-point names);
- anything else is dropped with a warning on standard error that names the entry
  point. Loading never raises.

With no extension installed nothing is added.
"""

import re
import sys
from importlib import metadata

if __package__:
    from . import knowledge_text
else:
    import knowledge_text

GROUP = "keeplane.knowledge_tools"
NAME = re.compile(r"^kb_[a-z0-9_]{1,40}$")
ARGUMENT = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
MAX_DESCRIPTION = 200
MAX_TOOLS = 5


class Extension:
    """One accepted registration, with text already neutralised."""

    def __init__(self, name, description, argument, argument_description, handler):
        self.name = name
        self.description = description
        self.argument = argument
        self.argument_description = argument_description
        self.handler = handler


def warn(label, reason):
    print("Keeplane: ignoring knowledge tool %s: %s" % (label, reason), file=sys.stderr)


def entry_points():
    """The group's entry points on any Python from 3.9 (a dict there, a selector later)."""
    found = metadata.entry_points()
    if hasattr(found, "select"):
        chosen = found.select(group=GROUP)
    else:
        chosen = found.get(GROUP, ())
    return sorted(chosen, key=lambda point: (point.name, point.value))


def text_of(value, limit):
    """One neutralised line, or None when it is not text or is too long."""
    if not isinstance(value, str):
        return None
    text = knowledge_text.neutral(" ".join(value.split()), 10 * limit)
    return text if text and len(text) <= limit else None


def check(label, loaded, taken, reserved):
    """An Extension for the loaded object, or None (after a warning)."""
    name = getattr(loaded, "name", None)
    if not isinstance(name, str) or not NAME.match(name):
        warn(label, "its name must match kb_ followed by 1 to 40 of a-z, 0-9, _")
        return None
    if name in reserved or name in taken:
        warn(label, "the name %s is already used" % name)
        return None
    description = text_of(getattr(loaded, "description", None), MAX_DESCRIPTION)
    if description is None:
        warn(
            label,
            "its description must be text of at most %d characters" % MAX_DESCRIPTION,
        )
        return None
    argument = getattr(loaded, "argument", None)
    if not isinstance(argument, str) or not ARGUMENT.match(argument):
        warn(label, "its argument must be a short lower-case name")
        return None
    what = text_of(getattr(loaded, "argument_description", None), MAX_DESCRIPTION)
    if what is None:
        warn(
            label,
            "its argument_description must be text of at most %d characters"
            % MAX_DESCRIPTION,
        )
        return None
    handler = getattr(loaded, "handler", None)
    if not callable(handler):
        warn(label, "its handler is not callable")
        return None
    return Extension(name, description, argument, what, handler)


def load(reserved):
    """The accepted extension tools, in a fixed order; never raises.

    ``reserved`` holds the built-in tool names an extension may not take.
    """
    accepted = {}
    try:
        points = entry_points()
    except Exception as error:  # a broken installation must not stop Keeplane
        warn(GROUP, "the entry points could not be read (%s)" % type(error).__name__)
        return []
    for point in points:
        label = "%s (%s)" % (point.name, point.value)
        try:
            loaded = point.load()
        except (Exception, SystemExit) as error:
            warn(label, "it did not load (%s)" % type(error).__name__)
            continue
        try:
            extension = check(label, loaded, accepted, reserved)
        except Exception as error:  # odd objects, such as a failing property
            warn(label, "it could not be read (%s)" % type(error).__name__)
            continue
        if extension is None:
            continue
        if len(accepted) >= MAX_TOOLS:
            warn(label, "at most %d extension tools are used" % MAX_TOOLS)
            continue
        accepted[extension.name] = extension
    return list(accepted.values())
