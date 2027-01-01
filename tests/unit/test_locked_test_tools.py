"""A workflow that reads a provider key installs Python packages by hash.

Plain-English cases: locked-test-tools-cases.md. The workflows are read as text
because the test dependencies have no YAML parser.
"""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TESTS = ROOT / "tests"
KEY = re.compile(r"\$\{\{\s*secrets(\.\w*API_KEY\b|\s*\[)")
INSTALL = re.compile(r"\b(?:pipx?[\d.]*|easy_install)\b[^\n;&|]*\binstall\b[^\n;&|]*")
FLAGS = ("--require-hashes", "--only-binary=:all:", "--no-deps")
PIN = re.compile(r"^([\w.-]+)==([\w.]+)", re.MULTILINE)


def code(text):
    """The text without comment lines, with continued lines joined."""
    kept = [line for line in text.splitlines() if not line.lstrip().startswith("#")]
    return re.sub(r"\\\n\s*", " ", "\n".join(kept))


def unhashed(text):
    """The install commands that lack one of the flags."""
    return [
        command
        for command in INSTALL.findall(code(text))
        if not all(flag in command.split() for flag in FLAGS)
    ]


def readers():
    found = sorted((ROOT / ".github/workflows").glob("*.y*ml"))
    return {p.name: p.read_text() for p in found if KEY.search(code(p.read_text()))}


def pins(path):
    text = path.read_text()
    result = {name.lower(): version for name, version in PIN.findall(text)}
    for included in re.findall(r"^-r (\S+)", text, re.MULTILINE):
        result.update(pins(path.parent / included))
    return result


def test_the_workflows_that_read_a_key_are_found():
    assert {
        "benchmark.yml",
        "knowledge-backtest.yml",
        "provider-check.yml",
        "real-model.yml",
        "real-task-set.yml",
    } <= set(readers())


def test_they_install_only_by_hash():
    for name, text in readers().items():
        assert not unhashed(text), name
        for command in INSTALL.findall(code(text)):
            files = re.findall(r"\s-r (\S+)", command)
            assert files, f"{name}: {command}"
            # Only requirement files: no package named on the command itself.
            rest = command.split("install", 1)[1].split()
            words = [w for w in rest if not w.startswith("-") and w not in files]
            assert not words, f"{name}: {command}"
            for file in files:
                assert "--hash=sha256:" in (ROOT / file).read_text(), file


@pytest.mark.parametrize(
    "command",
    [
        "pip install pytest",
        ".venv/bin/pip install -r tests/requirements.txt",
        "python3 -m pip install --require-hashes -r x.txt",
        "pip --quiet install \\\n  pytest",
        "sh -c 'true; /tmp/venv/bin/pip3 install --quiet pytest'",
        "uv pip install pytest",
        "pipx install ruff",
    ],
)
def test_an_install_without_the_flags_is_noticed(command):
    assert unhashed(command)


@pytest.mark.parametrize(
    "name", ["requirements-locked.txt", "requirements-locked-pytest.txt"]
)
def test_every_listed_package_has_a_hash(name):
    lines = code((TESTS / name).read_text()).splitlines()
    assert lines
    for line in lines:
        assert re.fullmatch(r"[\w.-]+==[\w.]+( +--hash=sha256:[0-9a-f]{64})+", line)


def test_the_locked_versions_are_the_named_ones():
    locked = pins(TESTS / "requirements-locked.txt")
    for name, version in pins(TESTS / "requirements.txt").items():
        assert locked.get(name) == version, name
    scoring = pins(TESTS / "requirements-locked-pytest.txt")
    assert "pytest" in scoring
    assert scoring.items() <= locked.items()
