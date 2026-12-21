"""Sign in, code in any repo through Keeplane and manage your own provider keys."""

import argparse
import importlib
import json
import shlex
import subprocess
import sys
from decimal import Decimal
from decimal import InvalidOperation
from pathlib import Path

if __package__:
    from . import (
        account_session,
        browser_login,
        coding,
        credential_refresh,
        cost_reading,
        device_login,
        key_movement,
        knowledge_build,
        knowledge_index,
        knowledge_map,
        knowledge_model,
        knowledge_sources,
        model_pair,
        opencode_adapter,
        project_identity,
        provider_keys,
        settings_file,
        sign_in_again,
        substitution,
        usage,
    )
    from .credential_profile import ProfileError, default_path, opened, saved_server
    from .project_registration import register
    from .server_connection import ConnectionError, SignInExpired, account, model_price, models
else:
    import account_session
    import browser_login
    import coding
    import credential_refresh
    import cost_reading
    import device_login
    import key_movement
    import knowledge_build
    import knowledge_index
    import knowledge_map
    import knowledge_model
    import knowledge_sources
    import model_pair
    import opencode_adapter
    import project_identity
    import provider_keys
    import settings_file
    import sign_in_again
    import substitution
    import usage
    from credential_profile import ProfileError, default_path, opened, saved_server
    from project_registration import register
    from server_connection import ConnectionError, SignInExpired, account, model_price, models

# Commands that send something with the saved sign-in (ST29 "Sign out").
SIGNED_IN_COMMANDS = {"code", "keys", "whoami", "refresh", "logout",
                      "register-project", "models", "use", "usage"}
# `benchmark price` uses the sign-in. `benchmark run` doesn't read it itself: its
# child `keeplane` commands do (so the CI container can run them as another user),
# and the first of them says when the developer is signed out.
BENCHMARK_SIGNED_IN = {"price", "pair", "reading"}

# Spec 004 ST17 (D150): the developer's switch for this repo's project.
SWITCHED = ("This repo's next tasks use {model}. "
            "Run `keeplane use --auto` to let Keeplane choose again.")
AUTO = "This repo's next tasks use the model Keeplane chooses."
# A developer can't switch to a model the project doesn't allow (keeplane #178).
# Wording decided by the associate product owner for task 009-07.
NOT_ALLOWED = ("{model} isn't allowed for this project. Nothing was saved. "
               "Choose one that `keeplane models` lists.")
SIGNED_OUT_USE = ("You're signed out of Keeplane, so nothing was saved. "
                  "Run `keeplane login` to sign in.")


def marked(issuer, project_id, credential, notify):
    """The allowed models, marking the one the next task uses (ST17)."""
    result = models(issuer, project_id, credential)
    allowed = {row["id"] for row in result["models"]}
    current, chosen_by, notices = coding.current_choice(
        issuer, project_id, credential, allowed)
    for notice in notices:
        notify(notice)
    for row in result["models"]:
        row["current"] = row["id"] == current
    result["chosen_by"] = chosen_by
    return result


def use_model(profile_path, project_id, model, name=None):
    """Save the switch for this repo's project, only for an allowed model."""
    with opened(profile_path) as profile:
        credential = profile.load()
        actor = account(credential.issuer, credential.access_token)
        if actor["id"] != credential.actor_id:
            raise ProfileError("The server account changed; sign in again.")
        if name:
            # Any repo works with no setup (D149): record it as `code` does.
            register(credential.issuer, project_id, name, credential.access_token)
        catalog = models(credential.issuer, project_id, credential.access_token)
    if model not in {row["id"] for row in catalog["models"]}:
        raise ConnectionError(NOT_ALLOWED.format(model=model), 403)
    settings_file.set_project_model(project_id, model)
    return SWITCHED.format(model=model)


def project_command(action, profile_path, project_id, name=None, notify=None):
    with opened(profile_path) as profile:
        credential = profile.load()
        actor = account(credential.issuer, credential.access_token)
        if actor["id"] != credential.actor_id:
            raise ProfileError("The server account changed; sign in again.")
        secrets = (credential.access_token, credential.refresh_token)

        def report(message):
            for secret in secrets:
                message = message.replace(secret, "[redacted]")
            if notify:
                notify(message)

        if action == "register-project":
            result = register(
                credential.issuer, project_id, name, credential.access_token
            )
        elif action == "models":
            if name:
                # Any repo works with no setup (D149): record it as `code` does.
                register(credential.issuer, project_id, name, credential.access_token)
            result = marked(credential.issuer, project_id, credential.access_token,
                            report)
        else:
            raise ValueError("Choose a project command")
        output = json.dumps(result, indent=2)
        for secret in secrets:
            output = output.replace(secret, "[redacted]")
        return output


def profile_path(given, *, create=False):
    """The profile to use: --profile, or the default one (ADR 030)."""
    if given:
        return given
    path = default_path()
    if create:
        # Only the default's own folder is made; a --profile folder must already exist.
        path.parent.parent.mkdir(parents=True, exist_ok=True)
        try:
            path.parent.mkdir(mode=0o700)
        except FileExistsError:
            pass
    return str(path)


def coding_knowledge(args):
    """``knowledge=`` and ``index=`` for coding.run (Spec 013 K3)."""
    return {"knowledge": args.knowledge, "index": args.index}


def knowledge_signed_in(args):
    """Whether a knowledge subcommand sends something with the saved sign-in.

    `sources` and a `build --dry-run` make no request; add each new subcommand
    that does here.
    """
    return args.knowledge_action == "build" and not args.dry_run


def knowledge_command(args):
    """Run one `keeplane knowledge` subcommand; return what to print."""
    if args.knowledge_action == "interfaces":
        return knowledge_index.interfaces_output(
            args.directory.expanduser().resolve(), args.index, args.json)
    if args.knowledge_action == "sources":
        return knowledge_sources.listing()
    if args.knowledge_action == "build":
        return knowledge_build_command(args)
    if args.knowledge_action in ("serve", "backtest"):
        return lazy_knowledge(args)
    raise ValueError("Choose a knowledge command")


def lazy_knowledge(args):
    """`serve` and `backtest` live in their own modules, loaded only when used."""
    name = "knowledge_" + args.knowledge_action
    if args.knowledge_action == "serve" and not (
        (args.knowledge and args.index) or args.repo or args.results or args.web
    ):
        print("keeplane knowledge serve: error: give --knowledge and --index, or --repo "
              "or --results", file=sys.stderr)
        raise SystemExit(2)
    try:
        if __package__:
            module = importlib.import_module("." + name, __package__)
        else:
            module = importlib.import_module(name)
    except ModuleNotFoundError as error:
        if error.name not in (name, (__package__ or "") + "." + name):
            raise
        print("This command isn't available yet.", file=sys.stderr)
        raise SystemExit(2) from None
    status = module.run(args)
    # `serve` talks on standard output itself: nothing of ours may be printed there.
    if isinstance(status, str) and args.knowledge_action != "serve":
        # A report holds text from outside: every printed line starts with
        # spaces, so no line of a job log can start with `::`.
        if args.knowledge_action == "backtest" and status.startswith("# "):
            status = module.indented(status)
        return status  # a report to print
    return status if type(status) is int else 0


def knowledge_build_command(args):
    directory = args.directory.expanduser().resolve()
    folder = (args.knowledge.expanduser() if args.knowledge
              else Path(knowledge_map.repo_root(directory)) / "docs" / "knowledge")
    index = args.index.expanduser() if args.index else None
    notify = lambda message: print(message, file=sys.stderr)  # noqa: E731
    if args.dry_run:
        result = knowledge_build.build(directory, folder, dry_run=True,
                                       rules_pointer=args.rules_pointer, ref=args.commit,
                                       index_dir=index)
    else:
        with knowledge_model.connected(args.profile, args.project, args.name, args.model,
                                       args.gateway, directory, notify) as (client, report):
            client.output_budget = knowledge_build.OVERVIEW_OUTPUT_BUDGET
            try:
                result = knowledge_build.build(directory, folder, client.complete,
                                               client.model, False, notify,
                                               rules_pointer=args.rules_pointer, ref=args.commit,
                                               index_dir=index,
                                               complete_once=client.complete_once)
            finally:
                # ADR 029: usage counted so far is reported, even if the build stopped.
                print(report(), end="", file=sys.stderr)
    lines = result.lines()
    if not args.dry_run:
        rows = list(client.counts.values())
        lines.append("Tokens: %d in, %d out, %d model calls." % (
            sum(r["input_tokens"] for r in rows), sum(r["output_tokens"] for r in rows),
            sum(r["requests"] for r in rows)))
    return "\n".join(lines + ["Knowledge base: " + str(folder)])


def benchmark_pair(args):
    """Print the pair's two models with their prices (for `benchmark run --pair`)."""
    project_id, name = repo_project(None, None, need_name=True)
    with opened(args.profile) as profile:
        credential = profile.load()
        register(credential.issuer, project_id, name, credential.access_token)
        chosen = model_pair.start(credential.issuer, project_id, args.name,
                                  credential.access_token)
        answer = {"executor": chosen.executor, "advisor": chosen.advisor,
                  "name": chosen.name, "note": chosen.note}
        for role in ("executor", "advisor"):
            answer[role + "_price"] = model_price(credential.issuer, getattr(chosen, role),
                                                  credential.access_token)
    print(json.dumps(answer))
    return 0


READING_OFF = 3  # the server said there is no reading for this model: do not ask again


def benchmark_reading(args):
    """Print the usage reading of the key behind a model (for `benchmark run` and the
    backtest). One request, the reading GET, when ``--project`` names the project; without
    it the folder's project is worked out and recorded once, and its id is printed first
    (``project_id=<uuid>``) so the run can pass it on. Nothing but that line and the route's
    own fields is printed. Exit 0 with a reading, 1 with none, 3 when the server says there
    is none for this model."""
    if args.project is not None:
        try:
            project_id, name = project_identity.resolve(Path.cwd(), args.project, "x").id, None
        except project_identity.ProjectIdentityError:
            return 1
    else:
        project_id, name = repo_project(None, None, need_name=True)
    with opened(args.profile) as profile:
        credential = profile.load()
        if name is not None:
            register(credential.issuer, project_id, name, credential.access_token)
            print("project_id=" + project_id)
        found, off = cost_reading.lookup(credential, args.model, project_id)
    if found is None:
        return READING_OFF if off else 1
    print(key_movement.reading_text(found))
    return 0


def failure_kind(error):
    """A word for what failed, from the exception's class alone."""
    if isinstance(error, PermissionError):
        return "permission denied"
    if isinstance(error, FileNotFoundError):
        return "file not found"
    if isinstance(error, OSError):
        return "file or network error"
    if isinstance(error, TypeError):
        return "unexpected value type"
    return "unexpected value"


def benchmark_command(args):
    """`keeplane benchmark list|run|price`; the exit status (0, 2 for a stop or refusal)."""
    if __package__:
        from . import benchmark_run, benchmark_report, benchmark_suite
    else:
        import benchmark_run
        import benchmark_report
        import benchmark_suite
    if args.benchmark_action == "list":
        try:
            suites, warnings = benchmark_suite.available()
        except benchmark_suite.SuiteError:
            print("The ready-made suite could not be read.", file=sys.stderr)
            return 1
        for warning in warnings:
            print(warning, file=sys.stderr)
        for suite in suites.values():
            print("%s\t%s\tversion %s\t%d tasks" % (
                benchmark_report.plain(suite.id), benchmark_report.plain(suite.title),
                benchmark_report.plain(suite.version), len(suite.tasks)))
        return 0
    if args.benchmark_action == "price":
        with opened(args.profile) as profile:
            credential = profile.load()
            answer = model_price(credential.issuer, args.model, credential.access_token)
        print(json.dumps(answer))
        return 0
    if args.benchmark_action == "pair":
        return benchmark_pair(args)
    if args.benchmark_action == "reading":
        return benchmark_reading(args)
    try:
        key_start = key_movement.parse_starts(args.key_start)
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 2
    options = benchmark_run.Options(
        key_start=key_start,
        model=args.model, pair=args.pair, max_usd=args.max_usd, max_task_usd=args.max_task_usd, unpriced=args.unpriced,
        suite=args.suite, tasks=[t for t in (args.tasks or "").split(",") if t],
        json=args.json, profile=args.profile_given,
        turn_command=shlex.split(args.turn_command) if args.turn_command else None,
        home=args.developer_home, python=args.python or sys.executable,
        junit_jar=args.junit_jar,
        timeout=args.task_timeout, score_timeout=args.score_timeout,
        log_dir=args.log_dir, sandbox_users=args.sandbox_users,
        keep_privileges=args.keep_privileges)
    try:
        report, status = benchmark_run.run(options)
        benchmark_run.finish_up(report, options)
    except benchmark_run.Refused as refused:
        print(str(refused), file=sys.stderr)
        return refused.status
    except benchmark_suite.SuiteError as error:
        print(str(error), file=sys.stderr)
        return 2
    print(benchmark_report.markdown(report), end="")
    return status


def repo_project(project_id, name=None, *, need_name=False):
    """--project when given, otherwise the project of the repo in this folder."""
    if project_id is not None and not need_name:
        return project_identity.resolve(Path.cwd(), project_id, "").id, None
    project = project_identity.resolve(Path.cwd(), project_id, name)
    return project.id, project.name


def money_amount(text):
    """A number of US dollars above zero, for ``--max-usd``."""
    try:
        value = Decimal(text)
    except (InvalidOperation, ValueError):
        raise argparse.ArgumentTypeError("must be a number of US dollars") from None
    if not value.is_finite() or value <= 0:
        raise argparse.ArgumentTypeError("must be more than zero")
    return value


def cost_rates(text):
    """``new,write,read,output`` dollars per million tokens, for ``--cost-rates``."""
    try:
        values = [Decimal(part) for part in text.split(",")]
    except (InvalidOperation, ValueError):
        raise argparse.ArgumentTypeError("must be four numbers") from None
    if len(values) != 4 or any(not v.is_finite() or v < 0 for v in values):
        raise argparse.ArgumentTypeError("must be four numbers, none below zero")
    return dict(zip(("new", "write", "read", "output"), values))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    login = commands.add_parser("login", help="Sign in through the browser, or with a code when none can open")
    login.add_argument("--server", help="Default: the server you last signed in to")
    login.add_argument("--profile", help="Default: ~/.config/keeplane/account")
    login.add_argument("--timeout", type=int, default=120)
    login.add_argument("--device", action="store_true", help="Sign in using a code on another browser")
    init = commands.add_parser("init", help="Preview existing project instructions and settings")
    init_mode = init.add_mutually_exclusive_group(required=True)
    init_mode.add_argument("--preview", action="store_true")
    init_mode.add_argument("--apply", type=Path, metavar="PLAN", help="Confirm one saved root-instruction migration")
    init.add_argument("--directory", type=Path, default=Path.cwd())
    init.add_argument("--source", choices=("CLAUDE.md", "QWEN.md"))
    init.add_argument("--plan", type=Path, help="Save a selected instruction preview outside the repository")
    code = commands.add_parser(
        "code", help="Run a local coding turn through the protected gateway",
        description="Code in the repo in this folder. Every option has a default.")
    code.add_argument("--profile", help="Default: ~/.config/keeplane/account")
    code.add_argument("--project", help="Default: worked out from the repo")
    code.add_argument("--name", help="Default: the repo's remote path or folder name")
    code.add_argument("--model", help="This turn only. Default: your `keeplane use` "
                      "choice, then the model Keeplane picks for this project")
    code.add_argument("--pair", metavar="NAME", help="Run the task on a pair your admin set up: "
                      "an executor model, advised by another model")
    code.add_argument("--runtime", help="Default: the settings file, then opencode on PATH")
    code.add_argument("--gateway", help="Default: the address your server gave at sign-in, ending in /v1")
    code.add_argument("--directory", type=Path, default=Path.cwd())
    code.add_argument("--timeout", type=float, default=300)
    code.add_argument("--instructions", action="append", default=[], type=Path)
    code.add_argument("--knowledge", type=Path, metavar="PATH",
                      help="Default: docs/knowledge in the repo, when it has one")
    code.add_argument("--index", type=Path, metavar="PATH",
                      help="Default: keeplane/index in the clone's Git folder")
    code.add_argument("--use-case", choices=("coding", "ci"), default="coding",
                      help="Which caching defaults apply. Default: coding")
    stored = code.add_mutually_exclusive_group()
    stored.add_argument("--stored-answers", dest="stored_answers", action="store_true",
                        default=None,
                        help="CI only: replay stored answers for exact repeats "
                             "(needs KEEPLANE_ANSWER_STORE)")
    stored.add_argument("--no-stored-answers", dest="stored_answers", action="store_false")
    trim = code.add_mutually_exclusive_group()
    trim.add_argument("--trim", action="store_true", help=(
        "Trim old tool output as the model's provider decides (the default; with a "
        "provider cache in use, only near the model's limit)"))
    trim.add_argument("--no-trim", action="store_true", help=(
        "Keep no tool results and trim no old output (also KEEPLANE_TRIM=0)"))
    code.add_argument("--state-dir", type=Path)
    code.add_argument("--session")
    code.add_argument("--no-result-cache", action="store_true", help=(
        "Don't keep the answers of read, search and question tools (the "
        "tool-result cache); trimming, where it is on, and recall of trimmed "
        "output are not changed"))
    code.add_argument("--require-knowledge-tools", action="store_true", help=(
        "Stop before a request is sent on if the knowledge tools are not offered to "
        "the model (used by the knowledge backtest)"))
    code.add_argument("--max-usd", type=money_amount, metavar="USD", help=(
        "Stop the turn once what it has cost reaches this many US dollars (the larger "
        "of the estimate and the provider's charges). Requests already in flight when "
        "the cap is reached are finished and counted, so the turn can pass the cap"))
    code.add_argument("--cost-rates", type=cost_rates, metavar="NEW,WRITE,READ,OUTPUT",
                      help=argparse.SUPPRESS)
    code.add_argument("prompt")
    caching = commands.add_parser(
        "caching", help="Show the caching switches for this repo",
        description="Show which caching switches are allowed and on for a use case, "
                    "and which level set each one.")
    caching.add_argument("caching_action", choices=("show",))
    caching.add_argument("--use-case", choices=("coding", "ci", "chat"), default="coding")
    caching.add_argument("--profile", help="Default: ~/.config/keeplane/account")
    caching.add_argument("--project", help="Default: worked out from the repo")
    caching.add_argument("--directory", type=Path, default=Path.cwd())
    knowledge = commands.add_parser(
        "knowledge", help="Build and keep a knowledge base for this repo",
        description="Reviewed knowledge in Git, and an index of facts the model can ask.")
    knowledge_commands = knowledge.add_subparsers(dest="knowledge_action", required=True)
    knowledge_build_parser = knowledge_commands.add_parser(
        "build", help="Build the index and write the reviewed knowledge",
        description="Build the index of facts from one commit (no model), then write "
                    "the reviewed knowledge folder: the components and the conventions "
                    "from the repo's files, and one model call for the overview. "
                    "Review the result as an ordinary Git change.")
    knowledge_build_parser.add_argument("--knowledge", type=Path, metavar="PATH",
                                        help="Default: docs/knowledge in the repo")
    knowledge_build_parser.add_argument("--index", type=Path, metavar="PATH",
                                        help="Default: keeplane/index in the clone's Git folder")
    knowledge_build_parser.add_argument("--model", help="Default: your `keeplane use` "
                                        "choice, then the model Keeplane picks for this project")
    knowledge_build_parser.add_argument("--dry-run", action="store_true", help=(
        "Build the index and the files that need no model; call no model and need no sign-in"))
    knowledge_build_parser.add_argument("--commit", default="HEAD", metavar="REF", help=(
        "Build from the files at this commit, read from Git, not the working folder"))
    knowledge_build_parser.add_argument("--rules-pointer", action="store_true", help=(
        "Write rules.md as a pointer to where this repo's agent rules are kept, "
        "instead of an empty heading for the team"))
    knowledge_build_parser.add_argument("--profile", help="Default: ~/.config/keeplane/account")
    knowledge_build_parser.add_argument("--project", help="Default: worked out from the repo")
    knowledge_build_parser.add_argument("--name", help="Default: the repo's remote path or folder name")
    knowledge_build_parser.add_argument("--gateway", help="Default: the address your server gave at sign-in, ending in /v1")
    knowledge_build_parser.add_argument("--directory", type=Path, default=Path.cwd())
    knowledge_commands.add_parser("sources", help="List where knowledge can come from")
    interfaces = knowledge_commands.add_parser(
        "interfaces", help="List what the system offers to others and calls in others",
        description="Print the routes, topics, queues and tables the system offers and "
                    "calls, read from the index (no model, no network).")
    interfaces.add_argument("--json", action="store_true", help="Print JSON")
    interfaces.add_argument("--index", type=Path, metavar="PATH",
                            help="Default: keeplane/index in the clone's Git folder")
    interfaces.add_argument("--directory", type=Path, default=Path.cwd())
    serve = knowledge_commands.add_parser(
        "serve", help="Answer the model's five questions from the index (read-only)")
    serve.add_argument("--knowledge", type=Path, metavar="PATH",
                       help="The reviewed knowledge folder (with --index)")
    serve.add_argument("--index", type=Path, metavar="PATH",
                       help="The index folder")
    serve.add_argument("--repo", type=Path, metavar="PATH",
                       help="The repo's working tree: also offer read and search")
    serve.add_argument("--results", type=Path, metavar="PATH",
                       help="The tool-result cache folder: also offer recall, and keep answers")
    serve.add_argument("--no-tool-cache", action="store_true",
                       help="With --results: offer recall but keep no read, search or question answers")
    serve.add_argument("--store-url", metavar="URL", help=argparse.SUPPRESS)
    serve.add_argument("--web", action="store_true", help=argparse.SUPPRESS)
    backtest = knowledge_commands.add_parser(
        "backtest", help="Score the knowledge base against past changes",
        description="Run the backtest. Its options are the backtest module's own.")
    # The module owns its options, so the two cannot drift; it is loaded only
    # when this command is the one asked for (`keeplane knowledge backtest ...`).
    if getattr(sys, "argv", [])[1:3] == ["knowledge", "backtest"]:
        try:
            module = importlib.import_module(
                ".knowledge_backtest" if __package__ else "knowledge_backtest",
                __package__ or None)
            module.add_arguments(backtest)
        except (ImportError, AttributeError):
            print("This command isn't available yet.", file=sys.stderr)
            raise SystemExit(2) from None
    benchmark = commands.add_parser(
        "benchmark", help="Run a benchmark suite on a model, as developers will meet it",
        description="Run tasks with hidden tests through `keeplane code` and report "
                    "how many a model finishes, what that cost and how long it took.")
    benchmark_commands = benchmark.add_subparsers(dest="benchmark_action", required=True)
    benchmark_commands.add_parser("list", help="List the suites that can run")
    bench_run = benchmark_commands.add_parser(
        "run", help="Run a suite on one model",
        description="Run each task of a suite in a fresh folder through `keeplane code`.")
    bench_run.add_argument("--model", help="A model `keeplane models` lists. With --pair, "
                           "only the pair's executor is accepted")
    bench_run.add_argument("--pair", help="Run on a pair: an executor model advised by "
                           "another (the executor is the model)")
    bench_run.add_argument("--max-usd", type=Decimal, metavar="N",
                           help="Stop when the cost counted for the limit (the larger of the estimate and the provider's charge) reaches N dollars. Default: 2, most: 20")
    bench_run.add_argument("--max-task-usd", type=Decimal, metavar="N",
                           help="Stop a task's turn when its cost reaches N dollars (at most 20). "
                                "Each turn is also stopped at what is left of --max-usd; "
                                "requests in flight are finished and counted")
    bench_run.add_argument("--unpriced", action="store_true", help=(
        "Run a model that has no price, with no cost figures, under a token limit "
        "of twice the suite's expected tokens"))
    bench_run.add_argument("--suite", default="ready-made", help="Default: ready-made")
    bench_run.add_argument("--junit-jar", type=Path, metavar="FILE", help=(
        "The JUnit Platform Console Standalone 1.11.4 jar a junit task needs; "
        "its SHA-256 must be the pinned one. Default: $KEEPLANE_JUNIT_JAR"))
    bench_run.add_argument("--tasks", help="Only these task ids, comma-separated")
    bench_run.add_argument("--json", type=Path, metavar="FILE", help="Also write the report as JSON")
    # Used by the real task set's workflow and the tests; not part of the guide's options.
    bench_run.add_argument("--turn-command", help=argparse.SUPPRESS)
    bench_run.add_argument("--developer-home", type=Path, help=argparse.SUPPRESS)
    bench_run.add_argument("--python", help=argparse.SUPPRESS)
    bench_run.add_argument("--task-timeout", type=int, help=argparse.SUPPRESS)
    bench_run.add_argument("--score-timeout", type=int, default=180, help=argparse.SUPPRESS)
    bench_run.add_argument("--log-dir", type=Path, help=argparse.SUPPRESS)
    bench_run.add_argument("--sandbox-users", action="store_true", help=argparse.SUPPRESS)
    bench_run.add_argument("--keep-privileges", action="store_true", help=argparse.SUPPRESS)
    bench_run.add_argument("--key-start", action="append", type=key_movement.start_argument,
                           metavar="KEY_ID=USD", help=(
                               "The key's usage reading at the start of the whole run, "
                               "from the reading route (repeat for each key). Without it, "
                               "this run reads the key before its first request"))
    bench_price = benchmark_commands.add_parser("price", help=argparse.SUPPRESS)
    bench_price.add_argument("--model", required=True)
    bench_pair = benchmark_commands.add_parser("pair", help=argparse.SUPPRESS)
    bench_pair.add_argument("--name", required=True)
    bench_reading = benchmark_commands.add_parser("reading", help=argparse.SUPPRESS)
    bench_reading.add_argument("--model", required=True)
    bench_reading.add_argument("--project", help=argparse.SUPPRESS)
    for sub in (bench_run, bench_price, bench_pair, bench_reading):
        sub.add_argument("--profile", help="Default: ~/.config/keeplane/account")
    keys = commands.add_parser("keys", help="Manage your server-held model provider keys")
    key_commands = keys.add_subparsers(dest="key_action", required=True)
    key_list = key_commands.add_parser("list", help="List allowed models and your saved key status")
    key_list.add_argument("--profile")
    key_list.add_argument("--project", help="Default: worked out from the repo")
    for action in ("set", "status", "check", "remove"):
        command = key_commands.add_parser(action)
        command.add_argument("--profile")
        command.add_argument("--model", required=True)
        if action == "set":
            command.add_argument("--key-stdin", action="store_true", help="Read the key from a pipe instead of the hidden prompt")
    for action, help_text in {
        "whoami": "Show the current account",
        "refresh": "Rotate this CLI credential pair once",
        "logout": "Revoke this CLI session and remove its local credential",
        "forget": "Delete the sign-in saved on this machine, or, once signed out, the saved server address.",
        "register-project": "Record your use of this repo's project",
        "models": "List the models this repo's project may use, marking the current one",
        "usage": "Show your own tokens and the estimate and the confirmed cost per model, today and this month",
    }.items():
        command = commands.add_parser(action, help=help_text, description=help_text)
        command.add_argument("--profile", help="Default: ~/.config/keeplane/account")
        if action in {"register-project", "models"}:
            command.add_argument("--project", help="Default: worked out from the repo")
        if action == "usage":
            command.add_argument("--json", action="store_true", help="Print the usage as JSON, with input split into new, cache write and cache read")
        if action == "register-project":
            command.add_argument("--name", help="Default: the repo's remote path or folder name")
    use = commands.add_parser(
        "use", help="Choose the model for this repo's next tasks",
        description="Save the model this repo's next tasks use, or let Keeplane choose.")
    use.add_argument("model", nargs="?", metavar="MODEL",
                     help="A model `keeplane models` lists")
    use.add_argument("--auto", action="store_true",
                     help="Clear your choice and let Keeplane choose")
    use.add_argument("--profile", help="Default: ~/.config/keeplane/account")
    use.add_argument("--project", help="Default: worked out from the repo")
    args = parser.parse_args()
    if args.command == "use" and (args.model is None) == (not args.auto):
        parser.error("Name one MODEL, or pass --auto.")
    try:
        # What was typed, kept apart from the default: a benchmark's child commands
        # run as another user and must find their own default, not this one's.
        args.profile_given = getattr(args, "profile", None)
        if args.command != "init":
            args.profile = profile_path(getattr(args, "profile", None),
                                        create=args.command == "login")
        # Clearing a switch is local, so it needs no sign-in.
        needs_sign_in = (args.command in SIGNED_IN_COMMANDS and not (
            args.command == "use" and args.auto)) or (
            args.command == "knowledge" and knowledge_signed_in(args)) or (
            args.command == "benchmark" and args.benchmark_action in BENCHMARK_SIGNED_IN)
        if needs_sign_in and not sign_in_again.signed_in(args.profile):
            if args.command == "logout":
                print(sign_in_again.ALREADY_SIGNED_OUT)
                return 0
            print(SIGNED_OUT_USE if args.command == "use"
                  else sign_in_again.SIGNED_OUT_MESSAGES[args.command], file=sys.stderr)
            return 1
        if args.command == "init":
            if sys.version_info < (3, 11):
                print("Migration preview requires Python 3.11 or newer.", file=sys.stderr)
                return 2
            if args.apply or args.source or args.plan:
                if args.apply and (args.source or args.plan) or bool(args.source) != bool(args.plan):
                    parser.error("Use --preview with both --source and --plan, or --apply PLAN.")
                if __package__:
                    from . import migration_apply
                else:
                    import migration_apply
                try:
                    result = migration_apply.apply(args.directory, args.apply) if args.apply else migration_apply.review(args.directory, args.source, args.plan)
                except migration_apply.MigrationError as error:
                    print(str(error), file=sys.stderr)
                    return 2
                except (OSError, ValueError, TypeError, RecursionError):
                    print("Cannot safely complete this migration. Check the plan and repository files.", file=sys.stderr)
                    return 2
                print(json.dumps(result, indent=2))
                return 0
            if __package__:
                from .migration_preview import report
            else:
                from migration_preview import report
            return report(args.directory)
        elif args.command == "login":
            # An expired sign-in is replaced; one the server still accepts is refused.
            saved = sign_in_again.clear_expired(args.profile)
            # --server, else this profile's sign-in, else the server kept at sign-out.
            server = args.server or (saved and saved[0]) or saved_server(args.profile)
            if not server:
                raise ConnectionError(browser_login.NO_SERVER)
            # With no browser, browser sign-in uses the device code by itself (ST29).
            (device_login if args.device else browser_login).login(
                server, args.profile, timeout=args.timeout)
            output = "Signed in to Keeplane."
        elif args.command in {"whoami", "logout", "forget"}:
            output = account_session.run(args.command, args.profile)
        elif args.command == "refresh":
            output = credential_refresh.refresh(args.profile)
        elif args.command == "use":
            project_id, name = repo_project(args.project)
            if args.auto:
                settings_file.set_project_model(project_id, None)
                output = AUTO
            else:
                output = use_model(args.profile, project_id, args.model, name)
        elif args.command == "caching":
            signed = sign_in_again.signed_in(args.profile)
            project_id = (project_identity.resolve(
                args.directory.expanduser().resolve(), args.project,
                "" if args.project else None).id
                          if signed else None)
            output = coding.show_caching(args.profile, signed, project_id,
                                         args.directory, args.use_case)
        elif args.command == "usage":
            output = usage.show(args.profile, as_json=args.json)
        elif args.command == "benchmark":
            return benchmark_command(args)
        elif args.command == "knowledge":
            output = knowledge_command(args)
            if type(output) is int:  # an exit status from serve or backtest
                return output
        elif args.command == "keys":
            if args.key_action == "list":
                output = provider_keys.list_keys(args.profile, *repo_project(args.project))
            else:
                output = provider_keys.run(args.key_action, args.profile, args.model,
                                           key_stdin=getattr(args, "key_stdin", False))
        elif args.command == "code":
            def start():
                with opencode_adapter.termination_requested() as cancelled:
                    return coding.run(
                        args.profile, args.project, args.name, args.model, args.runtime,
                        args.directory, args.gateway, args.prompt, args.timeout,
                        cancelled=cancelled, instructions=args.instructions,
                        state_dir=args.state_dir, session=args.session,
                        use_case=args.use_case, stored_answers=args.stored_answers,
                        **({"tool_result_cache": False} if args.no_result_cache else {}),
                        **({"pair": args.pair} if args.pair else {}),
                        **({"require_knowledge_tools": True} if args.require_knowledge_tools else {}),
                        **({"max_usd": args.max_usd, "cost_rates": args.cost_rates}
                           if args.max_usd is not None else {}),
                        notify=lambda message: print(message, file=sys.stderr),
                        **coding_knowledge(args),
                        **({"trim": False} if args.no_trim else {"trim": True} if args.trim else {}),
                    )

            try:
                result = start()
            except SignInExpired as expired:
                # ST29, D190: in a terminal, offer to sign in again, then ask to start.
                result = sign_in_again.recover(expired, start, args.profile)
                if result is None:
                    return 1
            print(result.stdout, end="")
            print(result.stderr, end="", file=sys.stderr)
            return result.returncode
        else:
            project_id, name = repo_project(
                args.project, getattr(args, "name", None),
                need_name=args.command == "register-project")
            output = project_command(
                args.command, args.profile, project_id, name,
                notify=lambda message: print(message, file=sys.stderr))
        print(output)
    except SignInExpired as expired:
        print(sign_in_again.EXPIRED_NOT_SAVED if args.command == "use"
              else sign_in_again.expired_message(
                  expired, args.command, getattr(args, "key_action", None)),
              file=sys.stderr)
        return 1
    except (ProfileError, ConnectionError, project_identity.ProjectIdentityError,
            settings_file.SettingsError, knowledge_map.MapError,
            knowledge_build.BuildError) as error:
        print(str(error), file=sys.stderr)
        return 1
    except opencode_adapter.CostCapped as capped:
        # Stopped like a time limit, with its own exit status (125) and words.
        print(getattr(capped, "output", None) or "", end="")
        notes = getattr(capped, "keeplane_notes", "")
        if notes:
            print(notes)
        print("Coding turn stopped at its cost cap of $%s%s; review any edits before retrying."
              % (format(capped.cap, "f"),
                 " (%s)" % capped.reason if getattr(capped, "reason", None) else ""),
              file=sys.stderr)
        return 125
    except subprocess.TimeoutExpired as expired:
        # Task 013-22: what the runtime wrote before it was stopped is kept, then
        # the closing notes of installed packages, then the message.
        print(getattr(expired, "output", None) or "", end="")
        notes = getattr(expired, "keeplane_notes", "")
        if notes:
            print(notes)
        print("Coding turn timed out; review any edits before retrying.", file=sys.stderr)
        return 124
    except opencode_adapter.Cancelled:
        print("Coding turn terminated; review any edits before retrying.", file=sys.stderr)
        return 143
    except KeyboardInterrupt:
        print("Cancelled.", file=sys.stderr)
        return 130
    except substitution.Refused as error:
        # The runtime would expand `{env:` or `{file:` in this text: say which.
        print(str(error), file=sys.stderr)
        return 1
    except (ValueError, TypeError, OSError) as error:
        # The kind only, never the text: it can hold a path or a value.
        print("Cannot complete this Keeplane command securely (reason: %s)."
              % failure_kind(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
