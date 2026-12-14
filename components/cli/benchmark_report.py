"""What a benchmark run reports: tool-call counts from the runtime's events, the
totals, the markdown for the terminal and the JSON for `--json` and the handlers."""

import json
import os
import re
import tempfile
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

if __package__:
    from . import provider_charge
else:
    import provider_charge

REPORT_FORMAT = 1
CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def plain(value, limit=80):
    """Text from outside as one safe line: no control characters, cut."""
    return CONTROL.sub(" ", str(value))[:limit].strip()


def dollars(value):
    amount = Decimal(value)
    places = Decimal("0.01") if amount >= 1 else Decimal("0.0001")
    return "$" + format(amount.quantize(places, rounding=ROUND_HALF_UP), "f")


def tool_counts(stdout):
    """``(tool calls, failed tool calls)`` from the runtime's JSON event lines.

    A tool call is an event whose part is a tool part in a finished state; it
    failed when that state is an error. A call seen twice (running, then done)
    counts once, by its call id, with its last state. Lines that are not events
    are ignored.
    """
    by_id, anonymous = {}, []
    for line in stdout.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        part = event.get("part") if isinstance(event.get("part"), dict) else event
        if event.get("type") not in ("tool_use", "tool") and part.get("type") != "tool":
            continue
        state = part.get("state")
        status = state.get("status") if isinstance(state, dict) else state
        if status not in ("completed", "error"):
            continue
        identifier = part.get("callID") or part.get("id")
        if isinstance(identifier, str) and identifier:
            by_id[identifier] = status
        else:
            anonymous.append(status)
    states = list(by_id.values()) + anonymous
    return len(states), sum(1 for s in states if s == "error")


def keeplane_version():
    try:
        from importlib import metadata
        return metadata.version("keeplane-cli")
    except Exception:  # noqa: BLE001 - a source checkout is not installed
        pass
    try:
        text = (Path(__file__).resolve().parents[2] / "pyproject.toml").read_text()
        found = re.search(r'^version = "([^"]+)"', text, re.MULTILINE)
        return found.group(1) if found else "unknown"
    except OSError:
        return "unknown"


def start(suite, options, planned):
    return {
        "format": REPORT_FORMAT,
        "keeplane_version": keeplane_version(),
        "model": options.model,
        "provider_model": None,
        "pair": options.pair,
        "suite": {"id": suite.id, "title": suite.title, "version": suite.version,
                  "hash": suite.hash},
        "planned_tasks": planned,
        "unpriced": bool(options.unpriced),
        "limit_usd": None,
        "token_limit": None,
        "expected_cost_usd": None,
        "stopped": None,
        "tasks": [],
        "totals": {},
    }


def roles_of(delta, roles):
    """Per role (``executor``, ``advisor``) the tokens and real cost of a task's usage.

    ``delta`` is the usage change per model; a role that made no request is absent.
    """
    found = {}
    for model, change in (delta or {}).items():
        role = roles.get(model)
        if role is None:
            continue
        cost = change.get("cost")
        ok = change.get("status") == "estimate" and cost is not None
        found[role] = {"model": model, "input_tokens": change["input"],
                       "output_tokens": change["output"],
                       "cost_usd": str(cost) if ok else None}
    return found


def cost_by_role(rows):
    """``{"executor": cost or None, "advisor": ...}`` over the tasks; None when any is unknown."""
    totals = {}
    for role in ("executor", "advisor"):
        parts = [r.get("roles", {}).get(role) for r in rows]
        parts = [p for p in parts if p is not None]
        costs = [p["cost_usd"] for p in parts]
        totals[role] = (str(sum((Decimal(c) for c in costs), Decimal(0)))
                        if costs and all(c is not None for c in costs) else None)
    return totals


def charge_totals(rows):
    """``(total, by model)``: the provider's charge over the tasks and, per model, Keeplane's
    cost beside it (ADR 035 section 9). A figure is None when any task lacks it."""
    found = [provider_charge.amount(r.get("provider_charge_usd")) for r in rows]
    total = (sum(found, Decimal(0))
             if rows and all(c is not None for c in found) else None)
    models = {}
    for r in rows:
        ours, theirs = r.get("cost_by_model") or {}, r.get("provider_charge_by_model") or {}
        for name in set(ours) | set(theirs):
            entry = models.setdefault(name, {"keeplane_usd": Decimal(0),
                                             "provider_usd": Decimal(0)})
            for key, source in (("keeplane_usd", ours), ("provider_usd", theirs)):
                if entry[key] is not None:
                    entry[key] = entry[key] + Decimal(source[name]) if name in source else None
    return total, {m: {k: None if v is None else str(v) for k, v in e.items()}
                   for m, e in models.items()}


def charge_flags(by_model):
    """The flag lines for the models whose two totals differ too much."""
    lines = []
    for name in sorted(by_model):
        line = provider_charge.flag(name, by_model[name]["keeplane_usd"],
                                    by_model[name]["provider_usd"])
        if line:
            lines.append(line)
    return lines


def finish(report, stopped):
    """Fill in the totals from the tasks so far (a partial run is a valid report)."""
    rows = report["tasks"]
    finished = sum(1 for r in rows if r["finished"])
    calls = sum(r["tool_calls"] for r in rows)
    failed = sum(r["failed_tool_calls"] for r in rows)
    costs = [r["cost_usd"] for r in rows]
    known = bool(rows) and all(c is not None for c in costs)
    total = sum((Decimal(c) for c in costs if c is not None), Decimal(0))
    tokens = {name: sum(r[name] or 0 for r in rows)
              for name in ("input_tokens", "cache_write_tokens", "cache_read_tokens",
                           "output_tokens")}
    report["stopped"] = stopped
    charge, by_model = charge_totals(rows)
    report["totals"] = {
        "provider_charge_usd": None if charge is None else str(charge),
        "by_model": by_model,
        "charge_flags": charge_flags(by_model),
        "tasks": len(rows),
        "finished": finished,
        "cost_usd": str(total) if known else None,
        "cost_per_finished_usd": str(total / finished) if known and finished else None,
        "seconds": round(sum(r["seconds"] or 0 for r in rows), 1),
        "tool_calls": calls,
        "failed_tool_calls": failed,
        "failed_share": round(failed / calls, 3) if calls else None,
        **tokens,
    }
    if report.get("executor_model"):
        report["totals"]["cost_by_role"] = cost_by_role(rows)


def write_json(path, report):
    """Write the report atomically; a failure is the caller's OSError."""
    target = Path(path)
    handle, name = tempfile.mkstemp(prefix=".benchmark-", dir=str(target.parent))
    try:
        with os.fdopen(handle, "w") as stream:
            stream.write(json.dumps(report, indent=2) + "\n")
        os.replace(name, str(target))
    except BaseException:
        try:
            os.unlink(name)
        except OSError:
            pass
        raise


def count(value):
    return "n/a" if value is None else format(value, ",")


def markdown(report):
    totals, suite = report["totals"], report["suite"]
    lines = ["# Benchmark: %s on %s" % (plain(suite["id"]), plain(report["model"])), ""]
    lines.append("- Model: %s" % plain(report["model"]))
    if report.get("provider_model"):
        lines.append("- Provider model name: %s" % plain(report["provider_model"]))
    if report.get("executor_model"):
        lines.append("- Pair: %s (executor %s, advisor %s)" % (
            plain(report["pair"]), plain(report["executor_model"]),
            plain(report["advisor_model"])))
        if report.get("note"):
            lines.append("- Note: " + plain(report["note"]))
    lines.append("- Suite: %s, version %s, hash %s"
                 % (plain(suite["id"]), plain(suite["version"]), suite["hash"][:12]))
    lines.append("- Keeplane version: %s" % plain(report["keeplane_version"]))
    lines += ["", "| Task | Finished | Score | Seconds | Input tokens | Output tokens "
              "| Cost | Provider charge | Tool calls | Failed |",
              "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for r in report["tasks"]:
        if r["kind"] == "change":
            score = "F1 %.2f" % (r["score"] or 0)
        elif r["passed"] is not None:
            score = "%d/%d" % (r["passed"], r["total"])
        else:
            score = "n/a"
        cost = dollars(r["cost_usd"]) if r["cost_usd"] is not None else (r["cost_note"] or "n/a")
        charged = provider_charge.amount(r.get("provider_charge_usd"))
        lines.append("| %s | %s | %s | %s | %s | %s | %s | %s | %d | %d |" % (
            plain(r["task"]), "yes" if r["finished"] else "no", score, r["seconds"],
            count(r["input_tokens"]), count(r["output_tokens"]), cost,
            "n/a" if charged is None else dollars(charged),
            r["tool_calls"], r["failed_tool_calls"]))
    if totals.get("tasks") is None:
        return "\n".join(lines) + "\n"
    if totals["cost_usd"] is None:
        cost = "no cost figures" if report["unpriced"] else "cost not known"
    elif not totals["finished"]:
        cost = "%s in all, none finished" % dollars(totals["cost_usd"])
    else:
        cost = "%s in all, %s per finished task" % (
            dollars(totals["cost_usd"]), dollars(totals["cost_per_finished_usd"]))
    share = ("none made" if totals["failed_share"] is None
             else "%d%% (%d of %d)" % (round(100 * totals["failed_share"]),
                                       totals["failed_tool_calls"], totals["tool_calls"]))
    lines += ["", "Finished: %d of %d tasks." % (totals["finished"], report["planned_tasks"]),
              "Real cost: %s." % cost,
              *(["Real cost by role: executor %s, advisor %s." % tuple(
                  dollars(totals["cost_by_role"][r]) if totals["cost_by_role"][r] is not None
                  else "not known" for r in ("executor", "advisor"))]
                if totals.get("cost_by_role") else []),
              *(["Provider charge: %s (the provider's own figure; Keeplane's cost is an "
                 "estimate)." % dollars(totals["provider_charge_usd"])]
                if totals.get("provider_charge_usd") is not None else []),
              *totals.get("charge_flags", []),
              "Total time: %s s." % totals["seconds"],
              "Failed tool calls: %s." % share]
    if report["stopped"]:
        lines += ["", plain(report["stopped"], 300)]
    return "\n".join(lines) + "\n"
