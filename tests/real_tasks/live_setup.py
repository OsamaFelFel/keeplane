"""Set up a running preview for the real task set: one developer, one real model.

Run on a machine where ``KEEPLANE_REAL_PROVIDERS=1 python3 deploy/local/up.py``
has started the preview. It signs in as the preview's first admin, creates a
developer, adds ONE cloud model with a shared provider key read from a file,
waits for the model enroller, and signs the developer in to the CLI in a new
home folder. It prints the home folder; run the task set with ``HOME`` set to it
(see ``tests/real_tasks/README.md``). The key is read from the file and sent
only to the preview's own app, in the request body. It is never printed,
never put on a command line and never written anywhere.

    python3 -m tests.real_tasks.live_setup --model MODEL [--model MODEL] \\
        [--anthropic-key-file FILE] [--openai-key-file FILE] --home DIR

A ``claude*`` model uses the Anthropic key file, any other the OpenAI one.
"""

import argparse
import secrets
import sys
from pathlib import Path

from tests.e2e import test_preview_sign_in_live as preview
from tests.support.client import BASE, RUNTIME, Browser


def source_of(model):
    return "anthropic" if model.startswith("claude") else "openai"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--model", action="append", required=True, help="A provider model name"
    )
    parser.add_argument("--anthropic-key-file", type=Path)
    parser.add_argument("--openai-key-file", type=Path)
    parser.add_argument("--home", required=True, type=Path, help="A new folder")
    parser.add_argument("--server", default=BASE)
    options = parser.parse_args(argv)
    files = {"anthropic": options.anthropic_key_file, "openai": options.openai_key_file}
    keys = {}
    for model in options.model:
        path = files[source_of(model)]
        if path is None:
            raise SystemExit(f"No key file for {model}")
        keys[model] = path.read_text().strip()
    username = "real-tasks-" + secrets.token_hex(4)
    password = secrets.token_urlsafe(24)
    admin = Browser(options.server)
    admin_password = (RUNTIME / "first-admin-password").read_text().strip()
    if admin.login("first-admin", admin_password)[0] != 200:
        raise SystemExit("The preview's first admin could not sign in")
    _, listing, _ = admin.fetch("/api/models")
    approved = sum(1 for row in listing["models"] if row.get("approved"))
    status, _, _ = admin.fetch(
        "/api/users",
        {"username": username, "role": "developer", "password": password},
        method="POST",
    )
    if status != 201:
        raise SystemExit(f"Creating the developer returned {status}")
    for model in options.model:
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
            reason = reason.replace(keys[model], "[redacted]")
            raise SystemExit(f"Adding {model} returned {status}: {reason}")
    if not preview.wait_for_report(preview.settled(approved + len(options.model)), 300):
        raise SystemExit("The model enroller did not enroll the models")
    options.home.mkdir(parents=True)
    developer = preview.Cli(options.home, username, password, options.server)
    code, _, _ = developer.run("login", "--server", options.server, "--timeout", "60")
    if code != 0:
        raise SystemExit("The developer could not sign in to the CLI")
    print(options.home)
    return 0


if __name__ == "__main__":
    sys.exit(main())
