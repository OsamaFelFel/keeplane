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
"""

import argparse
import json
import secrets
import sys
from pathlib import Path
from urllib.parse import urlparse

from tests.real_tasks.run import MODEL_NAME, Prices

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


def load_state(path):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return {"models": [], "users": []}


def save_state(path, state):
    path = Path(path)
    path.write_text(json.dumps(state))
    path.chmod(0o600)


def teardown(state_file):
    """Remove the models (and their key) and the developer; True when clean."""
    state = load_state(state_file)
    if not state["models"] and not state["users"]:
        return True
    from tests.e2e import test_developer_journey as journey
    from tests.support.client import RUNTIME

    failures = []
    password = (RUNTIME / "first-admin-password").read_text().strip()
    journey.restore(journey.PREVIEW, password, state, failures)
    for failure in failures:
        print("Teardown: " + failure, file=sys.stderr)
    if not failures:
        save_state(state_file, {"models": [], "users": []})
    return not failures


def setup(options):
    from tests.e2e import test_preview_sign_in_live as preview
    from tests.e2e import test_project_classes_live as classes
    from tests.support.client import RUNTIME, Browser

    files = {
        "anthropic": options.anthropic_key_file,
        "openai": options.openai_key_file,
    }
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
    if not preview.wait_for_report(preview.settled(approved + len(options.model)), 300):
        raise SystemExit("The model enroller did not enroll the models")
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
    options = parser.parse_args(argv)
    if options.teardown:
        return 0 if teardown(options.state) else 1
    if not options.model or not options.home:
        parser.error("--model and --home are required")
    from tests.support.client import BASE

    options.server = check_server(options.server or BASE)
    check_models(options.model)
    try:
        setup(options)
    except BaseException:
        teardown(options.state)  # Whatever failed, the billed key must not stay.
        raise
    return 0


if __name__ == "__main__":
    sys.exit(main())
