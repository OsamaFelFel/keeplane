"""The real-model workflow spends the owner's money, so it must stay narrow.

Plain-English cases: real-model-workflow-cases.md. The workflow is read as text
because the test dependencies have no YAML parser.
"""

import re
from pathlib import Path

WORKFLOW = Path(__file__).resolve().parents[2] / ".github/workflows/real-model.yml"
TEXT = WORKFLOW.read_text()
CODE = "\n".join(
    line for line in TEXT.splitlines() if not line.lstrip().startswith("#")
)
HEAD, STEPS_TEXT = CODE.split("\n    steps:\n")
STEPS = re.split(r"\n      - (?=\S)", "\n" + STEPS_TEXT)[1:]
SECRET = re.compile(r"\$\{\{\s*secrets\.")


def test_runs_only_on_request():
    triggers = HEAD.split("\npermissions:")[0].split("\non:\n")[1]
    names = re.findall(r"^  (\w+):", triggers, re.MULTILINE)
    assert names == ["workflow_dispatch"]
    assert "push" not in triggers
    assert "pull_request" not in CODE  # also covers pull_request_target
    assert not re.search(
        r"^\s*(push|schedule|workflow_run|issue_comment)\s*:", CODE, re.MULTILINE
    )
    assert "\npermissions:\n  contents: read\n" in CODE
    assert not re.search(
        r"^\s+(actions|id-token|pull-requests|contents): write", CODE, re.MULTILINE
    )


def test_secrets_appear_only_in_the_choosing_step():
    holders = [step for step in STEPS if SECRET.search(step)]
    assert len(holders) == 1 and "id: choose" in holders[0]
    assert re.findall(r"secrets\.(\w+)", CODE) == [
        "LIVE_ANTHROPIC_API_KEY",
        "LIVE_OPENAI_API_KEY",
    ]
    assert not SECRET.search(HEAD)  # nothing in the workflow or job env


def test_key_is_masked_private_and_deleted():
    choose = next(step for step in STEPS if "id: choose" in step)
    assert choose.index("::add-mask::") < choose.index("printf")
    assert "umask 077" in choose and "chmod 600" in choose
    assert "set -x" not in choose
    assert not re.search(r"echo[^\n]*\$chosen\b(?!\")", choose.replace('"$chosen"', ""))
    assert (
        "::notice::Real-model journey skipped: no LIVE_ANTHROPIC_API_KEY or "
        "LIVE_OPENAI_API_KEY secret" in choose
    )
    assert "if: always()" in STEPS[-1] and 'rm -rf "$RUNNER_TEMP/real-key"' in STEPS[-1]


def test_later_steps_never_get_the_key_only_its_file():
    for step in STEPS:
        if "id: choose" in step:
            continue
        assert not re.search(r"ANTHROPIC_KEY|OPENAI_KEY|\$chosen", step)
    assert "-e KEEPLANE_REAL_PROVIDER_KEY_FILE=/run/real-key/key" in CODE


def test_every_later_step_skips_when_no_key_was_set():
    for step in STEPS[1:-1]:
        assert "steps.choose.outputs.provider" in step, step.splitlines()[0]
    assert "if: always()" in STEPS[-1]


def test_every_workflow_that_reads_a_provider_key_runs_only_on_request():
    workflows = WORKFLOW.parent
    keyed = [
        path
        for path in sorted(workflows.glob("*.y*ml"))
        if "secrets.LIVE_" in path.read_text()
    ]
    assert keyed, "no workflow reads a LIVE_ provider key"
    for path in keyed:
        lines = [
            line
            for line in path.read_text().splitlines()
            if not line.lstrip().startswith("#")
        ]
        starts = [i for i, line in enumerate(lines) if re.match(r"on:", line)]
        assert len(starts) == 1, path.name
        assert lines[starts[0]].strip() == "on:", f"{path.name}: on: must be a block"
        block = []
        for line in lines[starts[0] + 1 :]:
            if line.strip() and not line.startswith(" "):
                break
            block.append(line)
        names = re.findall(r"^  ([\w-]+):", "\n".join(block), re.MULTILINE)
        assert names == ["workflow_dispatch"], f"{path.name}: triggers {names}"
