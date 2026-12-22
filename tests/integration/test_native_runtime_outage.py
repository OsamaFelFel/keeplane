"""Spec 004 ST16: the gateway retries a model that is down, then stops.

Owner decision of 31 October 2026: the same model is retried twice on a 5xx,
a timeout or a 429 that arrives before the first streamed byte. A stream that
has started is never retried, and the model is never switched.
"""

import json

import pytest
from integrations.gateway.agentgateway.runtime_config import RETRY_ATTEMPTS, outage_retry

from components.cli import coding
from tests.integration.test_native_runtime_authorization import gateway_config
from tests.support.native_runtime_trial import native_runtime_trial

# The product waits 60 seconds per attempt; the fixture uses 2 seconds so a
# timeout case finishes quickly. Every other value is the product's own.
FIXTURE_ATTEMPT_TIMEOUT = "2s"


def named(policy, check):
    """Tell the fixture which gateway policy made a decision; clients cannot."""
    policy["protocol"]["http"]["addRequestHeaders"]["x-fixture-check"] = json.dumps(check)


def outage_config(existing, admin, *, timeout=None):
    value = gateway_config(existing, admin)
    for route in value["binds"][0]["listeners"][0]["routes"]:
        route["policies"].update(outage_retry())
        named(route["policies"]["extAuthz"], "entry")
        if timeout:
            route["policies"]["timeout"] = {"backendRequestTimeout": timeout}
    for row in value["policies"]:
        named(row["policy"]["extAuthz"], "selected")
    return value


def finished_stream(response):
    """Whether a streamed answer arrived whole: no transport break, a final event."""
    if response["incomplete"]:
        return False
    events = [
        line[6:] for line in response["body"].splitlines() if line.startswith("data: ")
    ]
    if events and events[-1] == "[DONE]":
        return True
    for event in reversed(events):
        try:
            choices = json.loads(event).get("choices") or []
        except (ValueError, AttributeError):
            continue
        return any(choice.get("finish_reason") for choice in choices)
    return False


def checks(observed, check):
    return [row for row in observed["decisions"] if row["check"] == check]


def fixture_config(existing, admin):
    return outage_config(existing, admin, timeout=FIXTURE_ATTEMPT_TIMEOUT)


ALL_DOWN = ["503"] * (RETRY_ATTEMPTS + 1)

CASES = {
    # case: (provider script, stream, expected status, expected provider contacts)
    "down-503": (ALL_DOWN, False, {503}, RETRY_ATTEMPTS + 1),
    "down-500": (["500"] * 3, False, {500}, 3),
    "down-502": (["502"] * 3, False, {502}, 3),
    "down-504": (["504"] * 3, False, {504}, 3),
    "down-501": (["501"] * 3, False, {501}, 3),
    "down-520": (["520"] * 3, False, {520}, 3),
    "down-529": (["529"] * 3, False, {529}, 3),
    "down-599": (["599"] * 3, False, {599}, 3),
    "rate-limited": (["429"] * 3, False, {429}, 3),
    "recovers-on-second-retry": (["503", "503", "ok"], False, {200}, 3),
    "recovers-after-429": (["429", "ok"], False, {200}, 2),
    "stream-recovers": (["503", "ok"], True, {200}, 2),
    "timeout": (["slow"] * 3, False, {504}, 3),
    "too-big": (["context"], False, {400}, 1),
    "too-big-local": (["local-context"], False, {400}, 1),
}
# The case each scenario reports, from native-runtime-outage-cases.md.
CASE_IDS = {
    "down-503": "OUT-01",
    **{f"down-{code}": "OUT-02" for code in (500, 501, 502, 504, 520, 529, 599)},
    "rate-limited": "OUT-03",
    "recovers-on-second-retry": "OUT-04",
    "recovers-after-429": "OUT-05",
    "stream-recovers": "OUT-06",
    "timeout": "OUT-07",
    "too-big": "OUT-08",
    "too-big-local": "OUT-11",
}


def runtime_error(body):
    """The coding runtime's error event for a refused request, as CODE-05 models it."""
    message = json.loads(body)["error"]["message"]
    return json.dumps(
        {
            "type": "error",
            "error": {
                "name": "APIError",
                "data": {"message": message, "statusCode": 400, "responseBody": body},
            },
        }
    )


@pytest.mark.live
@pytest.mark.infrastructure
@pytest.mark.parametrize("existing", [False, True], ids=["managed", "existing"])
@pytest.mark.parametrize("case", sorted(CASES))
def test_a_down_model_is_retried_twice_and_never_switched(
    tmp_path, report_file, existing, case
):
    script, stream, statuses, contacts = CASES[case]
    report = {
        "existing": existing,
        "id": CASE_IDS[case],
        "case": case,
        "passed": False,
    }

    def save_report():
        report_file.write_text(json.dumps(report, indent=2) + "\n")

    save_report()
    body = {
        "model": "private",
        "messages": [{"role": "user", "content": "synthetic outage prompt"}],
    }
    if stream:
        body["stream"] = True
    with native_runtime_trial(tmp_path, existing, fixture_config) as trial:
        # Public is allowed and up: it must still receive nothing.
        trial.call("allow_public")
        trial.call("outage", json.dumps(script))
        too_big = case.startswith("too-big")
        response = trial.probe(
            {"body": body, "timeout": 20, "observe_protocol": stream, "observe_error": too_big}
        )
        status = response if isinstance(response, int) else response["status"]
        observed = trial.call("summary")
        report.update(
            {
                "status": status,
                "provider_contacts": observed["calls"],
                "steps": observed["outage_steps"],
                "selected_models": [row["model_id"] for row in observed["decisions"]],
            }
        )
        if stream:
            whole = isinstance(response, dict) and finished_stream(response)
            report["finished"] = whole
        save_report()
        assert status in statuses
        # The same model only, the expected number of times.
        assert observed["calls"] == ["mock-private"] * contacts
        assert set(report["selected_models"]) == {"private"}
        # Each attempt passed its own selected-model check before contact.
        selected = checks(observed, "selected")
        assert [(row["model_id"], row["status"]) for row in selected] == [
            ("private", 200)
        ] * contacts
        entry = checks(observed, "entry")
        assert entry and all(row["status"] == 200 for row in entry)
        assert len(entry) + len(selected) == len(observed["decisions"])
        assert observed["developer_key_forwarded"] == [False] * contacts
        if stream:
            # The answer after the retry arrives whole, with its final event.
            assert finished_stream(response)
        if too_big:
            # The gateway passes the refusal on, and the CLI reads it as a task
            # too big for the model, not as a model that is down.
            problem = coding.model_problem(runtime_error(response["body"]))
            report["cli_problem"] = problem
            assert problem == "too_big"
        report["passed"] = True
        save_report()


@pytest.mark.live
@pytest.mark.infrastructure
@pytest.mark.parametrize("existing", [False, True], ids=["managed", "existing"])
def test_out_09_a_started_stream_is_never_retried(tmp_path, report_file, existing):
    report = {"existing": existing, "passed": False}
    body = {
        "model": "private",
        "messages": [{"role": "user", "content": "synthetic stream prompt"}],
        "stream": True,
    }
    with native_runtime_trial(tmp_path, existing, fixture_config) as trial:
        trial.call("allow_public")
        trial.call("outage", json.dumps(["mid", "ok", "ok"]))
        response = trial.probe({"body": body, "timeout": 20, "observe_protocol": True})
        observed = trial.call("summary")
        report.update(
            {
                "response": response
                if isinstance(response, int)
                else {
                    **{k: response[k] for k in ("status", "incomplete")},
                    "finished": finished_stream(response),
                },
                "provider_contacts": observed["calls"],
            }
        )
        report_file.write_text(json.dumps(report, indent=2) + "\n")
        # The first byte went out: the partial answer shows, never as a finished
        # one, and nothing is sent again. The pinned gateway may end the
        # client's stream cleanly after the provider drops it, so a stream with
        # no final event counts as incomplete, as in the protocol cases.
        assert isinstance(response, dict) and response["status"] == 200
        assert "partial " in response["body"]
        assert not finished_stream(response)
        assert observed["calls"] == ["mock-private"]
        assert observed["outage_steps"] == ["mid"]
        report["passed"] = True
        report_file.write_text(json.dumps(report, indent=2) + "\n")


@pytest.mark.live
@pytest.mark.infrastructure
@pytest.mark.parametrize("existing", [False, True], ids=["managed", "existing"])
def test_out_10_an_unreachable_provider_is_retried_twice(tmp_path, report_file, existing):
    """Connection refused counts as down: three checked attempts, then an error."""
    report = {"existing": existing, "passed": False}
    with native_runtime_trial(tmp_path, existing, fixture_config) as trial:
        trial.call("allow_public")
        report["published"] = trial.call("unreachable")
        assert report["published"]["applied"]
        trial.call("reset")
        status = trial.probe({"timeout": 20})
        observed = trial.call("summary")
        selected = checks(observed, "selected")
        report.update(
            {
                "status": status,
                "provider_contacts": observed["calls"],
                "selected": [(row["model_id"], row["status"]) for row in selected],
            }
        )
        report_file.write_text(json.dumps(report, indent=2) + "\n")
        assert isinstance(status, int) and 500 <= status <= 599
        # Nothing answered, and Public, which is up, received nothing.
        assert observed["calls"] == []
        assert report["selected"] == [("private", 200)] * (RETRY_ATTEMPTS + 1)
        report["passed"] = True
        report_file.write_text(json.dumps(report, indent=2) + "\n")
