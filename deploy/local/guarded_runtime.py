"""Install the protected runtime on this preview's managed gateway only.

``deploy/local/up.py`` runs it on every start (ADR 028): it turns on CLI
sign-in, registers the fixed CLI clients, starts a fresh guarded gateway and
then the private model enroller (ADR 027), whose first pass enrols every saved
approval. Naming models enrols exactly those first, as tests do.
"""

import subprocess
import time

# The enroller's own report after each pass (run_model_enroller).
ENROLLER_REPORTS = (
    "No model is enrolled for protected access.",
    "Protected access is ready: ",
    "Protected access is up to date: ",
    "Model enrolment did not complete.",
    "A model change is waiting",
)
# Asked from the gateway's own network, with its CA and the name it expects.
# The certificate's dates are checked before; an expired CA is accepted as the
# gateway accepts it.
LINK_PROBE = """
import socket, ssl, sys, time

context = ssl.create_default_context(cafile="/run/app-link-ca/ca.pem")
context.verify_flags |= ssl.VERIFY_X509_STRICT | ssl.VerifyFlags(0x200000)
deadline = time.monotonic() + 60
while True:
    try:
        with socket.create_connection(("app", 3443), timeout=3) as raw:
            with context.wrap_socket(raw, server_hostname="app") as tls:
                tls.sendall(b"GET / HTTP/1.1\\r\\nHost: app\\r\\n"
                            b"Connection: close\\r\\n\\r\\n")
                if tls.recv(12) == b"HTTP/1.1 404":
                    sys.exit(0)
    except OSError:
        pass
    if time.monotonic() > deadline:
        sys.exit(1)
    time.sleep(0.5)
"""


class Stopped(RuntimeError):
    """A refusal whose own words reach the operator."""


class LinkUnavailable(Stopped):
    """The app did not answer over TLS as the gateway would ask it."""


def shown_check(stderr):
    """The store check's own lines, without Compose's; nothing of a crash."""
    if "Traceback (most recent call last)" in stderr:
        return ""
    lines = [
        line
        for line in stderr.strip().splitlines()
        if not line.lstrip().startswith(("Container ", "Network ", "Volume "))
    ]
    return "\n".join(lines[-20:])


def compose_command(repo, runtime):
    return [
        "docker",
        "compose",
        "--env-file",
        str(runtime / ".env"),
        "-f",
        str(repo / "compose.yaml"),
        "-f",
        str(repo / "deploy/local/runtime.yaml"),
    ]


def closing_refusal(repo, runtime, *, env):
    """Why the running preview may not close its plain port, or None.

    It changes nothing: the running gateway is asked over its own network
    whether the app answers over TLS, then what it has loaded.
    """

    def run(arguments):
        return subprocess.run(
            compose_command(repo, runtime) + arguments,
            cwd=repo,
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )

    step = ["run", "--rm", "--no-deps", "runtime-install", "python"]
    try:
        running = run(["ps", "-q", "--status", "running", "gateway"])
        if running.returncode or not running.stdout.strip():
            return "The preview is not running. Start it with up.py first."
        if run(step + ["-c", LINK_PROBE]).returncode:
            return "The app does not answer over TLS on port 3443. See the app's log."
        moved = run(step + ["manage.py", "check_plain_port_closing"])
    except (OSError, subprocess.TimeoutExpired):
        return "The running preview could not be asked."
    if not moved.returncode:
        return None
    said = shown_check(moved.stderr).removeprefix("CommandError: ")
    return said or "The running preview could not be asked."


def install(repo, runtime, models, port, *, env, wait_ready, linked=lambda: None):
    compose = compose_command(repo, runtime)
    environment = dict(env, KEEPLANE_RUNTIME_PORT=str(port))
    # The one install value: the app's listener and the callbacks follow it.
    app_link = environment.get("KEEPLANE_APP_TLS") == "1"

    def run(arguments):
        result = subprocess.run(
            compose + arguments,
            cwd=repo,
            env=environment,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        if result.returncode:
            raise RuntimeError("Protected runtime setup did not complete.")
        return result.stdout.strip()

    # Replacing guards while an old request retains a router/backend snapshot
    # is unsupported. Stop the old process before resetting operator files.
    try:
        old = run(["ps", "-q", "gateway"])
        # The enroller writes the guard directory; stop it before the reset.
        run(["stop", "model-enroller", "gateway", "app"])
        run(["run", "--rm", "--no-deps", "runtime-init"])
        run(
            [
                "up",
                "-d",
                "--no-build",
                "--pull",
                "never",
                "--no-deps",
                "--force-recreate",
                "gateway",
            ]
        )
        current = run(["ps", "-q", "gateway"])
        if not current or current == old:
            raise RuntimeError("A fresh managed gateway is required for enrollment.")
        if app_link:
            # No older gateway is left to accept a model row on the app's TLS
            # port, so look again before anything listens there.
            checked = subprocess.run(
                compose
                + ["run", "--rm", "--no-deps", "runtime-install", "python",
                   "manage.py", "check_gateway_store", "--wait", "60"],
                cwd=repo,
                env=environment,
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            )
            if checked.returncode:
                raise Stopped(
                    "The check of the gateway's store did not pass, so the app's "
                    "TLS listener was not turned on. Keeplane and the gateway are "
                    "stopped. To remove a listed row, follow 'The second check of "
                    "a preview' in docs/guide/gateway-recovery.md.\n"
                    + shown_check(checked.stderr)
                )
        run(
            [
                "run",
                "--rm",
                "--no-deps",
                "runtime-install",
                "python",
                "manage.py",
                "migrate",
                "--noinput",
            ]
        )
        # The fixed browser and device CLI clients; a changed one is refused.
        register = [
            "run",
            "--rm",
            "--no-deps",
            "runtime-install",
            "python",
            "manage.py",
            "register_cli_client",
        ]
        run(register)
        run(register + ["--device"])
        run(
            [
                "up",
                "-d",
                "--no-build",
                "--pull",
                "never",
                "--no-deps",
                "--force-recreate",
                "app",
            ]
        )
        wait_ready()
        if app_link:
            try:
                run(
                    ["run", "--rm", "--no-deps", "runtime-install", "python", "-c",
                     LINK_PROBE]
                )
            except RuntimeError:
                raise LinkUnavailable(
                    "The app did not answer over TLS on port 3443 with its "
                    "certificate. See the app's log."
                ) from None
            # Before the enroller sends the callbacks there.
            linked()
        if models:
            command = [
                "run",
                "--rm",
                "--no-deps",
                "runtime-install",
                "python",
                "manage.py",
                "install_runtime_guard",
            ]
            for identifier in models:
                command.extend(["--model", identifier])
            run(command)
        # From here the private enroller (ADR 027) keeps the guard in step with
        # saved model changes; neither the app nor the gateway restarts.
        run(
            [
                "up",
                "-d",
                "--no-build",
                "--pull",
                "never",
                "--no-deps",
                "--force-recreate",
                "model-enroller",
            ]
        )
    except (OSError, subprocess.TimeoutExpired, RuntimeError) as error:
        # Even a failed manifest rollback must not leave a serving endpoint.
        # This targets only the Compose project the operator explicitly started.
        try:
            stopped = subprocess.run(
                compose + ["stop", "model-enroller", "gateway"],
                cwd=repo,
                env=environment,
                capture_output=True,
                timeout=30,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            raise RuntimeError(
                "Runtime setup failed and stopping its managed gateway could not be confirmed. Stop it before continuing."
            ) from None
        if stopped.returncode:
            raise RuntimeError(
                "Runtime setup failed and stopping its managed gateway could not be confirmed. Stop it before continuing."
            ) from None
        if isinstance(error, Stopped):
            raise error
        raise RuntimeError(
            "Runtime setup failed; its managed gateway is stopped. Start a fresh instance before trying enrollment again."
        ) from None
    return f"http://127.0.0.1:{port}/v1"


def enroller_report(repo, runtime, *, env, timeout=90, sleep=time.sleep):
    """The model enroller's first report on this start, or None if none came."""
    deadline = time.monotonic() + timeout
    while True:
        try:
            result = subprocess.run(
                compose_command(repo, runtime)
                + [
                    "--profile",
                    "runtime",
                    "logs",
                    "--no-color",
                    "--no-log-prefix",
                    "model-enroller",
                ],
                cwd=repo,
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            result = None
        if result is not None and not result.returncode:
            for line in result.stdout.splitlines():
                if line.strip().startswith(ENROLLER_REPORTS):
                    return line.strip()
        if time.monotonic() >= deadline:
            return None
        sleep(1)
