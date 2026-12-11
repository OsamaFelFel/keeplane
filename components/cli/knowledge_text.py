"""Reviewed knowledge text, read and made safe for a model (Spec 013 K3, ADR 031).

Shared by `keeplane code` (the note) and the read-only tool server (`kb_overview`).
Pure on purpose: it imports no process or network module, so the server that imports
it still has none (KNS-09).
"""

import os
import re
import stat

if __package__:
    from . import knowledge_files, substitution
else:
    import knowledge_files
    import substitution

# About 2,000 tokens of the overview and 1,000 of the conventions, whatever the files hold.
OVERVIEW_LIMIT = 7000
CONVENTIONS_LIMIT = 4000
START = "----- {name} starts -----"
END = "----- {name} ends -----"
# Text that could pass for the note's own start or end line.
MARKER_WORDS = re.compile(r"(README|conventions)\.md\s+(starts|ends)", re.IGNORECASE)
LEADING_DASHES = re.compile(r"^([ \t]*)-{3,}", re.MULTILINE)


def read_handle(handle, name, limit, not_found):
    """The start of an opened regular file as text; ``not_found`` is the message
    when it is not a regular file."""
    with os.fdopen(handle, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError(not_found)
        raw = stream.read(4 * limit)
    text = raw.decode("utf-8", errors="replace").strip()
    if "\0" in text:
        raise ValueError(
            "The knowledge base's %s holds a NUL character, so nothing was sent." % name
        )
    return text


def read_text_at(fd, name, limit):
    """The start of one file below an opened folder, never through a link. A missing
    file raises FileNotFoundError, a link or another kind of file ValueError."""
    try:
        handle = os.open(name, os.O_RDONLY | knowledge_files.NOFOLLOW, dir_fd=fd)
    except FileNotFoundError:
        raise
    except OSError:
        raise ValueError("%s is not a regular file." % name) from None
    return read_handle(handle, name, limit, "%s is not a regular file." % name)


def neutral(text, limit):
    """Repo text made safe for the note: no expansion sequence, no fake note marker, short."""
    text = substitution.neutralise(text)
    # Neither marker can be formed from the text, however it overlaps itself.
    previous = None
    while previous != text:
        previous = text
        text = MARKER_WORDS.sub(
            lambda match: match.group(1) + ".md [" + match.group(2) + "]", text
        )
        text = LEADING_DASHES.sub(lambda match: match.group(1) + "===", text)
    if len(text) > limit:
        text = text[:limit].rsplit("\n", 1)[0].rstrip() + "\n[cut here]"
    return text
