"""Measure several models with ``keeplane benchmark run``.

The helpers behind ``.github/workflows/benchmark.yml``. Four commands:

    python3 -m tests.real_tasks.measure plan  ...   check the inputs, read each
        provider model's rates, write the plan (no key is read; it needs no secret)
    python3 -m tests.real_tasks.measure usage ...   the provider key's usage, numbers only
    python3 -m tests.real_tasks.measure run   ...   run the plan, one model after
        another, inside the spending limits
    python3 -m tests.real_tasks.measure price-list ... a one-model price list for
        the knowledge base backtest

A key is never in an argument or in the environment of a child: ``usage`` reads a
private header file, and setup reads key files (see ``live_setup.py``). Messages
name the kind of failure, never an exception's text, a token or a key.
"""

import argparse
import json
import re
import shlex
import subprocess
import sys
from datetime import datetime, timezone
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import urlparse
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from components.cli import provider_charge
from tests.real_tasks import run as task_run
from tests.real_tasks.collect import slug

# A Keeplane model id on a connection (the server's own rule), the provider's
# model name (may hold "/" and ":"; never braces, which the runtime would expand).
MODEL_ID = re.compile(r"[a-z0-9][a-z0-9.-]{0,62}")
PROVIDER_MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}")
TASK_ID = re.compile(r"[a-z0-9-]{1,63}")
SUITES = Path(__file__).resolve().parents[2] / "components" / "cli" / "benchmark_suites"
PROVIDERS = ("openrouter", "anthropic")
MAX_MODELS = 8
DEFAULT_PER_MODEL = Decimal(2)
MAX_PER_MODEL = Decimal(5)
DEFAULT_TOTAL = Decimal(6)
MAX_TOTAL = Decimal(15)
RATE_SOURCE = "openrouter /models"
TOO_FEW = "Five tasks are too few to judge."
CENT = Decimal("0.0001")
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"


class Refused(Exception):
    """An input or a listing that can't be used; the text is safe to print."""


# ---------------------------------------------------------------- the inputs


def parse_models(text):
    """``[(id, provider, provider_model)]`` from ``id=provider:model id=...``."""
    tokens = (text or "").split()
    if not tokens:
        raise Refused("models is empty: give id=provider:model, separated by spaces")
    if len(tokens) > MAX_MODELS:
        raise Refused(f"At most {MAX_MODELS} models in one run")
    models, seen = [], set()
    for token in tokens:
        name, equals, rest = token.partition("=")
        provider, colon, provider_model = rest.partition(":")
        if not equals or not colon:
            raise Refused(
                "Each model is id=provider:model, for example "
                "ergo=openrouter:amazon/ergo-1.0"
            )
        if not MODEL_ID.fullmatch(name):
            raise Refused(
                "A Keeplane model id is lowercase letters, numbers, dots and "
                "dashes, starting with a letter or number (up to 63)"
            )
        if provider not in PROVIDERS:
            raise Refused("The provider is openrouter or anthropic")
        if not PROVIDER_MODEL.fullmatch(provider_model):
            raise Refused(
                "A provider model name uses letters, numbers and . _ : / - only"
            )
        if provider == "anthropic" and provider_model != name:
            raise Refused(
                "An anthropic model uses its own name as its id: "
                "claude-haiku-4-5=anthropic:claude-haiku-4-5"
            )
        if name in seen:
            raise Refused("A model id is used twice")
        seen.add(name)
        models.append((name, provider, provider_model))
    listed = [m for _, p, m in models if p == "openrouter"]
    if len(set(listed)) != len(listed):
        raise Refused("A provider model is listed twice")
    return models


def suite_task_ids(suite, folder=SUITES):
    """The task ids of a suite, read from its own task folders."""
    if not re.fullmatch(r"[a-z0-9-]{1,63}", suite or ""):
        raise Refused("There is no suite with that name")
    tasks = Path(folder) / suite / "tasks"
    if not tasks.is_dir():
        raise Refused("There is no suite called " + suite)
    return sorted(p.name for p in tasks.iterdir() if (p / "task.json").is_file())


def parse_tasks(text, known):
    """The chosen task ids, in the order given; empty means all (an empty list).

    Ids are separated by commas or spaces. Each uses lowercase letters, digits and
    dashes only, none twice, at most the suite's number of tasks, and each is one of
    the suite's tasks. A refusal names an id only after it passed the character check.
    """
    tokens = [t for t in re.split(r"[,\s]+", text or "") if t]
    for token in tokens:
        if not TASK_ID.fullmatch(token):
            raise Refused(
                "A task id is lowercase letters, numbers and dashes only; "
                "give them separated by commas or spaces"
            )
    if len(set(tokens)) != len(tokens):
        raise Refused("A task id is given twice")
    if len(tokens) > len(known):
        raise Refused(f"The suite has {len(known)} tasks; at most that many ids")
    for token in tokens:
        if token not in known:
            raise Refused("The suite has no task called " + token)
    return tokens


def parse_limit(text, default, most, name):
    """A dollar limit above 0 and at most ``most``; empty means ``default``."""
    text = (text or "").strip()
    if not text:
        return default
    try:
        value = Decimal(text)
    except InvalidOperation:
        raise Refused(f"{name} is a number of US dollars") from None
    if not value.is_finite() or not 0 < value <= most:
        raise Refused(f"{name} is more than 0 and at most {most}")
    return value


# --------------------------------------------------------------- the rates


def per_million(value):
    """Dollars per million tokens from a per-token price text, or None when absent."""
    if value is None or value == "":
        return None
    try:
        number = Decimal(str(value)) * 1_000_000
    except InvalidOperation:
        raise Refused("A price in the provider's list is not a number") from None
    if not number.is_finite() or number < 0:
        raise Refused("A price in the provider's list is not a plain price")
    return number.quantize(CENT, rounding=ROUND_HALF_UP)


def rates_for(listing, provider_model, today):
    """The model's rates as the connection route takes them, from ``/models``.

    Input, output and cache read (and cache write when the list has it), in US
    dollars per million tokens. A ``:free`` model the list does not show is priced
    at 0. Any other model the list does not show, or shows without a prompt and
    completion price, is refused: its cost could not be worked out.
    """
    entry = next(
        (
            row
            for row in listing
            if isinstance(row, dict) and row.get("id") == provider_model
        ),
        None,
    )
    pricing = entry.get("pricing") if isinstance(entry, dict) else None
    if not isinstance(pricing, dict):
        if provider_model.endswith(":free"):
            pricing = {"prompt": "0", "completion": "0"}
        else:
            raise Refused("The provider's list has no price for " + provider_model)
    if pricing.get("overrides"):
        raise Refused(
            "The provider's price for "
            + provider_model
            + " depends on prompt length; one rate can't price it"
        )
    rates = {
        "input": per_million(pricing.get("prompt")),
        "output": per_million(pricing.get("completion")),
    }
    if rates["input"] is None or rates["output"] is None:
        raise Refused(
            "The provider's list has no prompt and completion price for "
            + provider_model
        )
    rates["cache_read"] = per_million(pricing.get("input_cache_read"))
    rates["cache_write"] = per_million(pricing.get("input_cache_write"))
    body = {
        name: format(value, "f") for name, value in rates.items() if value is not None
    }
    body["date"] = today
    body["source"] = RATE_SOURCE
    return body


def check_https(url):
    parts = urlparse(url)
    if (
        parts.scheme != "https"
        or not parts.hostname
        or parts.username
        or parts.password
        or parts.query
        or parts.fragment
        or "{" in url
    ):
        raise Refused(
            "The provider's address must be https:// with no user, query or fragment"
        )
    return url.rstrip("/")


class NoRedirects(HTTPRedirectHandler):
    """Refuse every redirect: a header with the key must go to one host only."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise HTTPError(req.full_url, code, "redirect refused", headers, fp)


def fetch_json(url, header_file=None, timeout=60):
    """GET a JSON document over https; the header file (if any) holds the one
    ``Authorization`` line. A redirect is refused, so the key never goes to
    another address. Failures say the kind, never the text."""
    check_https(url)
    headers = {"Accept": "application/json"}
    if header_file:
        line = Path(header_file).read_text().strip()
        name, _, value = line.partition(":")
        headers[name.strip()] = value.strip()
    try:
        opener = build_opener(NoRedirects)
        with opener.open(Request(url, headers=headers), timeout=timeout) as answer:
            return json.loads(answer.read().decode("utf-8"))
    except Exception as error:  # noqa: BLE001 - say the kind only
        raise Refused(
            f"Could not read {urlparse(url).path or '/'} ({type(error).__name__})"
        ) from None


# ------------------------------------------------------------------ the plan


def build_plan(
    models_text,
    per_model_text,
    total_text,
    listing,
    today,
    tasks_text="",
    known_tasks=(),
    per_task_text="",
):
    """The checked plan: models with rates, the tasks and the two limits."""
    models = parse_models(models_text)
    tasks = parse_tasks(tasks_text, list(known_tasks))
    per_model = parse_limit(
        per_model_text, DEFAULT_PER_MODEL, MAX_PER_MODEL, "max_usd_per_model"
    )
    total = parse_limit(total_text, DEFAULT_TOTAL, MAX_TOTAL, "max_total_usd")
    # Optional: empty means no cap of a task's own (each task is still held to what is left
    # of the model's limit, which is itself held to what is left of the run's).
    per_task = parse_limit(per_task_text, None, per_model, "max_usd_per_task")
    rows = []
    for name, provider, provider_model in models:
        rates = (
            rates_for(listing, provider_model, today)
            if provider == "openrouter"
            else None
        )
        rows.append(
            {
                "id": name,
                "provider": provider,
                "provider_model": provider_model,
                "rates": rates,
            }
        )
    return {
        "models": rows,
        "tasks": tasks,
        "partial": bool(tasks) and len(tasks) < len(known_tasks),
        "max_usd_per_model": format(per_model, "f"),
        "max_total_usd": format(total, "f"),
        "max_usd_per_task": None if per_task is None else format(per_task, "f"),
    }


def plan_command(options):
    models = parse_models(options.models)
    known = suite_task_ids(options.suite) if (options.tasks or "").strip() else []
    listing = []
    if any(p == "openrouter" for _, p, _ in models):
        base = check_https(options.base_url)
        document = fetch_json(base + "/models")
        listing = document.get("data") if isinstance(document, dict) else None
        if not isinstance(listing, list):
            raise Refused("The provider's list of models is not in the expected form")
    plan = build_plan(
        options.models,
        options.max_usd_per_model,
        options.max_total_usd,
        listing,
        datetime.now(timezone.utc).date().isoformat(),
        options.tasks,
        known,
        options.max_usd_per_task,
    )
    needs = {p for _, p, _ in models}
    for provider, path in (
        ("openrouter", options.openrouter_key_file),
        ("anthropic", options.anthropic_key_file),
    ):
        if options.skip_key_check:
            break
        if provider in needs and not (path and Path(path).is_file()):
            raise Refused(
                {
                    "openrouter": "A model on openrouter needs the "
                    "LIVE_OPENAI_COMPATIBLE_API_KEY secret",
                    "anthropic": "A model on anthropic needs the "
                    "LIVE_ANTHROPIC_API_KEY secret",
                }[provider]
            )
    out = Path(options.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "plan.json").write_text(json.dumps(plan, indent=2) + "\n")
    connection = [
        {"name": m["id"], "model": m["provider_model"], "rates": m["rates"]}
        for m in plan["models"]
        if m["provider"] == "openrouter"
    ]
    (out / "connection-models.json").write_text(json.dumps(connection, indent=2) + "\n")
    anthropic = [m["id"] for m in plan["models"] if m["provider"] == "anthropic"]
    lines = [
        "anthropic_args=" + " ".join("--model " + name for name in anthropic),
        "has_connection=" + ("true" if connection else "false"),
        "has_anthropic=" + ("true" if anthropic else "false"),
        "tasks=" + ",".join(plan["tasks"]),
    ]
    if options.github_output:
        with open(options.github_output, "a") as stream:
            stream.write("\n".join(lines) + "\n")
    summary = [
        "## Benchmark plan",
        "",
        f"- Models: {len(plan['models'])}; limit per model ${plan['max_usd_per_model']}, "
        f"limit for the run ${plan['max_total_usd']}"
        + (
            f"; no task may cost more than ${plan['max_usd_per_task']}."
            if plan.get("max_usd_per_task")
            else "."
        )
        + " Each task is also stopped at what is left of the model's limit and of the run's.",
    ]
    summary.append(
        "- Tasks: only " + ", ".join(plan["tasks"]) + "."
        if plan["tasks"]
        else "- Tasks: all of the suite."
    )
    for m in plan["models"]:
        if m["rates"]:
            r = m["rates"]
            summary.append(
                f"- {m['id']} on {m['provider_model']}: input ${r['input']}, output "
                f"${r['output']}, cache read ${r.get('cache_read', 'none')} per million tokens "
                f"({r['source']}, {r['date']})."
            )
        else:
            summary.append(f"- {m['id']} on anthropic: the shipped price list.")
    print("\n".join(summary))
    return 0


# ------------------------------------------------------------ the key's usage


def usage_numbers(document):
    """Only the numbers of a ``/key`` answer."""
    data = document.get("data") if isinstance(document, dict) else None
    data = data if isinstance(data, dict) else {}
    out = {}
    for name in ("usage", "limit"):
        value = data.get(name)
        out[name] = (
            value
            if isinstance(value, (int, float)) and not isinstance(value, bool)
            else None
        )
    return out


def usage_command(options):
    numbers = usage_numbers(
        fetch_json(check_https(options.base_url) + "/key", options.header_file)
    )
    Path(options.out).write_text(json.dumps(numbers) + "\n")
    print("key usage recorded")
    return 0


def charge_total(results_dir):
    """The provider charges the benchmark reports in a folder record (ADR 035 section 9).

    ``provider_charge_usd`` is the sum of the charges recorded (a floor when ``complete`` is
    false), ``charged`` of ``requests`` the counted requests that carried one; ``without``
    counts the reports with none (a model on another provider's key). Numbers only.
    """
    total, found, without, charged, requests, complete = Decimal(0), 0, 0, 0, 0, True
    for path in sorted(Path(results_dir).glob("*.json")):
        try:
            report = json.loads(path.read_text())
            totals = report["totals"]
            if report.get("format") != 1 or "suite" not in report:
                continue
            floor = totals.get("provider_charge_floor_usd")
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
        found += 1
        try:
            total += Decimal(floor)
        except (InvalidOperation, TypeError, ValueError):
            without += 1
            continue
        k, n = totals.get("provider_charge_requests") or 0, totals.get("counted_requests") or 0
        charged, requests = charged + k, requests + n
        complete = complete and k >= n > 0
    return {
        "provider_charge_usd": str(total) if found > without else None,
        "reports": found,
        "without": without,
        "charged": charged,
        "requests": requests,
        "complete": complete and found > without,
    }


def charge_total_command(options):
    print(json.dumps(charge_total(options.results)))
    return 0


def usage_lines(before, after=None, charge=None):
    """The step summary's lines about the provider key's usage (numbers only).

    With no ``after`` (the key is gone from the runner before the run) only the
    reading taken before the run is shown.
    """

    def shown(value):
        return "n/a" if value is None else format(value, ".6g")

    if after is None:
        lines = [
            "## Provider key usage before the run",
            "",
            "| | Before |",
            "| --- | ---: |",
        ]
        for name in ("usage", "limit"):
            lines.append(f"| {name} | {shown(before.get(name))} |")
        return "\n".join(lines) + "\n"
    lines = [
        "## Provider key usage",
        "",
        "| | Before | After |",
        "| --- | ---: | ---: |",
    ]
    for name in ("usage", "limit"):
        lines.append(
            f"| {name} | {shown(before.get(name))} | {shown(after.get(name))} |"
        )
    if before.get("usage") is not None and after.get("usage") is not None:
        lines += [
            "",
            "Change in the key's usage since this run started; it includes any run in "
            "another lane at the same time: "
            + shown(after["usage"] - before["usage"])
            + ".",
        ]
        lines += charge_lines(after["usage"] - before["usage"], charge)
    return "\n".join(lines) + "\n"


def charge_lines(spend, charge):
    """The key's own spend change beside Keeplane's provider-charge total, with the flag.

    Both are the provider's figures; the flag is the rule of ADR 035 section 9 (more than
    max($0.01, 5% of the key's change)). Keeplane's total covers the reports that carry a
    charge, which are the models on the OpenRouter key.
    """
    ours = (charge or {}).get("provider_charge_usd")
    if ours is None:
        return ["", "Keeplane recorded no provider charge for this run, so nothing is compared."]
    gap = Decimal(str(ours)) - Decimal(str(spend))
    complete = charge.get("complete", True)
    line = (
        "Keeplane's provider-charge total for this run: " + dollars4(ours)
        + ("" if complete else "+") + " (" + str(charge.get("charged", 0)) + " of "
        + str(charge.get("requests", 0)) + " requests charged; "
        + str(charge.get("reports", 0) - charge.get("without", 0))
        + " reports with a charge, " + str(charge.get("without", 0)) + " without)."
    )
    lines = ["", line]
    if not complete:
        lines.append("Some requests carried no charge, so the total is a floor and is not flagged.")
    elif abs(gap) > max(Decimal("0.01"), Decimal("0.05") * Decimal(str(spend))):
        lines.append(
            "Flag: the key's spend change " + dollars4(spend) + " and Keeplane's total "
            + dollars4(ours) + " differ by " + dollars4(abs(gap)) + "."
        )
    else:
        lines.append("The two agree within the flag rule (more than the larger of $0.01 and 5%).")
    return lines


def dollars4(value):
    return "$" + format(Decimal(str(value)).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP), "f")


def usage_lines_command(options):
    def load(path):
        try:
            return json.loads(Path(path).read_text())
        except (OSError, ValueError):
            return {}

    after = load(options.after) if options.after else None
    charge = load(options.charge) if getattr(options, "charge", None) else None
    print(usage_lines(load(options.before), after, charge), end="")
    return 0


# ------------------------------------------------------------------- running


def clean_cell(value, limit=120):
    return re.sub(r"[\x00-\x1f\x7f|]", " ", str(value))[:limit].strip()


def dollars(value):
    return "$" + format(Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP), "f")


def row_from_report(label, provider_model, report):
    """One table row from a benchmark report."""
    totals = report.get("totals") or {}
    return {
        "label": label,
        "provider_model": provider_model,
        "status": "ran",
        "finished": totals.get("finished"),
        "planned": report.get("planned_tasks"),
        "cost_usd": totals.get("cost_usd"),
        "cost_per_finished_usd": totals.get("cost_per_finished_usd"),
        "seconds": totals.get("seconds"),
        "failed_share": totals.get("failed_share"),
        "failed_tool_calls": totals.get("failed_tool_calls"),
        "tool_calls": totals.get("tool_calls"),
        "stopped": report.get("stopped"),
        "not_run": totals.get("not_run") or 0,
        "cost_capped": totals.get("cost_capped") or 0,
        "ran": totals.get("ran"),
        "stop_kind": report.get("stop_kind"),
        "provider_refused": report.get("provider_refused"),
        "refused_model": report.get("refused_model"),
    }


def row_without_report(label, provider_model, status, note):
    return {
        "label": label,
        "provider_model": provider_model,
        "status": status,
        "finished": None,
        "planned": None,
        "cost_usd": None,
        "cost_per_finished_usd": None,
        "seconds": None,
        "failed_share": None,
        "failed_tool_calls": None,
        "tool_calls": None,
        "stopped": note,
        "not_run": 0,
        "ran": None,
        "stop_kind": None,
        "provider_refused": None,
        "refused_model": None,
    }


def table(rows):
    lines = [
        "| Model | Provider model | Finished | Cost per finished task | Total cost "
        "| Seconds | Failed tool calls | Stopped |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for r in rows:
        if r["status"] != "ran":
            lines.append(
                f"| {clean_cell(r['label'])} | {clean_cell(r['provider_model'])} "
                f"| n/a | n/a | n/a | n/a | n/a | {clean_cell(r['stopped'])} |"
            )
            continue
        per = (
            "none finished"
            if not r["finished"]
            else "n/a"
            if r["cost_per_finished_usd"] is None
            else dollars(r["cost_per_finished_usd"])
        )
        share = (
            "none made"
            if r["failed_share"] is None
            else "%d%% (%d of %d)"
            % (round(100 * r["failed_share"]), r["failed_tool_calls"], r["tool_calls"])
        )
        total = "n/a" if r["cost_usd"] is None else dollars(r["cost_usd"])
        planned = "?" if r["planned"] is None else r["planned"]
        if r.get("not_run"):
            # Only the tasks that ran are the denominator.
            planned = f"{r['ran']} that ran, {r['not_run']} not run"
        lines.append(
            f"| {clean_cell(r['label'])} | {clean_cell(r['provider_model'])} "
            f"| {r['finished']}/{planned} | {per} | {total} | {r['seconds']} | {share} "
            f"| {clean_cell(r['stopped']) if r['stopped'] else 'no'} |"
        )
    return "\n".join(lines) + "\n"


TOO_EASY = (
    "Every model finished all %d tasks, so the tier was too easy for these models. It is "
    "not retuned inside this measurement's budget."
)


def too_easy(rows, suite, partial=False):
    """The note for a harder-tier run in which every model finished every task.

    Not for a run of some of the tier's tasks: that says nothing about the tier.
    """
    if suite != "ready-made-java" or partial:
        return None
    models = [r for r in rows if r["status"] == "ran"]
    if not models or any(
        r["planned"] is None or r.get("not_run") or r["finished"] != r["planned"]
        for r in models
    ):
        return None
    return TOO_EASY % models[0]["planned"]


def report_text(
    rows, per_model, total, spent, suite=None, tasks=(), partial=False
):
    lines = [
        "# Benchmark: several models",
        "",
        f"Limit per model {dollars(per_model)}; limit for the run {dollars(total)}; "
        f"the cost counted for the limit {dollars(spent)}.",
        "",
        table(rows).rstrip("\n"),
        "",
        TOO_FEW,
    ]
    capped = [(r["label"], r["cost_capped"]) for r in rows if r.get("cost_capped")]
    if capped:
        lines += [
            "",
            "Tasks stopped at their cost cap (their cost counted; each counts as finished "
            "only if its work passed its tests): "
            + "; ".join(f"{label} {count}" for label, count in capped)
            + ". Requests in flight when a cap is reached are finished and counted, so a cap "
            "can be passed by those.",
        ]
    if tasks:
        lines += ["", "Tasks run: only " + ", ".join(tasks) + "."]
    lines += [
        "",
        "Costs in the table are the Estimate `keeplane usage` shows for each task, at the "
        "rates registered on the connection or in the shipped price list (an "
        "estimate, never a bill). The run's cost counted for the limit takes, for each "
        "task, the larger of the Estimate and the provider's charge, and for each "
        "model the larger of that and the key's movement.",
    ]
    note = too_easy(rows, suite, partial)
    if note:
        lines += ["", note]
    return "\n".join(lines) + "\n"


def benchmark_options(options, extra):
    """The namespace ``run.benchmark_command`` reads."""
    values = {
        "benchmark": options.benchmark,
        "keeplane": options.keeplane,
        "out": options.out,
        "timeout": options.timeout,
        "score_timeout": options.score_timeout,
        "python": options.python,
        "tasks": options.tasks,
        "suite": getattr(options, "suite", None),
        "junit_jar": getattr(options, "junit_jar", None),
        "developer_home": options.developer_home,
        "sandbox_users": options.sandbox_users,
        "keep_privileges": options.keep_privileges,
        "max_usd": None,
        "max_task_usd": getattr(options, "max_task_usd", None),
    }
    values.update(extra)
    return argparse.Namespace(**values)


def execute(options, model, limit, report_file):
    """Run one `keeplane benchmark run`; returns ``(exit code, its error text)``."""
    env = {
        k: v
        for k, v in task_run.clean_environment().items()
        if not k.startswith("PYTHON")
    }
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    command = task_run.benchmark_command(
        benchmark_options(options, {"max_usd": format(limit, "f")}),
        model,
        report_file,
    )
    done = subprocess.run(
        command, env=env, check=False, stderr=subprocess.PIPE, text=True
    )
    if done.stderr:
        print(done.stderr, end="", file=sys.stderr, flush=True)
    return done.returncode, done.stderr or ""


def usable_limit(per_model, total, spent):
    """The ``--max-usd`` for the next run, or None when the run's limit is used."""
    remaining = total - spent
    if remaining <= 0:
        return None
    limit = min(per_model, remaining).quantize(CENT, rounding=ROUND_DOWN)
    return limit if limit > 0 else None


def counted_by_tasks(report):
    """What the model's own limit counted: for each task, the larger of its two figures."""
    counted = (
        provider_charge.larger(t.get("cost_usd"), t.get("provider_charge_floor_usd"))
        for t in report.get("tasks") or []
    )
    return sum((c for c in counted if c is not None), Decimal(0))


def run_plan(plan, options, run_one=execute):
    """Run each model inside both limits.

    ``run_one(options, model, limit, report_file)`` returns ``(exit code,
    error text)`` and may write the report; tests give a fake one. Returns
    ``(rows, spent, failed)``.
    """
    per_model = Decimal(plan["max_usd_per_model"])
    total = Decimal(plan["max_total_usd"])
    out = Path(options.out)
    (out / "logs").mkdir(parents=True, exist_ok=True)
    rows, spent, failed = [], Decimal(0), False
    refused = {}  # connection -> the status its provider refused with
    state = {"sign_in": False}
    connections = {m["id"]: m.get("provider", "openrouter") for m in plan["models"]}

    def one(model, provider_model, file_name):
        nonlocal spent, failed
        label, connection = model, connections[model]
        if state["sign_in"]:
            rows.append(
                row_without_report(
                    label, provider_model, "skipped", "not run: the Keeplane sign-in expired"
                )
            )
            return
        if connection in refused:
            rows.append(
                row_without_report(
                    label,
                    provider_model,
                    "skipped",
                    f"not run: the provider refused the request (HTTP {refused[connection]})",
                )
            )
            return
        limit = usable_limit(per_model, total, spent)
        if limit is None:
            rows.append(
                row_without_report(
                    label,
                    provider_model,
                    "skipped",
                    "not started: the run's limit was reached",
                )
            )
            return
        report_file = out / file_name
        report_file.unlink(missing_ok=True)
        print(f"== {label}", flush=True)
        code, _ = run_one(options, model, limit, report_file)
        if not report_file.is_file():
            if code == 2:
                rows.append(
                    row_without_report(
                        label,
                        provider_model,
                        "refused",
                        "refused before a task started",
                    )
                )
                return
            spent += limit  # nothing is known: count the whole limit
            failed = failed or code != 0
            rows.append(
                row_without_report(
                    label, provider_model, "no report", f"no report (exit {code})"
                )
            )
            return
        report = json.loads(report_file.read_text())
        row = row_from_report(label, provider_model, report)
        cost = report.get("totals", {}).get("cost_usd")
        # A refused unit is charged what it used, never the whole limit.
        totals = report.get("totals", {})
        used_nothing = report.get("stop_kind") is not None and not any(
            totals.get(k) for k in ("input_tokens", "cache_write_tokens",
                                    "cache_read_tokens", "output_tokens"))
        estimate = Decimal(cost) if cost is not None else Decimal(0) if used_nothing else limit
        # A provider's charge above the estimate counts, as in the model's own limit.
        moved = provider_charge.amount((report.get("key_usage") or {}).get("movement_usd"))
        spent += max(estimate, counted_by_tasks(report), moved or Decimal(0))
        rows.append(row)
        if row.get("stop_kind") == "sign_in":
            state["sign_in"] = True  # nothing more can be sent, to any connection
        elif row.get("provider_refused") is not None:
            # The refused model's own connection; the run's model when none is named.
            refused[connections.get(row.get("refused_model") or model, connection)] = (
                row["provider_refused"])

    for model in plan["models"]:
        one(model["id"], model["provider_model"], slug(model["id"]) + ".json")
    return rows, spent, failed


def run_command(options):
    if not task_run.outside_repo(options.out):
        raise Refused("--out must be outside the repository")
    plan = json.loads(Path(options.plan).read_text())
    options.keeplane = (
        shlex.split(options.keeplane)
        if options.keeplane
        else [sys.executable, str(task_run.CLI)]
    )
    options.benchmark = [sys.executable, str(task_run.CLI)]
    options.max_task_usd = plan.get("max_usd_per_task")
    if not options.tasks and plan.get("tasks"):
        options.tasks = ",".join(plan["tasks"])
    rows, spent, failed = run_plan(plan, options, execute)
    per_model, total = (
        Decimal(plan["max_usd_per_model"]),
        Decimal(plan["max_total_usd"]),
    )
    text = report_text(
        rows, per_model, total, spent, getattr(options, "suite", None),
        plan.get("tasks") or (), bool(plan.get("partial")),
    )
    out = Path(options.out)
    (out / "report.md").write_text(text)
    (out / "summary.json").write_text(
        json.dumps(
            {
                "rows": rows,
                "tasks": plan.get("tasks") or [],
                "spent_usd": str(spent),
                "limits": {
                    "per_model": plan["max_usd_per_model"],
                    "total": plan["max_total_usd"],
                    "per_task": plan.get("max_usd_per_task"),
                },
            },
            indent=2,
        )
        + "\n"
    )
    print(text)
    return 1 if failed else 0


# --------------------------------------------------- the backtest's price list


def price_list_command(options):
    """A price list with one row, the model's, for `knowledge_backtest.py --price-list`."""
    plan = json.loads(Path(options.plan).read_text())
    rows = [m for m in plan["models"] if m["id"] == options.model and m["rates"]]
    if not rows:
        raise Refused("The plan has no priced model with that id")
    r = rows[0]["rates"]
    read, write, source = r.get("cache_read"), r.get("cache_write"), r["source"]
    if Decimal(r["input"]) == 0 and Decimal(r["output"]) == 0:
        # A free model has nothing to charge for either kind of cache.
        read, write = read or "0.0000", write or "0.0000"
    row = {
        "provider": "openai_compatible",
        "model": options.model,
        "input_per_million": r["input"],
        "output_per_million": r["output"],
        "cache_write_per_million": write,
        "cache_read_per_million": read,
        "source": source,
    }
    document = {
        "version": 1,
        "currency": "USD",
        "date": r["date"],
        "note": "Rates read from the provider's list on the run's date.",
        "prices": [row],
    }
    text = json.dumps(document, separators=(",", ":"))
    if options.out:
        Path(options.out).write_text(text + "\n")
    else:
        print(text)
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)

    plan = commands.add_parser("plan")
    plan.add_argument("--models", required=True)
    plan.add_argument("--max-usd-per-model", default="")
    plan.add_argument("--max-total-usd", default="")
    plan.add_argument("--max-usd-per-task", default="")
    plan.add_argument("--base-url", default=OPENROUTER_BASE_URL)
    plan.add_argument("--suite", default="ready-made")
    plan.add_argument("--tasks", default="", help="Task ids of the suite; empty is all")
    plan.add_argument("--openrouter-key-file")
    plan.add_argument("--anthropic-key-file")
    plan.add_argument(
        "--skip-key-check",
        action="store_true",
        help="For a job that holds no key and only needs the rates",
    )
    plan.add_argument("--out", required=True)
    plan.add_argument("--github-output")
    plan.set_defaults(handler=plan_command)

    usage = commands.add_parser("usage")
    usage.add_argument("--base-url", default=OPENROUTER_BASE_URL)
    usage.add_argument("--header-file", required=True)
    usage.add_argument("--out", required=True)
    usage.set_defaults(handler=usage_command)

    lines = commands.add_parser("usage-lines")
    lines.add_argument("--before", required=True)
    lines.add_argument("--after")
    lines.add_argument("--charge", help="a file with the output of charge-total")
    lines.set_defaults(handler=usage_lines_command)

    total = commands.add_parser("charge-total")
    total.add_argument("--results", required=True)
    total.set_defaults(handler=charge_total_command)

    run = commands.add_parser("run")
    run.add_argument("--plan", required=True)
    run.add_argument("--out", required=True)
    run.add_argument("--keeplane")
    run.add_argument("--tasks")
    run.add_argument("--suite", default="ready-made")
    run.add_argument("--junit-jar", type=Path)
    run.add_argument("--timeout", type=int, default=600)
    run.add_argument("--score-timeout", type=int, default=180)
    run.add_argument("--python", default=sys.executable)
    run.add_argument("--developer-home", type=Path)
    run.add_argument("--sandbox-users", action="store_true")
    run.add_argument("--keep-privileges", action="store_true")
    run.set_defaults(handler=run_command)

    prices = commands.add_parser("price-list")
    prices.add_argument("--plan", required=True)
    prices.add_argument("--model", required=True)
    prices.add_argument("--out")
    prices.set_defaults(handler=price_list_command)

    options = parser.parse_args(argv)
    try:
        return options.handler(options)
    except Refused as refused:
        print(f"::error::{refused}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
