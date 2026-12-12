"""A recorded-style long conversation for the tests of trimming by provider.

Deterministic: a system message, tool definitions, a first user message and then
assistant tool calls with tool results of 2 to 20 KB, as a coding runtime sends
them (the whole history again on each request).
"""

import json
import random

TOOLS = [
    {"type": "function", "function": {"name": name, "description": name * 10,
                                      "parameters": {"type": "object", "properties": {}}}}
    for name in ("read", "bash", "grep", "edit")
]


def result_text(number, rng):
    size = rng.randint(2000, 20000)
    line = "line %d of tool output: value=%d path=src/module_%d.py\n" % (number, number * 7, number % 9)
    return (line * (size // len(line) + 1))[:size]


def messages(count, seed=11):
    """The conversation after ``count`` tool round trips (a prefix of the same one)."""
    rng = random.Random(seed)
    rows = [
        {"role": "system", "content": "You are a coding agent. " * 40},
        {"role": "user", "content": "Fix the failing test in the repo."},
    ]
    for number in range(count):
        text = result_text(number, rng)
        rows.append({"role": "assistant", "content": None, "tool_calls": [
            {"id": "call_%d" % number, "type": "function",
             "function": {"name": "read",
                          "arguments": json.dumps({"filePath": "src/module_%d.py" % (number % 9)})}}]})
        rows.append({"role": "tool", "tool_call_id": "call_%d" % number, "content": text})
    return rows


def body(count, seed=11):
    return json.dumps({"model": "m", "messages": messages(count, seed), "tools": TOOLS,
                       "stream": False}, separators=(",", ":"), ensure_ascii=False).encode()
