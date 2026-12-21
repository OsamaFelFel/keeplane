"""Run a local coding turn with the signed-in account in the current repo's project."""

import json
import os
import shutil
import socket
from pathlib import Path
from urllib.parse import urlsplit

if __package__:
    from . import (
        answer_store,
        benchmark_answers,
        caching_settings,
        knowledge_access,
        knowledge_map,
        knowledge_turn_notes,
        knowledge_turn_record,
        model_pair,
        opencode_adapter,
        project_identity,
        provider_keys,
        result_cache,
        result_store,
        result_trim,
        settings_file,
        substitution,
        usage,
        usage_journal,
    )
    from .credential_profile import ProfileError, opened
    from .project_registration import register
    from .server_connection import (
        ConnectionError,
        KeeplaneUnavailable,
        SignInExpired,
        Unreachable,
        account,
        gateway_endpoint,
        model_alternatives,
        model_choice,
        model_price,
        caching_settings as server_caching_settings,
        models,
        prompt_caching,
        prompt_caching_answer,
        request,
        web_turn as server_web_turn,
    )
else:
    import answer_store
    import benchmark_answers
    import caching_settings
    import knowledge_access
    import knowledge_map
    import knowledge_turn_notes
    import knowledge_turn_record
    import model_pair
    import opencode_adapter
    import project_identity
    import provider_keys
    import result_cache
    import result_store
    import result_trim
    import settings_file
    import substitution
    import usage
    import usage_journal
    from credential_profile import ProfileError, opened
    from project_registration import register
    from server_connection import (
        ConnectionError,
        KeeplaneUnavailable,
        SignInExpired,
        Unreachable,
        account,
        gateway_endpoint,
        model_alternatives,
        model_choice,
        model_price,
        caching_settings as server_caching_settings,
        models,
        prompt_caching,
        prompt_caching_answer,
        request,
        web_turn as server_web_turn,
    )


NO_MODELS = ("No models are available for this project yet, so nothing was sent. "
             "Ask an admin to add a model, or approve one for this project's class, "
             "in Models and routing.")

UNAVAILABLE = ("{requested} is approved for this project but can't be used right now, so "
               "nothing was sent. Choose another model allowed for this project, or ask "
               "an admin to check it in Models and routing.")

# Spec 004 ST16, owner decision of 31 October 2026: the gateway has already
# retried a model that is down; Keeplane never switches it, it tells the developer.
STOPPED = {
    "down": "{model} is unavailable right now, so this task stopped. ",
    "too_big": "This task is too big for {model}'s context, so it stopped. ",
}
# Wording decided by the associate product owner for task 009-07.
SWITCH = {
    "down": "Wait and try again, or run `keeplane use <model>` with another model "
            "allowed for this project",
    "too_big": "Make the task smaller, or run `keeplane use <model>` with another "
               "model allowed for this project",
}
# Owner decision on governance issue #52: the task was sent and failed, so the
# ST12 "nothing was sent" message is not used when no other model is allowed.
NO_OTHER_MODEL = {
    "down": ("{model} is unavailable right now and no other model is allowed for "
             "this project. Wait and try again, or ask your admin to set up "
             "another model."),
    # Product decision on governance issue #57: same pattern as #52.
    "too_big": ("This task is too big for {model}'s context and no other model is "
                "allowed for this project. Make the task smaller, or ask your admin "
                "to set up a model with a larger context."),
}
# How providers and runners word a context-length refusal. The llama.cpp
# server, Keeplane's local runner, answers "request (N tokens) exceeds the
# available context size (M tokens), try increasing it" with the error type
# "exceed_context_size_error".
CONTEXT_SIGNS = ("context_length_exceeded", "maximum context length", "context window",
                 "contextoverflow", "prompt is too long", "too many tokens",
                 "exceeds the available context size", "exceed_context_size_error")

REASONS = {
    "missing": "No provider key is added for {requested}",
    "refused": "The provider refused your key for {requested}",
    "outdated": "Your provider key for {requested} was saved for an earlier model setup",
}


NO_GATEWAY = ("Keeplane doesn't know your gateway address yet, so nothing was sent. "
              "Pass --gateway with the address your admin gave you, ending in /v1.")

NO_ROUTED_MODEL = ("None of the models allowed for this project can be used right now, "
                   "so nothing was sent. Choose one with `keeplane use <model>`; "
                   "`keeplane models` lists them.")

# Spec 004 ST17 (D105, D150): which model a task uses, and which one answered.
# Wording decided by the associate product owner for task 009-07.
USING_PICK = ("Using {model} for this task, chosen by Keeplane. "
              "Run `keeplane use <model>` to choose another.")
USING_SWITCH = ("Using {model} for this task, as you chose with `keeplane use`. "
                "Run `keeplane use --auto` to let Keeplane choose.")
ANSWERED_BY = "Answered by {models}."
# A developer can't switch to a model the project doesn't allow (keeplane #178).
SWITCH_NOT_ALLOWED = ("You switched this repo to {model}, but it isn't allowed for this "
                      "project any more{sent}. Run `keeplane use <model>` with a model "
                      "`keeplane models` lists, or `keeplane use --auto` to let "
                      "Keeplane choose.")
NOTHING_SENT = ", so nothing was sent"
PROJECT_REFUSED = "Nothing was sent."
# The server's refusal of a model the project doesn't allow, as opposed to,
# for example, "This project is unavailable".
MODEL_REFUSED = "This model is not eligible for the project"
# The switch stays saved when the developer's own key can't be used for it.
OWN_KEY = {
    "missing": "is missing",
    "refused": "is refused",
    "outdated": "is out of date",
}
OWN_KEY_NO_OTHER = ("Your own key for {model} {state}, and no other allowed model is "
                    "available for this project. Run `keeplane keys list` to see your keys.")
SWITCH_UNAVAILABLE = ("{model} is approved for this project but can't be used right now. "
                      "Try again in a few minutes.")
UNMARKED = "Your `keeplane use` choice isn't shown in this list until the file is fixed."
OWN_KEY_MOVED = ("Your own key for {model} {state}, so {task} uses {other}. "
                 "Run `keeplane keys list` to see your keys.")

# 009-15 (ADR 028): an outage, not the model, stopped the turn. Either the
# gateway didn't answer, or it refused because Keeplane's check couldn't run
# (the app or its database down or restarting). The sign-in still works.
GATEWAY_DOWN = ("Keeplane's gateway can't be reached right now, so this task stopped "
                "and nothing {more}was sent. Try again in a few minutes, or ask your "
                "admin to check the gateway.")
# Wording decided by the associate product owner: `code` couldn't connect to
# Keeplane at all, or Keeplane said it is unavailable (502, 503 or 504),
# before the task started. A TLS or certificate problem keeps its own message.
START_UNAVAILABLE = ("Keeplane isn't available right now, so nothing was sent. Try "
                     "again in a few minutes, or ask your admin to check Keeplane.")
SERVER_DOWN = ("Keeplane isn't available right now, so this task stopped and nothing "
               "{more}was sent. Try again in a few minutes, or ask your admin to check "
               "Keeplane.")

# The reason Keeplane gives with its 503 when its gateway, not Keeplane itself,
# is why it can't choose a model.
GATEWAY_REASON = "Keeplane's gateway can't be reached"

# What the gateway's refusal says when Keeplane's check couldn't run, so the
# request never reached a model (D177): agentgateway's own text, then
# Keeplane's reasons when its storage or check is down. Gateway 1.6 says
# "external authorization failed", 1.8 says "authorization failed" (also for a
# plain policy denial, which is why an outage also needs Keeplane not to
# answer); a CLI may talk to a server on either, so both are recognised.
CHECK_REFUSALS = ("external authorization failed",
                  "authorization failed",
                  "keeplane storage is unavailable",
                  "gateway authorization is unavailable")

# Spec 004 ST11 (ADR 030): the provider refused the developer's own key during
# a task, and the server's recheck confirmed it.
KEY_REFUSED = ("The provider refused your own key for {model}, so this task stopped. "
               "Replace it with `keeplane keys set --model {model}`. "
               "Run `keeplane keys list` to see your keys.")

NO_RUNTIME = ("Keeplane can't find OpenCode V2 " + opencode_adapter.VERSION + ". Install "
              "it, then put `opencode` on your PATH, pass --runtime PATH, or set "
              '"runtime" in your Keeplane settings file.')

WRONG_RUNTIME = ("Keeplane needs OpenCode V2 " + opencode_adapter.VERSION + ", and {path} "
                 "is another version or doesn't run. Install " + opencode_adapter.VERSION
                 + ", then put it on your PATH, pass --runtime PATH, or set \"runtime\" in your "
                 "Keeplane settings file.")

NOT_ALLOWED = "This model is not currently allowed for the project."


def not_allowed(message):
    """Keeplane's own refusal of a model; a benchmark that asked is told it was not the provider's."""
    benchmark_answers.mark("not_allowed")
    return ConnectionError(message)
PAIR_AND_MODEL = ("--pair chooses the executor model, so --model can't be used with it. "
                  "Nothing was sent.")

TASK_MODEL_FIELDS = {"project_id", "requested_model_id", "persona", "level",
                     "model_id", "chosen_by", "reason"}
CHOSEN_BY = {None, "developer", "persona_rule", "complexity_level", "first_allowed"}
KEY_REASONS = {"missing", "refused", "outdated"}


def find_runtime(given=None):
    """OpenCode from --runtime, then the settings file, then PATH (ADR 030).

    The adapter checks the exact version before every turn.
    """
    if given:
        return str(Path(given).expanduser())
    try:
        saved = settings_file.runtime()
    except settings_file.SettingsError as error:
        raise ConnectionError(str(error)) from None
    if saved:
        return saved
    found = shutil.which("opencode")
    if found is None:
        raise ConnectionError(NO_RUNTIME)
    return found


def task_model(issuer, project_id, credential, switch=None, *, persona=None, level=None):
    """Ask the server which allowed model a task with no --model goes to.

    The developer's saved switch is sent as ``model_id``: the server puts it
    before persona rules and levels, refuses it with 403 when the project
    doesn't allow it, and moves the task in its routing order only when the
    developer's own key for it can't be used (``reason``). The CLI names no
    persona or level yet; judging a task's level is task 004-03.
    """
    query = {name: value for name, value in
             (("model_id", switch), ("persona", persona), ("level", level))
             if value is not None} or None
    body = request(issuer, "/api/runtime/projects/" + project_id + "/task-model",
                   credential, query=query)
    try:
        data = json.loads(body)
        if (not isinstance(data, dict) or set(data) != TASK_MODEL_FIELDS
                or data["project_id"] != project_id
                or data["requested_model_id"] != switch
                or data["persona"] != persona or data["level"] != level
                or data["chosen_by"] not in CHOSEN_BY
                or (data["model_id"] is None) != (data["chosen_by"] is None)
                or (data["model_id"] is not None and (
                    not isinstance(data["model_id"], str)
                    or not 0 < len(data["model_id"]) <= 256
                    or any(ord(c) < 32 or ord(c) == 127 for c in data["model_id"])))):
            raise ValueError
        reason = data["reason"]
        if switch is None:
            valid = reason is None and data["chosen_by"] != "developer"
        elif reason is None:
            valid = data["model_id"] == switch and data["chosen_by"] == "developer"
        elif reason == "unavailable":
            valid = data["model_id"] is None
        else:
            valid = (reason in KEY_REASONS and data["model_id"] != switch
                     and data["chosen_by"] != "developer")
        if not valid:
            raise ValueError
    except (ValueError, UnicodeError, RecursionError, TypeError):
        raise ConnectionError("The server returned an invalid model choice.") from None
    return data


def turn_prompt_caching(issuer, project_id, model, credential):
    """Whether this turn asks the gateway for provider prompt caching (D108).

    Only when the server says this model takes the markers (an anthropic
    model; others get none) and the project's data class allows it. An older
    server, or any answer the CLI can't use, means off: caching is an
    optimisation, so it never stops a turn. A sign-in that expired still does.
    """
    try:
        return prompt_caching(issuer, project_id, model, credential)
    except SignInExpired:
        raise
    except (ConnectionError, Unreachable, KeeplaneUnavailable):
        return False


def turn_caching_settings(issuer, project_id, credential, directory, use_case, requested):
    """The resolved switches for this turn, with what the server holds (ADR 034 section 7).

    An older server has no organisation level and can't say whether a data class
    allows stored answers, so they are not allowed. Caching is an optimisation,
    so a server that can't answer now never stops the turn: the ceilings the CLI
    can't read are treated as not allowed (never widened) and the turn goes on.
    A sign-in that expired still stops it.
    """
    try:
        held = server_caching_settings(issuer, project_id, credential)
    except SignInExpired:
        raise
    except (ConnectionError, Unreachable, KeeplaneUnavailable):
        held = {"ceilings": {"provider_caching": False, "stored_answers": False},
                "organisation": None, "unreadable": True}
    else:
        try:
            caching_settings.check_organisation(held["organisation"])
            caching_settings.check_ceilings(held["ceilings"])
        except caching_settings.SettingsError:
            # An answer Keeplane can't use: never widen, and don't stop the turn.
            held = {"ceilings": {"provider_caching": False, "stored_answers": False},
                    "organisation": None, "unreadable": True}
    try:
        resolved = caching_settings.load(directory, use_case, ceilings=held["ceilings"],
                                         organisation=held["organisation"],
                                         requested=requested)
    except caching_settings.SettingsError as error:
        raise ConnectionError(str(error)) from None
    if held.get("unreadable"):
        resolved.warnings.append(
            "The server's caching settings could not be read, so provider caching "
            "and stored answers are off for this task.")
    return resolved


def show_caching(profile_path, signed_in, project_id, directory, use_case, notify=None):
    """The resolved caching switches and where each value came from (``keeplane caching show``).

    Signed in, the server's levels (the data class ceilings, the organisation)
    are included; signed out, only the built-in defaults, the project file and
    the use case are, and the output says so.
    """
    directory = Path(directory).expanduser().resolve(strict=True)
    ceilings = organisation = None
    note = "Signed out: the server's levels (data class, organisation) are not included."
    try:
        if signed_in:
            with opened(profile_path) as profile:
                credential = profile.load()
                held = server_caching_settings(credential.issuer, project_id,
                                               credential.access_token)
            ceilings, organisation = held["ceilings"], held["organisation"]
            note = "Includes the server's levels for this project."
        resolved = caching_settings.load(directory, use_case, ceilings=ceilings,
                                         organisation=organisation)
    except caching_settings.SettingsError as error:
        raise ConnectionError(str(error)) from None
    return "\n".join([resolved.table(), note] + resolved.warnings)


def turn_cache_adapter(issuer, project_id, model, credential):
    """``(markers, provider kind)`` for this turn's model (ADR 034 section 3).

    The same question as ``turn_prompt_caching``, which also says the kind. An
    older server, or any answer the CLI can't use, means no markers and the kind
    ``other``: all input counted as new, nothing added to requests.
    """
    try:
        return prompt_caching_answer(issuer, project_id, model, credential)
    except SignInExpired:
        raise
    except (ConnectionError, Unreachable, KeeplaneUnavailable):
        return False, "other"


def chosen_model(issuer, project_id, model, credential, notify, *, switched=False):
    """Use another allowed model when the requested one needs the developer's key."""
    try:
        choice = model_choice(issuer, project_id, model, credential)
    except ConnectionError as error:
        if error.status == 404:
            return model  # An older server has no choice route; the gateway still checks.
        raise
    return moved_for_key(model, choice["reason"], choice["model_id"], notify,
                         switched=switched)


def moved_for_key(model, reason, other, notify, *, switched=False):
    """The model to use after the server's answer for a requested model.

    For the developer's saved switch the task moves and the switch stays; the
    notice says why (associate product owner, task 009-07).
    """
    if reason is None:
        return model
    if reason == "unavailable":
        raise ConnectionError(UNAVAILABLE.format(requested=model), 503)
    why = REASONS[reason].format(requested=model)
    fix = "keeplane keys set --model " + model
    action = "Add one" if reason == "missing" else "Replace it"
    if other is None:
        raise ConnectionError(
            "Add or replace your provider key: " + why
            + ", and no other allowed model is available for this project. Run `"
            + fix + "`.", 403)
    if switched:
        notify(OWN_KEY_MOVED.format(model=model, state=OWN_KEY[reason],
                                    task="this task", other=other))
    else:
        notify(why + "; using " + other + " instead. " + action + " with `" + fix + "`.")
    return other


def saved_switch(project_id):
    """The developer's `keeplane use` switch for this project, or None.

    A settings file the CLI can't trust stops a turn: it also names the
    runtime the CLI runs.
    """
    try:
        return settings_file.project_model(project_id)
    except settings_file.SettingsError as error:
        raise ConnectionError(str(error)) from None


class SwitchNotAllowed(ConnectionError):
    """The server refused the saved switch: the project doesn't allow it any more."""


def _route(issuer, project_id, credential, switch):
    """The task-model answer, or None from an older server without the route.

    A 403 for the switch itself means the project doesn't allow it any more;
    any other refusal keeps the server's own reason.
    """
    try:
        return task_model(issuer, project_id, credential, switch)
    except SignInExpired:
        raise
    except ConnectionError as error:
        if error.status == 404:
            return None
        if error.status == 403 and switch is not None and error.detail == MODEL_REFUSED:
            benchmark_answers.mark("not_allowed")
            raise SwitchNotAllowed(
                SWITCH_NOT_ALLOWED.format(model=switch, sent=NOTHING_SENT), 403) from None
        if error.status == 403 and error.detail:
            # Its own sentence with one full stop, then what happened (associate
            # product owner); only `code` prints it, so nothing was sent.
            raise ConnectionError(
                error.detail.rstrip(". ") + ". " + PROJECT_REFUSED, 403) from None
        raise


def routed_model(issuer, project_id, credential, allowed, notify):
    """The model for a turn with no --model: the switch, else Keeplane's pick."""
    switch = saved_switch(project_id)
    if switch is not None and switch not in allowed:
        benchmark_answers.mark("not_allowed")
        raise ConnectionError(
            SWITCH_NOT_ALLOWED.format(model=switch, sent=NOTHING_SENT), 403)
    routed = _route(issuer, project_id, credential, switch)
    if switch is None:
        if routed is None:  # An older server: no task-model route.
            raise ConnectionError(NO_ROUTED_MODEL, 404)
        if routed["model_id"] is None:
            raise ConnectionError(NO_ROUTED_MODEL)
        if routed["model_id"] not in allowed:
            raise not_allowed(NOT_ALLOWED)
        notify(USING_PICK.format(model=routed["model_id"]))
        return routed["model_id"]
    if routed is None:
        # An older server: the switch goes through the model-choice route.
        model = chosen_model(issuer, project_id, switch, credential, notify,
                             switched=True)
    else:
        model = moved_for_key(switch, routed["reason"], routed["model_id"], notify,
                              switched=True)
    if model == switch:
        notify(USING_SWITCH.format(model=switch))
    return model


def current_choice(issuer, project_id, credential, allowed):
    """What the next task uses, for `keeplane models`.

    Returns (model or None, "you", "keeplane" or None, notices). Only the mark
    is lost when the choice can't be worked out; the list still shows.
    """
    try:
        switch = settings_file.project_model(project_id)
    except settings_file.SettingsError as error:
        return None, None, [str(error) + " " + UNMARKED]
    if switch is not None and switch not in allowed:
        return None, None, [SWITCH_NOT_ALLOWED.format(model=switch, sent="")]
    try:
        routed = _route(issuer, project_id, credential, switch)
    except SwitchNotAllowed:
        return None, None, [SWITCH_NOT_ALLOWED.format(model=switch, sent="")]
    except SignInExpired:
        raise
    except ConnectionError:
        routed = False  # The server can't say now; only the mark may be missing.
    if switch is None:
        model = routed["model_id"] if routed else None
        return (model, "keeplane", []) if model in allowed else (None, None, [])
    if not routed or routed["reason"] is None:
        return switch, "you", []  # An older or unavailable server: the switch stands.
    if routed["reason"] == "unavailable":
        return None, None, [SWITCH_UNAVAILABLE.format(model=switch)]
    other = routed["model_id"]
    if other is None or other not in allowed:
        return None, None, [OWN_KEY_NO_OTHER.format(
            model=switch, state=OWN_KEY[routed["reason"]])]
    return other, "keeplane", [OWN_KEY_MOVED.format(
        model=switch, state=OWN_KEY[routed["reason"]], task="your next task",
        other=other)]


def answered_by(stdout, model, allowed):
    """Every allowed model the runtime's events name, in order; else the one sent."""
    names = []
    for event in _events(stdout):
        for key, value in _walk(event):
            if key in ("modelID", "model_id", "model") and isinstance(value, str):
                value = value.removeprefix(opencode_adapter.PROVIDER + "/")
                if value in allowed and value not in names:
                    names.append(value)
    names = names or [model]
    return ANSWERED_BY.format(models=usage.joined(names))


def _walk(value, depth=0):
    """Yield (key, value) pairs of a decoded error event, bounded in depth."""
    if depth > 8:
        return
    if isinstance(value, dict):
        for key, item in value.items():
            yield key, item
            yield from _walk(item, depth + 1)
    elif isinstance(value, list):
        for item in value[:64]:
            yield from _walk(item, depth + 1)


def _events(stdout):
    for line in stdout.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict):
            yield event


def gateway_refused_sign_in(stdout):
    """None, or whether earlier steps went out before the gateway said 401.

    The runtime prints an event only once a model step has started, so any event
    before the 401 error means part of the task had already been sent.
    """
    earlier = False
    for event in _events(stdout):
        if event.get("type") == "error":
            if any(key in ("statusCode", "status") and type(value) is int and value == 401
                   for key, value in _walk(event)):
                return earlier
        else:
            earlier = True
    return None


def provider_refusal(stdout):
    """Whether one of the runtime's error events carries a 401 or 403.

    The gateway passes the provider's answer on, so a refused own key shows
    here like the gateway's own refusals; only the server's recheck tells
    them apart.
    """
    return any(
        key in ("statusCode", "status") and type(value) is int and value in (401, 403)
        for event in _events(stdout) if event.get("type") == "error"
        for key, value in _walk(event))


def model_problem(stdout):
    """Return "down", "too_big" or None for the runtime's error events.

    The gateway has already retried a model that is down: a 429 or 5xx that
    remains is final. A context-length refusal is never retried.
    """
    for event in _events(stdout):
        if event.get("type") != "error":
            continue
        statuses, text = set(), []
        for key, value in _walk(event):
            if key in ("statusCode", "status") and type(value) is int:
                statuses.add(value)
            elif isinstance(value, str):
                text.append(value.lower())
        text = " ".join(text).replace(" ", "")
        if any(sign.replace(" ", "") in text for sign in CONTEXT_SIGNS):
            return "too_big"
        if any(status == 429 or 500 <= status <= 599 for status in statuses):
            return "down"
    return None


def error_statuses(stdout):
    """Every HTTP status in the runtime's error events."""
    return {
        value
        for event in _events(stdout) if event.get("type") == "error"
        for key, value in _walk(event)
        if key in ("statusCode", "status") and type(value) is int
    }


def _reason(text):
    """The gateway's reason in an error field: plain text, or its JSON ``error``."""
    try:
        data = json.loads(text)
    except (ValueError, RecursionError):
        data = text
    if isinstance(data, dict):
        data = data.get("error")
        if isinstance(data, dict):
            data = data.get("message")
    return data.strip().lower() if isinstance(data, str) else ""


def check_refused(stdout):
    """Whether an error event is the gateway's refusal before any model was tried.

    The gateway answers so when Keeplane's route check can't run: its own
    "external authorization failed" (1.6) or "authorization failed" (1.8) when
    the app doesn't answer, or Keeplane's
    reason, passed on, when its storage is down. Only the error's message, or
    the answer's body the runtime keeps beside it, counts, and only when the
    reason starts with one of these: a model's error that merely mentions one
    is not Keeplane being down.
    """
    return any(
        _reason(value).startswith(CHECK_REFUSALS)
        for event in _events(stdout) if event.get("type") == "error"
        for key, value in _walk(event)
        if key in ("message", "responseBody") and isinstance(value, str))


def outage(result, issuer, credential):
    """GATEWAY_DOWN or SERVER_DOWN when an outage stopped a failed turn, else None.

    The relay says when the gateway didn't answer. Otherwise it is an outage
    only when the request never reached a model (D177): the gateway refused it
    because Keeplane's check couldn't run, and Keeplane itself doesn't answer,
    or answers with a 5xx, straight afterwards. A model that was tried and
    failed keeps its ST16 message, even while Keeplane is down.
    """
    more = "more " if any(
        isinstance(row, dict) and row.get("requests")
        for row in (getattr(result, "usage", None) or {}).values()) else ""
    if getattr(result, "gateway_unreachable", 0):
        return GATEWAY_DOWN.format(more=more)
    if not (any(status == 403 or 500 <= status <= 599
                for status in error_statuses(result.stdout))
            and check_refused(result.stdout)):
        return None
    try:
        account(issuer, credential)
    except Unreachable:
        return SERVER_DOWN.format(more=more)
    except ConnectionError as error:
        if error.status is not None and 500 <= error.status <= 599:
            return SERVER_DOWN.format(more=more)
    return None


def gateway_answers(gateway, timeout=5):
    """Whether anything accepts a connection at the gateway's address."""
    url = urlsplit(gateway)
    try:
        port = url.port or (443 if url.scheme == "https" else 80)
        socket.create_connection((url.hostname, port), timeout=timeout).close()
    except (OSError, ValueError):
        return False
    return True


def start_outage(error, gateway, keeplane_answered):
    """The message for an outage that stopped `code` before the runtime started.

    GATEWAY_DOWN when Keeplane answered the sign-in check and then said it
    was unavailable because its gateway is (its reason, when the CLI gets
    it), or the CLI can't connect to the gateway either. Otherwise
    START_UNAVAILABLE: Keeplane itself is down or not answering.
    """
    if (keeplane_answered and isinstance(error, KeeplaneUnavailable)
            and error.status == 503
            and (error.detail == GATEWAY_REASON or not gateway_answers(gateway))):
        return GATEWAY_DOWN.format(more="")
    return START_UNAVAILABLE


def problem_message(problem, model, alternatives):
    """Tell the developer what happened and which allowed models they may choose."""
    message = STOPPED[problem].format(model=model)
    if alternatives is None:
        return message + SWITCH[problem] + "; `keeplane models` lists them."
    if not alternatives:
        return NO_OTHER_MODEL[problem].format(model=model)
    return message + SWITCH[problem] + ": " + ", ".join(alternatives) + "."


KNOWLEDGE_OFF_NOTICE = ("The knowledge base is switched off for this project "
                        "(the knowledge_layers setting), so this task runs without it.")
KNOWLEDGE_OFF = ("The knowledge base is switched off for this project (the knowledge_layers "
                 "setting), but this run needs it, so nothing was sent.")
NO_TOOLS_NOTICE = ("No knowledge tools reached the model: the tool server did not list them "
                   "in time, so this task ran without them.")
OFFERED_PREFIX = "Knowledge tools offered to the model: "


def offered_line(offered):
    """The one line that says which knowledge tools the model was offered (names only)."""
    if not offered:
        return OFFERED_PREFIX + "0\n"
    return OFFERED_PREFIX + "{} ({})\n".format(len(offered), ", ".join(offered))


def turn_notes(base, index_path, prompt, notify):
    """The closing notes of installed packages for a turn that ended, or "".

    Only with a knowledge base and an index folder (where the turn's record is
    kept). A warning goes to ``notify``; nothing here fails a turn.
    """
    if base is None or index_path is None:
        return ""
    text, warnings = knowledge_turn_notes.collect(base, index_path, prompt)
    for warning in warnings:
        if notify:
            notify(warning)
    return text


def trimming_setup(directory, project_id, trim, notify):
    """``(Settings, tools)`` for trimming and the tool-result cache, or ``(None, None)``.

    ADR 034 sections 4 and 5. The tool-result cache is on unless turned off
    (``trim`` False, or ``KEEPLANE_TRIM=0``). Whether old output is trimmed is
    decided by the caching settings and the provider (on by default). The tool server that gives
    trimmed output back goes with the cache: if the cache can't be made, or a path
    would be expanded by the runtime, neither is used and the turn is as it was.
    """
    if trim is False or (trim is None and os.environ.get("KEEPLANE_TRIM") == "0"):
        return None, None
    folder = result_cache.folder_for(project_id)
    try:
        for name, path in (("repo path", directory), ("result cache path", folder)):
            # As given and as resolved: the runtime expands either spelling.
            knowledge_access.check_path(str(path), name)
            knowledge_access.check_path(os.path.realpath(str(path)), name)
        cache = result_cache.Cache(folder)
    except (substitution.Refused, OSError):
        if notify:
            notify("Keeplane couldn't use its tool-result cache here, so old tool output "
                   "is not trimmed in this task. The task runs anyway.")
        return None, None
    result_cache.clear_stats(folder)
    return (result_trim.Settings(cache, str(directory)),
            {"repo": str(directory), "results": str(folder)})


NO_CAP_BASIS = ("A cost cap needs rates or a provider that reports its charge: this "
                "model has no price on the server. Give its rates with --cost-rates, or "
                "run without --max-usd.")


def cap_rates(issuer, token, models, given=None):
    """Dollars per million tokens by kind, for a turn's cost cap: ``{model: rates}``.

    ``given`` (``{"new", "write", "read", "output"}``) is used for the first model when
    the caller knows the exact rates; otherwise each model's list rates come from the
    server, which has no cache discount (every input kind at the input rate), so the
    estimate can only be too high, never too low. A model with no price has no entry:
    only the provider's own charges count for it.
    """
    rates = {}
    for index, model in enumerate(models):
        if given is not None and index == 0:
            rates[model] = dict(given)
            continue
        price = model_price(issuer, model, token)["price"]
        if price is not None:
            rates[model] = {"new": price["input_per_million"],
                            "write": price["input_per_million"],
                            "read": price["input_per_million"],
                            "output": price["output_per_million"]}
    return rates


def store_installed():
    """Whether a result store is installed (one is all the cache will use)."""
    try:
        return len(result_store.entry_points()) == 1
    except Exception:  # noqa: BLE001 - an unreadable list is no store
        return False


def run(profile_path, project_id, name, model, binary, directory, gateway, prompt,
        timeout=300, *, cancelled=None, instructions=(), state_dir=None, session=None,
        notify=None, knowledge=None, index=None, trim=None, use_case="coding",
        stored_answers=None, tool_result_cache=None, pair=None,
        require_knowledge_tools=False, max_usd=None, cost_rates=None):
    """One coding turn. Only the profile and prompt are needed (Spec 009 ST30).

    Tool results are kept by commit (ADR 034) unless ``trim`` is False or
    ``KEEPLANE_TRIM=0``. Old tool output is trimmed only when trimming is turned on
    as the caching settings and the provider decide (ADR 034 section 4): with a provider
    cache in use only near the model's limit, otherwise by rule. On by default.

    The project comes from the repo, the gateway from the profile, the model
    from the developer's `keeplane use` switch or the server's task-model
    route, and the runtime from the settings file or PATH; each given value
    overrides.

    ``pair`` names a pair of an executor and an advisor model (ADR 035 section 5, ``model_pair``):
    the pair's executor is the model, and the advisor is asked for a plan and when the
    executor is stuck. `keeplane benchmark run --pair` passes its pair here too.
    """
    if gateway is not None:
        gateway = gateway_endpoint(gateway)
    directory = Path(directory).expanduser().resolve(strict=True)
    if not directory.is_dir():
        raise ValueError("Choose a working repository directory.")
    # ADR 034 section 7: the project's own file and the use case, before anything
    # is sent; the server's levels are added once the project is known to it.
    requested = {} if stored_answers is None else {"stored_answers": stored_answers}
    if trim is True:
        requested["trimming"] = True  # only turns on what every level allows
    if tool_result_cache is not None:
        requested["tool_result_cache"] = tool_result_cache  # False: keep recall, not answers
    try:
        early = caching_settings.load(directory, use_case, requested=requested)
    except caching_settings.SettingsError as error:
        raise ConnectionError(str(error)) from None
    # Spec 013 K3: the repo's knowledge base, if it has one; a path given with
    # --knowledge that holds none is refused before anything is sent.
    if require_knowledge_tools and not early.on("knowledge_layers"):
        raise ConnectionError(KNOWLEDGE_OFF)
    try:
        base = (knowledge_access.find(directory, knowledge)
                if early.on("knowledge_layers") else None)
    except ValueError as error:
        raise ConnectionError(str(error)) from None
    index_path = None
    if base is not None:
        try:
            index_path = knowledge_access.index_folder(directory, index)
        except substitution.Refused as error:
            raise ConnectionError(str(error)) from None
        except (ValueError, knowledge_map.MapError):
            # No Git folder to keep an index in, or no Git: the overview and the
            # conventions are still given, without the question tools.
            if notify:
                notify(knowledge_access.NO_INDEX_FOLDER)
    if index_path is not None:
        # The index may be missing or built from another commit: say how to
        # build it, and carry on (K3).
        advice = knowledge_access.freshness(directory, index_path, index is not None)
        if advice and notify:
            notify(advice)
    project = project_identity.resolve(directory, project_id, name)
    project_id = project.id
    binary = find_runtime(binary)
    with opened(profile_path) as profile:
        credential = profile.load()
        if gateway is None:
            # The address the server gave at sign-in (task 009-02), once saved.
            saved = getattr(credential, "gateway", None)
            if not saved:
                raise ConnectionError(NO_GATEWAY)
            gateway = gateway_endpoint(saved)
        # 009-15: the checks before the runtime starts. Keeplane not answering,
        # or answering that it is unavailable, means nothing was sent.
        actor = None
        try:
            actor = account(credential.issuer, credential.access_token)
            if actor["id"] != credential.actor_id:
                raise ProfileError("The server account changed; sign in again.")
            register(credential.issuer, project_id, project.name, credential.access_token)
            # Usage an earlier turn sent and did not report (it was stopped).
            usage_journal.recover(profile_path, credential)
            catalog = models(credential.issuer, project_id, credential.access_token)
            if not catalog["models"]:
                raise ConnectionError(NO_MODELS)
            allowed = {row["id"] for row in catalog["models"]}
            secrets = (credential.access_token, credential.refresh_token)

            def report(message):
                for secret in secrets:
                    message = message.replace(secret, "[redacted]")
                if notify:
                    notify(message)

            pair_turn = None
            if pair is not None:
                if model is not None:
                    raise ConnectionError(PAIR_AND_MODEL)
                # The server checks both models for this project and developer; the
                # executor is never swapped for another model (ADR 035 section 5).
                chosen = model_pair.start(credential.issuer, project_id, pair,
                                          credential.access_token)
                if chosen.executor not in allowed or chosen.advisor not in allowed:
                    raise not_allowed(NOT_ALLOWED)
                if chosen.note:
                    report(chosen.note)
                model = chosen.executor
                pair_turn = model_pair.Turn(chosen, project_id)
            elif model is None:
                # The developer's `keeplane use` switch, else Keeplane's pick (ST17).
                model = routed_model(credential.issuer, project_id,
                                     credential.access_token, allowed, report)
                if model not in allowed:
                    raise not_allowed(NOT_ALLOWED)
            else:
                if model not in allowed:
                    raise not_allowed(NOT_ALLOWED)
                model = chosen_model(credential.issuer, project_id, model,
                                     credential.access_token, report)
                if model not in allowed:
                    raise not_allowed(NOT_ALLOWED)
            settings = turn_caching_settings(credential.issuer, project_id,
                                             credential.access_token, directory,
                                             use_case, requested)
            for warning in settings.warnings:
                report("Caching settings: " + warning)
            answer = turn_cache_adapter(credential.issuer, project_id, model,
                                        credential.access_token)
            cache, kind = answer[0], answer[1]
            window = getattr(answer, "window", None)
            kinds = kind
            if pair_turn is not None:
                # Each model's own provider kind goes with its usage report.
                kinds = {model: kind, pair_turn.advisor: turn_cache_adapter(
                    credential.issuer, project_id, pair_turn.advisor,
                    credential.access_token)[1]}
            cache = cache and settings.on("provider_caching")
            if base is not None and not settings.on("knowledge_layers"):
                if require_knowledge_tools:
                    raise ConnectionError(KNOWLEDGE_OFF)
                if notify:
                    notify(KNOWLEDGE_OFF_NOTICE)
                base, index_path = None, None  # a level above turned it off
            # ADR 036: the server records the turn when web access is on for the project.
            web_turn = server_web_turn(credential.issuer, project_id, credential.access_token)
            answers = None
            if settings.on("stored_answers"):
                # ADR 034 section 6: the folder is required, checked before the turn.
                try:
                    answers = answer_store.open_store(use_case, project_id, directory)
                except answer_store.StoreError as error:
                    raise ConnectionError(str(error)) from None
        except SignInExpired:
            raise
        except (Unreachable, KeeplaneUnavailable) as error:
            # Keeplane's own answer; a model the server says can't be used
            # right now keeps its own message.
            raise ConnectionError(
                start_outage(error, gateway, actor is not None)) from None
        if index_path is not None:
            knowledge_turn_record.clear(index_path)
        # ADR 034 section 7: the switches and numbers of the levels above.
        trimming, tools = trimming_setup(
            directory, project_id,
            False if not (settings.on("trimming") or settings.on("tool_result_cache"))
            else trim, report)
        if trimming is not None:
            if settings.on("trimming"):
                trimming.keep = settings.trimming["keep"]
                trimming.threshold = settings.trimming["characters"]
                trimming.batch = settings.trimming["batch"]
            else:
                trimming = None  # the tool-result cache stays on
        if tools is not None and not settings.on("tool_result_cache"):
            # Trimming still gives old output back by recall; read, search and
            # question answers are not kept by the tool server.
            tools = dict(tools, no_cache=True)
        # The routes of an installed result store stay closed unless one is in use.
        store_routes = (tools is not None and not tools.get("no_cache")
                        and store_installed())
        rates = None
        if max_usd is not None:
            rates = cap_rates(credential.issuer, credential.access_token,
                              [model] + ([pair_turn.advisor] if pair_turn is not None else []),
                              cost_rates)
            own = rates.get(model)
            if own is None:
                # Nothing to count the turn's cost by: refuse before the first request.
                raise ConnectionError(NO_CAP_BASIS)
            if not any(own.values()) and notify:
                notify("Cost cap: the rates for %s are all zero (a free model), so only "
                       "the provider's own charges count towards the cap." % model)
        # Every request is written to this journal as it is sent and answered, so a
        # turn that is killed is still reported by the next signed-in command.
        journal = usage_journal.Journal.start(
            profile_path, credential.issuer, project_id, credential.actor_id)
        try:
            result = opencode_adapter.run(
                binary, directory, gateway, model, prompt, credential.access_token,
                timeout, cancelled=cancelled, instructions=instructions,
                prompt_cache=cache, provider_kind=kind, context_window=window,
                state_dir=state_dir, session=session,
                **({} if pair_turn is None else {"pair": pair_turn}),
                account_context={"issuer": credential.issuer, "actor_id": actor["id"],
                                 "project_id": project_id},
                journal=journal,
                **({} if max_usd is None else {"max_usd": max_usd, "rates": rates}),
                **({} if answers is None else {"answers": answers}),
                **({} if base is None else {"knowledge": base, "index": index_path}),
                **({"require_knowledge_tools": True} if require_knowledge_tools else {}),
                **({} if tools is None else {"trimming": trimming, "tools": tools}),
                **({} if web_turn is None else {"web_turn": web_turn}),
                **({"server": credential.issuer, "ext_routes": store_routes}
                   if web_turn is not None or store_routes else {}),
            )
        except (FileNotFoundError, PermissionError):
            journal.close()
            raise ConnectionError(WRONG_RUNTIME.format(path=binary)) from None
        except (opencode_adapter.TimedOut, KeyboardInterrupt) as stopped:
            # Task 013-22: a turn that was stopped still used the model calls
            # the relay saw. Report them (a timeout is marked as one), keep the
            # partial event stream, and stop exactly as before.
            warning, accepted = usage_journal.report(
                journal, credential.issuer, project_id, credential.access_token,
                getattr(stopped, "usage", None),
                timed_out=(isinstance(stopped, opencode_adapter.TimedOut)
                           and not isinstance(stopped, opencode_adapter.CostCapped)),
                provider_kind=kinds)
            journal.close(remove=accepted)
            if warning and notify:
                notify(warning.rstrip("\n"))
            if pair_turn is not None and notify:
                notify(model_pair.report(pair_turn.summary(),
                                         getattr(stopped, "usage", None)).rstrip("\n"))
            if isinstance(stopped, opencode_adapter.TimedOut):
                # The closing note of installed packages still goes to the developer.
                notes = turn_notes(base, index_path, prompt, notify)
                if base is not None and index_path is not None:
                    # The tools were offered whatever way the turn ended: say so here too.
                    line = offered_line(getattr(stopped, "offered_tools", None))
                    notes = (notes.rstrip("\n") + "\n" if notes else "") + line.rstrip("\n")
                for secret in (credential.access_token, credential.refresh_token):
                    stopped.output = opencode_adapter.redacted(
                        stopped.output or "", secret)
                    notes = notes.replace(secret, "[redacted]")
                stopped.keeplane_notes = notes
            raise
        except opencode_adapter.KnowledgeToolsNotOffered as error:
            journal.close()
            raise ConnectionError(str(error)) from None
        except ValueError as error:
            journal.close()
            # The adapter's exact-version check; other ValueErrors stay generic.
            if str(error).startswith("This prototype requires OpenCode V2"):
                raise ConnectionError(WRONG_RUNTIME.format(path=binary)) from None
            raise
        if base is not None and index_path is not None:
            # Names only: which knowledge tools the model was offered (a backtest reads this).
            offered = getattr(result, "offered_tools", None)
            result.stderr += offered_line(offered)
            if offered == []:
                result.stderr += NO_TOOLS_NOTICE + "\n"
        if tools is not None:
            # Recalls and cache hits and misses of the turn's tool server; sent with
            # the usage report (ADR 034 section 10).
            result.tool_stats = result_cache.read_stats(tools["results"], strict=True)
        # ADR 032: what installed packages add after the turn, whatever its outcome.
        notes = turn_notes(base, index_path, prompt, notify)
        # ST11: a 401 or 403 on the developer's own key has the server recheck it
        # first. The server only answers a sign-in that still works, so a 401
        # it confirms as a refused key isn't an expired sign-in.
        key_refused = bool(result.returncode) and provider_refusal(result.stdout) and \
            provider_keys.refused_after_failure(credential.issuer, credential.access_token,
                                                project_id, model)
        refused = (gateway_refused_sign_in(result.stdout)
                   if result.returncode and not key_refused else None)
        if refused is not None:
            # ST29: the gateway refused the sign-in; nothing more is sent, not even
            # a request for other models.
            if notes:
                result.stdout = knowledge_turn_notes.add_to_answer(result.stdout, notes)
            for secret in secrets:
                result.stdout = result.stdout.replace(secret, "[redacted]")
                result.stderr = result.stderr.replace(secret, "[redacted]")
            # Requests already answered in this turn stay in the journal; the next
            # signed-in command reports them.
            journal.close()
            raise SignInExpired(more=refused, result=result)
        stopped = (outage(result, credential.issuer, credential.access_token)
                   if result.returncode and not key_refused else None)
        problem = (model_problem(result.stdout)
                   if result.returncode and not key_refused and not stopped else None)
        if key_refused:
            result.stderr += KEY_REFUSED.format(model=model) + "\n"
        elif stopped:
            result.stderr += stopped + "\n"
        elif problem:
            try:
                alternatives = model_alternatives(
                    credential.issuer, project_id, model, credential.access_token)
            except ConnectionError:
                alternatives = None  # An older server: the developer still gets the reason.
            result.stderr += problem_message(problem, model, alternatives) + "\n"
        elif not result.returncode:
            result.stderr += answered_by(result.stdout, model, allowed) + "\n"
        if pair_turn is not None:
            # The executor and the advisor on their own lines, each with its role.
            result.stderr += model_pair.report(pair_turn.summary(),
                                               getattr(result, "usage", None))
        # ADR 029: one usage report per model, from the gateway's answers.
        warning, accepted = usage_journal.report(
            journal, credential.issuer, project_id, credential.access_token,
            getattr(result, "usage", None), provider_kind=kinds,
            tool_stats=getattr(result, "tool_stats", None),
            trimming=trimming is not None, stored=answers is not None)
        result.stderr += warning
        # A report the server did not accept stays in the journal for the next command.
        journal.close(remove=accepted)
        if answers is not None:
            hits = sum(row.get("stored_answer_hits", 0)
                       for row in (getattr(result, "usage", None) or {}).values())
            if hits:
                result.stderr += ("{} answer{} replayed from the stored answers; no model "
                                  "was called for {}.\n".format(
                                      hits, "" if hits == 1 else "s",
                                      "it" if hits == 1 else "them"))
        # After the checks above have read the runtime's output, before redaction.
        if notes:
            result.stdout = knowledge_turn_notes.add_to_answer(result.stdout, notes)
        for secret in secrets:
            result.stdout = result.stdout.replace(secret, "[redacted]")
            result.stderr = result.stderr.replace(secret, "[redacted]")
        return result
