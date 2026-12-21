"""Set up and tear down a real-provider preview for the real task set.

Run on a machine where ``KEEPLANE_REAL_PROVIDERS=1 python3 deploy/local/up.py``
has started the preview. Setup signs in as the preview's first admin, creates a
developer, adds cloud models with a shared provider key read from a file each,
waits for the model enroller, and signs the developer in to the CLI in a new
home folder. It prints the home folder; run the task set as that developer (see
``tests/real_tasks/README.md``). The key is read from the file and sent only to
the preview's own app, in the request body, and only after these checks pass:

- the server is this machine (``http`` on loopback) or ``https``;
- every model has a row in the shipped price list;
- the app's address for the provider is EMPTY, which means the provider's own
  address. Any other value, or a failure to read it, counts as "not real", so
  a key is never sent to the fixture or to an unknown address.

Everything setup creates is written to a state file BEFORE it is created, so
``--teardown`` (run it always, whatever happened) removes the models, which
holds the billed key, and the developer. Teardown is safe to repeat.

    python3 -m tests.real_tasks.live_setup --state FILE --model MODEL \\
        [--model MODEL] [--anthropic-key-file FILE] [--openai-key-file FILE] \\
        --home DIR
    python3 -m tests.real_tasks.live_setup --state FILE --teardown

A ``claude*`` model uses the Anthropic key file, any other the OpenAI one.

``--connection-url`` adds one ``openai_compatible`` provider connection (an https
address, one key read from ``--connection-key-file``) and, for each entry of the
``--connection-models`` file (``[{"name", "model", "rates"}]``, see
``measure.py plan``), a model on it with its own rates, approved for the default
class. The connection's key usage reading is then turned on, shown to runs, in a request of
its own; if that fails the run goes on without a reading. ``--pair NAME=EXECUTOR:ADVISOR`` then sets a pair and writes ``ok`` or the
reason to ``--pair-status``; a server with no pairs does not fail the setup.
Teardown removes the pair, the models, the developer and the connection.
"""

import argparse
import json
import re
import secrets
import sys
from pathlib import Path
from urllib.parse import urlparse

from tests.real_tasks.run import MODEL_NAME, Prices

# The server's own rule for a model id on a connection, a provider's model name
# (no braces: the runtime would expand them) and a pair argument.
MODEL_ID = re.compile(r"[a-z0-9][a-z0-9.-]{0,62}")
PROVIDER_MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}")
PAIR = re.compile(
    r"[a-z0-9][a-z0-9-]{0,62}=[a-z0-9][a-z0-9.-]{0,62}:[a-z0-9][a-z0-9.-]{0,62}"
)

# The preview's app variable that holds each provider's address for the fixture.
FIXTURE_ADDRESS = {
    "anthropic": "PREVIEW_ANTHROPIC_BASE_URL",
    "openai": "PREVIEW_OPENAI_BASE_URL",
}
LOOPBACK = ("127.0.0.1", "localhost", "::1")


def source_of(model):
    return "anthropic" if model.startswith("claude") else "openai"


def check_server(server):
    """The server a key may be sent to: https, or http on this machine only."""
    parsed = urlparse(server)
    if parsed.scheme == "https" and parsed.hostname:
        return server
    if parsed.scheme == "http" and parsed.hostname in LOOPBACK:
        return server
    raise SystemExit("--server must be https, or http on this machine")


def check_models(models, prices=None):
    """Valid names, each with a list price (so its cost can be estimated)."""
    prices = prices or Prices()
    for model in models:
        if not MODEL_NAME.fullmatch(model):
            raise SystemExit(f"Model names start with a letter or digit: {model}")
        if not prices.has(
            model, "anthropic" if source_of(model) == "anthropic" else "openai"
        ):
            raise SystemExit(f"No list price for {model}; nothing was added")


def preview_is_real(run_in_app, provider):
    """True only when the app answers and its fixture address is empty.

    ``run_in_app(argv)`` runs a command in the preview's app container and
    returns an object with ``returncode`` and ``stdout``. The variable is always
    set in the preview's app (empty in real mode), so a failed exec, no Docker
    or any other error counts as not real.
    """
    try:
        result = run_in_app(
            ["sh", "-c", f'printf %s "${{{FIXTURE_ADDRESS[provider]}-}}"']
        )
    except Exception:  # noqa: BLE001 - anything but a clean empty answer is "not real"
        return False
    return result.returncode == 0 and not result.stdout.strip()


EMPTY = {"models": [], "users": [], "pairs": [], "connection_names": []}


def load_state(path):
    try:
        state = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        state = {}
    return {**{name: list(value) for name, value in EMPTY.items()}, **state}


def save_state(path, state):
    path = Path(path)
    path.write_text(json.dumps(state))
    path.chmod(0o600)


def teardown(state_file):
    """Remove the models (and their key) and the developer; True when clean."""
    state = load_state(state_file)
    if not any(state[name] for name in EMPTY):
        return True
    from tests.e2e import test_developer_journey as journey
    from tests.support.client import RUNTIME, Browser

    failures = []
    password = (RUNTIME / "first-admin-password").read_text().strip()
    # A pair uses models, and a connection is refused while models use it, so the
    # order is: pairs, models and developer, then connections.
    remove_by_admin(
        Browser, journey.PREVIEW.base, password, failures, pairs=state["pairs"]
    )
    journey.restore(journey.PREVIEW, password, state, failures)
    remove_by_admin(
        Browser,
        journey.PREVIEW.base,
        password,
        failures,
        connections=state["connection_names"],
    )
    for failure in failures:
        print("Teardown: " + failure, file=sys.stderr)
    if not failures:
        save_state(state_file, {name: [] for name in EMPTY})
    return not failures


def remove_by_admin(browser, base, password, failures, pairs=(), connections=()):
    """Delete the named pairs and connections; a missing one is already gone."""
    if not pairs and not connections:
        return
    try:
        admin = browser(base)
        if admin.login("first-admin", password)[0] != 200:
            raise RuntimeError("sign-in failed")
        for name in pairs:
            status, _, _ = admin.fetch(f"/api/pairs/{name}", {}, method="DELETE")
            if status not in (200, 204, 404):
                failures.append(f"pair removal returned {status}")
        if connections:
            status, listing, _ = admin.fetch("/api/connections")
            rows = (listing or {}).get("connections", []) if status == 200 else None
            if rows is None:
                failures.append(f"connection listing returned {status}")
            for row in rows or []:
                if row.get("name") in connections:
                    status, _, _ = admin.fetch(
                        f"/api/connections/{row['id']}", {}, method="DELETE"
                    )
                    if status not in (200, 404):
                        failures.append(f"connection removal returned {status}")
        admin.fetch("/sign-out", method="POST")
    except Exception as error:  # noqa: BLE001 - report, never hide, an incomplete restore.
        failures.append(f"removal raised {type(error).__name__}")


def read_connection_models(options):
    """The checked ``--connection-models`` entries (none without a connection)."""
    if not options.connection_url:
        if options.connection_models or options.connection_key_file:
            raise SystemExit("--connection-url is needed with the connection options")
        return []
    check_https_address(options.connection_url)
    if not options.connection_models or not options.connection_key_file:
        raise SystemExit("--connection-models and --connection-key-file are needed")
    try:
        entries = json.loads(Path(options.connection_models).read_text())
    except (OSError, ValueError):
        raise SystemExit("--connection-models is not a readable JSON list") from None
    if not isinstance(entries, list) or not entries:
        raise SystemExit("--connection-models holds no model")
    for entry in entries:
        if (
            not isinstance(entry, dict)
            or not MODEL_ID.fullmatch(str(entry.get("name")))
            or not PROVIDER_MODEL.fullmatch(str(entry.get("model")))
            or not isinstance(entry.get("rates"), dict)
        ):
            raise SystemExit(
                "A --connection-models entry needs a name, model and rates"
            )
    return entries


def check_https_address(url):
    """A key goes to a connection's address only over https."""
    parsed = urlparse(url)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
    ):
        raise SystemExit("--connection-url must be an https address")


def add_connection(admin, options, state, entries):
    """One connection with its key, then each model on it with its own rates."""
    key = options.connection_key_file.read_text().strip()
    name = "measure-" + secrets.token_hex(4)
    # Listed first, so teardown finds it even if the add fails midway.
    state["connection_names"].append(name)
    save_state(options.state, state)
    status, made, _ = admin.fetch(
        "/api/connections",
        {
            "name": name,
            "kind": "openai_compatible",
            "base_url": options.connection_url,
            "key": key,
        },
        method="POST",
    )
    if status != 201:
        reason = str((made or {}).get("error", ""))[:200]
        raise SystemExit(
            f"Adding the connection returned {status}: "
            + reason.replace(key, "[redacted]")
        )
    for entry in entries:
        state["models"].append(entry["name"])
        save_state(options.state, state)
        status, result, _ = admin.fetch(
            "/api/models",
            {
                "name": entry["name"],
                "model": entry["model"],
                "connection": made["id"],
                "approved_classes": ["Public"],
                "rates": entry["rates"],
            },
            method="POST",
        )
        if status != 200:
            reason = str((result or {}).get("error", ""))[:200]
            raise SystemExit(
                f"Adding {entry['name']} returned {status}: "
                + reason.replace(key, "[redacted]")
            )
    turn_reading_on(admin, options, made["id"])


def reading_setting(connection_url):
    """The key usage reading for a keyed https connection: the provider's ``/key`` under
    the connection's own address, the usage and limit fields, shown to runs."""
    base = urlparse(connection_url).path.rstrip("/")
    return {
        "path": base + "/key",
        "usage_field": "data.usage",
        "limit_field": "data.limit",
        "shown_to": "runs",
    }


def turn_reading_on(admin, options, connection_id):
    """Turn the key usage reading on, in a request of its own (the API refuses it
    combined with other changes). A failure is noted and the run goes on without a
    reading; it never fails the setup, and nothing the server said is printed."""
    try:
        status, _, _ = admin.fetch(
            f"/api/connections/{connection_id}",
            {"usage_reading": reading_setting(options.connection_url)},
            method="PATCH",
        )
    except Exception:  # noqa: BLE001 - the run goes on without a reading
        status = None
    if status != 200:
        print(
            "The key usage reading was not turned on; the run goes on without it.",
            file=sys.stderr,
        )
        return False
    return True


def set_pair(admin, options, state):
    """Set the pair; a server without pairs is reported, not a failure."""
    name, _, rest = options.pair.partition("=")
    executor, _, advisor = rest.partition(":")
    state["pairs"].append(name)
    save_state(options.state, state)
    status, result, _ = admin.fetch(
        "/api/pairs",
        {"name": name, "executor_model": executor, "advisor_model": advisor},
        method="POST",
    )
    note = "ok" if status == 201 else f"not set: the server answered {status}"
    if options.pair_status:
        options.pair_status.write_text(note + "\n")
    print("Pair " + name + ": " + note, file=sys.stderr)


def setup(options):
    from tests.e2e import test_preview_sign_in_live as preview
    from tests.e2e import test_project_classes_live as classes
    from tests.support.client import RUNTIME, Browser

    files = {
        "anthropic": options.anthropic_key_file,
        "openai": options.openai_key_file,
    }
    options.model = options.model or []
    connection_models = read_connection_models(options)
    for model in options.model:
        if files[source_of(model)] is None:
            raise SystemExit(f"No key file for {model}")
    for provider in {source_of(m) for m in options.model}:

        def in_app(argv):
            return classes.compose("exec", "-T", "app", *argv, timeout=60)

        if not preview_is_real(in_app, provider):
            raise SystemExit(
                f"The preview is not in real-provider mode for {provider}; "
                "no key was sent"
            )
    keys = {m: files[source_of(m)].read_text().strip() for m in options.model}
    username = "real-tasks-" + secrets.token_hex(4)
    password = secrets.token_urlsafe(24)
    admin = Browser(options.server)
    admin_password = (RUNTIME / "first-admin-password").read_text().strip()
    if admin.login("first-admin", admin_password)[0] != 200:
        raise SystemExit("The preview's first admin could not sign in")
    _, listing, _ = admin.fetch("/api/models")
    approved = sum(1 for row in listing["models"] if row.get("approved"))
    state = load_state(options.state)
    save_state(options.state, state)
    status, user, _ = admin.fetch(
        "/api/users",
        {"username": username, "role": "developer", "password": password},
        method="POST",
    )
    if status != 201:
        raise SystemExit(f"Creating the developer returned {status}")
    state["users"].append(user["id"])
    save_state(options.state, state)
    for model in options.model:
        # Listed first, so teardown removes it even if the add fails midway.
        state["models"].append(model)
        save_state(options.state, state)
        status, result, _ = admin.fetch(
            "/api/models",
            {
                "name": model,
                "model": model,
                "source": source_of(model),
                "key_choice": "shared",
                "shared_key": keys[model],
                "approved_classes": ["Public"],
            },
            method="POST",
        )
        if status != 200:
            reason = str((result or {}).get("error", ""))[:200]
            raise SystemExit(
                f"Adding {model} returned {status}: "
                + reason.replace(keys[model], "[redacted]")
            )
    if connection_models:
        add_connection(admin, options, state, connection_models)
    count = len(options.model) + len(connection_models)
    if not preview.wait_for_report(preview.settled(approved + count), 300):
        raise SystemExit("The model enroller did not enroll the models")
    if options.pair:
        set_pair(admin, options, state)
    options.home.mkdir(parents=True)
    developer = preview.Cli(options.home, username, password, options.server)
    code, _, _ = developer.run("login", "--server", options.server, "--timeout", "60")
    if code != 0:
        raise SystemExit("The developer could not sign in to the CLI")
    print(options.home)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--state", required=True, type=Path)
    parser.add_argument("--teardown", action="store_true")
    parser.add_argument("--model", action="append", help="A provider model name")
    parser.add_argument("--anthropic-key-file", type=Path)
    parser.add_argument("--openai-key-file", type=Path)
    parser.add_argument("--home", type=Path, help="A new folder")
    parser.add_argument("--server")
    parser.add_argument("--connection-url", help="An https provider address")
    parser.add_argument("--connection-key-file", type=Path)
    parser.add_argument("--connection-models", type=Path, help="JSON list of models")
    parser.add_argument("--pair", help="NAME=EXECUTOR:ADVISOR, set after the models")
    parser.add_argument(
        "--pair-status", type=Path, help="Where to write ok or the reason"
    )
    options = parser.parse_args(argv)
    if options.teardown:
        return 0 if teardown(options.state) else 1
    if (not options.model and not options.connection_url) or not options.home:
        parser.error("--model or --connection-url, and --home, are required")
    if options.pair and not PAIR.fullmatch(options.pair):
        parser.error("--pair is NAME=EXECUTOR:ADVISOR")
    from tests.support.client import BASE

    options.server = check_server(options.server or BASE)
    check_models(options.model or [])
    try:
        setup(options)
    except BaseException:
        teardown(options.state)  # Whatever failed, the billed key must not stay.
        raise
    return 0


if __name__ == "__main__":
    sys.exit(main())
