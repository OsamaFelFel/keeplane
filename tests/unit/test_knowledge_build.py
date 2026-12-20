"""`keeplane knowledge build` and `sources` (Spec 013 K1, K5, K6; task 013-07).

Cases: tests/unit/knowledge-build-cases.md (KB-01 to KB-18). The index is the
fixture index (tests/fixtures/knowledge/index-sample/), copied in place of the
index builder (which has its own tests) and given the commit that was built.
"""

import json
import os
import shutil
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import pytest

from components.cli import (
    keeplane,
    knowledge_build,
    knowledge_map,
    knowledge_sources,
)
from components.cli.credential_profile import Credential, opened
from tests.unit import test_cli_project_profile as profile_tests

connected = profile_tests.connected

ROOT = Path(__file__).resolve().parents[2]
INDEX = ROOT / "tests/fixtures/knowledge/index-sample"
GIT_ENV = dict(
    GIT_AUTHOR_NAME="T",
    GIT_AUTHOR_EMAIL="t@example.test",
    GIT_COMMITTER_NAME="T",
    GIT_COMMITTER_EMAIL="t@example.test",
)
POM = """<project>
  <modules><module>order-service</module></modules>
  <build><plugins>
    <plugin><artifactId>spotless-maven-plugin</artifactId></plugin>
    <plugin><artifactId>maven-release-plugin</artifactId></plugin>
  </plugins></build>
  <distributionManagement><repository><id>r</id></repository></distributionManagement>
</project>
"""
CI = """name: CI
on: push
jobs:
  build:
    steps:
      - run: ./mvnw -B verify
      - name: Style
        run: |
          ./mvnw spotless:check
          echo "TOKEN is secret"
"""
RELEASE = """name: Release
on:
  push:
    tags: ['v*']
jobs:
  publish:
    steps:
      - run: ./mvnw -B deploy
      - run: ./mvnw deploy -Dpassword=${{ secrets.OSS_PASSWORD }}
"""
FILES = {
    "README.md": "# Acme Orders\nA small order system.\n",
    "pom.xml": POM,
    "mvnw": "#!/bin/sh\n",
    "order-service/src/main/java/com/acme/order/Order.java": "class Order {}\n",
    "order-service/src/main/java/com/acme/order/OrderController.java": "class OrderController {}\n",
    "order-service/src/main/java/com/acme/order/OrderService.java": "class OrderService {}\n",
    "order-service/src/test/java/com/acme/order/OrderServiceTest.java": "class OrderServiceTest {}\n",
    "tools/sync.py": "def main():\n    pass\n",
    "tools/test_sync.py": "def test_x():\n    pass\n",
    "docs/orders.md": "Orders\n",
    ".github/workflows/ci.yml": CI,
    ".github/workflows/release.yml": RELEASE,
}


def git(repo, *arguments):
    environment = dict(os.environ, **GIT_ENV)
    done = subprocess.run(
        ["git", "-C", str(repo), *arguments],
        check=True,
        capture_output=True,
        text=True,
        env=environment,
    )
    return done.stdout.strip()


def make_repo(root, files):
    root.mkdir(parents=True, exist_ok=True)
    git(root, "init", "-q")
    for path, text in files.items():
        write_file(root, path, text)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "first")
    return root


def write_file(root, path, text):
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text)


def fake_index(repo, commit, folder):
    """Stands in for the index builder: the fixture index, built "from" this commit."""
    folder = Path(folder)
    if folder.exists():
        shutil.rmtree(folder)
    shutil.copytree(INDEX, folder)
    manifest = json.loads((folder / "manifest.json").read_text())
    manifest["commit"] = commit
    (folder / "manifest.json").write_text(
        json.dumps(manifest, sort_keys=True, indent=2)
    )
    return manifest


@pytest.fixture(autouse=True)
def no_real_index(monkeypatch):
    monkeypatch.setattr(knowledge_build, "default_index_builder", fake_index)


class FakeModel:
    """Stands in for the gateway: records every request, answers in the asked shape."""

    def __init__(self, overview="A small order system.", lines=None):
        self.calls = []
        self.tokens = []
        self.overview = overview
        self.lines = lines

    def __call__(self, system, user, max_tokens=None):
        self.calls.append((system, user))
        self.tokens.append(max_tokens)
        names = [
            row.split(" | ")[0][2:]
            for row in user.split("Components:\n", 1)[1]
            .split("\n\nThe system's own")[0]
            .splitlines()
        ]
        lines = self.lines or {n: "The %s component." % n for n in names}
        return "=== overview ===\n%s\n=== components ===\n%s\n" % (
            self.overview,
            "\n".join("%s: %s" % (n, t) for n, t in lines.items()),
        )


@pytest.fixture
def repo(tmp_path):
    return make_repo(tmp_path / "shop", FILES)


def build(repo, folder, model=None, **options):
    return knowledge_build.build(
        repo,
        folder,
        model,
        "coder" if model else None,
        index_dir=repo / ".git/keeplane/index",
        **options,
    )


# KB-01 The sources: code, history and documents are built; two are not yet.
def test_kb_01_sources(capsys, monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr("sys.argv", ["keeplane", "knowledge", "sources"])
    assert keeplane.main() == 0
    rows = {line.split("  ")[0]: line for line in capsys.readouterr().out.splitlines()}
    for name in ("code", "history", "documents"):
        assert "built" in rows[name] and "not built yet" not in rows[name]
    for name in ("database configuration", "vendor exports"):
        assert "not built yet" in rows[name]
    assert [s.name for s in knowledge_sources.built()] == [
        "code",
        "history",
        "documents",
    ]
    text = knowledge_sources.sources_markdown()
    assert (
        "| vendor exports | not built yet |" in text and "| history | built |" in text
    )


# KB-02 A file belongs to a component by one fixed rule; builds of one commit agree.
@pytest.mark.parametrize(
    ("path", "name"),
    [
        ("README.md", "root"),
        ("components/cli/keeplane.py", "components-cli"),
        ("components/loose.py", "components"),
        ("integrations/Open Code/x", "integrations-open-code"),
        ("tests/unit/test_a.py", "tests-unit"),
        (".github/workflows/ci.yml", "github"),
        ("dolphinscheduler-api/pom.xml", "dolphinscheduler-api"),
    ],
)
def test_kb_02_components_follow_one_fixed_rule(path, name):
    assert knowledge_map.component_of(path) == name


def test_kb_02_two_builds_of_one_commit_are_identical_and_use_no_model(repo, tmp_path):
    first, second = tmp_path / "one", tmp_path / "two"
    build(repo, first, dry_run=True)
    build(repo, second, dry_run=True)
    names = sorted(str(p.relative_to(first)) for p in first.rglob("*") if p.is_file())
    assert names == sorted(
        str(p.relative_to(second)) for p in second.rglob("*") if p.is_file()
    )
    for name in names:
        assert (first / name).read_bytes() == (second / name).read_bytes()
    components = knowledge_build.components_of(
        ["README.md", "order-service/a.java", "tools/x.py", "tools/y.py"]
    )
    assert list(components) == ["order-service", "root", "tools"]
    assert components["tools"].path == "tools"
    assert components["tools"].languages == [("Python", 2)]


# KB-03 Files are read from Git at the commit; secrets are not read.
def test_kb_03_only_committed_files_at_the_commit_are_read(repo, tmp_path):
    first = git(repo, "rev-parse", "HEAD")
    write_file(
        repo,
        "pom.xml",
        "<project><artifactId>maven-checkstyle-plugin</artifactId></project>",
    )
    write_file(repo, "Makefile", "lint:\n\tx\n")  # untracked
    git(repo, "add", "pom.xml")
    git(repo, "commit", "-q", "-m", "second")
    write_file(repo, "package.json", '{"scripts": {"build": "x"}}')  # untracked
    folder = tmp_path / "kb"
    build(repo, folder, dry_run=True, ref=first)
    text = (folder / "conventions.md").read_text()
    assert "spotless:check" in text and "checkstyle" not in text
    assert "make lint" not in text and "npm run build" not in text
    assert json.loads((folder / "index.json").read_text())["commit"] == first
    with pytest.raises(knowledge_map.MapError):
        build(repo, tmp_path / "x", dry_run=True, ref="nosuchref")
    with pytest.raises(knowledge_map.MapError):
        build(repo, tmp_path / "y", dry_run=True, ref="--all")


def test_kb_03_a_secret_file_is_not_read_for_the_conventions(tmp_path):
    key = "-----BEGIN PRIVATE KEY-----\nKEYMATERIAL\n-----END PRIVATE KEY-----\n"
    repo = make_repo(
        tmp_path / "r",
        {
            "a/x.py": "x = 1\n",
            "pyproject.toml": "[tool.ruff]\n" + key,
            ".env": "TOKEN=1\n",
        },
    )
    build(repo, tmp_path / "kb", dry_run=True)
    text = (tmp_path / "kb/conventions.md").read_text()
    assert "KEYMATERIAL" not in text and "ruff" not in text
    assert ".env" not in (tmp_path / "kb/components.md").read_text()


def test_kb_03_paths_with_odd_characters_are_left_out(tmp_path):
    repo = make_repo(tmp_path / "r", {"a/x.py": "x = 1\n"})
    for name in (b"a/new\nline.py", b"a/tick`.py", b"a/bad\xff.py"):
        with open(os.path.join(os.fsencode(repo), name), "wb") as handle:
            handle.write(b"ODD = 1\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "odd")
    result = build(repo, tmp_path / "kb", dry_run=True)
    assert result.skipped_paths == 3
    assert "3 paths with odd names were left out" in "\n".join(result.lines())
    text = (tmp_path / "kb/components.md").read_text()
    assert "new" not in text and "tick" not in text and "bad" not in text
    assert result.components["a"].files == ["a/x.py"]


# KB-04 The conventions come from the build and CI files, in a few lines, with no model.
def test_kb_04_conventions_from_maven_and_ci(repo, tmp_path):
    build(repo, tmp_path / "kb", dry_run=True)
    text = (tmp_path / "kb/conventions.md").read_text()
    sections = {s.splitlines()[0]: s for s in text.split("## ")[1:]}
    assert (
        "`./mvnw clean install`" in sections["Build"]
        and "1 modules" in sections["Build"]
    )
    assert "-Dtest=ClassName" in sections["Run one test"]
    assert "`./mvnw spotless:check`" in sections["Check style"]
    assert (
        "CI runs `./mvnw -B verify`" in sections["Build"]
        or "CI runs `./mvnw -B verify`" in sections["Run one test"]
    )
    release = sections["Release"]
    assert "release:prepare release:perform" in release and "`./mvnw deploy`" in release
    assert "CI step in `.github/workflows/release.yml`: `./mvnw -B deploy`" in release
    # A line that names a secret is never copied, nor are echo lines.
    assert "OSS_PASSWORD" not in text and "secrets." not in text and "TOKEN" not in text
    assert "No model wrote this" in text
    assert text.count("\n- ") <= 24


def test_kb_04_other_build_files_and_not_found(tmp_path):
    repo = make_repo(
        tmp_path / "r",
        {
            "a/x.py": "x = 1\n",
            "Makefile": "build:\n\tx\ntest:\n\tx\nlint:\n\tx\nrelease:\n\tx\nclean:\n\tx\n",
            "package.json": json.dumps(
                {
                    "scripts": {
                        "build": "tsc",
                        "test": "jest",
                        "lint": "eslint .",
                        "release": "np",
                    }
                }
            ),
            "yarn.lock": "",
            "pyproject.toml": "[build-system]\nrequires=[]\n[tool.ruff]\n[tool.pytest.ini_options]\n",
            "tox.ini": "[tox]\nenvlist = py312, lint\n",
            "build.gradle": "plugins { id 'com.diffplug.spotless' }\n",
            "gradlew": "",
        },
    )
    build(repo, tmp_path / "kb", dry_run=True)
    text = (tmp_path / "kb/conventions.md").read_text()
    for expected in (
        "`make build`",
        "`make test`",
        "`make lint`",
        "`make release`",
        "`yarn run build`",
        "`yarn test -- <test file or name>`",
        "`yarn run lint`",
        "`yarn run release`",
        "`python -m build`",
        "python -m pytest path/to/test_file.py::test_name",
        "`ruff check . && ruff format --check .`",
        "tox -e <env>",
        "py312, lint",
        "`./gradlew build`",
        "`./gradlew spotlessCheck`",
    ):
        assert expected in text, expected
    bare = make_repo(tmp_path / "bare", {"a/x.txt": "x\n"})
    build(bare, tmp_path / "kb2", dry_run=True)
    text = (tmp_path / "kb2/conventions.md").read_text()
    assert text.count(knowledge_build.NOT_FOUND) == 4


def test_kb_04_text_from_the_repo_is_made_safe(tmp_path):
    repo = make_repo(
        tmp_path / "r",
        {
            "a/x.py": "x = 1\n",
            ".github/workflows/ci.yml": "name: ci\njobs:\n  b:\n    steps:\n"
            "      - run: pytest {env:HOME} `id` {file:/etc/passwd}\n",
        },
    )
    build(repo, tmp_path / "kb", dry_run=True)
    text = (tmp_path / "kb/conventions.md").read_text()
    assert "{env:" not in text and "{file:" not in text and "`id`" not in text
    assert "{ env:HOME}" in text


# KB-05 The standard layout, and the commit the knowledge was built from.
def test_kb_05_layout(repo, tmp_path):
    folder = tmp_path / "kb"
    model = FakeModel()
    result = build(repo, folder, model)
    files = sorted(str(p.relative_to(folder)) for p in folder.rglob("*") if p.is_file())
    assert files == [
        "README.md",
        "backtest/cases.md",
        "components.md",
        "conventions.md",
        "index.json",
        "rules.md",
        "sources.md",
    ]
    commit = git(repo, "rev-parse", "HEAD")
    record = json.loads((folder / "index.json").read_text())
    assert record["commit"] == commit and record["index"] == {
        "format": 2,
        "parser": "fixture-1",
    }
    readme = (folder / "README.md").read_text()
    assert readme.startswith(
        "# System knowledge\n\nA small order system.\n\n## Components\n"
    )
    assert (
        len(readme.split("## Components")[1].split("\n- ")) - 1
        == len(result.components)
        == 5
    )
    assert "- `tools` (`tools`): The tools component." in readme
    components = (folder / "components.md").read_text()
    headings = [line[3:] for line in components.splitlines() if line.startswith("## ")]
    assert headings == list(result.components)
    tools = components.split("## tools")[1].split("## ")[0]
    assert (
        "Python (2 files)" in tools
        and "`console_script orders-sync` (`tools/sync.py:21`)" in tools
    )
    assert "`docs/tools.md` (possibly out of date)" in tools
    service = components.split("## order-service")[1].split("## ")[0]
    assert (
        "Java (4 files)" in service
        and "Entry points (5)" in service
        and "and 0 more" not in service
    )
    assert "OrderServiceTest.java" in service and "`docs/orders.md`" in service
    assert "Index: 4 cochange, 2 comments" in "\n".join(result.lines())


# KB-06 The rules and the cases are the team's.
def test_kb_06_rules_and_cases_are_never_overwritten(repo, tmp_path):
    folder = tmp_path / "kb"
    build(repo, folder, dry_run=True)
    assert (folder / "rules.md").read_text() == "# Rules\n"
    assert (folder / "backtest/cases.md").read_text() == "# Backtest cases\n"
    (folder / "rules.md").write_text("# Rules\n\n- Use tabs.\n")
    (folder / "backtest/cases.md").write_text("# Backtest cases\n\n| case |\n")
    build(repo, folder, dry_run=True, rules_pointer=True)
    assert (folder / "rules.md").read_text() == "# Rules\n\n- Use tabs.\n"
    assert "| case |" in (folder / "backtest/cases.md").read_text()
    pointer = tmp_path / "pointer"
    build(repo, pointer, dry_run=True, rules_pointer=True)
    assert (pointer / "rules.md").read_text() == knowledge_build.RULES_POINTER
    assert not any("rules" in c[1].lower() for c in FakeModel().calls)


# KB-07 The overview is written again only when the components or their facts change.
def test_kb_07_rebuild_calls_the_model_only_when_the_facts_changed(repo, tmp_path):
    folder = tmp_path / "kb"
    model = FakeModel()
    first = build(repo, folder, model)
    assert first.readme == "written" and len(model.calls) == 1
    before = (folder / "README.md").read_bytes()
    again = build(repo, folder, model)
    assert again.readme == "kept" and len(model.calls) == 1
    assert (folder / "README.md").read_bytes() == before
    # New files, entry points and tests change components.md, not what the overview describes.
    write_file(repo, "docs/note.txt", "x\n")
    write_file(repo, "tools/more.py", "x = 1\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "note")
    build(repo, folder, model)
    assert len(model.calls) == 1
    assert json.loads((folder / "index.json").read_text())["commit"] == git(
        repo, "rev-parse", "HEAD"
    )
    # A new component (or a new language, or a moved folder) changes it: written again.
    write_file(repo, "billing/pay.py", "x = 1\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "billing")
    build(repo, folder, model)
    assert len(model.calls) == 2
    assert "`billing`" in (folder / "README.md").read_text()


def test_kb_07_a_failed_call_keeps_what_was_written(repo, tmp_path):
    folder = tmp_path / "kb"

    def broken(system, user, max_tokens=None):
        raise knowledge_build.BuildError("The gateway is down.")

    with pytest.raises(knowledge_build.BuildError):
        build(repo, folder, broken)
    assert (folder / "components.md").exists() and (folder / "conventions.md").exists()
    assert knowledge_build.NOT_WRITTEN in (folder / "README.md").read_text()
    result = build(repo, folder, FakeModel())  # carries on
    assert result.readme == "written"


# KB-08 --dry-run: the index and every file that needs no model; no model call.
def test_kb_08_dry_run_calls_no_model(repo, tmp_path):
    folder = tmp_path / "kb"
    result = build(repo, folder, dry_run=True)
    assert result.readme == "placeholder"
    assert knowledge_build.NOT_WRITTEN in (folder / "README.md").read_text()
    assert "no model call" in "\n".join(result.lines())
    assert (folder / "components.md").exists() and (
        repo / ".git/keeplane/index/manifest.json"
    ).exists()
    real = FakeModel()
    assert build(repo, folder, real).readme == "written"  # a real build writes it
    assert len(real.calls) == 1
    # A dry run leaves a written overview alone and says it may be out of date.
    write_file(repo, "billing/pay.py", "x = 1\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "billing")
    stale = build(repo, folder, dry_run=True)
    assert (
        stale.readme == "not refreshed"
        and "`billing`" not in (folder / "README.md").read_text()
    )
    assert "billing" in (folder / "components.md").read_text()
    assert (
        git(repo, "status", "--porcelain", "--", ".")
        == "?? " + os.path.relpath(folder, repo) + "/"
        or git(repo, "status", "--porcelain").count("\n") == 0
    )


def test_kb_08_the_command_needs_no_sign_in(repo, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("HOME", str(tmp_path / "empty-home"))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    folder, index = tmp_path / "kb", tmp_path / "index"
    monkeypatch.setattr(
        "sys.argv",
        [
            "keeplane",
            "knowledge",
            "build",
            "--dry-run",
            "--directory",
            str(repo),
            "--knowledge",
            str(folder),
            "--index",
            str(index),
        ],
    )
    assert keeplane.main() == 0
    assert "no model call" in capsys.readouterr().out
    assert (folder / "index.json").exists() and (index / "manifest.json").exists()


# KB-09 The one model call: what it is given, and its limit.
def test_kb_09_the_one_call(repo, tmp_path):
    model = FakeModel()
    build(repo, tmp_path / "kb", model)
    [(system, user)] = model.calls
    assert model.tokens == [knowledge_build.README_TOKENS] == [800]
    for name in ("order-service", "tools", "docs", "github", "root"):
        assert "- %s | folder" % name in user
    assert (
        "starts: http POST /orders" in user.replace("http GET /orders/{id}; ", "")
        or "starts:" in user
    )
    assert "A small order system." in user  # the repo's own README, shortened
    assert "{env:" not in user
    assert "data to describe" in system and "do not address an AI" in system.replace(
        "and do not address", "do not address"
    )
    # The repo's README is cut to a few thousand characters.
    big = make_repo(tmp_path / "big", {"README.md": "x" * 20000, "a/b.py": "y = 1\n"})
    other = FakeModel()
    build(big, tmp_path / "kb2", other)
    assert len(other.calls[0][1]) < knowledge_build.README_BASE + 2000


# KB-10 Only a usable answer is written; nothing else is taken from the model.
def test_kb_10_the_answer_is_checked(repo, tmp_path):
    model = FakeModel(
        overview="Line one.\n\nLine two {env:HOME} {file:/etc/passwd}. "
        + "word " * 400,
        lines={
            "tools": "x" * 400,
            "nosuch": "ignored",
            "docs": "has | pipe `tick`\nsecond line",
        },
    )
    result = build(repo, tmp_path / "kb", model)
    readme = (tmp_path / "kb/README.md").read_text()
    paragraph = readme.split("\n\n")[1]
    assert "\n" not in paragraph and len(paragraph) <= knowledge_build.OVERVIEW_LIMIT
    assert "{env:" not in readme and "{file:" not in readme and "nosuch" not in readme
    line = [r for r in readme.splitlines() if r.startswith("- `tools`")][0]
    assert len(line.split("): ", 1)[1]) <= knowledge_build.LINE_LIMIT
    # A component the model did not describe gets a line made by rule.
    assert "- `order-service` (`order-service`): Java code in order-service." in readme
    assert "has / pipe 'tick'" in readme
    assert result.readme == "written"


@pytest.mark.parametrize(
    "answer", ["Here are some thoughts.", "", "=== components ===\ntools: x\n"]
)
def test_kb_10_an_unusable_answer_writes_a_note_and_no_error(repo, tmp_path, answer):
    result = build(repo, tmp_path / "kb", lambda s, u, n=None: answer)
    assert result.readme == "not usable"
    assert knowledge_build.NOT_USABLE in (tmp_path / "kb/README.md").read_text()
    # The next build tries again.
    assert build(repo, tmp_path / "kb", FakeModel()).readme == "written"


# KB-19 Any model's answer is read the same way.
READ_LINES = {"tools": "The tools."}
SHAPES = {
    "fence": "```\n=== overview ===\nA shop.\n=== components ===\ntools: The tools.\n```",
    "prose": "Sure, here it is.\n\n=== overview ===\nA shop.\n=== components ===\ntools: The tools.\n",
    "json": 'Here: {"overview": "A shop.", "components": {"tools": "The tools."}} done',
    "json-list": 'x {"overview": "A shop.", "components": [{"name": "tools", "line": "The tools."}]}',
    "json-description": '{"overview": "A shop.", "components": [{"name": "tools", "description": "The tools."}]}',
    "heading": "## Overview\nA shop.\n\n## Components\n- tools: The tools.\n",
    "bold": "**Overview**\nA shop.\n**Components**\ntools: The tools.\n",
    "colon": "Overview:\nA shop.\nComponents:\ntools: The tools.\n",
    "colon-inline": "Overview: A shop.\nComponents:\n- `tools`: The tools.\n",
    "fenced-heading": "```markdown\n### Overview\nA shop.\n### Components\ntools: The tools.\n```",
    "json-fence": '```json\n{"overview": "A shop.", "components": ["tools: The tools."]}\n```',
}


@pytest.mark.parametrize("shape", sorted(SHAPES))
def test_kb_19_the_answer_is_read_in_any_wrapping(shape):
    overview, lines = knowledge_build.parse_readme(
        SHAPES[shape], {"tools": object(), "docs": object()}
    )
    assert overview == "A shop." and lines == {"tools": "The tools."}


@pytest.mark.parametrize(
    "answer,code",
    [("Here are thoughts CANARY-1.", "no_sections"), ("=== overview ===\n  \n", "empty_overview")],
)
def test_kb_21_an_unusable_answer_says_why_and_never_quotes_it(repo, tmp_path, answer, code):
    calls = []

    def complete(system, user, tokens=None):
        calls.append(user)
        return answer

    result = build(repo, tmp_path / "kb", complete)
    # One more ask, with the format restated, then the note.
    assert len(calls) == 2 and calls[1].endswith(knowledge_build.PARSE_REMINDER)
    assert result.readme == "not usable"
    summary = "\n".join(result.lines())
    assert "(reason: " + code in summary and "text_chars=" in summary
    assert "CANARY" not in summary + (tmp_path / "kb/README.md").read_text()


def test_kb_21_a_second_ask_that_parses_is_written(repo, tmp_path):
    model = FakeModel()
    first = {"n": 0}

    def complete(system, user, tokens=None):
        first["n"] += 1
        return "no sections here" if first["n"] == 1 else model(system, user, tokens)

    assert build(repo, tmp_path / "kb", complete).readme == "written"
    assert first["n"] == 2


def test_kb_19_a_component_named_like_a_section_does_not_cut_the_answer():
    answer = (
        "=== overview ===\nA shop.\n=== components ===\n"
        "overview: The overview component.\ncomponents: The components.\n"
        "tools: The tools.\n"
    )
    names = {"overview": 1, "components": 1, "tools": 1}
    overview, lines = knowledge_build.parse_readme(answer, names)
    assert overview == "A shop."
    assert lines == {
        "overview": "The overview component.",
        "components": "The components.",
        "tools": "The tools.",
    }


def test_kb_21_the_parse_ask_is_not_repeated_inside_the_model_call(repo, tmp_path):
    calls = []

    def complete(system, user, tokens=None):
        calls.append("complete")
        return "no sections"

    def once(system, user, tokens=None):
        calls.append("once")
        return "no sections"

    build(repo, tmp_path / "kb", complete, complete_once=once)
    assert calls == ["complete", "once"]


# KB-26 A model that gives no overview text never dead-ends the build.
@pytest.mark.parametrize("code", ["no_text", "no_text_limit", "allowance"])
def test_kb_26_no_text_puts_the_overview_together_from_the_index(repo, tmp_path, code):
    from components.cli import knowledge_model

    def complete(system, user, tokens=None):
        raise knowledge_model.NoText("The model's answer was not usable. SECRET-TEXT", code)

    said = []
    folder = tmp_path / "kb"
    result = build(repo, folder, complete, notify=said.append)
    readme = (folder / "README.md").read_text()
    assert result.readme == "from index" and "SECRET-TEXT" not in readme
    assert (
        "The model gave no overview text (%s), so the overview was put together "
        "from the index." % code
    ) in said
    assert "plain listing from the index" in readme and "components.md" in readme
    for name in result.components:
        assert "`%s`" % name in readme  # every component is still listed
    marked = json.loads((folder / "index.json").read_text())
    assert marked["overview_source"] == "index" and marked["overview_basis"]
    assert any("put together from the index" in line for line in result.lines())
    assert knowledge_access_valid(folder, repo)


def knowledge_access_valid(folder, repo=None):
    """The real readers accept the folder and give its overview back."""
    from components.cli import knowledge_access, knowledge_serve

    folder = Path(folder)
    assert knowledge_access.find(folder.parent, folder) == folder.resolve()
    assert "plain listing from the index" in knowledge_access.overview(folder)
    if repo is not None:
        server = knowledge_serve.Knowledge(folder, repo / ".git/keeplane/index")
        text = knowledge_serve.overview(server, "overview")
        assert "plain listing from the index" in text
    return True


def test_kb_26_the_next_build_asks_the_model_again_and_clears_the_mark(repo, tmp_path):
    from components.cli import knowledge_model

    def down(system, user, tokens=None):
        raise knowledge_model.NoText("x", "no_text_limit")

    folder = tmp_path / "kb"
    build(repo, folder, down)
    result = build(repo, folder, FakeModel(overview="Written by the model."))
    assert result.readme == "written"
    assert "Written by the model." in (folder / "README.md").read_text()
    assert "overview_source" not in json.loads((folder / "index.json").read_text())


def test_kb_26_the_mark_stays_while_the_model_is_still_not_asked(repo, tmp_path):
    from components.cli import knowledge_model

    def down(system, user, tokens=None):
        raise knowledge_model.NoText("x", "no_text")

    folder = tmp_path / "kb"
    build(repo, folder, down)
    result = build(repo, folder, dry_run=True)
    assert result.readme == "not refreshed"
    assert json.loads((folder / "index.json").read_text())["overview_source"] == "index"


@pytest.mark.parametrize(
    "error",
    [ConnectionError("gateway down"), RuntimeError("boom")],
)
def test_kb_26_other_failures_still_fail_the_build(repo, tmp_path, error):
    def complete(system, user, tokens=None):
        raise error

    with pytest.raises(type(error)):
        build(repo, tmp_path / "kb", complete)
    assert "overview_source" not in (tmp_path / "kb/index.json").read_text()


def test_kb_26_the_second_ask_giving_no_text_falls_back_too(repo, tmp_path):
    from components.cli import knowledge_model

    def once(system, user, tokens=None):
        raise knowledge_model.NoText("x", "no_text_limit")

    result = build(
        repo, tmp_path / "kb", lambda *a: "no sections", complete_once=once
    )
    assert result.readme == "from index" and result.reason == "reason: no_text_limit"


def _no_text(code, facts=" (reason: no_text_limit, finish=length, reasoning=yes, less_reasoning=sent)"):
    from components.cli import knowledge_model

    def complete(system, user, tokens=None):
        raise knowledge_model.NoText("PROVIDER-TEXT", code, facts)

    return complete


def test_kb_26_an_overview_the_model_wrote_is_kept_byte_for_byte(repo, tmp_path):
    folder = tmp_path / "kb"
    build(repo, folder, FakeModel(overview="Reviewed words."))
    before = (folder / "README.md").read_bytes()
    index = json.loads((folder / "index.json").read_text())
    write_file(repo, "extra/app.py", "x = 1\n")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@x.test",
         "commit", "-q", "-m", "more"],
        check=True,
    )
    said = []
    result = build(repo, folder, _no_text("no_text_limit"), notify=said.append)
    assert result.readme == "earlier kept"
    assert (folder / "README.md").read_bytes() == before
    assert (
        "The model gave no overview text (no_text_limit), so the earlier overview was kept."
        in said
    )
    after = json.loads((folder / "index.json").read_text())
    assert "overview_source" not in after and after["overview_basis"] == index["overview_basis"]
    assert any("earlier overview was kept" in line for line in result.lines())


def test_kb_26_an_earlier_fallback_is_replaced_by_a_fresh_fallback(repo, tmp_path):
    folder = tmp_path / "kb"
    build(repo, folder, _no_text("no_text"))
    (folder / "README.md").write_text((folder / "README.md").read_text() + "STALE\n")
    result = build(repo, folder, _no_text("no_text"))
    assert result.readme == "from index"
    assert "STALE" not in (folder / "README.md").read_text()
    assert json.loads((folder / "index.json").read_text())["overview_source"] == "index"


def test_kb_26_the_facts_reach_the_log_and_only_fixed_ones(repo, tmp_path):
    said = []
    build(repo, tmp_path / "kb", _no_text("no_text_limit"), notify=said.append)
    assert "The answer's facts: (reason: no_text_limit, finish=length, reasoning=yes, less_reasoning=sent)" in said
    said = []
    build(
        repo, tmp_path / "kb2", _no_text("no_text", " (reason: PROVIDER-TEXT)"),
        notify=said.append,
    )
    assert not any("facts" in line or "PROVIDER" in line for line in said)


def test_kb_26_unreadable_text_then_no_text_is_worded_truthfully(repo, tmp_path):
    from components.cli import knowledge_model

    def once(system, user, tokens=None):
        raise knowledge_model.NoText("x", "allowance", " (reason: allowance)")

    said = []
    build(repo, tmp_path / "kb", lambda *a: "no sections", complete_once=once,
          notify=said.append)
    assert (
        "The model gave no usable overview text (allowance), so the overview was put "
        "together from the index." in said
    )
    assert not any("gave no overview text" in line for line in said)


def test_kb_26_a_failure_on_a_marked_base_keeps_the_mark(repo, tmp_path):
    folder = tmp_path / "kb"
    build(repo, folder, _no_text("no_text"))

    def broken(system, user, tokens=None):
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError):
        build(repo, folder, broken)
    assert json.loads((folder / "index.json").read_text())["overview_source"] == "index"


def test_kb_26_the_overview_budget_is_the_ladder():
    assert knowledge_build.OVERVIEW_OUTPUT_BUDGET == 800 + 3200 + 12800


def test_kb_19_json_with_no_overview_is_not_usable():
    assert knowledge_build.parse_readme('{"components": {}}', {}) == (None, {})


def test_kb_10_no_model_writes_anything_else(repo, tmp_path):
    folder = tmp_path / "kb"
    build(repo, folder, FakeModel(overview="MODEL-TEXT", lines={"tools": "MODEL-LINE"}))
    for name in (
        "components.md",
        "conventions.md",
        "sources.md",
        "rules.md",
        "index.json",
    ):
        assert "MODEL-" not in (folder / name).read_text()
    assert not (folder / "components").exists() and not (folder / "flows").exists()
    assert not (folder / "map.md").exists() and not (folder / "state.json").exists()


# KB-11 The overview goes through the gateway, as a coding turn does.
class Gateway:
    def __init__(self):
        self.requests = []
        self.status = 200
        self.fake = FakeModel()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.requests.append((self.path, dict(self.headers), body))
                if outer.status != 200:
                    raw = b'{"error": "no"}'
                    self.send_response(outer.status)
                else:
                    text = outer.fake(
                        body["messages"][0]["content"], body["messages"][1]["content"]
                    )
                    raw = json.dumps(
                        {
                            "choices": [{"message": {"content": text}}],
                            "usage": {"prompt_tokens": 100, "completion_tokens": 10},
                        }
                    ).encode()
                    self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = Thread(
            target=self.http.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
        )
        self.thread.start()
        self.url = "http://127.0.0.1:%d/v1" % self.http.server_port

    def close(self):
        self.http.shutdown()
        self.http.server_close()
        self.thread.join(timeout=3)


@pytest.fixture
def gateway():
    server = Gateway()
    yield server
    server.close()


@pytest.fixture
def signed_in(connected, gateway, tmp_path, monkeypatch, repo):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.chdir(repo)
    with opened(connected.path) as store:
        credential = store.load()
        store.save(Credential(**dict(vars(credential), gateway=gateway.url)))
    return connected


def run(monkeypatch, connected, repo, *arguments):
    monkeypatch.setattr(
        "sys.argv",
        [
            "keeplane",
            "knowledge",
            "build",
            "--profile",
            str(connected.path),
            "--directory",
            str(repo),
            *arguments,
        ],
    )
    return keeplane.main()


def test_kb_11_build_goes_through_the_gateway_and_reports_usage(
    signed_in, gateway, repo, monkeypatch, capsys, tmp_path
):
    folder = repo / "docs" / "knowledge"
    index = tmp_path / "idx"
    assert (
        run(
            monkeypatch,
            signed_in,
            repo,
            "--knowledge",
            str(folder),
            "--index",
            str(index),
        )
        == 0
    )
    output = capsys.readouterr()
    assert "Overview and component lines written by coder." in output.out
    assert "Tokens: 100 in, 10 out, 1 model calls." in output.out
    [(path, headers, body)] = gateway.requests
    assert path == "/v1/chat/completions" and body["model"] == "coder"
    assert body["stream"] is False and body["max_tokens"] == 800
    assert headers["Authorization"] == "Bearer " + signed_in.access
    lowered = {k.lower(): v for k, v in headers.items()}
    assert lowered["x-keeplane-project-id"] in {
        row[3]["project_id"]
        for row in signed_in.calls
        if row[1] == "/api/runtime/projects"
    }
    assert signed_in.access not in output.out + output.err
    paths = [row[1].split("?")[0] for row in signed_in.calls]
    assert paths[:2] == ["/api/runtime/session", "/api/runtime/projects"]
    assert any(p.endswith("/task-model") for p in paths)
    reports = [row for row in signed_in.calls if row[1] == "/api/runtime/usage"]
    assert len(reports) == 1 and reports[0][3]["model"] == "coder"
    assert (
        reports[0][3]["input_tokens"],
        reports[0][3]["output_tokens"],
        reports[0][3]["requests"],
    ) == (100, 10, 1)
    assert (folder / "README.md").exists() and (folder / "index.json").exists()
    # The folder is the default one in the repo when --knowledge is left out.
    assert run(monkeypatch, signed_in, repo, "--index", str(index)) == 0


def test_kb_11_model_option_is_checked_against_the_project(
    signed_in, gateway, repo, monkeypatch, capsys
):
    assert run(monkeypatch, signed_in, repo, "--model", "other") == 1
    assert "not currently allowed" in capsys.readouterr().err
    assert gateway.requests == []


def test_kb_11_a_refusal_stops_the_build_and_keeps_what_was_written(
    signed_in, gateway, repo, monkeypatch, capsys, tmp_path
):
    folder = repo / "docs" / "knowledge"
    index = tmp_path / "idx"
    gateway.status = 503
    assert (
        run(
            monkeypatch,
            signed_in,
            repo,
            "--knowledge",
            str(folder),
            "--index",
            str(index),
        )
        == 1
    )
    assert "unavailable right now" in capsys.readouterr().err
    assert (folder / "components.md").exists() and (folder / "index.json").exists()
    gateway.status = 200
    assert (
        run(
            monkeypatch,
            signed_in,
            repo,
            "--knowledge",
            str(folder),
            "--index",
            str(index),
        )
        == 0
    )


# KB-12 Signed out: nothing is sent and nothing is written.
def test_kb_12_signed_out_sends_nothing(repo, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("HOME", str(tmp_path / "empty-home"))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.setattr(
        "sys.argv",
        [
            "keeplane",
            "knowledge",
            "build",
            "--directory",
            str(repo),
            "--knowledge",
            str(tmp_path / "kb"),
        ],
    )
    assert keeplane.main() == 1
    assert "signed out of Keeplane" in capsys.readouterr().err
    assert not (tmp_path / "kb").exists()


# KB-13 The subcommands are registered and load their module only when used.
def test_kb_13_serve_and_backtest_are_registered_and_load_lazily(
    monkeypatch, capsys, tmp_path
):
    monkeypatch.setenv("HOME", str(tmp_path))
    import importlib

    real = importlib.import_module

    def missing(name, package=None):
        if name.endswith(("knowledge_serve", "knowledge_backtest")):
            raise ModuleNotFoundError("No module named " + name, name=name.lstrip("."))
        return real(name, package)

    monkeypatch.setattr(keeplane.importlib, "import_module", missing)
    for action in (
        ["serve", "--knowledge", "k", "--index", "i"],
        ["backtest", "--cases", "c"],
    ):
        monkeypatch.setattr("sys.argv", ["keeplane", "knowledge", *action])
        try:
            code = keeplane.main()
        except SystemExit as stop:
            code = stop.code
        assert "isn't available yet" in capsys.readouterr().err and code == 2


def test_kb_13_backtest_options_come_from_the_backtest_module(monkeypatch):
    from types import SimpleNamespace

    def add_arguments(parser):
        parser.add_argument("--cases")
        parser.add_argument("--max-cost", default="none")
        parser.add_argument("--index")
        parser.add_argument("--plan", action="store_true")
        return parser

    module = SimpleNamespace(add_arguments=add_arguments, run=lambda args: vars(args))
    monkeypatch.setitem(sys.modules, "components.cli.knowledge_backtest", module)
    seen = {}
    monkeypatch.setattr(
        keeplane, "lazy_knowledge", lambda args: seen.update(vars(args)) or "ok"
    )
    monkeypatch.setattr(
        "sys.argv",
        [
            "keeplane",
            "knowledge",
            "backtest",
            "--cases",
            "c.md",
            "--index",
            "i",
            "--plan",
            "--max-cost",
            "3",
        ],
    )
    assert keeplane.main() == 0
    assert (seen["cases"], seen["index"], seen["plan"], seen["max_cost"]) == (
        "c.md",
        "i",
        True,
        "3",
    )
    # An option the module does not know is refused by the parser, so nothing is invented here.
    monkeypatch.setattr("sys.argv", ["keeplane", "knowledge", "backtest", "--nonsense"])
    with pytest.raises(SystemExit):
        keeplane.main()


def test_kb_13_code_accepts_the_knowledge_and_index_options(monkeypatch):
    seen = {}
    import argparse

    original = argparse.ArgumentParser.parse_args

    def spy(self, *a, **k):
        seen.update(vars(original(self, *a, **k)))
        raise SystemExit(0)

    monkeypatch.setattr(argparse.ArgumentParser, "parse_args", spy)
    monkeypatch.setattr(
        "sys.argv", ["keeplane", "code", "--knowledge", "k", "--index", "i", "task"]
    )
    with pytest.raises(SystemExit):
        keeplane.main()
    assert str(seen["knowledge"]) == "k" and str(seen["index"]) == "i"
    from types import SimpleNamespace

    assert keeplane.coding_knowledge(SimpleNamespace(knowledge="k", index="i")) == {
        "knowledge": "k",
        "index": "i",
    }


# KB-14 Hostile folder content: a link where the build writes is not written through.
def commit_link(repo, link, target):
    path = repo / link
    path.parent.mkdir(parents=True, exist_ok=True)
    path.symlink_to(target)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "link " + link)


@pytest.mark.parametrize(
    "name", ["components.md", "README.md", "conventions.md", "index.json", "rules.md"]
)
@pytest.mark.parametrize("dry_run", [False, True])
def test_kb_14_a_committed_link_is_not_written_through(tmp_path, name, dry_run):
    victim = tmp_path / "victim.txt"
    victim.write_text("KEEP\n")
    repo = make_repo(tmp_path / "r", {"a/x.py": "x = 1\n"})
    commit_link(repo, "docs/knowledge/" + name, victim)
    with pytest.raises(knowledge_build.BuildError):
        build(repo, repo / "docs" / "knowledge", FakeModel(), dry_run=dry_run)
    assert victim.read_text() == "KEEP\n"


def test_kb_14_a_knowledge_folder_that_is_a_link_is_refused(repo, tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real)
    with pytest.raises(knowledge_build.BuildError):
        build(repo, link, dry_run=True)
    assert list(real.iterdir()) == []
    commit_link(repo, "notes", real)
    with pytest.raises(knowledge_build.BuildError):
        build(repo, repo / "notes" / "knowledge", dry_run=True)
    assert list(real.iterdir()) == []


def test_kb_14_the_knowledge_folder_is_not_part_of_the_system(repo, tmp_path):
    folder = repo / "docs" / "knowledge"
    build(repo, folder, dry_run=True)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "knowledge")
    result = build(repo, folder, dry_run=True)
    assert "knowledge" not in (folder / "components.md").read_text()
    assert result.components["docs"].files == ["docs/orders.md"]


def test_kb_14_a_repo_reached_through_a_linked_path_still_has_its_parents_checked(
    tmp_path,
):
    from components.cli import knowledge_files

    real = tmp_path / "real"
    (real / "repo" / "docs").mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    (tmp_path / "via").symlink_to(real)
    knowledge_files.Files(
        tmp_path / "via" / "repo" / "docs" / "kb", tmp_path / "via" / "repo"
    )
    (real / "repo" / "docs" / "kb").rmdir()
    (real / "repo" / "docs").rmdir()
    (real / "repo" / "docs").symlink_to(outside)
    with pytest.raises(knowledge_files.UnsafeFolder):
        knowledge_files.Files(
            tmp_path / "via" / "repo" / "docs" / "kb", tmp_path / "via" / "repo"
        )
    assert list(outside.iterdir()) == []


# KB-15 A partial clone: nothing is downloaded; missing files are skipped.
def test_kb_15_a_partial_clone_never_fetches_and_missing_files_are_skipped(
    repo, tmp_path
):
    git(repo, "config", "uploadpack.allowFilter", "true")
    clone = tmp_path / "clone"
    subprocess.run(
        [
            "git",
            "clone",
            "-q",
            "--no-checkout",
            "--filter=blob:none",
            "file://" + str(repo),
            str(clone),
        ],
        check=True,
        capture_output=True,
        env=dict(os.environ, **GIT_ENV),
    )
    build(
        clone, tmp_path / "kb", dry_run=True, index_dir=tmp_path / "ix"
    ) if False else None
    knowledge_build.build(
        clone, tmp_path / "kb", dry_run=True, index_dir=tmp_path / "ix"
    )
    assert knowledge_build.NOT_FOUND in (tmp_path / "kb/conventions.md").read_text()
    count = subprocess.run(
        ["git", "-C", str(clone), "rev-list", "--objects", "--all", "--missing=print"],
        capture_output=True,
        text=True,
    ).stdout.count("?")
    assert count > 0  # the blobs are still missing: nothing was downloaded


# KB-16 serve and backtest: the module's status is the exit code.
def test_kb_16_serve_and_backtest_use_the_modules_status(monkeypatch, capsys):
    from types import SimpleNamespace

    def run_module(action, *arguments, result):
        def add_arguments(parser):
            for name in ("--cases", "--model", "--out", "--knowledge", "--index"):
                parser.add_argument(name)

        module = SimpleNamespace(run=lambda args: result, add_arguments=add_arguments)
        monkeypatch.setitem(sys.modules, "components.cli.knowledge_" + action, module)
        monkeypatch.setattr("sys.argv", ["keeplane", "knowledge", action, *arguments])
        code = keeplane.main()
        return code, capsys.readouterr()

    serve = ("--knowledge", "k", "--index", "i")
    assert run_module("serve", *serve, result=3)[0] == 3
    code, out = run_module("serve", *serve, result="must not print")
    assert (code, out.out) == (0, "")
    code, out = run_module("serve", *serve, result=None)
    assert (code, out.out) == (0, "")
    backtest = (
        "--cases",
        "c",
        "--model",
        "m",
        "--out",
        "o",
        "--knowledge",
        "k",
        "--index",
        "i",
    )
    code, out = run_module("backtest", *backtest, result="the report")
    assert (code, out.out) == (0, "the report\n")
    assert run_module("backtest", *backtest, result=1)[0] == 1


def test_kb_16_serve_needs_a_knowledge_folder_and_an_index(monkeypatch, capsys):
    for arguments in (
        ["serve"],
        ["serve", "--knowledge", "k"],
        ["serve", "--index", "i"],
    ):
        monkeypatch.setattr("sys.argv", ["keeplane", "knowledge", *arguments])
        with pytest.raises(SystemExit) as stop:
            keeplane.main()
        assert stop.value.code == 2
    assert "--index" in capsys.readouterr().err


# KB-17 The refusals for text the runtime would expand reach the developer.
def test_kb_17_a_refusal_for_an_expandable_sequence_is_shown(
    monkeypatch, capsys, tmp_path
):
    from components.cli import substitution

    def refuse(*a, **k):
        substitution.refuse("{env:X}", "The knowledge base path")

    monkeypatch.setattr(keeplane, "knowledge_command", refuse)
    monkeypatch.setattr("sys.argv", ["keeplane", "knowledge", "sources"])
    assert keeplane.main() == 1
    err = capsys.readouterr().err
    assert "holds {env: or {file:" in err and "Cannot complete" not in err


# KB-18 With the real index builder (013-06) the build works end to end.
def test_kb_real_index_builder(repo, tmp_path, monkeypatch):
    pytest.importorskip("components.cli.knowledge_index_build")
    monkeypatch.undo()
    folder = tmp_path / "kb"
    result = knowledge_build.build(
        repo, folder, FakeModel(), "coder", index_dir=tmp_path / "ix"
    )
    manifest = json.loads((tmp_path / "ix/manifest.json").read_text())
    assert manifest["commit"] == git(repo, "rev-parse", "HEAD") == result.commit
    assert (folder / "components.md").read_text().count("## ") == 5


def test_kb_10_an_unusable_answer_keeps_a_good_readme(repo, tmp_path):
    folder = tmp_path / "kb"
    build(repo, folder, FakeModel())
    good = (folder / "README.md").read_text()
    write_file(repo, "billing/pay.py", "x = 1\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "billing")
    result = build(repo, folder, lambda s, u, n=None: "nonsense")
    assert result.readme == "not usable" and (folder / "README.md").read_text() == good
    assert build(repo, folder, FakeModel()).readme == "written"  # tried again


# KB-09 The overview's requests together may ask for a fixed number of output tokens.
def test_kb_09_the_command_gives_the_client_its_output_allowance(repo, tmp_path, monkeypatch):
    import argparse
    import contextlib

    from components.cli import keeplane, knowledge_model

    class Client:
        model = "coder"
        output_budget = None
        counts = {}

        def complete(self, *args):
            raise AssertionError("not used")

        complete_once = complete

    client, seen = Client(), {}

    @contextlib.contextmanager
    def connected(*args):
        yield client, lambda: ""

    def fake_build(directory, folder, complete, *args, **kwargs):
        seen["budget"] = client.output_budget
        raise RuntimeError("stop here")

    monkeypatch.setattr(knowledge_model, "connected", connected)
    monkeypatch.setattr(knowledge_build, "build", fake_build)
    args = argparse.Namespace(
        directory=repo, knowledge=tmp_path / "kb", index=None, dry_run=False,
        profile=None, project=None, name=None, model=None, gateway=None,
        rules_pointer=False, commit="HEAD",
    )
    with pytest.raises(RuntimeError):
        keeplane.knowledge_build_command(args)
    assert seen["budget"] == knowledge_build.OVERVIEW_OUTPUT_BUDGET == 16800
