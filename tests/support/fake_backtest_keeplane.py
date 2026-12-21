"""A stand-in `keeplane` for the knowledge base backtest tests.

``usage --json`` prints the usage answer (``"kinds_reported": false`` when
``FAKE_NO_KINDS`` is set, as from an older server) from a state file. ``code`` records
what it saw (the folder's commit count, whether a knowledge base was passed or
found, the environment's names) in a log file, adds tokens to the model's total
and answers with the JSON in ``FAKE_ANSWERS``: ``{"with": [...], "without":
[...]}``, chosen by whether ``--knowledge`` was passed. ``FAKE_COUNTS`` is
"input,output[,cache_write,cache_read]" per run (input is all kinds);
``FAKE_MISSING_KINDS`` adds that many requests without kinds. ``FAKE_TIMEOUT_CALLS``
("1,3") makes those ``code`` calls (counted from 1) hit their time limit as the real
command does: no answer, "Coding turn timed out", exit 124, and no usage recorded
(a real one reports the calls it made) unless ``FAKE_TIMEOUT_RECORDS`` is "input,output". ``FAKE_CAP_CALLS`` ("2") stops those calls at their cost cap (exit 125, usage from ``FAKE_CAP_RECORDS``). ``FAKE_REFUSE_CALLS`` ("2:402,3:429") makes
those ``code`` calls end with the gateway's last answer being that status (recorded in the
answers file the harness names), a made-up provider error event and exit 1, with usage
recorded unless ``FAKE_REFUSE_NO_USAGE``; with ``FAKE_REFUSE_AFTER_ANSWER`` the call gives
its answer first. ``FAKE_STOP_CALLS`` ("2:sign_in", "3:not_allowed") makes those calls end
as Keeplane's own stop, with no answer from the gateway. With ``FAKE_COUNT_REQUESTS`` each
``code`` call adds one counted request to the usage answer (otherwise the answer says one
request, whatever was run). No network, no model.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

TOOLS = [
    "kb_uses",
    "kb_entry_points",
    "kb_tests_for",
    "kb_touches",
    "kb_changes_with",
    "kb_locate",
    "kb_overview",
]


def period(counts, requests=1):
    """One period of the `keeplane usage --json` answer from a state row
    ``[input, output, write, read, without_kinds]`` (input is all kinds)."""
    tokens_in, tokens_out, write, read, missing = counts
    answer = {
        "input_tokens": tokens_in,
        "output_tokens": tokens_out,
        "requests": requests,
        "requests_without_usage": 0,
        "estimated_cost": None,
        "cost_partial": False,
    }
    answer.update(
        cache_write_tokens=write,
        cache_read_tokens=read,
        requests_without_kinds=missing,
    )
    return answer


def show(state):
    trim = state.pop("__trim__", None)
    requests = state.pop("__requests__", 1)
    models = [
        {
            "model": name,
            "cost_status": "local",
            "today": period(counts, requests),
            "this_month": period(counts, requests),
        }
        for name, counts in sorted(state.items())
    ]
    print(
        json.dumps(
            {
                "time_zone": "UTC",
                "today": "2026-12-10",
                "month": "2026-12",
                "kinds_reported": not os.environ.get("FAKE_NO_KINDS"),
                "price_list": None,
                "models": models,
                **(
                    {}
                    if trim is None
                    else {
                        "savings": [
                            {
                                "provider": "anthropic",
                                "model": "claude-test",
                                "today": {},
                                "this_month": {
                                    "trimming": {"used": trim[0], "tokens_saved": trim[1]}
                                },
                            }
                        ]
                    }
                ),
            }
        )
    )


def main(argv):
    state_file = Path(os.environ["FAKE_STATE"])
    state = json.loads(state_file.read_text()) if state_file.is_file() else {}
    if argv[:1] == ["usage"]:
        if "--json" not in argv:
            print("The backtest reads `keeplane usage --json`.", file=sys.stderr)
            return 2
        show(state)
        return 0
    if argv[:2] == ["benchmark", "reading"]:
        # The next of FAKE_READINGS ("key_id=usd,..."; "fail" fails), one per call.
        parts = [p for p in os.environ.get("FAKE_READINGS", "").split(",") if p]
        counter = Path(str(state_file) + ".readings")
        taken = int(counter.read_text()) if counter.is_file() else 0
        counter.write_text(str(taken + 1))
        if os.environ.get("FAKE_READING_LOG"):
            with open(os.environ["FAKE_READING_LOG"], "a") as seen:
                seen.write(json.dumps(argv) + "\n")
        if "--project" not in argv:
            print("project_id=11111111-1111-4111-8111-111111111111")  # recorded once
        if taken >= len(parts) or parts[taken] == "fail":
            return 1
        if parts[taken] == "off":
            return 3
        key_id, _, usd = parts[taken].partition("=")
        print(json.dumps({"key_id": key_id, "usage_usd": usd, "limit_usd": None,
                          "taken_at": "2026-12-21T01:%02d:00+00:00" % min(taken, 59)}))
        return 0
    if argv[:2] == ["knowledge", "serve"]:
        if os.environ.get("FAKE_NO_SERVER"):
            return 1
        for line in sys.stdin:
            message = json.loads(line)
            if message.get("method") == "initialize":
                print(
                    json.dumps(
                        {
                            "jsonrpc": "2.0",
                            "id": message["id"],
                            "result": {"capabilities": {}},
                        }
                    )
                )
            elif message.get("method") == "tools/list":
                tools = TOOLS[:-1] if os.environ.get("FAKE_FOUR_TOOLS") else TOOLS
                if "--results" in argv:  # trimming on: recall, and read and search with the cache
                    tools = [*tools, "recall"]
                    if "--no-tool-cache" not in argv:
                        tools += ["read", "search"]
                print(
                    json.dumps(
                        {
                            "jsonrpc": "2.0",
                            "id": message["id"],
                            "result": {"tools": [{"name": n} for n in tools]},
                        }
                    )
                )
            sys.stdout.flush()
        return 0
    if argv[:2] == ["caching", "show"]:
        off = os.environ.get("FAKE_LAYERS_OFF")
        # The real table's format (caching_settings.Resolved.table).
        print("Use case: coding")
        print("{:<30}{:<14}{:<7}{}".format("Switch", "Allowed", "On", "Set by"))
        print("{:<30}{:<14}{:<7}{}".format("knowledge layers", "yes", "off" if off else "on",
                                           "project file"))
        return 0
    if argv[:2] == ["code", "--help"]:
        print(
            "usage: keeplane code"
            + ("" if os.environ.get("FAKE_NO_FLAG") else " [--knowledge PATH]")
            + ("" if os.environ.get("FAKE_NO_INDEX_FLAG") else " [--index PATH]")
        )
        return 0
    if argv[:1] != ["code"]:
        return 2
    model = argv[argv.index("--model") + 1]
    knowledge = argv[argv.index("--knowledge") + 1] if "--knowledge" in argv else None
    index = argv[argv.index("--index") + 1] if "--index" in argv else None
    commits = subprocess.run(
        ["git", "rev-list", "--count", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()
    seen = {
        "cwd": os.getcwd(),
        "commits": commits,
        "knowledge": knowledge,
        "index": index,
        "index_files": sorted(
            str(p.relative_to(index)) for p in Path(index).rglob("*") if p.is_file()
        )
        if index
        else None,
        "knowledge_files": sorted(
            str(p.relative_to(knowledge))
            for p in Path(knowledge).rglob("*")
            if p.is_file()
        )
        if knowledge
        else None,
        "repo_has_knowledge": Path("docs/knowledge").exists(),
        "env_names": sorted(os.environ),
        "argv": argv,
        "files": sorted(
            str(p)
            for p in Path(".").rglob("*")
            if p.is_file() and ".git" not in p.parts
        ),
    }
    with open(os.environ["FAKE_LOG"], "a") as log:
        log.write(json.dumps(seen) + "\n")
    tokens = [int(v) for v in os.environ.get("FAKE_COUNTS", "1000,200").split(",")]
    call = len(Path(os.environ["FAKE_LOG"]).read_text().splitlines())
    if str(call) in os.environ.get("FAKE_TIMEOUT_CALLS", "").split(","):
        recorded = os.environ.get("FAKE_TIMEOUT_RECORDS")
        if recorded:
            tokens = [int(v) for v in recorded.split(",")]
        else:
            os.environ["FAKE_SILENT"] = "1"
        os.environ["FAKE_EXIT"] = "124"
        os.environ["FAKE_TIMEOUT_NOTE"] = "1"
    if str(call) in os.environ.get("FAKE_CAP_CALLS", "").split(","):
        # Stopped at its cost cap, as `keeplane code --max-usd` does: exit 125, the usage
        # it recorded stays (``FAKE_CAP_RECORDS`` "input,output"), no answer.
        recorded = os.environ.get("FAKE_CAP_RECORDS")
        if recorded:
            tokens = [int(v) for v in recorded.split(",")]
        else:
            os.environ["FAKE_SILENT"] = "1"
        os.environ["FAKE_EXIT"] = "125"
        os.environ["FAKE_CAP_NOTE"] = "1"
    # As the real command does on every exit: the numbers of how the gateway answered.
    if os.environ.get("KEEPLANE_BENCHMARK_ANSWERS_FILE"):
        from components.cli import benchmark_answers

        benchmark_answers.write({"2xx": 1, "4xx": 0, "5xx": 0}, 200, model)
        stopped = dict(
            pair.split(":")
            for pair in os.environ.get("FAKE_STOP_CALLS", "").split(",")
            if pair
        ).get(str(call))
        if stopped:
            # Keeplane's own stop (``sign_in`` or ``not_allowed``): no answer from the gateway.
            benchmark_answers.write({"2xx": 0, "4xx": 0, "5xx": 0}, None, None)
            benchmark_answers.mark(stopped)
            print("Keeplane stopped the turn.")
            return 1
    refused = dict(
        pair.split(":") for pair in os.environ.get("FAKE_REFUSE_CALLS", "").split(",") if pair
    ).get(str(call))
    if refused:
        # The gateway's last answer was a refusal; a made-up provider event is printed.
        from components.cli import benchmark_answers

        benchmark_answers.write({"2xx": 0, "4xx": 1, "5xx": 0}, int(refused), model)
        print(
            json.dumps(
                {
                    "type": "error",
                    "timestamp": 1,
                    "error": {
                        "type": "api_error",
                        "message": "made-up refusal for account acct-0000",
                        "status": int(refused),
                        "response": {"body": '{"user_id":"user_made_up_0000"}'},
                    },
                }
            )
        )
        if os.environ.get("FAKE_REFUSE_NO_USAGE"):
            os.environ["FAKE_SILENT"] = "1"
        if not os.environ.get("FAKE_REFUSE_AFTER_ANSWER"):
            if not os.environ.get("FAKE_SILENT"):
                tokens = (tokens + [0, 0])[:4]
                old = state.get(model, [0, 0, 0, 0, 0])
                state[model] = [old[i] + tokens[i] for i in range(4)] + [old[4]]
                state_file.write_text(json.dumps(state))
            return 1
    if os.environ.get("FAKE_TRIM"):
        # "results,tokens" trimmed by each `code` call, reported as savings.
        more = [int(v) for v in os.environ["FAKE_TRIM"].split(",")]
        old_trim = state.get("__trim__", [0, 0])
        state["__trim__"] = [old_trim[0] + more[0], old_trim[1] + more[1]]
        state_file.write_text(json.dumps(state))
    if os.environ.get("FAKE_COUNT_REQUESTS"):
        state["__requests__"] = state.get("__requests__", 0) + 1
    if not os.environ.get("FAKE_SILENT"):
        tokens = (tokens + [0, 0])[:4]
        old = state.get(model, [0, 0, 0, 0, 0])
        missing = int(os.environ.get("FAKE_MISSING_KINDS", "0"))
        state[model] = [
            old[0] + tokens[0],
            old[1] + tokens[1],
            old[2] + tokens[2],
            old[3] + tokens[3],
            old[4] + missing,
        ]
        state_file.write_text(json.dumps(state))
    if os.environ.get("FAKE_TIMEOUT_NOTE"):
        print(
            "Coding turn timed out; review any edits before retrying.", file=sys.stderr
        )
    if os.environ.get("FAKE_CAP_NOTE"):
        print("Coding turn stopped at its cost cap; review any edits before retrying.",
              file=sys.stderr)
    if knowledge and os.environ.get("FAKE_NOT_OFFERED") and not os.environ.get("FAKE_EXIT"):
        print("The knowledge tools were not offered to the model, so the turn was "
              "stopped before any request was sent on.", file=sys.stderr)
        return 1
    if knowledge and not os.environ.get("FAKE_NO_OFFERED_LINE"):
        # Printed at every kind of end (a normal one, the cost cap, the time limit).
        names = ", ".join("keeplane_" + n for n in TOOLS)
        print("Knowledge tools offered to the model: %d (%s)" % (len(TOOLS), names),
              file=sys.stderr)
    if os.environ.get("FAKE_EXIT"):
        return int(os.environ["FAKE_EXIT"])
    answers = json.loads(os.environ["FAKE_ANSWERS"])
    answer = answers["with" if knowledge else "without"]
    print("I looked around.")
    if knowledge:
        # Two calls of kb_uses (answers of 40 and 80 characters) and one of
        # kb_touches (400 characters), each printed twice.
        for number, (tool, size) in enumerate(
            (("kb_uses", 40), ("kb_uses", 80), ("kb_touches", 400)), start=1
        ):
            call = {
                "type": "tool_use",
                "part": {
                    "type": "tool",
                    "id": f"toolu_{number}",
                    "tool": "keeplane_knowledge_" + tool,
                    "state": {"status": "completed", "output": "x" * size},
                },
            }
            print(json.dumps(call))
            print(json.dumps(call))  # a second event for the same call
    # A tool's output may hold anything, such as a file's contents: never the answer.
    leak = {"files": ["from_tool_output.py"]}
    print(json.dumps({"type": "tool_result", "part": {"text": json.dumps(leak)}}))
    final = "Done " + json.dumps({"files": answer})
    print(json.dumps({"type": "text", "part": {"text": final}}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
