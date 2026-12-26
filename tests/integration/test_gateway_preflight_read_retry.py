"""Exercise bounded read retries without contacting or changing a gateway."""

from collections import Counter
import json
from unittest.mock import patch

import pytest
from integrations.gateway.agentgateway import preflight


RUNTIME = (200, {"build": {"version": "1.8.1"}})
MODELS = (200, {"data": []})
MANAGEMENT = (200, {"resources": []})


def scenario(model_reads, management_reads):
    replies = {
        "/api/runtime": [RUNTIME],
        "/v1/models": list(model_reads),
        "/api/config/resources/llm.model": list(management_reads),
    }
    calls = []

    def respond(path, body=None):
        calls.append((path, body))
        return replies[path].pop(0)

    with (
        patch.object(preflight, "URL", "http://fixture"),
        patch.object(preflight, "EXPECTED_VERSION", "1.8.1"),
        patch.object(preflight, "MODEL", ""),
        patch.object(preflight, "fetch", side_effect=respond),
        patch.object(preflight.time, "sleep") as sleep,
    ):
        passed, message = preflight.check()
    counts = Counter(path for path, _ in calls)
    return (
        passed,
        message,
        counts,
        all(body is None for _, body in calls),
        sleep.call_count,
    )


def record(identifier, passed, observed):
    return {
        "case": identifier,
        "verdict": "pass" if passed else "fail",
        "observed": observed,
    }


def run_cases():
    results = []
    passed, message, calls, read_only, waits = scenario(
        [(0, None), MODELS], [(0, None), MANAGEMENT]
    )
    results.append(
        record(
            "K8S-14",
            passed
            and read_only
            and waits == 2
            and calls["/v1/models"] == 2
            and calls["/api/config/resources/llm.model"] == 2,
            {
                "message": message,
                "model_reads": calls["/v1/models"],
                "management_reads": calls["/api/config/resources/llm.model"],
            },
        )
    )

    passed, message, calls, read_only, waits = scenario(
        [MODELS], [(503, None), (503, None)]
    )
    results.append(
        record(
            "K8S-15",
            not passed
            and read_only
            and waits == 1
            and calls["/api/config/resources/llm.model"] == 2
            and message == "Gateway model-management read API is unavailable",
            {
                "message": message,
                "management_reads": calls["/api/config/resources/llm.model"],
            },
        )
    )

    passed, message, calls, read_only, waits = scenario([MODELS], [(401, None)])
    results.append(
        record(
            "K8S-16",
            not passed
            and read_only
            and waits == 0
            and calls["/api/config/resources/llm.model"] == 1
            and message == "Gateway model-management read API is unavailable",
            {
                "message": message,
                "management_reads": calls["/api/config/resources/llm.model"],
            },
        )
    )

    print(json.dumps({"results": results}, indent=2))
    return int(any(row["verdict"] == "fail" for row in results))


if __name__ == "__main__":
    raise SystemExit(run_cases())


def test_gateway_preflight_read_retry(monkeypatch, report_file, request, capsys):
    arguments = [__file__]
    monkeypatch.setattr("sys.argv", arguments)
    assert run_cases() in (None, 0)
    from tests.support.cases import verify_cases

    output = capsys.readouterr()
    print(output.out, end="")
    verify_cases(__file__, output.out, globals().get("REPORT", report_file))


@pytest.mark.parametrize("cut", ["first-line", "chunked-body"])
def test_a_cut_off_answer_fails_with_the_preflights_own_message(cut, capsys):
    from tests.unit.test_applied_gateway import CUT_OFF, SENT, cut_off_server

    with cut_off_server(CUT_OFF[cut]) as (address, seen):
        with (
            patch.object(preflight, "URL", address),
            patch.object(preflight, "EXPECTED_VERSION", "1.8.1"),
            patch.object(preflight, "RUNTIME_KEY_FILE", ""),
            patch.object(preflight, "ADMIN_KEY_FILE", ""),
            patch.object(preflight.time, "sleep"),
        ):
            assert preflight.main() == 1
    output = capsys.readouterr()
    assert json.loads(output.out)["message"] == "Gateway runtime API did not answer"
    assert SENT.decode() not in output.out + output.err
    # The preflight's usual tries for an answer that did not come.
    assert seen == ["/api/runtime"] * 3
