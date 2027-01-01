# Test Keeplane

Run Python tests from the repository root. Use Python 3.10 or newer for Django
and pytest; the local application launcher itself still supports Python 3.9.

```sh
python3 -m venv .venv
.venv/bin/pip install -r tests/requirements.txt
.venv/bin/python -m pytest
```

The default selection runs unit and integration checks without changing a live
application. Chart checks also require Helm 3.19 or newer on PATH, or
`KEEPLANE_HELM_BIN` pointing to Helm, on macOS or Linux. On Linux, install Helm 3
from your package manager or the [Helm release archive](https://helm.sh/docs/intro/install/)
and either put it on PATH or set, for example,
`KEEPLANE_HELM_BIN=/opt/helm/linux-amd64/helm`. Without Helm the chart checks are
skipped and report `KEEPLANE_HELM_BIN` in the skip reason; a skipped chart check
is unrun, not passed. Use `pytest tests/unit` for Python unit checks
only and `pytest --collect-only` to inspect the selected tests.
Reports use a new directory under `test-results/pytest/` for each invocation.
Set `KEEPLANE_TEST_REPORT_DIR` to choose another fresh directory.

The workflows that read a provider key install from
`tests/requirements-locked.txt` (and `tests/requirements-locked-pytest.txt` for
the environment that scores a task), which list every package with the hashes of
its wheels. After changing a version in `tests/requirements.txt` or a file it
includes, regenerate both with `python3 tests/hash_requirements.py` (needs
[uv](https://docs.astral.sh/uv/)).

## Frontend and browser

In `components/admin-ui`, run `npm ci`, `npm run build`, `npm run lint` and
`npm run test:unit`. With Keeplane running, install and run browser tests:

```sh
cd tests/browser
npm ci
npx playwright install chromium --only-shell
npm test -- --workers=1
```

Set `KEEPLANE_BASE_URL` for another address and `KEEPLANE_RUNTIME_DIR` for another
credential directory. Failures retain traces and screenshot differences under
`test-results/browser`. Review a visible change before updating its baseline.

## Running applications and deployments

Start the [Docker application](local-preview.md) and [isolated Kubernetes
installation](kubernetes-local.md). Build the native PostgreSQL test image:

```sh
docker build --target postgres -t keeplane-preview:postgres-local -f components/control-plane/Dockerfile .
.venv/bin/python tests/run_regression.py --output test-results/full-regression.json
```

The full runner executes fast checks, disposable component fixtures, Docker and
kind journeys, deployment checks and both browser runs. Docker uses port 3000;
kind uses port 13000. NetworkPolicy/TLS deployment checks additionally require
the isolated Calico environment described by their case files. An unavailable
required environment is a failure or an explicitly unrun group.
The full-chart tests load the current `keeplane-preview:kind-local` image into
that disposable cluster before installation, so an older cached build is not used.

Component checks include both packaged runtime images. Use `--preview-image` and
`--app-image` for different preview and PostgreSQL builds. The runner resolves
their local image IDs, records them and supplies both to the checks; a missing
image stops the run before live tests begin.
Keep a local tag on each source image. The PostgreSQL fixture builds through its
own temporary tag pinned to the resolved ID, then removes that temporary tag.

Use a fresh output filename. JUnit reports, case reports, stdout and stderr are
retained beside it, including failures. Each browser run has its own trace and
screenshot directory. The runner records the tested revision and original
preview settings. It prepares the configuration-owned `local-fixture` model as
unapproved, then restores its original approval and each preview's class mode.
Check the restoration fields in the result; if one is false, use the recorded
original settings to restore that preview in the UI. `--group docker` or another
named group selects a partial run; it does not establish full regression.
The real-model output-limit check allows 600 seconds per reply and still
requires 256 generated tokens through both direct and gateway paths; it does
not measure response speed. On slower CPUs, set
`KEEPLANE_MODEL_REQUEST_TIMEOUT=1200` to allow more time per reply without changing
those assertions. Optional native Qwen3 trials are selected separately
with `pytest -m optional`. The component group also excludes optional trials;
its packaged-image import and driver checks remain required.

To check packaged runtime imports, retained notices, SQLite migrations and
Gunicorn startup without a gateway, supply both image names:

```sh
KEEPLANE_RUNTIME_PREVIEW_IMAGE=keeplane-preview:kind-local \
KEEPLANE_RUNTIME_POSTGRES_IMAGE=keeplane-preview:postgres-local \
  .venv/bin/python -m pytest -m live tests/integration/test_runtime_image.py
```

The PostgreSQL variant also imports its native driver and checks retained source
archives. This check does not connect to a PostgreSQL server.

## User-story tests from the screen and the command

A separate set of end-to-end tests starts where a person starts: the real admin
screen in a browser, or the real `keeplane` command. They run against a running
preview with no made-up answers from Keeplane's own API. A stand-in model
provider is allowed, and so is a fault such as pausing the app or holding a
request and dropping it. The cases are listed in
`tests/e2e/user-story-cases.md`, with the order rule and how to add one.

Start the preview, then run the command side first (it needs an install with no
models) and the screen side after it:

```sh
python3 deploy/local/up.py
KEEPLANE_OPENCODE_V2_BIN=/path/to/opencode \
  .venv/bin/python -m pytest tests/e2e/test_user_story_*.py -m "live and user_story"
cd tests/browser-e2e && npm ci && npx playwright install chromium && npx playwright test
```

The command side needs the pinned coding runtime, as the developer journey does
(see `tests/e2e/developer-journey-cases.md`), and host port 14424 free. The
screen side keeps its own folder, `tests/browser-e2e`, so the browser behavior
checks above never run it. The command-side tests have their own `user_story` marker, so the `docker` and
`kind` groups of `tests/run_regression.py` do not collect them. A missing
service or runtime fails a test; nothing is skipped. In CI two jobs of the live preview workflow run side by side, each on its own fresh preview: `live-e2e-command` runs the command side and `live-e2e-screen` the screen side. Each then runs `tests/e2e/check_user_story_run.py` with its `--side`, which fails unless every case in `tests/e2e/user-story-must-run.txt` that belongs to that side ran and passed. A case belongs to the side whose test file holds it; a listed case that no side or both sides hold fails both jobs.
The screen job also runs the two specs of `tests/browser-e2e/removal-*` (the Remove button of a provider connection and of a web access destination, cases AR-01 and AR-02 in `tests/e2e/removal-must-run.txt`), which are not user stories; the same check fails the job unless they ran and passed.
The tests that need personal-data detection are in `tests/browser-e2e/detection` and run only in the `live-e2e-detection` job, on a preview started with the detection image.

## CI and evidence

PRs and updates to `main` run frontend checks, pytest unit/integration checks, documented Docker
startup on default and custom ports, Linux browser behavior and a disposable
PostgreSQL API/restore fixture. macOS visual baselines and full Kubernetes
acceptance have separate environments. Green CI covers only its selected checks.

Failed private gateway commands write `gateway-command-*.json` beside the case
reports. These contain the exit code and exception types, without command
arguments, credentials or raw output. A command failure still fails its check.

Reports are retained as CI artifacts for 30 days. State the
tested revision, results and unrun checks in the PR. Release evidence needs a
longer retention policy. Commit fixtures, readable cases and deliberate visual
baselines; keep routine generated output outside source control.

## Check image file permissions

After building the admin UI, run:

```sh
.venv/bin/python -m pytest tests/integration/test_app_image_permissions.py -m live
```

The disposable fixture packages the actual app and UI with restrictive input
permissions. The non-root image user must read the app, compiled UI and fonts
and must be unable to change them. It reuses cached base and
requirements layers where available, runs without network access, and removes
its own container and image. No running
preview or private credential is included.
