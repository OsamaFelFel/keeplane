"""A stand-in `keeplane` for the knowledge base backtest tests.

``usage`` prints the CLI's own usage table from a state file. ``code`` records
what it saw (the folder's commit count, whether a knowledge base was passed or
found, the environment's names) in a log file, adds tokens to the model's total
and answers with the JSON in ``FAKE_ANSWERS``: ``{"with": [...], "without":
[...]}``, chosen by whether ``--knowledge`` was passed. ``FAKE_COUNTS`` is
"input,output" per run. No network, no model.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from components.cli import usage


def period(tokens_in, tokens_out):
    return {
        "input_tokens": tokens_in,
        "output_tokens": tokens_out,
        "requests": 1,
        "requests_without_usage": 0,
        "estimated_cost": None,
        "cost_partial": False,
    }


def show(state):
    models = [
        {
            "model": name,
            "cost_status": "local",
            "today": period(*counts),
            "this_month": period(*counts),
        }
        for name, counts in sorted(state.items())
    ]
    data = {
        "time_zone": "UTC",
        "today": "2026-12-10",
        "month": "2026-12",
        "price_list": None,
        "models": models,
    }
    print(usage.table(data, utc=True))


def main(argv):
    state_file = Path(os.environ["FAKE_STATE"])
    state = json.loads(state_file.read_text()) if state_file.is_file() else {}
    if argv[:1] == ["usage"]:
        show(state)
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
                print(
                    json.dumps(
                        {
                            "jsonrpc": "2.0",
                            "id": message["id"],
                            "result": {"tools": [{"name": "knowledge_overview"}]},
                        }
                    )
                )
            sys.stdout.flush()
        return 0
    if argv[:2] == ["code", "--help"]:
        print(
            "usage: keeplane code"
            + ("" if os.environ.get("FAKE_NO_FLAG") else " [--knowledge PATH]")
        )
        return 0
    if argv[:1] != ["code"]:
        return 2
    model = argv[argv.index("--model") + 1]
    knowledge = argv[argv.index("--knowledge") + 1] if "--knowledge" in argv else None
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
    if os.environ.get("FAKE_EXIT"):
        return int(os.environ["FAKE_EXIT"])
    tokens = [int(v) for v in os.environ.get("FAKE_COUNTS", "1000,200").split(",")]
    if not os.environ.get("FAKE_SILENT"):
        old = state.get(model, [0, 0])
        state[model] = [old[0] + tokens[0], old[1] + tokens[1]]
        state_file.write_text(json.dumps(state))
    answers = json.loads(os.environ["FAKE_ANSWERS"])
    answer = answers["with" if knowledge else "without"]
    print("I looked around.")
    if knowledge:
        for index in (1, 2):
            call = {
                "type": "tool_use",
                "part": {"tool": "keeplane_knowledge_overview", "callID": f"c{index}"},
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
