"""Run one experimental local coding turn through a protected gateway."""

import argparse
import getpass
import json
import os
import pwd
import re
import secrets
import signal
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import contextmanager, suppress
from pathlib import Path
from urllib.parse import urlsplit

if __package__:
    from . import (
        knowledge_access,
        request_settings,
        settings_file,
        substitution,
        usage_relay,
    )
    from .instructions import snapshot
    from .session_state import account_binding, managed
else:
    import knowledge_access
    import request_settings
    import settings_file
    import substitution
    import usage_relay
    from instructions import snapshot
    from session_state import account_binding, managed


VERSION = "2.2.6"
# Built-in runtime plugins turned off by a "-" directive: the web fetch tool,
# the web search tool and every hosted web search provider.
DISABLED_BUILTINS = (
    "-opencode.tool.webfetch",
    "-opencode.tool.websearch",
    "-opencode.websearch.*",
)
# D185: cloud models only through API keys, and only through the gateway.
# Every built-in provider plugin is turned off: they add the runtime's own
# sign-ins (ChatGPT and OpenAI subscriptions, GitHub Copilot, GitLab and
# others, with their OAuth listeners), local-runner discovery and package
# installs. The gateway provider comes from these settings, not a plugin.
DISABLED_PROVIDERS = ("-opencode.provider.*",)
PROVIDER = "keeplane"
PROVIDER_PACKAGE = "@opencode/ai/providers/openai-compatible"
# Only this settings' provider may be used; the catalogue's other providers
# (OpenAI, Anthropic and the rest) are removed before a turn starts.
PROVIDER_POLICIES = (
    {"action": "provider.use", "resource": "*", "effect": "deny"},
    {"action": "provider.use", "resource": PROVIDER, "effect": "allow"},
)
# ADR 029: ask for token usage on streamed answers (stream_options.include_usage).
MODEL_COMPATIBILITY = {"supportsUsageInStreaming": True}
# Spec 004 ST26: with the developer's max_tokens, the runtime writes its own
# output cap as max_tokens too (it would otherwise send max_completion_tokens),
# and the request body overlay then replaces that value with the developer's.
# One cap reaches the gateway, by the developer's name and value.
OWN_MAX_TOKENS = {"maxTokensField": "max_tokens"}
# Every request asks the provider not to store it. The runtime adds this itself
# only for some provider addresses, and the relay's is not one of them.
OWN_BODY = {"store": False}
SETTINGS_KEYS = frozenset({"providers", "model", "share", "snapshots", "websearch",
                           "plugins", "experimental"})
# Words that name a sign-in, a stored credential or a key anywhere in the
# settings. The gateway credential reaches the runtime only through
# KEEPLANE_RUNTIME_GRANT (a one-turn relay token), named in "env".
SIGN_IN_WORDS = ("auth", "login", "apikey", "accesstoken", "refreshtoken", "bearer",
                 "credential", "subscription", "accountid", "secret", "password")


class MachineSettings(ValueError):
    """Machine-wide runtime settings exist; the message names the path."""


MACHINE_SETTINGS_REFUSED = (
    "Found {path}. Keeplane does not run beside machine-wide OpenCode settings, "
    "because they would override its own, so nothing was sent. Ask whoever "
    "manages this computer to remove it."
)


def machine_settings_paths():
    """Where the runtime reads machine-wide settings on this computer.

    Nothing a user, a repository or the environment sets changes these.
    """
    if sys.platform != "darwin":
        return (Path("/etc/opencode"),)
    # The signed-in user's file, by the name in the user database (not $USER, which
    # anyone can set), and the "unknown" one: the name the runtime gets without $USER.
    try:
        user = pwd.getpwuid(os.geteuid()).pw_name
    except KeyError:
        user = "user"
    managed = Path("/Library/Managed Preferences")
    return (Path("/Library/Application Support/opencode"),
            managed / user / "ai.opencode.managed.plist",
            managed / "unknown" / "ai.opencode.managed.plist",
            managed / "ai.opencode.managed.plist")


def refuse_machine_settings():
    """Raise ``MachineSettings`` if any of those paths is there.

    Only asks whether it exists: nothing is followed or read. A path that
    cannot be looked at counts as there.
    """
    for path in machine_settings_paths():
        try:
            os.lstat(path)
        except (FileNotFoundError, NotADirectoryError):
            continue
        except OSError:
            pass
        raise MachineSettings(MACHINE_SETTINGS_REFUSED.format(path=path))


# The error a turn that reaches its time limit raises (for callers that don't run processes).
TimedOut = subprocess.TimeoutExpired


NOT_OFFERED_STOPPED = ("The knowledge tools were not offered to the model, so the turn was "
                       "stopped before any request was sent on.")


class KnowledgeToolsNotOffered(ValueError):
    """A turn that must offer the knowledge tools could not (or did not)."""


class CostCapped(subprocess.TimeoutExpired):
    """A turn stopped because its recorded cost reached its cap (``--max-usd``).

    Stopped and reported like a turn that reached its time limit: the model calls it
    made were answered and cost tokens. ``cap`` is the cap in US dollars.
    """

    cap = None
    reason = None


class Cancelled(KeyboardInterrupt):
    """SIGTERM requested termination of the active coding turn."""


class Termination:
    requested = False
    active = False

    def request(self, *_):
        self.requested = True
        if self.active:
            raise Cancelled


@contextmanager
def termination_requested():
    cancelled = Termination()
    previous = signal.signal(signal.SIGTERM, cancelled.request)
    try:
        yield cancelled
    finally:
        signal.signal(signal.SIGTERM, previous)


def _text(value):
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return value if isinstance(value, str) else ""


def _keep_partial(error, process):
    """Keep what the stopped runtime had written: its event stream and log.

    The runtime is gone, so what is left in its pipes is read without waiting
    for detached children that may still hold them open.
    """
    output, errors = _text(error.output), _text(error.stderr)
    try:
        # A second call returns everything read so far, not only the rest.
        rest = process.communicate(timeout=1)
        output, errors = _text(rest[0]), _text(rest[1])
    except subprocess.TimeoutExpired as again:
        # Still held open: keep the most this second read got.
        output = max(output, _text(again.output), key=len)
        errors = max(errors, _text(again.stderr), key=len)
    except (ValueError, OSError):
        pass
    error.output, error.stderr = output, errors


def coding_turn(command, *, input, env, cwd, timeout, cancelled=None, pass_fds=(), stop=None, kill=None):
    if cancelled is not None and cancelled.requested:
        raise Cancelled
    process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, text=True, env=env, cwd=cwd,
                               start_new_session=True, pass_fds=pass_fds)
    if kill is not None:
        # Ends the runtime at once when the relay says the required tools did not come.
        finished = threading.Event()

        def watch():
            while not finished.is_set():
                if kill.wait(0.05):
                    with suppress(ProcessLookupError, PermissionError):
                        os.killpg(process.pid, signal.SIGKILL)
                    return
        threading.Thread(target=watch, daemon=True).start()
    try:
        try:
            if cancelled is not None:
                # Defer a signal during Popen until we own its process.
                cancelled.active = True
                if cancelled.requested:
                    raise Cancelled
            if stop is None:
                output, errors = process.communicate(input, timeout=timeout)
            else:
                output, errors = _wait_or_stop(process, input, timeout, stop, command)
        except (subprocess.TimeoutExpired, KeyboardInterrupt) as error:
            if cancelled is not None:
                cancelled.active = False
            try:
                # The pinned runtime interrupts its session and cleans up
                # managed shell tools on SIGINT, including separate groups.
                process.send_signal(signal.SIGINT)
                process.wait(timeout=4)
            except (ProcessLookupError, subprocess.TimeoutExpired, KeyboardInterrupt):
                pass
            finally:
                # Also stop remaining members of our group if the runtime
                # exited early, ignored interruption or cleanup was interrupted.
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            # Detached children may keep inherited pipes open. Wait only for
            # the owned parent; closing our pipes below never waits for EOF.
            try:
                process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                pass
            if isinstance(error, subprocess.TimeoutExpired):
                _keep_partial(error, process)
            raise
        return subprocess.CompletedProcess(command, process.returncode, output, errors)
    finally:
        if kill is not None:
            finished.set()  # the watcher is done with the process
        if cancelled is not None:
            cancelled.active = False
        for stream in (process.stdin, process.stdout, process.stderr):
            stream.close()


def _wait_or_stop(process, input, timeout, stop, command, step=0.25):
    """``process.communicate`` that also ends the wait when ``stop`` is set (a
    ``threading.Event``): raises ``CostCapped``, as a time limit raises ``TimeoutExpired``."""
    deadline = None if timeout is None else time.monotonic() + timeout
    while True:
        left = None if deadline is None else deadline - time.monotonic()
        if stop.is_set():
            raise CostCapped(command, timeout)
        if left is not None and left <= 0:
            raise subprocess.TimeoutExpired(command, timeout)
        try:
            done = process.communicate(input, timeout=step if left is None else min(step, left))
            if stop.is_set():
                # The runtime ended by itself (its request was refused) as the cap was
                # reached: the turn is still a capped one.
                raise CostCapped(command, timeout, output=done[0], stderr=done[1])
            return done
        except subprocess.TimeoutExpired:
            input = None  # sent with the first call; later calls only read


def redacted(text, *secrets):
    for secret in secrets:
        text = text.replace(secret, "[redacted]")
    return text


def _keys(value, depth=0):
    if depth > 32:
        raise ValueError("Runtime settings are nested too deeply.")
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from _keys(item, depth + 1)
    elif isinstance(value, list):
        for item in value:
            yield from _keys(item, depth + 1)


def relay_address(value):
    """True for the relay's own address: plain HTTP on 127.0.0.1 and a port."""
    if not isinstance(value, str):
        return False
    try:
        url = urlsplit(value)
        port = url.port
    except ValueError:
        return False
    return (url.scheme == "http" and url.netloc == "127.0.0.1:" + str(port)
            and port is not None and 0 < port < 65536 and not url.query
            and not url.fragment and not url.path.endswith("/")
            and value == url.geturl())


def check_settings(config, relay, instruction_plugin=None, knowledge=None, index=None, note_only=False, tools=None, store_url=None, web=False):
    """Refuse runtime settings other than the reviewed gateway-only shape (D185).

    Exactly these keys, each with its reviewed value: one provider, `keeplane`,
    through the built-in OpenAI-compatible package, with only the address of
    Keeplane's loopback usage relay (which sends everything on to the gateway
    and nowhere else), the relay token from KEEPLANE_RUNTIME_GRANT and at most the project
    header; one model entry that is exactly its name, the streamed-usage
    flag and a body that asks for no storage, plus at most the developer's
    reviewed request settings in that body (Spec 004 ST26) and, only with their
    max_tokens, the flag that makes the
    runtime's own output cap max_tokens too; sharing and snapshots off; web search off; the web-tool and provider
    plugin directives; at most Keeplane's own instruction plugin; and the
    gateway-only provider policy. With ``knowledge`` (Spec 013 K3), also one
    local tool server, Keeplane's own knowledge server, and nothing else. With
    ``tools`` (``{"repo": ..., "results": ...}``, ADR 034), that one server also
    reads the repo's working tree and the tool-result cache, with or without a
    knowledge base. With ``web`` (ADR 036), that one server, started with its web flag
    and given only the relay's address, may also offer the two web tools. The runtime's
    own web tools stay off in every case. No key anywhere may name a sign-in, key or
    credential.
    """
    if not relay_address(relay):
        raise ValueError("The gateway provider may only use Keeplane's loopback relay.")
    served = knowledge if knowledge and not note_only else None
    if tools is not None and set(tools) - {"no_cache"} != {"repo", "results"}:
        raise ValueError("Runtime settings may only add Keeplane's own tool server.")
    if web is not False and web is not True:
        raise ValueError("Runtime settings may only add Keeplane's own tool server.")
    if not isinstance(config, dict) or set(config) != SETTINGS_KEYS | ({"mcp"} if served or tools or web else set()):
        raise ValueError("Runtime settings have a missing or unreviewed key.")
    if store_url is not None and not (
        (served or tools or web)
        and relay_address(store_url)
        and store_url.endswith(usage_relay.SERVER_ROUTE)
        and urlsplit(store_url).netloc == urlsplit(relay).netloc
    ):
        raise ValueError("Runtime settings may only point the tool server at the relay.")
    if web and store_url is None:
        raise ValueError("Runtime settings may only point the tool server at the relay.")
    if served or tools or web:
        mcp = config["mcp"]
        servers = mcp.get("servers") if isinstance(mcp, dict) else None
        if (
            not isinstance(mcp, dict)
            or set(mcp) != {"servers"}
            or not isinstance(servers, dict)
            or list(servers) != [knowledge_access.SERVER]
            or not knowledge_access.entry_is_reviewed(
                servers[knowledge_access.SERVER], served, index if served else None,
                store_url=store_url, web=web, **(tools or {}))
        ):
            raise ValueError("Runtime settings may only add Keeplane's knowledge server.")
        if served:
            knowledge_access.check_path(served)
            if index is not None:
                knowledge_access.check_path(index, "index path")
        for name, folder in (tools or {}).items():
            if name != "no_cache":
                knowledge_access.check_path(folder, name + " path")
        if (tools or {}).get("no_cache", True) is not True:
            raise ValueError("Runtime settings may only add Keeplane's own tool server.")
    providers = config["providers"]
    if not isinstance(providers, dict) or list(providers) != [PROVIDER]:
        raise ValueError("Runtime settings must name only the Keeplane gateway as a provider.")
    provider = providers[PROVIDER]
    if (not isinstance(provider, dict)
            or set(provider) - {"package", "env", "settings", "models", "headers"}
            or provider.get("package") != PROVIDER_PACKAGE
            or provider.get("env") != ["KEEPLANE_RUNTIME_GRANT"]
            or provider.get("settings") != {"baseURL": relay}):
        raise ValueError("The gateway provider may only use the gateway address and grant.")
    headers = provider.get("headers", {})
    if (not isinstance(headers, dict) or set(headers) - {"X-Keeplane-Project-ID"}
            or not all(isinstance(value, str) for value in headers.values())):
        raise ValueError("The gateway provider may only send the project header.")
    models = provider.get("models")
    if not isinstance(models, dict) or len(models) != 1:
        raise ValueError("Runtime settings must use one gateway model.")
    [(model, options)] = models.items()
    if config["model"] != PROVIDER + "/" + model:
        raise ValueError("Runtime settings must use one gateway model.")
    body = options.get("body") if isinstance(options, dict) else None
    compatibility = dict(MODEL_COMPATIBILITY)
    if isinstance(body, dict) and "max_tokens" in body:
        compatibility.update(OWN_MAX_TOKENS)
    if (not isinstance(options, dict)
            or {key: value for key, value in options.items() if key != "body"}
            != {"name": model, "compatibility": compatibility}):
        raise ValueError("The gateway model may only hold its name and the streamed-usage flag.")
    if not isinstance(body, dict) or body.get("store") is not False:
        raise ValueError("The gateway model must ask for requests not to be stored.")
    added = {name: value for name, value in body.items() if name != "store"}
    if set(added) - set(request_settings.ALLOWED):
        raise ValueError("The gateway model may only add the reviewed request settings.")
    if added:
        try:
            request_settings.check(model, added)
        except settings_file.SettingsError:
            raise ValueError("The gateway model may only add the reviewed request settings.") from None
    if config["share"] != "disabled" or config["snapshots"] is not False:
        raise ValueError("Runtime settings must keep sharing and snapshots off.")
    if config["websearch"] is not False:
        raise ValueError("Runtime settings must keep web search off.")
    for key in _keys(config):
        folded = str(key).lower().replace("-", "").replace("_", "")
        if any(word in folded for word in SIGN_IN_WORDS):
            raise ValueError("Runtime settings may not hold a sign-in, credential or key.")
    if config["experimental"] != {"policies": list(PROVIDER_POLICIES)}:
        raise ValueError("Runtime settings must keep the gateway-only provider policy.")
    plugins = config["plugins"]
    expected = list(DISABLED_BUILTINS) + list(DISABLED_PROVIDERS)
    if not isinstance(plugins, list) or [row for row in plugins if isinstance(row, str)] != expected:
        raise ValueError("Runtime settings must keep web tools and provider sign-ins off.")
    packages = [row for row in plugins if not isinstance(row, str)]
    allowed = [] if instruction_plugin is None else [instruction_plugin]
    if (not all(isinstance(row, dict) and set(row) == {"package", "options"} for row in packages)
            or [row["package"] for row in packages] != allowed):
        raise ValueError("Runtime settings may only add Keeplane's instruction plugin.")
    # Only the knowledge note may carry its own label.
    for row in packages:
        sources = row["options"].get("sources") if isinstance(row["options"], dict) else None
        for source in sources if isinstance(sources, list) else []:
            if isinstance(source, dict) and "label" in source and not (
                    knowledge and source.get("path") == knowledge_access.NOTE_NAME
                    and source["label"] == knowledge_access.NOTE_LABEL):
                raise ValueError("Only the knowledge base note may carry a label.")
    # Last, over everything: the runtime expands {env:NAME} and {file:PATH}
    # anywhere in the settings, and the adapter's own settings hold neither.
    substitution.check_settings_text(config)


def run(binary, directory, gateway, model, prompt, grant, timeout=300, *, cancelled=None, instructions=(), state_dir=None, session=None, account_context=None, request_options=None, knowledge=None, index=None, prompt_cache=False, provider_kind=None, answers=None, trimming=None, tools=None, context_window=None, server=None, web_turn=None, ext_routes=None, journal=None, require_knowledge_tools=False, max_usd=None, rates=None):
    """Use a disposable profile; the gateway remains responsible for authorization.

    ``trimming`` (a ``result_trim.Settings``) makes the relay trim old tool output,
    and ``tools`` (``{"repo": ..., "results": ...}``) has the tool server also offer
    recall, read and search over the repo and the tool-result cache (ADR 034). With
    neither, the settings are exactly what they were before.

    ``request_options`` are the model's request settings (Spec 004 ST26); when
    not given they are read from the CLI settings file's ``models`` section.
    ``knowledge`` is a knowledge base folder and ``index`` its index folder (Spec 013
    K3): the runtime then gets Keeplane's knowledge server and a short note. With none, the settings are
    exactly what they were before. ``server`` is the Keeplane server the turn is signed in to:
    with it (and the tool server), an installed result store reaches that server's own routes
    through the turn's relay, which adds the sign-in; the tool server is given only the relay's
    address and the one-turn token the runtime already has. ``web_turn`` is the ID the server gave
    this turn when web access is on for its project (ADR 036); with it (and ``server``) the relay
    passes the tool server's page requests on, naming that turn, and the tool server offers the
    two web tools. ``answers`` is a CI turn's ``answer_store.Store``
    (ADR 034 section 6): the relay then keeps answers and replays exact repeats.

    When the knowledge tools are served, the turn text gets one fixed ask-first line, and the
    relay notes which of them the first tooled request offered (``result.offered_tools``:
    names only, ``None`` when no request offered any tool). With ``require_knowledge_tools``
    a first request that offers none is refused, nothing is sent on, and
    ``KnowledgeToolsNotOffered`` is raised; so it is before anything starts when there are
    no knowledge tools to serve.
    """
    if os.name != "posix":
        raise ValueError("This prototype currently supports macOS and Linux.")
    # Before anything starts: every way of starting the runtime comes through here.
    refuse_machine_settings()
    url = urlsplit(gateway)
    if (
        url.scheme not in ("http", "https")
        or not url.hostname
        or url.username
        or url.password
        or url.query
        or url.fragment
    ):
        raise ValueError("Gateway must be an HTTP(S) URL without credentials or query parameters.")
    if url.scheme == "http" and url.hostname not in ("localhost", "127.0.0.1", "::1"):
        raise ValueError("Use HTTPS for a gateway outside this machine.")
    if not model or any(character.isspace() for character in model) or "#" in model:
        raise ValueError("Provide a gateway model ID without whitespace or a variant suffix.")
    substitution.refuse(model, "The model ID")
    if not isinstance(grant, str) or re.fullmatch(r"[A-Za-z0-9._~-]{1,4096}", grant) is None:
        raise ValueError("Gateway credentials must use only letters, digits, dot, underscore, tilde or hyphen.")
    if timeout <= 0 or not prompt.strip():
        raise ValueError("Provide a prompt and a positive timeout.")
    # Checked before anything starts, so a refused setting sends nothing.
    request_options = request_settings.check(
        model, request_settings.for_model(model) if request_options is None else request_options)
    binary = str(Path(binary).expanduser().resolve(strict=True))
    directory = str(Path(directory).expanduser().resolve(strict=True))
    if not Path(directory).is_dir():
        raise ValueError("The working directory must be a directory.")
    served = knowledge is not None and index is not None
    if require_knowledge_tools and not served:
        raise KnowledgeToolsNotOffered(
            "The knowledge tools were not offered to the model: no knowledge base and "
            "index are served for this turn.")
    instruction_snapshot = snapshot(directory, instructions) if instructions else None
    if session is not None and (not isinstance(session, str) or re.fullmatch(r"[A-Za-z0-9_-]{1,128}", session) is None):
        raise ValueError("Provide a native session ID.")
    host = "[" + url.hostname.lower() + "]" if ":" in url.hostname else url.hostname.lower()
    if url.port and url.port != {"https": 443, "http": 80}[url.scheme]:
        host += ":" + str(url.port)
    gateway = url._replace(netloc=host, path=url.path.rstrip("/")).geturl()
    # The runtime holds only this one-turn token, good for the turn's relay on
    # 127.0.0.1; the relay sends the grant to the gateway. A model or an
    # instruction that gets the runtime's environment to the provider then
    # leaks nothing the gateway accepts.
    token = secrets.token_urlsafe(32)
    binding = {"directory": directory, "gateway": gateway, "model": model, "version": VERSION}
    if account_context is not None:
        binding.update(account_binding(account_context))
    # ADR 029: the runtime reaches the gateway only through this turn's relay,
    # which counts the usage in every answer, subagents' included.
    with managed(state_dir, binding, session) as state, \
            tempfile.TemporaryDirectory(prefix="keeplane-cli-") as temporary, \
            usage_relay.Relay(gateway, timeout, grant=grant, token=token,
                              prompt_cache=prompt_cache is True,
                              provider_kind=provider_kind, answers=answers,
                              context_window=context_window,
                              **({} if not served else {
                                  "tool_prefix": knowledge_access.OFFER_PREFIX,
                                  "require_tools": require_knowledge_tools is True}),
                              **({} if journal is None else {"journal": journal}),
                              **({} if max_usd is None else {"max_usd": max_usd, "rates": rates}),
                              **({} if trimming is None else {"trimming": trimming}),
                              **({} if server is None else {"server": server,
                                                            "ext_routes": (tools is not None) if ext_routes is None else ext_routes}),
                              **({} if web_turn is None else {"web_turn": web_turn})) as relay:
        profile = Path(temporary)
        environment = {
            name: value
            for name, value in os.environ.items()
            if name in ("PATH", "LANG", "LC_ALL", "SSL_CERT_FILE", "SSL_CERT_DIR")
        }
        for name, child in (
            ("HOME", "home"), ("XDG_CONFIG_HOME", "config"),
            ("XDG_CACHE_HOME", "cache"), ("XDG_DATA_HOME", "data"),
            ("XDG_STATE_HOME", "state"), ("TMPDIR", "tmp"),
        ):
            location = profile / child
            location.mkdir(mode=0o700)
            environment[name] = str(location)
        config = {
            "providers": {PROVIDER: {
                "package": PROVIDER_PACKAGE,
                "env": ["KEEPLANE_RUNTIME_GRANT"],
                "settings": {"baseURL": relay.url},
                "models": {model: {"name": model, "compatibility": dict(MODEL_COMPATIBILITY)}},
            }},
            "model": PROVIDER + "/" + model,
            "share": "disabled", "snapshots": False,
            # ADR 009: no built-in web search or web fetch, so a turn never sends
            # its content to a service no admin set up.
            "websearch": False,
            "plugins": list(DISABLED_BUILTINS) + list(DISABLED_PROVIDERS),
            "experimental": {"policies": [dict(row) for row in PROVIDER_POLICIES]},
        }
        # The runtime lays the body over each request: the no-storage flag and,
        # by the same names and values, the developer's settings (Spec 004 ST26).
        entry = config["providers"][PROVIDER]["models"][model]
        entry["body"] = {**OWN_BODY, **(request_options or {})}
        if request_options and "max_tokens" in request_options:
            entry["compatibility"].update(OWN_MAX_TOKENS)
        if account_context is not None:
            config["providers"][PROVIDER]["headers"] = {
                "X-Keeplane-Project-ID": account_context["project_id"],
            }
        store_url = None
        web = web_turn is not None
        if web and server is None:
            raise ValueError("Web access needs the signed-in server.")
        if server is not None and (tools is not None or web):
            store_url = "http://127.0.0.1:%d%s" % (
                relay.server.server_address[1], usage_relay.SERVER_ROUTE)
        if knowledge is not None or tools is not None or web:
            # No index folder (no Git here): the note only, with no question tools.
            if served or tools is not None or web:
                config["mcp"] = {"servers": {
                    knowledge_access.SERVER: knowledge_access.server_entry(
                        knowledge if served else None, index if served else None,
                        store_url=store_url, web=web, **(tools or {}))}}
        if knowledge is not None:
            # The note rides with the instruction plugin: context text only.
            instruction_snapshot = instruction_snapshot or {"directory": directory, "sources": []}
            instruction_snapshot["sources"].insert(0, knowledge_access.note_source(
                knowledge, index is not None, cached=tools is not None and index is not None
                and not tools.get("no_cache")))
        instruction_plugin = None
        if instruction_snapshot:
            instruction_plugin = str(Path(__file__).with_name("instruction_plugin").resolve())
            config["plugins"].insert(0, {
                "package": instruction_plugin,
                "options": instruction_snapshot,
            })
        check_settings(config, relay.url, instruction_plugin,
                       **({} if knowledge is None else {"knowledge": knowledge, "index": index,
                                          "note_only": index is None}),
                       **({} if tools is None else {"tools": tools}),
                       **({} if store_url is None else {"store_url": store_url}),
                       **({"web": True} if web else {}))
        configuration = json.dumps(config, ensure_ascii=False)
        if len(configuration.encode("utf-8")) > 120 * 1024:
            raise ValueError("Serialized runtime configuration exceeds 120 KiB; choose smaller instruction files.")
        # The grant is absent from the runtime, its configuration, arguments and files.
        # ADR 009: the runtime downloads no model catalogue and runs no update
        # check of its own (the update policy file below says the same).
        environment.update({
            "KEEPLANE_RUNTIME_GRANT": token,
            "OPENCODE_CONFIG_CONTENT": configuration,
            "OPENCODE_CONFIG_PROJECT_DISABLE": "1",
            "OPENCODE_DISABLE_MODELS_FETCH": "1",
            "OPENCODE_DISABLE_AUTOUPDATE": "1",
            "OPENCODE_DISABLE_FFF": "1",
        })
        if state:
            environment["OPENCODE_DB"] = state.database
        (profile / "config" / "opencode").mkdir()
        (profile / "config" / "opencode" / "opencode.json").write_text(
            '{"update":"disable"}\n'
        )
        version = subprocess.run(
            [binary, "--version"], env=environment, cwd=directory,
            capture_output=True, text=True, timeout=10, check=False,
        )
        if version.returncode or version.stdout.strip().removeprefix("opencode ").removeprefix("v") != VERSION:
            raise ValueError("This prototype requires OpenCode V2 " + VERSION + ".")
        prompt = knowledge_access.turn_text(prompt, served)
        command = [binary, "run", "--standalone", "--format", "json", "--model", PROVIDER + "/" + model]
        if session:
            command += ["--session", session]
        try:
            result = coding_turn(
                command,
                input=prompt, env=environment, cwd=directory,
                timeout=timeout,
                cancelled=cancelled,
                **({"kill": relay.stop} if require_knowledge_tools else {}),
                pass_fds=(state.lock,) if state else (),
                **({} if max_usd is None else {"stop": relay.capped}),
            )
        except (subprocess.TimeoutExpired, KeyboardInterrupt) as stopped:
            # Task 013-22: the runtime is stopped, but the model calls it made
            # were answered and cost tokens. Count them, and keep the partial
            # event stream, for the caller to report before it re-raises.
            relay.close(wait=1)
            if (require_knowledge_tools and relay.offered is None and relay.refusals
                    and not isinstance(stopped, CostCapped)):
                # Cut off while still refused for missing tools: that is the cause.
                raise KnowledgeToolsNotOffered(NOT_OFFERED_STOPPED) from None
            stopped.usage = relay.usage()
            stopped.offered_tools = relay.offered
            if isinstance(stopped, CostCapped):
                stopped.cap = max_usd
                stopped.reason = relay.cap_reason
            if isinstance(stopped, subprocess.TimeoutExpired):
                stopped.output = redacted(_text(stopped.output), grant, token)
                stopped.stderr = redacted(_text(stopped.stderr), grant, token)
            raise
        # Counts per model from the gateway's answers (ADR 029), once every
        # answer still on its way has been counted.
        relay.close()
        result.usage = relay.usage()
        result.offered_tools = relay.offered
        if relay.not_offered and require_knowledge_tools:
            raise KnowledgeToolsNotOffered(NOT_OFFERED_STOPPED)
        result.gateway_unreachable = relay.unreachable
        for secret in (grant, token):
            result.stdout = result.stdout.replace(secret, "[redacted]")
            result.stderr = result.stderr.replace(secret, "[redacted]")
        # Some native failures are JSON error events despite an exit status of zero.
        for line in result.stdout.splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if isinstance(event, dict) and event.get("type") == "error":
                result.returncode = result.returncode or 1
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", required=True, help="Path to OpenCode V2 2.2.6")
    parser.add_argument("--gateway", required=True, help="Protected gateway API base, including /v1")
    parser.add_argument("--model", required=True, help="Model ID registered in that gateway")
    parser.add_argument("--directory", type=Path, default=Path.cwd())
    parser.add_argument("--timeout", type=float, default=300)
    parser.add_argument("--instructions", action="append", default=[], type=Path,
                        help="Reviewed UTF-8 instruction file directly in --directory; repeatable")
    parser.add_argument("--state-dir", type=Path, help="Private Keeplane-owned session directory outside the repository")
    parser.add_argument("--session", help="Resume this native session ID from --state-dir")
    parser.add_argument("prompt")
    args = parser.parse_args()
    grant = os.environ.pop("KEEPLANE_GATEWAY_GRANT", None)
    try:
        if grant is None:
            if not sys.stdin.isatty():
                parser.error("Set KEEPLANE_GATEWAY_GRANT for a noninteractive invocation.")
            grant = getpass.getpass("Keeplane gateway credential: ")
        with termination_requested() as cancelled:
            result = run(args.runtime, args.directory, args.gateway, args.model,
                         args.prompt, grant, args.timeout, cancelled=cancelled,
                         instructions=args.instructions, state_dir=args.state_dir,
                         session=args.session)
    except subprocess.TimeoutExpired as error:
        print(getattr(error, "output", None) or "", end="")
        print("Coding turn timed out; review any edits before retrying.", file=sys.stderr)
        return 124
    except Cancelled:
        print("Coding turn terminated; review any edits before retrying.", file=sys.stderr)
        return 143
    except KeyboardInterrupt:
        print("Coding turn cancelled; review any edits before retrying.", file=sys.stderr)
        return 130
    except (OSError, ValueError, settings_file.SettingsError) as error:
        print(str(error).replace(grant or "\0", "[redacted]"), file=sys.stderr)
        return 2
    print(result.stdout, end="")
    print(result.stderr, end="", file=sys.stderr)
    return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
