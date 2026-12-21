"""What a benchmark run reports: tool-call counts from the runtime's events, the
totals, the markdown for the terminal and the JSON for `--json` and the handlers."""

import json
import os
import re
import tempfile
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

if __package__:
    from . import cost_ledger, key_movement, provider_charge
    from . import cost_figures
else:
    import cost_ledger
    import key_movement
    import provider_charge
    import cost_figures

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
    cost beside it (ADR 035 section 9).

    ``total`` is the whole figure, None unless every counted request of every task carried a
    charge. Each model's entry has Keeplane's estimate, the provider's charge as a floor with
    how many of the counted requests carried one, and ``provider_usd``, the whole figure or
    None.
    """
    models = {}
    for r in rows:
        ours = r.get("cost_by_model") or {}
        detail = r.get("charge_detail") or {}
        for name in set(ours) | set(detail):
            entry = models.setdefault(name, {
                "keeplane": Decimal(0), "floor": Decimal(0), "charged": 0, "requests": 0})
            entry["keeplane"] = (
                None if entry["keeplane"] is None or name not in ours
                else entry["keeplane"] + Decimal(ours[name]))
            row = detail.get(name) or {}
            if row.get("floor_usd") is not None:
                entry["floor"] += Decimal(row["floor_usd"])
            entry["charged"] += row.get("charged", 0)
            entry["requests"] += row.get("requests", 0)
    by_model = {}
    for name, e in models.items():
        whole = e["requests"] > 0 and e["charged"] >= e["requests"]
        by_model[name] = {
            "keeplane_usd": None if e["keeplane"] is None else str(e["keeplane"]),
            "provider_floor_usd": str(e["floor"]) if e["charged"] else None,
            "provider_usd": str(e["floor"]) if whole else None,
            "charged_requests": e["charged"],
            "requests": e["requests"],
        }
    found = [provider_charge.amount(r.get("provider_charge_usd")) for r in rows]
    total = (sum(found, Decimal(0))
             if rows and all(c is not None for c in found) else None)
    return total, by_model


def whole_count(value):
    return type(value) is int and value >= 0


def row_sums(estimate, floor, charged, requests):
    """One task's (or one task's model's) sums when every figure is known, else None.

    Known means: both counts are whole numbers, the charges cover as many requests as are
    said to carry one, and the requests are priced, either by an estimate or by a charge on
    each of them. A missing count is never read as 0.
    """
    if not (whole_count(charged) and whole_count(requests)) or charged > requests:
        return None
    ours, theirs = provider_charge.amount(estimate), provider_charge.amount(floor)
    if ours and not requests:  # an estimate that stands for no request is not a figure
        return None
    if charged and theirs is None:
        return None
    if ours is None and not (requests > 0 and charged == requests):
        return None
    return ours, theirs, charged, requests


def record_of_rows(parts):
    """The ledger's cost of record over the ``row_sums`` of every row, or None.

    None when there is no row, when any row is not fully known, and when any error occurs:
    a malformed stored value never stops a report.
    """
    try:
        if not parts or any(p is None for p in parts):
            return None
        paid, requests = sum(p[2] for p in parts), sum(p[3] for p in parts)
        estimate = (sum((p[0] for p in parts), Decimal(0))
                    if all(p[0] is not None for p in parts) else None)
        if estimate is None and paid != requests:
            return None
        floors = [p[1] for p in parts if p[1] is not None]
        return cost_ledger.from_totals(
            estimate, sum(floors, Decimal(0)) if paid else None, paid, requests)
    except Exception:  # noqa: BLE001 - a bad stored value gives no figure, not a crash
        return None


def task_sums(r):
    # A task that sent more requests than its counted ones (a model whose requests all went
    # unanswered is not in the counts) is not fully known. An older row has no such key.
    if "sent_requests" in r and (not whole_count(r["sent_requests"])
                                 or r["sent_requests"] != r.get("counted_requests")):
        return None
    return row_sums(r.get("cost_usd"), r.get("provider_charge_floor_usd"),
                    r.get("provider_charge_requests"), r.get("counted_requests"))


def model_sums(r, name):
    """A task's sums for one model; None when the task is not fully known, and "skip" when it
    did not use the model."""
    if task_sums(r) is None:
        return None
    ours, detail = (r.get("cost_by_model") or {}), (r.get("charge_detail") or {})
    if name not in ours and name not in detail:
        return "skip"
    row = detail.get(name)
    if not isinstance(row, dict):
        return None
    return row_sums(ours.get(name), row.get("floor_usd"), row.get("charged"), row.get("requests"))


def record_of_tasks(rows):
    try:
        return record_of_rows([task_sums(r) for r in rows])
    except Exception:  # noqa: BLE001
        return None


def key_senders(report):
    """The senders of a benchmark run for ``key_movement.compare``: each model that sent
    requests, with the cost of record from the tasks' stored sums and its own start and end
    readings from the run's key block. A run whose tasks are not all fully known has an
    unknown sender, so it is never compared."""
    try:
        rows = report.get("tasks") or []
        block = report.get("key_usage")
        models = block.get("by_model") if isinstance(block, dict) else None
        models = models if isinstance(models, dict) else {}
        costs = records_by_model(rows)
        senders = []
        for name in sorted(costs):
            found = costs[name]
            counts = [(r.get("charge_detail") or {}).get(name) for r in rows]
            counts = [c.get("requests") if isinstance(c, dict) else None for c in counts
                      if c is not None]
            requests = sum(counts) if all(whole_count(c) for c in counts) else None
            read = models.get(name)
            start, end = ({}, {}) if not isinstance(read, dict) else (
                key_movement.readings_of(read.get("start")),
                key_movement.readings_of(read.get("end")))
            senders.append(key_movement.Sender(
                "the model %s" % plain(name),
                None if found is None else found.record_usd, requests, start, end))
        if rows and (not senders or any(task_sums(r) is None for r in rows)):
            senders.append(key_movement.Sender("the run's requests", None, None, {}, {}))
        return senders
    except Exception:  # noqa: BLE001 - nothing is compared from what cannot be read
        return [key_movement.Sender("the run's requests", None, None, {}, {})]


def key_comparison(report):
    """The key's movement against this run's requests: the one ``key_movement.compare``."""
    return key_movement.compare(key_senders(report))


def records_by_model(rows):
    """``{model: Cost or None}`` over the tasks; a task that is not fully known leaves every
    model not known."""
    try:
        names = {name for r in rows for name in
                 set(r.get("cost_by_model") or {}) | set(r.get("charge_detail") or {})}
    except Exception:  # noqa: BLE001
        return {}
    found = {}
    for name in names:
        try:
            parts = [model_sums(r, name) for r in rows]
            found[name] = record_of_rows([p for p in parts if p != "skip"])
        except Exception:  # noqa: BLE001
            found[name] = None
    return found


def task_requests(r):
    """Every request a task sent, or None when that is not known: the requests the usage
    reading sent over all models, else the counted ones (an older row has no such key)."""
    counted = r.get("counted_requests")
    if not cost_figures.whole(counted):
        return None
    if "sent_requests" in r:
        sent = r["sent_requests"]
        return sent if cost_figures.whole(sent) and sent >= counted else None
    return counted


def task_cost(r, date=None):
    """The ``cost`` object of one task, from the sums its row holds."""
    try:
        return cost_figures.figures(
            r.get("cost_usd"), r.get("provider_charge_floor_usd"),
            r.get("provider_charge_requests"), task_requests(r), date)
    except Exception:  # noqa: BLE001 - a bad stored value is no figure, never a crash
        return cost_figures.figures(None, None, None, None, date)


def model_costs(rows, by_model, date=None):
    """``{model: cost object}``: a model's estimate and confirmed charges over the tasks.
    Not known for any model when a task's own request count is not known."""
    if any(task_requests(r) is None for r in rows):
        return {name: cost_figures.figures(None, None, None, None, date) for name in by_model}
    out = {}
    for name, e in by_model.items():
        try:
            out[name] = cost_figures.figures(
                e.get("keeplane_usd"), e.get("provider_floor_usd"), e.get("charged_requests"),
                e.get("requests"), date)
        except Exception:  # noqa: BLE001
            out[name] = cost_figures.figures(None, None, None, None, date)
    return out


def models_costs(rows):
    """``({model: Cost-less sums}, {model: cost object})`` over the tasks, or two empty
    mappings when a stored value cannot be summed: a bad stored value never stops a report."""
    try:
        by_model = charge_totals(rows)[1]
        return by_model, model_costs(rows, by_model)
    except Exception:  # noqa: BLE001
        return {}, {}


def price_dates(rows, report=None):
    """The price list dates the tasks recorded (a report of the same run has them in its rows)."""
    found = {cost_figures.date_text(r.get("price_list_date")) for r in rows
             if isinstance(r, dict)}
    return sorted(d for d in found if d)


def charge_summary(rows):
    """``(floor, charged, counted)`` over the tasks: the charges recorded and the requests."""
    floors = [provider_charge.amount(r.get("provider_charge_floor_usd")) for r in rows]
    known = [f for f in floors if f is not None]
    return (sum(known, Decimal(0)) if known else None,
            sum(r.get("provider_charge_requests") or 0 for r in rows),
            sum(r.get("counted_requests") or 0 for r in rows))


def finish(report, stopped):
    """Fill in the totals from the tasks so far (a partial run is a valid report)."""
    rows = report["tasks"]
    refused = sum(1 for r in rows if r.get("not_run"))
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
        "provider_charge_floor_usd": None if charge_summary(rows)[0] is None
        else str(charge_summary(rows)[0]),
        "provider_charge_requests": charge_summary(rows)[1],
        "counted_requests": charge_summary(rows)[2],
        "by_model": by_model,
        "tasks": len(rows),
        # Tasks the provider (or Keeplane) refused, and those never started after that.
        "not_run": refused + len(report.get("not_started") or []),
        "cost_capped": sum(1 for r in rows if r.get("cost_capped_usd")),
        "ran": len(rows) - refused,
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
    # The two figures of a cost, apart: every task, every model and the whole run.
    dates = price_dates(rows)
    date = dates[0] if len(dates) == 1 else None
    report["price_list_date"] = date
    for r in rows:
        r["cost"] = task_cost(r, r.get("price_list_date"))
    report["totals"]["cost"] = cost_figures.combine([r["cost"] for r in rows], date)
    for name, figures in model_costs(rows, by_model, date).items():
        report["totals"]["by_model"][name]["cost"] = figures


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


def confirmed_lines(report):
    """The Confirmed line of the run, then each model's two figures when there are several."""
    rows = report["tasks"]
    total = cost_figures.combine([task_cost(r) for r in rows])
    lines = ["Confirmed: %s." % cost_figures.confirmed_text(total, dollars)]
    by_model, costs = models_costs(rows)
    try:
        if len(costs) > 1:
            for name in sorted(costs):
                e = by_model[name]
                ours = "n/a" if e.get("keeplane_usd") is None else dollars(e["keeplane_usd"])
                lines.append("- %s: Estimate %s, Confirmed %s." % (
                    plain(name), ours, cost_figures.confirmed_text(costs[name], dollars)))
    except Exception:  # noqa: BLE001 - a bad stored value leaves out the per-model lines
        lines = lines[:1]
    return lines


def lines_under_table(report):
    """The two lines under the tables: what the Estimate rests on, and where a model's
    Confirmed figure differs from the estimate of the same requests."""
    rows = report["tasks"]
    dates = price_dates(rows)
    if not dates and cost_figures.date_text(report.get("price_list_date")):
        dates = [report["price_list_date"]]
    lines = [cost_figures.price_line(dates)]
    _, costs = models_costs(rows)
    try:
        for name in sorted(costs):
            line = cost_figures.difference_line(plain(name), costs[name], dollars)
            if line:
                lines.append(line)
    except Exception:  # noqa: BLE001
        lines = lines[:1]
    return lines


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
              "| Estimate | Confirmed | Tool calls | Failed |",
              "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for r in report["tasks"]:
        if r["kind"] == "change":
            score = "F1 %.2f" % (r["score"] or 0)
        elif r["passed"] is not None:
            score = "%d/%d" % (r["passed"], r["total"])
        else:
            score = "n/a"
        cost = dollars(r["cost_usd"]) if r["cost_usd"] is not None else (r["cost_note"] or "n/a")
        lines.append("| %s | %s | %s | %s | %s | %s | %s | %s | %d | %d |" % (
            plain(r["task"]), "not run" if r.get("not_run") else "yes" if r["finished"]
            else "no (cost cap)" if r.get("cost_capped_usd") else "no",
            score, r["seconds"],
            count(r["input_tokens"]), count(r["output_tokens"]), cost,
            cost_figures.confirmed_text(task_cost(r), dollars),
            r["tool_calls"], r["failed_tool_calls"]))
    lines += ["", *lines_under_table(report)]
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
    if totals.get("not_run"):
        reason = next((r["not_run"] for r in report["tasks"] if r.get("not_run")),
                      (report.get("not_started") or [{}])[0].get("not_run", ""))
        finished_line = "Finished: %d of %d tasks that ran; %d not run: %s." % (
            totals["finished"], totals["ran"], totals["not_run"], plain(reason, 80))
    else:
        finished_line = "Finished: %d of %d tasks." % (totals["finished"], report["planned_tasks"])
    capped = [r for r in report["tasks"] if r.get("cost_capped_usd")]
    lines += ["", finished_line,
              *["Task %s was stopped at its cost cap of %s%s." % (
                  plain(r["task"]), dollars(r["cost_capped_usd"]),
                  "" if not r["finished"] else ", and its work passed" if r["kind"] == "tests"
                  else ", and its work scored as finished") for r in capped],
              "Estimate: %s." % cost,
              *(["Estimate by role: executor %s, advisor %s." % tuple(
                  dollars(totals["cost_by_role"][r]) if totals["cost_by_role"][r] is not None
                  else "not known" for r in ("executor", "advisor"))]
                if totals.get("cost_by_role") else []),
              *confirmed_lines(report),
              *key_movement.lines(report.get("key_usage"), key_comparison(report), dollars),
              "Total time: %s s." % totals["seconds"],
              "Failed tool calls: %s." % share]
    if report["stopped"]:
        lines += ["", plain(report["stopped"], 300)]
    return "\n".join(lines) + "\n"
