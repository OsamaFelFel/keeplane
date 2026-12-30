"""Spec 004 ST16: after the gateway's retries, the CLI says what to do next."""

import json
import subprocess
import uuid

import pytest

from components.cli import coding, opencode_adapter
from tests.unit.test_cli_project_profile import (  # noqa: F401
    code,
    connected,
    native_model,
    runtime,
)


def failed_turn(monkeypatch, fake, event):
    def turn(command, **options):
        fake[1].append((command, options))
        return subprocess.CompletedProcess(command, 0, json.dumps(event) + "\n", "")

    monkeypatch.setattr(opencode_adapter, "coding_turn", turn)


def api_error(status, message="Service Unavailable"):
    return {
        "type": "error",
        "error": {
            "name": "APIError",
            "data": {"message": message, "statusCode": status, "isRetryable": True},
        },
    }


TOO_BIG = api_error(
    400, "This model's maximum context length is 8 tokens. (context_length_exceeded)"
)
# The pinned llama.cpp server (compose.yaml), Keeplane's local runner, refusing
# a 630-token request with a 256-token context, as recorded on 10 November 2026.
LOCAL_TOO_BIG_BODY = {
    "error": {
        "code": 400,
        "message": "request (630 tokens) exceeds the available context size "
        "(256 tokens), try increasing it",
        "type": "exceed_context_size_error",
        "n_prompt_tokens": 630,
        "n_ctx": 256,
    }
}


@pytest.mark.parametrize("status", [429, 500, 502, 503, 504])
def test_code_03_a_model_still_down_after_the_retries_names_the_alternatives(
    connected, runtime, monkeypatch, tmp_path, capsys, status  # noqa: F811
):
    connected.model_ids = ["coder", "general", "local"]
    connected.alternatives = ["general", "local"]
    failed_turn(monkeypatch, runtime, api_error(status))
    project = str(uuid.uuid4())
    assert code(monkeypatch, connected, runtime, project, tmp_path) == 1
    # Exactly one turn with the requested model: the CLI never switches.
    assert len(runtime[1]) == 1 and native_model(runtime) == "keeplane/coder"
    output = capsys.readouterr()
    assert output.err.endswith(
        "coder is unavailable right now, so this task stopped. Wait and try again, "
        "or run `keeplane use <model>` with another model allowed for this project: "
        "general, local.\n"
    )
    assert json.loads(output.out)["type"] == "error"  # The native error still shows.
    assert (
        "GET",
        f"/api/runtime/projects/{project}/model-alternatives?model_id=coder",
    ) in [(row[0], row[1]) for row in connected.calls]
    assert connected.access not in output.out + output.err


@pytest.mark.parametrize("status", [429, 503])
def test_code_04_no_other_allowed_model_says_so_without_the_no_model_message(
    connected, runtime, monkeypatch, tmp_path, capsys, status  # noqa: F811
):
    # Owner decision on governance issue #52: the task was sent and failed.
    failed_turn(monkeypatch, runtime, api_error(status))
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path) == 1
    output = capsys.readouterr()
    assert output.err.endswith(
        "coder is unavailable right now and no other model is allowed for this "
        "project. Wait and try again, or ask your admin to set up another model.\n"
    )
    assert "nothing was sent" not in output.err
    assert coding.NO_MODELS not in output.err
    assert len(runtime[1]) == 1 and native_model(runtime) == "keeplane/coder"


def test_no_other_allowed_model_names_the_model_that_was_used(
    connected, runtime, monkeypatch, tmp_path, capsys  # noqa: F811
):
    connected.model_ids = ["general"]
    failed_turn(monkeypatch, runtime, api_error(502))
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path,
                "--model", "general") == 1
    assert native_model(runtime) == "keeplane/general"
    assert capsys.readouterr().err.endswith(
        "general is unavailable right now and no other model is allowed for this "
        "project. Wait and try again, or ask your admin to set up another model.\n"
    )


def test_the_no_model_message_itself_is_unchanged():
    assert coding.NO_MODELS == (
        "No models are available for this project yet, so nothing was sent. "
        "Ask an admin to add a model, or approve one for this project's class, "
        "in Models and routing."
    )


def test_code_05_a_task_too_big_for_the_model_names_the_problem_and_alternatives(
    connected, runtime, monkeypatch, tmp_path, capsys  # noqa: F811
):
    connected.model_ids = ["coder", "large"]
    connected.alternatives = ["large"]
    failed_turn(monkeypatch, runtime, TOO_BIG)
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path) == 1
    assert len(runtime[1]) == 1 and native_model(runtime) == "keeplane/coder"
    assert capsys.readouterr().err.endswith(
        "This task is too big for coder's context, so it stopped. Make the task "
        "smaller, or run `keeplane use <model>` with another model allowed for this "
        "project: large.\n"
    )


def test_code_06_too_big_without_an_alternative_says_no_other_model_is_allowed(
    connected, runtime, monkeypatch, tmp_path, capsys  # noqa: F811
):
    failed_turn(monkeypatch, runtime, TOO_BIG)
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path) == 1
    assert capsys.readouterr().err.endswith(
        "This task is too big for coder's context and no other model is allowed for "
        "this project. Make the task smaller, or ask your admin to set up a model with "
        "a larger context.\n"
    )


@pytest.mark.parametrize(
    "event",
    [
        api_error(400, LOCAL_TOO_BIG_BODY["error"]["message"]),
        {
            "type": "error",
            "error": {
                "name": "APIError",
                "data": {
                    "message": "Bad Request",
                    "statusCode": 400,
                    "responseBody": json.dumps(LOCAL_TOO_BIG_BODY),
                },
            },
        },
    ],
    ids=["message", "body-only"],
)
def test_code_07_a_local_runner_s_context_refusal_is_a_task_too_big(
    connected, runtime, monkeypatch, tmp_path, capsys, event  # noqa: F811
):
    connected.model_ids = ["coder", "large"]
    connected.alternatives = ["large"]
    failed_turn(monkeypatch, runtime, event)
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path) == 1
    assert len(runtime[1]) == 1 and native_model(runtime) == "keeplane/coder"
    assert capsys.readouterr().err.endswith(
        "This task is too big for coder's context, so it stopped. Make the task "
        "smaller, or run `keeplane use <model>` with another model allowed for this "
        "project: large.\n"
    )


def test_code_07_a_local_runner_s_context_refusal_with_no_other_model(
    connected, runtime, monkeypatch, tmp_path, capsys  # noqa: F811
):
    failed_turn(monkeypatch, runtime, api_error(400, LOCAL_TOO_BIG_BODY["error"]["message"]))
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path) == 1
    assert capsys.readouterr().err.endswith(
        "This task is too big for coder's context and no other model is allowed for "
        "this project. Make the task smaller, or ask your admin to set up a model with "
        "a larger context.\n"
    )


@pytest.mark.parametrize("status", [404, 503])
def test_an_older_or_unavailable_server_still_gets_the_reason(
    connected, runtime, monkeypatch, tmp_path, capsys, status  # noqa: F811
):
    connected.alternatives_status = status
    failed_turn(monkeypatch, runtime, api_error(503))
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path) == 1
    assert capsys.readouterr().err.endswith(
        "coder is unavailable right now, so this task stopped. Wait and try again, or "
        "run `keeplane use <model>` with another model allowed for this project; "
        "`keeplane models` lists them.\n"
    )


@pytest.mark.parametrize(
    "alternatives",
    [["coder"], ["a b"], ["x"] * 2, "general", [7]],
    ids=["itself", "space", "duplicate", "not-a-list", "not-text"],
)
def test_malformed_alternatives_are_not_shown(
    connected, runtime, monkeypatch, tmp_path, capsys, alternatives  # noqa: F811
):
    connected.alternatives = alternatives
    failed_turn(monkeypatch, runtime, api_error(503))
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path) == 1
    assert "`keeplane models` lists them." in capsys.readouterr().err


@pytest.mark.parametrize(
    "event",
    [
        api_error(403, "This model is not eligible for the project"),
        api_error(400, "Bad request"),
        {"type": "error", "error": {"message": "Stream ended unexpectedly"}},
        {"type": "text", "statusCode": 503},
    ],
    ids=["403", "400", "no-status", "not-an-error"],
)
def test_other_failures_keep_their_own_output(  # A 401: test_cli_sign_in_again.py
    connected, runtime, monkeypatch, tmp_path, capsys, event  # noqa: F811
):
    failed_turn(monkeypatch, runtime, event)
    returncode = code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path)
    # Only a turn that finished says which model answered it (ST17).
    assert capsys.readouterr().err == ("" if returncode else "Answered by coder.\n")
    assert all("/model-alternatives" not in row[1] for row in connected.calls)


def test_a_successful_turn_asks_for_no_alternatives(
    connected, runtime, monkeypatch, tmp_path, capsys  # noqa: F811
):
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path) == 0
    assert all("/model-alternatives" not in row[1] for row in connected.calls)
    assert capsys.readouterr().err == "Answered by coder.\n"


NOT_INSTALLED = "This model is not installed for runtime access"


@pytest.mark.parametrize(
    "alternatives,expected",
    [
        (
            ["general", "local"],
            "coder isn't set up for use, so this task stopped. An admin may have just "
            "changed or removed it. Wait a few minutes and try again, or run "
            "`keeplane use <model>` with another model allowed for this project: "
            "general, local.",
        ),
        (
            [],
            "coder isn't set up for use and no other model is allowed for this project. "
            "An admin may have just changed or removed it. Wait a few minutes and try "
            "again, or ask your admin to set up the model.",
        ),
        (
            None,
            "coder isn't set up for use, so this task stopped. An admin may have just "
            "changed or removed it. Wait a few minutes and try again, or run "
            "`keeplane use <model>` with another model allowed for this project; "
            "`keeplane models` lists them.",
        ),
    ],
    ids=["others", "none", "older-server"],
)
def test_a_model_not_installed_gets_advice(alternatives, expected):
    for event in (
        api_error(403, NOT_INSTALLED),
        {"type": "error", "error": {"data": {
            "message": "Forbidden", "statusCode": 403,
            "responseBody": json.dumps({"error": NOT_INSTALLED})}}},
    ):
        problem = coding.model_problem(json.dumps(event))
        assert problem == "not_installed"
        assert coding.problem_message(problem, "coder", alternatives) == expected


def test_a_task_that_meets_a_model_not_installed_lists_the_others(
    connected, runtime, monkeypatch, tmp_path, capsys  # noqa: F811
):
    failed_turn(monkeypatch, runtime, api_error(403, NOT_INSTALLED))
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path)
    assert "coder isn't set up for use" in capsys.readouterr().err
    assert any("/model-alternatives" in row[1] for row in connected.calls)


def test_classification_reads_only_error_events():
    assert coding.model_problem("not json\n" + json.dumps(api_error(503))) == "down"
    assert coding.model_problem(json.dumps(TOO_BIG)) == "too_big"
    named = {"type": "error", "error": {"name": "ContextOverflowError", "data": {}}}
    assert coding.model_problem(json.dumps(named)) == "too_big"
    assert coding.model_problem(json.dumps({"type": "error", "error": {"status": True}})) is None
    assert coding.model_problem("") is None
