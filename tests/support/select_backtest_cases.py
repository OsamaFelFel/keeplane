"""Choose the backtest cases by rule (Spec 013 K4, ADR 031 section 4).

Not part of the shipped CLI. It reads a Git repo only, with no API: the
first-parent history of a branch at or before a pinned cutoff, where each
commit whose subject ends with ``(#N)`` is a squash-merged pull request.

    PYTHONPATH=. python3 -m tests.support.select_backtest_cases \\
        --repo PATH --cutoff SHA --cases cases.md [--branch dev] [--count 20]

A case is a commit by a human author that changes 1 to 12 scored files
(see ``knowledge_backtest.Rule``). The 20 most recent are taken. Its
requirement is the subject without the ``(#N)`` suffix and leading ``[...]``
tags, with paths, file names, backticked text and code identifiers removed;
a case whose requirement still names one of its scored files is dropped and
the next one taken. Drops are written to the cases file. The cases file lists
no scored files.
"""

import argparse
import json
import re
import sys
from pathlib import Path

from components.cli import knowledge_backtest as kb

CASE_COUNT = kb.CASE_COUNT
REQUIREMENT_LIMIT = 600
BacktestError = kb.BacktestError
SUFFIX = re.compile(r"\s*\(#(\d+)\)\s*$")
LEADING_TAGS = re.compile(r"^(?:\s*\[[^\]]*\])+\s*")
CONTROL = re.compile(r"[\x00-\x1f\x7f]")
KNOWN_NAMES = re.compile(
    r"\b(?:Dockerfile|Makefile|Jenkinsfile|Vagrantfile|Procfile|Gemfile)\b"
)


def git(repo, *args):
    return kb.git(repo, *args)


def is_identifier(word):
    """A code identifier: an inner capital letter, or a #, . or _ inside the word."""
    word = word.strip("()[]{}<>,;:!?\"'*").rstrip(".")
    if not word:
        return False
    if re.search(r"[#._]", word):
        return True
    letters = word.lstrip("@$&%^~=+-/|\\")  # a mark before the word is not part of it
    return any(c.isupper() for c in letters[1:])


def strip_answers(text):
    """Remove what would name the files: paths, file names, backticks, identifiers."""
    text = re.sub(r"```.*?```", " ", text, flags=re.DOTALL)
    text = re.sub(r"`[^`]*`", " ", text)
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"[A-Za-z][A-Za-z0-9+.-]*://\S+", " ", text)
    text = re.sub(r"\S*/\S*", " ", text)  # anything with a slash is a path
    text = KNOWN_NAMES.sub(" ", text)
    text = re.sub(r"(?<!\w)#\d+\b", " ", text)  # pull request references
    text = re.sub(r"[{}]", "", text)  # never a runtime expansion marker
    text = CONTROL.sub(" ", text)
    words = [w for w in text.split() if not is_identifier(w)]
    text = " ".join(words)
    text = re.sub(r"\(\s*[,;:]*\s*\)", " ", text)
    text = re.sub(r"\s+([,.;:!?])", r"\1", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip(" ,;:-")


def requirement_for(subject):
    """The subject without ``(#N)`` and leading tags, with answers removed."""
    text = SUFFIX.sub("", subject or "")
    text = strip_answers(LEADING_TAGS.sub("", text, count=1))
    if len(text) > REQUIREMENT_LIMIT:
        text = text[:REQUIREMENT_LIMIT]
        if " " in text:
            text = text.rsplit(" ", 1)[0]
        text = text.rstrip(" ,;:-")
    return text


def names_a_file(requirement, files):
    """Whether the requirement still holds the base name of a scored file."""
    words = {w.lower() for w in re.findall(r"[A-Za-z0-9]+", requirement)}
    for path in files:
        stem = path.rsplit("/", 1)[-1].rsplit(".", 1)[0].lower()
        if stem and (
            stem in words
            or re.search(rf"\b{re.escape(stem)}\b", requirement, re.IGNORECASE)
        ):
            return True
    return False


def history(repo, cutoff):
    """``(sha, parent, author, email, subject)`` newest first, first parent only."""
    raw = git(
        repo,
        "log",
        "--first-parent",
        "-z",
        "--format=%H%x1f%P%x1f%an%x1f%ae%x1f%s",
        cutoff,
    )
    rows = []
    for record in raw.split("\0"):
        fields = record.strip("\n").split("\x1f")
        if len(fields) == 5:
            sha, parents, name, email, subject = fields
            parent = parents.split()[0] if parents else None
            rows.append((sha, parent, name, email, subject))
    return rows


def select_cases(repo, cutoff, rule=None, count=CASE_COUNT):
    """The ``count`` most recent qualifying commits at or before ``cutoff``.

    Returns ``(cases, base, cutoff_sha, drops)``; the base commit is the
    parent of the earliest case. A commit is a case when its subject ends with
    ``(#N)``, its author is not a bot and it changes ``rule.min_files`` to
    ``rule.max_files`` scored files.
    """
    rule = rule or kb.DOLPHINSCHEDULER
    cutoff_sha = git(repo, "rev-parse", "--verify", cutoff + "^{commit}").strip()
    cases, drops = [], []
    for sha, parent, name, email, subject in history(repo, cutoff_sha):
        match = SUFFIX.search(subject)
        if not match or parent is None or rule.is_bot(name, email):
            continue
        files = kb.scored_files(repo, parent, sha, rule)
        if not rule.min_files <= len(files) <= rule.max_files:
            continue
        number = int(match.group(1))
        requirement = requirement_for(subject)
        if not requirement:
            drops.append({"pr": number, "commit": sha, "reason": "empty requirement"})
            continue
        if names_a_file(requirement, files):
            drops.append(
                {
                    "pr": number,
                    "commit": sha,
                    "reason": "requirement names a scored file",
                }
            )
            continue
        cases.append(
            {
                "pr": number,
                "commit": sha,
                "parent_commit": parent,
                "requirement": requirement,
            }
        )
        if len(cases) == count:
            break
    if not cases:
        raise BacktestError("No commit before the cutoff qualifies as a case.")
    return cases, cases[-1]["parent_commit"], cutoff_sha, drops


def cell(text):
    return str(text).replace("|", "\\|").replace("\n", " ")


def write_cases(path, cases, base, cutoff, rule=None, drops=(), branch=None):
    """The cases file: a table to read and a JSON block the runner reads.

    It holds no expected files: the runner reads those from Git when it scores.
    """
    rule = rule or kb.DOLPHINSCHEDULER
    lines = [
        "# Backtest cases",
        "",
        (
            "Chosen by rule, not by hand: the most recent squash-merged pull requests "
            f"on the first-parent history of {branch or 'the branch'} up to the cutoff, "
            f"by human authors, that change {rule.min_files} to {rule.max_files} scored "
            f"files ({', '.join(rule.extensions)}; not in test folders, "
            f"{', '.join(rule.excluded_prefixes)})."
        ),
        "",
        f"- Cutoff commit: `{cutoff}`",
        f"- Base commit (parent of the earliest case; the knowledge base is built here): `{base}`",
        f"- Cases: {len(cases)}",
        f"- Dropped by rule: {len(drops)}",
        "",
        (
            "The requirement is the commit subject without its `(#N)` suffix and leading "
            "tags, with paths, file names, backticked text and code identifiers removed, "
            f"at most {REQUIREMENT_LIMIT} characters. Check that none gives the answer away."
        ),
        "",
        "| PR | Commit | Parent commit | Requirement |",
        "| ---: | --- | --- | --- |",
    ]
    for case in cases:
        lines.append(
            f"| #{case['pr']} | `{case['commit'][:12]}` "
            f"| `{case['parent_commit'][:12]}` | {cell(case['requirement'])} |"
        )
    if drops:
        lines += ["", "Dropped (the next pull request was taken):", ""]
        lines += [f"- #{d['pr']}: {d['reason']}" for d in drops]
    document = {
        "branch": branch,
        "cutoff_commit": cutoff,
        "base_commit": base,
        "rule": rule.to_dict(),
        "drops": list(drops),
        "cases": cases,
    }
    lines += [
        "",
        "## Machine-readable",
        "",
        "```json",
        json.dumps(document, indent=2),
        "```",
        "",
    ]
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--cutoff", required=True, help="The commit that ends the history"
    )
    parser.add_argument(
        "--cases", type=Path, required=True, help="The cases file to write"
    )
    parser.add_argument("--repo", type=Path, default=Path.cwd(), help="The Git repo")
    parser.add_argument("--branch", help="The branch name, recorded in the cases file")
    parser.add_argument("--count", type=int, default=CASE_COUNT)
    options = parser.parse_args(argv)
    try:
        cases, base, cutoff, drops = select_cases(
            options.repo, options.cutoff, count=options.count
        )
        if len(cases) < options.count:
            raise BacktestError(
                f"Only {len(cases)} pull requests qualify before the cutoff; "
                f"{options.count} are needed."
            )
    except BacktestError as error:
        print(str(error), file=sys.stderr)
        return 2
    write_cases(options.cases, cases, base, cutoff, drops=drops, branch=options.branch)
    print(f"Selected {len(cases)} cases; base commit {base}; cutoff {cutoff}.")
    print("PRs: " + ", ".join(str(c["pr"]) for c in cases))
    print(f"Dropped by rule: {len(drops)}")
    print("Requirement characters: " + str(sum(len(c["requirement"]) for c in cases)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
