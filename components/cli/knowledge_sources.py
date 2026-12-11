"""Where a system's knowledge comes from (Spec 013 K6, ADR 031 section 1).

A source has a name, a status and a short description. The code, its history and the repo's documents are built; the others are
listed so a team can see what is not covered yet.
"""

from dataclasses import dataclass

BUILT = "built"
NOT_BUILT = "not built yet"


@dataclass(frozen=True)
class Source:
    name: str
    status: str
    what: str


SOURCES = (
    Source(
        "code",
        BUILT,
        "The files Git tracks at one commit: classes, functions, wiring, entry "
        "points, what it offers and calls, tests, tables and settings (Java and Python)",
    ),
    Source(
        "history",
        BUILT,
        "Git history reachable from that commit: which files change together "
        "and the last change to each",
    ),
    Source(
        "documents",
        BUILT,
        "Markdown, reStructuredText and AsciiDoc files in the repo, matched to "
        "components without a model",
    ),
    Source(
        "database configuration", NOT_BUILT, "How the system's databases are set up"
    ),
    Source("vendor exports", NOT_BUILT, "Exports from tools the system depends on"),
)


def built():
    return [source for source in SOURCES if source.status == BUILT]


def listing():
    """The text `keeplane knowledge sources` prints: one line per source."""
    width = max(len(source.name) for source in SOURCES)
    return "\n".join(
        source.name.ljust(width)
        + "  "
        + source.status.ljust(len(NOT_BUILT))
        + "  "
        + source.what
        for source in SOURCES
    )


def sources_markdown():
    """The content of sources.md."""
    lines = [
        "# Sources",
        "",
        "Where the knowledge in this folder comes from.",
        "",
        "| Source | Status | What it covers |",
        "| --- | --- | --- |",
    ]
    lines += ["| %s | %s | %s |" % (s.name, s.status, s.what) for s in SOURCES]
    lines += [
        "",
        "Only sources marked built are used by `keeplane knowledge build`.",
        "",
    ]
    return "\n".join(lines)
