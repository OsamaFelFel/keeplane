"""Choose the backtest cases by rule (Spec 013 K4, ADR 031 sections 4 and 6).

Not part of the shipped CLI, and it opens no connection: it reads a Git repo
and the pull request texts the workflow fetched beforehand into a folder.

    PYTHONPATH=. python3 -m tests.support.select_backtest_cases \\
        --repo PATH --cutoff SHA --pulls DIR --cases cases.md [--branch dev]

A case is a commit on the first-parent history of a branch, at or before a
pinned cutoff, whose subject ends with ``(#N)`` (a squash-merged pull request),
by a human author, that changes 1 to 12 scored files (see
``knowledge_backtest.Rule``). The 20 most recent are taken. Its requirement is
the pull request's title and description cleaned by rule
(``knowledge_backtest.clean_requirement``): the text of pull request N is read
from ``DIR/N.json`` (``{"title": ..., "body": ...}``). When a text is not there
yet the script stops with status 3 and says which pull request it needs; the
workflow fetches it (a failed fetch fails the plan) and runs it again. A case
whose requirement is empty, or whose number is not a pull request (GitHub
answered 404), is dropped and the next one taken; any other failed fetch fails the plan; drops are written
to the cases file, which also holds each title and description as fetched (so
its hash covers them) and the pull request template's lines. It lists no scored
files.
"""

import argparse
import json
import re
import sys
from pathlib import Path

from components.cli import knowledge_backtest as kb

CASE_COUNT = kb.CASE_COUNT
REQUIREMENT_LIMIT = kb.REQUIREMENT_LIMIT
BacktestError = kb.BacktestError
SUFFIX = re.compile(r"\s*\(#(\d+)\)\s*$")
TEMPLATE_NAME = re.compile(
    r"(?:\.github/|docs/)?pull_request_template(?:\.md|\.txt)?\Z", re.IGNORECASE
)
NEEDS_EXIT = 3
TITLE_LIMIT = kb.TITLE_LIMIT
BODY_LIMIT = kb.BODY_LIMIT


class NotAPull(Exception):
    """The number in the commit subject is not a pull request (GitHub said 404)."""

    def __init__(self, number):
        super().__init__(f"{number} is not a pull request")
        self.number = number


class NeedPull(Exception):
    """The text of this pull request has not been fetched yet."""

    def __init__(self, number):
        super().__init__(f"Needs pull request {number}")
        self.number = number


def git(repo, *args):
    return kb.git(repo, *args)


def read_pull(folder, number):
    """``(title, body)`` of a fetched pull request, cut at 300 and 20,000
    characters before anything is cleaned or stored; a missing file is
    NeedPull and a file marked ``not_a_pull_request`` is NotAPull."""
    path = Path(folder) / f"{number}.json"
    if not path.is_file():
        raise NeedPull(number)
    try:
        data = json.loads(path.read_text())
        if data.get("not_a_pull_request") is True:
            missing = True
        else:
            missing = False
            title, body = data["title"], data.get("body")
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        raise BacktestError(f"Pull request {number}'s text is not readable.") from None
    if missing:
        raise NotAPull(number)
    if not isinstance(title, str) or not (body is None or isinstance(body, str)):
        raise BacktestError(f"Pull request {number}'s text is not readable.")
    return title[:TITLE_LIMIT], (body or "")[:BODY_LIMIT]


def read_template(repo, commit):
    """``(path, lines)`` of the pull request template at ``commit``, or ``(None, [])``."""
    names = git(repo, "ls-tree", "-r", "--name-only", commit).splitlines()
    for name in sorted(names):
        if TEMPLATE_NAME.fullmatch(name):
            return name, kb.template_lines(git(repo, "show", f"{commit}:{name}"))
    return None, []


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


def select_cases(repo, cutoff, pulls, rule=None, count=CASE_COUNT, template=()):
    """The ``count`` most recent qualifying commits at or before ``cutoff``.

    ``pulls(number)`` gives ``(title, body)`` of a pull request. Returns
    ``(cases, base, cutoff_sha, drops)``; the base commit is the parent of the
    earliest case. A commit is a case when its subject ends with ``(#N)``, its
    author is not a bot, it changes ``rule.min_files`` to ``rule.max_files``
    scored files and its requirement is not empty.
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
        try:
            title, body = pulls(number)
        except NotAPull:
            drops.append({"pr": number, "commit": sha, "reason": "not a pull request"})
            continue
        requirement = kb.clean_requirement(title, body, template)
        if not requirement:
            drops.append({"pr": number, "commit": sha, "reason": "no text left"})
            continue
        cases.append(
            {
                "pr": number,
                "commit": sha,
                "parent_commit": parent,
                "title": title,
                "body": body,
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


def write_cases(
    path, cases, base, cutoff, rule=None, drops=(), branch=None, template=(None, ())
):
    """The cases file: a table to read and a JSON block the runner reads.

    It holds each pull request's title and description as fetched (so the
    cases hash covers them) and no expected files: the runner reads those from
    Git when it scores.
    """
    rule = rule or kb.DOLPHINSCHEDULER
    template_path, template_lines = template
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
        f"- Pull request template: {('`' + template_path + '`') if template_path else 'none found'}",
        "",
        (
            "The requirement is the pull request's title and description as GitHub "
            "showed them, cleaned by rule: comments, code, images, check-lists, "
            "headings, link targets and the template's lines dropped, every sentence "
            "with a file path dropped, at most "
            f"{REQUIREMENT_LIMIT} characters at a sentence end. The title and "
            "description as fetched are in the JSON block below."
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
        "template": {"path": template_path, "lines": list(template_lines)},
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
    parser.add_argument(
        "--pulls",
        type=Path,
        required=True,
        help="Folder of fetched pull request texts, N.json each",
    )
    parser.add_argument("--repo", type=Path, default=Path.cwd(), help="The Git repo")
    parser.add_argument("--branch", help="The branch name, recorded in the cases file")
    parser.add_argument("--count", type=int, default=CASE_COUNT)
    parser.add_argument(
        "--named",
        default="",
        help="Check that these pull requests (space- or comma-separated) are among "
        "the cases the normal choice picks; the cases file is not changed by it "
        "(the runner runs only these, in this order)",
    )
    options = parser.parse_args(argv)
    try:
        cutoff_sha = git(
            options.repo, "rev-parse", "--verify", options.cutoff + "^{commit}"
        ).strip()
        template = read_template(options.repo, cutoff_sha)
        cases, base, cutoff, drops = select_cases(
            options.repo,
            cutoff_sha,
            lambda number: read_pull(options.pulls, number),
            count=options.count,
            template=template[1],
        )
        named = kb.parse_named_cases(options.named)
        if named:
            # The file stays the normal choice, so its hash is the whole set's.
            kb.choose_named(cases, named)
        if len(cases) < options.count:
            raise BacktestError(
                f"Only {len(cases)} pull requests qualify before the cutoff; "
                f"{options.count} are needed."
            )
    except NeedPull as need:
        print(str(need), file=sys.stderr)
        return NEEDS_EXIT
    except BacktestError as error:
        print(str(error), file=sys.stderr)
        return 2
    write_cases(
        options.cases,
        cases,
        base,
        cutoff,
        drops=drops,
        branch=options.branch,
        template=template,
    )
    print(f"Selected {len(cases)} cases; base commit {base}; cutoff {cutoff}.")
    print("PRs: " + ", ".join(str(c["pr"]) for c in cases))
    print(f"Dropped by rule: {len(drops)}")
    print("Requirement characters: " + str(sum(len(c["requirement"]) for c in cases)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
