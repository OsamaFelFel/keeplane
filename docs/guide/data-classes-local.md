# Try data classes in the protected local preview

Start the [account preview](accounts-local.md), sign in at
[Data classes](http://127.0.0.1:3000/app/data-classes). A new installation starts
with data classes off. Turn on **Use data classes** to create the starter
Public, Internal and Confidential classes. You can add a
class, rename it, and choose from models already set up in Keeplane. **Edit**
also changes the model list. Removing a class asks for confirmation because
its model approvals will change; if it was a model's only approved class, the
model stays set up with no class approval. A class assigned to a project cannot
be removed. Turning classes off hides the class fields in Models and routing
and retains the definitions and approvals for later use.

The local preview stores classes and model approvals in the same persistent
Docker volume. Restarting the protected app keeps both. The Models and routing
setup dialog reads the current class list, including classes you add or rename.
The class list counts only models whose current gateway definition still
matches their Keeplane approval. When a gateway model changes, it disappears
from the effective class list until an admin sets it up again; the admin cannot
add that stale model to another class.

Run the [plain-English cases](../../tests/e2e/data-classes-cases.md):

```sh
.venv/bin/python -m pytest tests/e2e/test_data_classes.py -m live
.venv/bin/python -m pytest tests/integration/test_data_classes_store.py
```

The latest live suite records [HTTP evidence](https://github.com/OsamaFelFel/keeplane/blob/de0aba5f8052fbbec55a2060309812812f09588e/tests/e2e/runs/2026-10-10-optional-data-classes-full-final.json).
It creates and removes one trial class and one trial approval. It requires the
`local-fixture` model to be present and unapproved before it starts, so it
will refuse to overwrite your own approval. The isolated database suite checks
the project-in-use rule.

### With a customer-run gateway or PostgreSQL

The switch works the same way when Keeplane uses a customer-run gateway
(`existing` mode) and when it stores its settings in PostgreSQL. While classes
are off, the gateway's Keeplane checks apply no class, so any model set up in
Keeplane can take a project's work. Turning them on again applies the kept
classes, approvals and project classes at both checks from the next request,
with no restart. A model set up while classes were off gets no class approval
when they are turned on, so a classed project can't use it until an admin
approves it. A model the customer added to its gateway but never set up in
Keeplane is refused whether classes are on or off. The
[customer-run gateway class mode cases](../../tests/integration/existing-gateway-class-mode-cases.md)
check this through the pinned gateway on SQLite and on PostgreSQL:

```sh
docker build --target postgres -t keeplane-preview:postgres-local \
  -f components/control-plane/Dockerfile .
.venv/bin/python -m pytest tests/integration/test_existing_gateway_class_mode.py -m live
```

Assign a class to a project in [Projects](projects.md); that page also explains
how the class limits which models get the project's tasks. The
Docker model preview at port 3000 uses this same protected account session.

## Provider prompt caching

Each data class has a **Provider prompt caching** setting, on by default. It
governs the cache markers Keeplane adds to a developer's requests so a provider
such as Anthropic can reuse the unchanged start of a long prompt at a lower
cost; the provider then keeps that prompt for a short time. Turn it off for a
class whose prompts must not be kept at all. Edit a class (or add one) to
change it; the change is recorded in Audit like other class changes.

- A project with no class, and any project while data classes are off, keeps the
  default: caching on.
- `keeplane code` asks Keeplane whether the turn's model takes the markers and
  the project's class allows caching, and adds them only if both are yes. Only
  models served by the Anthropic provider get markers: other providers would be
  sent the extra fields unchanged, and a strict OpenAI-compatible server may
  refuse them. An unknown model gets none, and so does a model on an older
  server that doesn't say which provider serves it. Other providers are read
  for the cache they report: OpenAI's own caching shows as cache read, and a
  provider that reports no cache is counted as **not reported** in
  [`keeplane usage --json`](cli-usage.md#as-json).
- Keeplane's check refuses a request that carries markers for a class with
  caching off, whatever sent it. The check is deliberately strict: it reads the
  request text, and refuses any request whose body contains the marker's name
  (`prompt_cache_breakpoint`) or a JSON escape of a letter or `_` in the range
  `\u0040` to `\u007f` (for example a source file's escaped letters, such as
  `\u0041`, sent as part of the conversation). Such a conversation stays
  refused for a class with caching off for as long as that text is in it. Move
  the project to a class with caching on, or take that text out of the task.
- The setting does not control what a provider does by itself. OpenAI caches long
  prompts automatically, without markers, and Keeplane can't switch that off.
- It applies in the Docker preview and local install. The Kubernetes chart is
  unchanged and its requests are not checked for markers.

How it works: [Prompt caching](../architecture/runtime-authorization.md#provider-prompt-caching).

Cases: [prompt caching](../../tests/integration/prompt-caching-cases.md) and
[the relay and the CLI](../../tests/unit/prompt-caching-cases.md).

### Stored answers in CI

A class also has *Stored answers in CI*, off by default. Only when it is on may a
CI job keep this class's answers in its own folder and replay them for the exact
same request on the same code, so a project in a class that leaves it off never
stores an answer, whatever else allows it. A project with no class is not held
back. See [caching switches and stored answers](cli-caching.md).

### Web access

A class also has *Web access*, on by default. When an admin turns it off, a project in
that class gets no web tools in `keeplane code`, and the server refuses a page request
from it whatever the approved list says, logging it as `data_class`. A project with no
class is not held back. The setting is `web_access` on `api/data-classes`. See
[web access](web-access.md).

## Detect personal data in requests

Detection is off until you turn it on, and works only while data classes are
on. It first needs to be installed (below); until then the switch can't be
turned on and the page says "Personal-data detection isn't installed. Install
it, then turn this on."

Under **Personal data in requests** on Data classes, turn on **Detect personal
data in requests** and choose a class under **Handle it as** (Confidential
unless you change it). From then on, a request that carries personal data is
handled as that class, whatever its project: it can go only to models approved
for that class. If its project has a class too, the model must be approved for
both, so detection never loosens a project's own limit. Turning detection off
changes no route. Once detection has been set up, its class can't be removed, even
while detection is off: choose another class under **Handle it as** first. With the Audit
**Settings changes** switch on, each change is recorded, for example "Turned
personal-data detection on; detected requests handled as Confidential" or
"Changed the class for detected requests: Confidential to Internal".

What it finds, in English only: names, addresses, emails, phone numbers and
payment card numbers. Names and places inside code, stack traces, package
paths and time zones are ignored, as are common library and algorithm names
such as Kafka or Dijkstra. It is not perfect: on Keeplane's test sets it misses
about 1 in 11 requests with personal data and holds about 1 in 17 clean
requests.

A request is also handled as the chosen class when Keeplane can't check it:
the detector is down, still starting, fails, or can't finish within 200 ms.
**Long requests may be held for this reason alone**, such as a pasted file or
a long log; on a typical two-core server that starts at about 4 000
characters, and every request over 1 MiB is held without a check. Requests
with images or other parts that aren't text can't be checked and are held too.
If the detector is removed after detection was turned on, every request is held
until you turn detection off. When a held request asks for a model that isn't
approved for the class, nothing is sent and the developer sees:

```text
This request is handled as Confidential and coder isn't approved for it, so
nothing was sent. Run it with a model approved for Confidential, or ask your
admin to approve one.
```

Keeplane doesn't switch the model itself.

Request text is checked inside Keeplane only. It is never sent to another
service and never stored or logged.

### Install detection

1. Build the app from the `detection` image target, which adds the detector
   and its language model (about 750 MiB more image and about 750 MiB more app
   memory). For a shared PostgreSQL install use `postgres-detection`, or
   `postgres-cli-auth-detection` with CLI sign-in. The `detection` target has CLI
   sign-in, like the preview:

   ```sh
   docker build -f components/control-plane/Dockerfile --target detection \
     -t keeplane-app:detection .
   ```

2. Set `KEEPLANE_PERSONAL_DATA_DETECTION=1` for the app, then install the
   managed runtime again so the gateway's checks send each request's messages
   to Keeplane. A customer-run gateway must add the messages to its own checks;
   see [gateway modes](gateway-configuration.md#keeplanes-checks-on-a-customer-run-gateway).
   On Kubernetes, set `app.personalDataDetection.enabled: true` in the chart
   values instead; see
   [the installation reference](kubernetes-installation-reference.md#personal-data-detection).

   In the Docker preview, give both to the guarded runtime install
   ([guarded runtime](guarded-runtime.md)); the app, the runtime installer
   and the model enroller then all use the setting:

   ```sh
   KEEPLANE_RUNTIME_APP_IMAGE=keeplane-app:detection \
   KEEPLANE_PERSONAL_DATA_DETECTION=1 \
     python3 deploy/local/up.py
   ```

Without this setting the gateway's checks carry only the project and model, as
they always have, and detection can't be turned on. With it, the app loads the
language model (about 750 MiB) as it starts, whether or not detection is on, and reports ready
only once the model has loaded (at most 300 seconds); if the image has no
detector, the app's start-up log says so. Licences, notices and the
source offer for the detector are in
[the detection notices](../../components/control-plane/licenses/personal-data-detection.md).
With the Audit **Held-back requests** switch on, each held request is
recorded; see [Audit](audit-local.md).
