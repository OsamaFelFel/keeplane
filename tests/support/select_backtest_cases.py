"""Choose the backtest cases by rule (Spec 013 K4, ADR 031 section 5).

Not part of the shipped CLI. It reads merged pull requests (titles and merge
commits) from the GitHub REST API, or from a saved list, and the repo's Git
history, and writes the cases file the backtest reads:

    PYTHONPATH=. python3 -m tests.support.select_backtest_cases \\
        --cutoff COMMIT --cases backtest/cases.md [--count 20]

In CI the API call uses GITHUB_TOKEN; unauthenticated calls are rate limited.
The cases are the most recent pull requests merged into main up to the cutoff
that change 1 to 12 scored files. The cases file lists no scored files.
"""

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

from components.cli import knowledge_backtest as kb

CASE_COUNT = 20
MIN_FILES, MAX_FILES = 1, 12
REQUIREMENT_LIMIT = 600
GITHUB_API = "https://api.github.com"
SLUG = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*/[A-Za-z0-9._-]+")
BacktestError = kb.BacktestError


def git(repo, *args):
    return kb.git(repo, *args)


TYPE_PREFIX = re.compile(r"^\s*[A-Za-z]+(?:\([^)]*\))?!?:\s*")
KNOWN_NAMES = re.compile(
    r"\b(?:Dockerfile|Makefile|Jenkinsfile|Vagrantfile|Procfile|Gemfile)\b"
)


def strip_answers(text):
    """Remove what would name the files: paths, file names, backticked text."""
    text = re.sub(r"```.*?```", " ", text, flags=re.DOTALL)
    text = re.sub(r"`[^`]*`", " ", text)
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"[A-Za-z][A-Za-z0-9+.-]*://\S+", " ", text)
    text = re.sub(r"\S*/\S*", " ", text)  # anything with a slash is a path
    text = re.sub(r"(?<![\w.])\.[A-Za-z][\w.-]*", " ", text)  # .env, .gitignore
    text = re.sub(r"[\w-]*\w\.[A-Za-z][A-Za-z0-9]{0,9}\b", " ", text)  # name.ext
    text = KNOWN_NAMES.sub(" ", text)
    text = re.sub(r"(?<!\w)#\d+\b", " ", text)  # pull request references
    text = re.sub(r"\(\s*[,;:]*\s*\)", " ", text)
    text = re.sub(r"\s+([,.;:!?])", r"\1", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip(" ,;:-")


def requirement_for(title):
    """The pull request title without ``type(scope):``, with answers removed.

    The description is not used: descriptions name files and solutions.
    """
    text = strip_answers(TYPE_PREFIX.sub("", title or "", count=1))
    if len(text) > REQUIREMENT_LIMIT:
        text = text[:REQUIREMENT_LIMIT]
        if " " in text:
            text = text.rsplit(" ", 1)[0]
        text = text.rstrip(" ,;:-")
    return text


def select_cases(repo, prs, cutoff, count=CASE_COUNT):
    """The ``count`` most recent merged PRs before ``cutoff`` that change 1 to 12 scored files.

    ``prs`` is a list of dicts with ``number``, ``title`` and
    ``merge_commit_sha``. Recency is the order of the merge commits on the
    first-parent history of ``cutoff`` (which is included), so it does not
    depend on the order the API listed them in. Returns ``(cases, base,
    cutoff_sha)``; the base commit is the parent of the earliest case.
    """
    cutoff_sha = kb.git(repo, "rev-parse", "--verify", cutoff + "^{commit}").strip()
    history = kb.git(repo, "rev-list", "--first-parent", cutoff_sha).split()
    position = {sha: index for index, sha in enumerate(history)}
    candidates = sorted(
        (pr for pr in prs if pr.get("merge_commit_sha") in position),
        key=lambda pr: position[pr["merge_commit_sha"]],
    )
    cases = []
    for pr in candidates:
        merge = pr["merge_commit_sha"]
        parents = kb.git(repo, "rev-list", "--parents", "-n", "1", merge).split()[1:]
        if not parents:
            continue
        files = kb.scored_files(repo, parents[0], merge)
        if not MIN_FILES <= len(files) <= MAX_FILES:
            continue
        requirement = requirement_for(pr.get("title"))
        if not requirement:
            continue
        cases.append(
            {
                "pr": int(pr["number"]),
                "merge_commit": merge,
                "parent_commit": parents[0],
                "requirement": requirement,
            }
        )
        if len(cases) == count:
            break
    if not cases:
        raise BacktestError("No pull request before the cutoff qualifies as a case.")
    return cases, cases[-1]["parent_commit"], cutoff_sha


def fetch_prs(slug, token=None, pages=5):
    """Merged pull requests into main from the GitHub REST API (HTTPS only)."""
    if not SLUG.fullmatch(slug or ""):
        raise BacktestError("--github-repo must look like owner/name.")
    prs = []
    for page in range(1, pages + 1):
        url = (
            f"{GITHUB_API}/repos/{slug}/pulls?state=closed&base=main"
            f"&sort=updated&direction=desc&per_page=100&page={page}"
        )
        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": "keeplane-knowledge-backtest",
        }
        if token:
            headers["Authorization"] = "Bearer " + token
        try:
            with urllib.request.urlopen(
                urllib.request.Request(url, headers=headers), timeout=60
            ) as response:
                rows = json.load(response)
        except urllib.error.HTTPError as error:
            hint = " Set GITHUB_TOKEN: unauthenticated calls are rate limited."
            raise BacktestError(
                f"GitHub answered {error.code} for the pull request list."
                + (hint if error.code in (403, 429) else "")
            ) from None
        except (OSError, ValueError):
            raise BacktestError("Could not read the pull request list.") from None
        for row in rows:
            if row.get("merged_at") and row.get("merge_commit_sha"):
                prs.append(
                    {
                        "number": row["number"],
                        "title": row.get("title") or "",
                        "merge_commit_sha": row["merge_commit_sha"],
                    }
                )
        if len(rows) < 100:
            break
    else:
        raise BacktestError(
            f"The pull request listing reached its limit of {pages * 100}; "
            "older pull requests may be missing, so the cases can't be trusted."
        )
    return prs


def cell(text):
    return str(text).replace("|", "\\|").replace("\n", " ")


def write_cases(path, cases, base, cutoff):
    """The cases file: a table to read and a JSON block the runner reads.

    It holds no expected files: the runner reads those from Git when it scores.
    """
    lines = [
        "# Backtest cases",
        "",
        (
            "Chosen by rule, not by hand: the most recent pull requests merged into main "
            f"up to the cutoff that change {MIN_FILES} to {MAX_FILES} scored files "
            "(modified or added, not under `tests/`, `docs/` or `.github/`, not Markdown)."
        ),
        "",
        f"- Cutoff commit: `{cutoff}`",
        f"- Base commit (parent of the earliest case; the knowledge base is built here): `{base}`",
        f"- Cases: {len(cases)}",
        "",
        (
            "The requirement is the pull request title without its type and scope, with "
            "paths, file names and anything in backticks removed, at most "
            f"{REQUIREMENT_LIMIT} characters. Check that none gives the answer away."
        ),
        "",
        "| PR | Merge commit | Parent commit | Requirement |",
        "| ---: | --- | --- | --- |",
    ]
    for case in cases:
        lines.append(
            f"| #{case['pr']} | `{case['merge_commit'][:12]}` "
            f"| `{case['parent_commit'][:12]}` | {cell(case['requirement'])} |"
        )
    document = {"cutoff_commit": cutoff, "base_commit": base, "cases": cases}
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
        "--cutoff",
        required=True,
        help="The commit that ends the history to choose from",
    )
    parser.add_argument(
        "--cases", type=Path, required=True, help="The cases file to write"
    )
    parser.add_argument(
        "--repo", type=Path, default=Path.cwd(), help="The Git repo (full history)"
    )
    parser.add_argument("--count", type=int, default=CASE_COUNT)
    parser.add_argument(
        "--github-repo",
        help="owner/name (default $GITHUB_REPOSITORY; $GITHUB_TOKEN is used when set)",
    )
    parser.add_argument(
        "--prs-json",
        type=Path,
        help="A saved pull request list instead of the GitHub API",
    )
    options = parser.parse_args(argv)
    try:
        if options.prs_json:
            try:
                prs = json.loads(options.prs_json.read_text())
            except (OSError, ValueError):
                raise kb.BacktestError("Could not read --prs-json.") from None
        else:
            slug = options.github_repo or os.environ.get("GITHUB_REPOSITORY")
            prs = fetch_prs(slug, os.environ.get("GITHUB_TOKEN"))
        cases, base, cutoff = select_cases(
            options.repo, prs, options.cutoff, options.count
        )
        if len(cases) < options.count:
            raise kb.BacktestError(
                f"Only {len(cases)} pull requests qualify before the cutoff; "
                f"{options.count} are needed."
            )
    except kb.BacktestError as error:
        print(str(error), file=sys.stderr)
        return 2
    write_cases(options.cases, cases, base, cutoff)
    print(f"Selected {len(cases)} cases; base commit {base}; cutoff {cutoff}.")
    print("PRs: " + ", ".join(str(c["pr"]) for c in cases))
    print("Requirement characters: " + str(sum(len(c["requirement"]) for c in cases)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
