# Check a gateway policy decision

The experimental policy-decision endpoint checks current Keeplane records. It
forwards no model traffic and returns no provider key. It accepts the request's
`messages` only from an install set up for
[personal-data detection](#personal-data-detection), never stores or logs them,
and ignores them while detection is off. Deployment and
inference-route wiring are separate work; this does not select a release gateway.

An operator must configure `RUNTIME_AUTHORIZER_KEY_FILE` with an absolute path to
a private file readable by the app account. Its content is a random URL-safe
secret of 32–256 ASCII characters; a trailing newline is allowed. Share it only
with the gateway integration, never with the developer CLI. Protect this route
with private networking and TLS when integrating it; no network isolation is
installed by this slice. Missing or invalid configuration stops authorization.

```text
POST /internal/runtime/authorize
Authorization: Bearer <developer session credential>
X-Keeplane-Gateway-Credential: <operator gateway credential>
Content-Type: application/json

{"project_id":"00000000-0000-0000-0000-000000000001","model_id":"coder"}
```

The body must contain exactly these two fields, plus optionally the request's
`messages`. Metadata alone must fit within 4 KiB; with `messages` the body may
be up to 8 MiB (every other route keeps the app's 64 KiB request limit). Success
returns 200 with only `actor_id`, canonical `project_id` and `model_id`. The actor,
project access, class and current model setup come from the server. Active
organization accounts may use registered projects; usage is not an access grant,
and admins cannot bypass class or model restrictions. Cookies do not authenticate
this route. A current operator-supplied test session is required until browser
PKCE credential issuance is implemented.

| Status | Meaning |
| --- | --- |
| 200 | Current requested model is eligible for this actor and project |
| 400 / 413 / 415 | Invalid metadata, too much metadata or non-JSON content |
| 401 | Developer session is missing, invalid or withdrawn |
| 403 | Gateway credential, project access or model eligibility is denied |
| 503 | Operator credential, storage or current policy cannot be verified |

A customer-run (`existing`) gateway calls this check at its route and calls
`POST /internal/runtime/authorize/selected` on each model backend, after native
model selection. The final variant takes the same headers and the same two
fields and makes the same decision. When it allows the request and the Audit
**Model answers** switch is on, it writes one record (time, developer, project,
model) in its own transaction; a failed write is logged and the request is
still allowed. In customer-run mode the plain check, called once per request
at the route, writes the **Held-back requests** record: when detection holds
the request and that switch is on, one record (reference, time, developer,
project, class, reason and model, never request text), whether the model was
approved for the class or refused. The final variant runs again for every
backend attempt, so it writes a held-back record only when detection was
down, too slow or failed there, which the route check may not have met; such
a request can have two records, never none. A failed write is logged and the
decision stands. The plain check never writes a Model answers record. In managed mode the final variant returns 503
`Managed gateways use the installed runtime checks` before any decision: the
managed gateway records on its installed final check, so one request is never
recorded twice. The [model-answer cases](../../tests/integration/model-answer-record-cases.md)
cover both modes.

Responses are not cached. Replacing the key file withdraws the old gateway
credential on the next request. No credential, request body or key filename is
included in errors. Keep both credentials out of URLs and logs.

Before allowing a shared-key model, the callback also checks that its current
approved definition refers to a readable Keeplane-managed key inside the existing
`PROVIDER_KEY_DIR`. Missing, unreadable, malformed or changed definitions return
503. It reads no arbitrary resource-supplied file or symlink and returns no key.
Keyless models need no key directory. The catalog still describes setup/class
eligibility; it does not promise a usable provider key or healthy provider.
The check keeps storage's 12–512 character limit and accepted padding/UTF-8;
blank contents and control bytes that cannot form an HTTP credential are invalid.

This check prevents native last-known configuration from continuing after a
managed key file disappears. It does not verify that the provider still accepts
the key or implement rotation readback, customer key delivery, developer-owned
keys or encryption. Those remain separate work.

```mermaid
flowchart LR
  Gateway[Gateway integration] --> Identity[Developer session and private gateway key]
  Identity --> Project[Registered project and organization access]
  Project --> Policy[Current class and approved model definition]
  Policy --> Decision[Actor, project and model IDs]
```

A successful decision checks the requested model only. Provider-key selection,
inspection, routing, fallback and final-destination enforcement still require a
protected gateway integration. A local project ID does not prove content origin.
[Isolated HTTP cases](../../tests/integration/runtime-callback-cases.md) cover
the two credentials, withdrawal, denied contexts, malformed metadata and outages.

### Keeplane's own setup request on a customer-run gateway

Model setup sends one request through `gateway.url` with the gateway's runtime
key and no developer session, so the final variant refuses it. The developer
listener marks developer requests; each model's backend check sends unmarked
requests to `POST /internal/runtime/authorize/runtime-key` on the same app host.
That check admits only `Authorization: Bearer <runtime key>` (the file in
`GATEWAY_RUNTIME_KEY_FILE`) together with the gateway credential, both compared
in constant time and read again on every call. It never reads a session cookie
or authenticates a developer session or CLI sign-in, reads no body, writes no
Audit record and returns only `{"allowed": true}`. Everything else gets 403; an
unreadable key gets 503. Outside `GATEWAY_MODE=existing` it refuses with 403
before reading a key. Like the other gateway checks it is bearer-only, so the
browser CSRF check does not apply. See the
[key-only check cases](../../tests/integration/runtime-key-check-cases.md).

```mermaid
flowchart LR
  Dev[Developer listener sets the marker] --> Backend[Model backend check]
  Setup[Keeplane setup request on gateway.url] --> Backend
  Backend -- marked --> Final["/internal/runtime/authorize/selected"]
  Backend -- unmarked --> Key["/internal/runtime/authorize/runtime-key"]
  Final -.-> App[Keeplane app]
  Key -.-> App
```

## Try the native integration

The [disposable native check](../../tests/integration/native-runtime-authorization-cases.md)
connects this callback to the pinned gateway with real Django records and a mock
provider. Its sibling client carries only a test developer session. The gateway
adds its own file-backed credential and builds metadata from the requested
`X-Keeplane-Project-ID` and model. This header is an experimental requested context,
not proof of repository identity or a released CLI transport contract.

The fixture checks at entry and again for the selected native model backend. A
deliberate later rewrite to a denied model produces no provider call. Only the
guarded chat listener is reachable from the client network; raw model, management
and authorizer listeners bind to the gateway's private loopback namespace.
An existing configuration keeps its unrelated model intact.

```mermaid
flowchart LR
  Client --> Entry[Entry check]
  Entry --> Selection[Native model selection]
  Selection --> Selected[Selected model check]
  Selected --> Strip[Remove client credentials and context]
  Strip --> Mock[Mock model]
  Entry -.-> Django[Current Django authorization]
  Selected -.-> Django
```

The keyless fixture models remove developer authorization and Keeplane context
headers after their final check. Native forwarding keeps those headers by
default. A provider needing a key must instead receive its server-selected
credential without forwarding the developer session; production integration remains
separate work.

The shared-key variant verifies that native backend authentication replaces the
developer session with a synthetic server-held provider key after authorization.
It also confirms that missing or unreadable active keys stop provider contact.
Its bounded rotation diagnostic reports in-place replacement separately from a
new model revision and key-file reference, using match booleans only. A valid
local file alone does not attest the gateway's loaded value. Existing-mode fixture
mounts are explicit test setup, not an implemented customer key-delivery API.

The [actor-key check](../../tests/integration/native-actor-provider-key-cases.md)
tests per-request header injection from a trusted final callback. Its synthetic
server-only key map checks actor isolation and withdrawal; production personal-key
storage and selection remain separate work.

The [definition-generation check](../../tests/integration/native-definition-binding-cases.md)
stops a stale selected resource before key delivery, even when its model ID and
provider address match the current one. It depends on a controlled publisher
using a fresh generation for every complete definition; the native gateway does
not attest arbitrary definitions. Production publication remains separate work.

The [fallback generation check](../../tests/integration/native-fallback-definition-binding-cases.md)
uses a bounded map of current markers for two candidates. Each selected resource
checks its own marker before key delivery; a stale fallback cannot use the first
model's marker. This is a fixed disposable protocol, not production publication.

The [internal definition factory](../../tests/integration/definition-generation-factory-cases.md)
persists a fresh generation before building a guarded model candidate. It keeps
the approved raw fingerprint, generated envelope digest and complete global
wiring digest separate. Failed and retired generations remain recorded. This
factory writes no gateway configuration and enables no dispatch; native final
readback and approval/key validation remain required before integration.

The [internal publisher](../../tests/integration/definition-publication-cases.md)
can submit that candidate to explicitly declared, operator-controlled targets.
It requires trusted complete file and effective baselines before writing.
It retains failed/partial attempts and rereads every target after all writes,
recording each complete protected revision/fingerprint separately. This confirms
management desired state; it changes no approvals or keys and enables no traffic.

Native [external authorization](https://agentgateway.dev/docs/standalone/latest/documentation/configuration/security/external-authz/)
and [file-backed backend credentials](https://agentgateway.dev/docs/standalone/latest/documentation/configuration/security/backend-authn/key/)
provide the transport. These fixture checks do not install production isolation
or policy publication, cover every route/fallback/replica, or select a release
gateway. [The test cases](../../tests/integration/native-runtime-authorization-cases.md)
list prerequisites and the command.

The [fallback check](../../tests/integration/native-runtime-fallback-cases.md)
attaches selected-model checks to each candidate section of a fixed native
failover backend. A retry can reach the next provider only when its current
class, approval and shared key allow it. This is test wiring, not product routing
or production policy publication.

The [protocol check](../../tests/integration/native-runtime-protocol-cases.md)
checks SSE content and tool-call arguments through the same callback. A
tool-result request needs a fresh policy decision; withdrawing model approval
blocks the next valid request before provider contact. This does not execute tools
or cancel a response already in progress.

The [two-copy check](../../tests/integration/native-runtime-replica-cases.md)
uses one PostgreSQL primary for both authorizers. It checks withdrawal on each
serving path and isolates one copy's database link or authorizer without changing
the other copy. This remains a disposable Docker capability trial.

```mermaid
flowchart LR
  Client --> A[Gateway A and private authorizer]
  Client --> B[Gateway B and private authorizer]
  A --> Primary[Shared Keeplane PostgreSQL primary]
  B --> Primary
  A --> MockA[Private mock A]
  B --> MockB[Private mock B]
```

The [installed-runtime gate](../../tests/integration/installed-runtime-cases.md)
adds fresh operator enrollment to separate entry and selected-model callbacks.
It binds exact raw definitions, immutable shared-key files and complete file and
effective baselines without modifying model resources. It remains disabled by
default. [Managed installation](../guide/guarded-runtime.md) must verify applied
native guards before exposing and enabling the protected listener.

The internal managed installer now publishes only file-owned policy overlays;
raw API model values and approval fingerprints stay unchanged. It requires a
fresh gateway with an exact trusted JSON baseline, verifies complete applied
entry/final/provider wiring, and rechecks every enrollment before enabling the
manifest. Operator re-enrollment starts a new gateway process: native request routing
and backend policy reads do not share one lifetime snapshot. A failed final
filesystem publication reports an unconfirmed state and the launcher must stop
the gateway. The Docker preview's launcher (`deploy/local/up.py`) runs this
workflow on every start, with CLI sign-in on (ADR 028); its first enrollment is
the model enroller's first pass over every saved approval.

The internal [per-model binding reader](../../tests/unit/runtime-binding-cases.md)
is a prerequisite for automatic model activation. It keeps complete shared
entry/private wiring and the selected model's provider, authentication and final
guards, while excluding only provably disjoint stable-ID model targets. This
lets a publisher distinguish an unrelated registry update from a change to the
model being used. Ambiguous or unsupported routing fails closed. The existing
installed gate still uses its complete snapshot; this reader enables no traffic.
Admin model changes now read the changed model back from every serving copy
listed in `GATEWAY_COPY_URLS` before they are acknowledged; see
[every gateway copy](model-registration.md#every-gateway-copy). A copy that
can't confirm leaves the change unapproved (or, for a removal, withdrawn and
reported), and other models are untouched. In the Docker preview, the private model enroller now re-enrolls from that
confirmed state without restarting the gateway (see
[the model enroller](#model-enroller)). For Kubernetes, each copy's enroller
records its confirmed guard in a database row that the app checks for the copy
that sends each protected check (see [per-copy guard status](#per-copy-guard-status)).
The Helm chart runs that enroller as a container beside every Kubernetes
gateway copy and installs the protected runtime on each copy
(`gateway.enroller`, see
[the chart's model enroller](../guide/kubernetes-installation-reference.md#model-enroller)).
Developers reach the protected listener through Keeplane's one public address:
the chart's ClusterIP Service `<release>-gateway-runtime` carries port 5000
only, and an optional Ingress of its own, on the app's host, routes the exact
path `/v1/chat/completions` to it (see
[how developers reach protected models](../guide/kubernetes-installation-reference.md#how-developers-reach-protected-models)).
Still to come: a live run on a cluster, through an ingress controller and on
the real gateway image, and customer-run gateways that don't share one model
store.

## Model enroller

`manage.py run_model_enroller` runs as its own service in the gateway's network
namespace. It has no listener and takes nothing from the app. Its database
connection is read-only (`KEEPLANE_DATABASE_READ_ONLY=1` opens SQLite with
`mode=ro` and makes every PostgreSQL transaction read-only; in PostgreSQL its
role must also be read-only). In the Docker preview it mounts only the app
database's own folder of the account volume (`/state/database`, read-only, with
the journal SQLite keeps beside the file), not the signing secret or the rest of
`/state`; the preview has no PostgreSQL mode. Every 2 seconds it:

1. works out the models to enroll: every saved approval whose fingerprint
   matches the gateway's current definition and passes the installer's checks.
   A model that fails them is left out (refused) without blocking the others;
2. does nothing when the enabled declaration already lists exactly those
   models, the guard file protects exactly them, and it still verifies against
   the gateway;
3. holds the change for `HOLD_SECONDS` (196 seconds: three 60-second attempts,
   two 0.5-second backoffs and 15 seconds' margin) when it would change or
   remove the guard of a model that is being served, leaving the old guard in
   place. A request keeps the model's name through its retries,
   not its address: each attempt looks the address and key up again, then reads
   the model's guard, then runs the final check. The hold keeps the old guard
   in place until every request begun before the change has finished its
   retries. The app refuses the changed model throughout, because its old
   guard's fingerprint no longer matches the saved approval. Adding a model
   changes no existing guard and is not held. If the record of served models
   (`served.json`) is unreadable, every change is held once. If it is missing
   beside an enabled declaration, the served models are those the guard file
   protects.

   During the hold the other models are not kept waiting. On each pass the
   enroller confirms the guard in place again for the unchanged models only:
   those whose whole entry equals the one last confirmed and whose final check
   is in that guard. It does so only when the guard file is the one last
   confirmed and names this copy only, the copy is not being woken, and every
   check made after a guard write passes: the admin limit, the applied state,
   the loaded and effective configuration and each listed model's final check.
   The changed or removed model, and a model added during the hold, is not
   listed and is refused. The guard file and the length of the hold do not
   change, and a declaration that lists fewer models never ends a hold. If a
   check fails, nothing is written and the next pass tries again;
4. otherwise disables the declaration, writes the new guard, reads it back from
   the applied state, and enables the declaration for exactly those models, as
   the installer does. With nothing to enroll it restores the trusted base and
   confirms the protected port has closed.

It shares the installer's private lock, so the two never write at once. A
failure leaves the declaration disabled and is retried on the next pass.

Its log gets one line per new state: the hold ("A model change is waiting"),
then, when the hold ends, the settled state with the number of enrolled models
or "No model is enrolled for protected access.". The end of a hold is always
reported, even when it leaves no model or the same models, so a waiter reading
the last line never stops on a hold that has ended. Passes that find nothing
new write nothing.

### Per-copy guard status

In Kubernetes each gateway copy is a StatefulSet Pod with its own private guard
volume, which the app never mounts. So each copy's enroller also records the
declaration it confirmed in the guard-status table
(`model_registry_gatewayguardstatus`), one row per copy, keyed by the Pod name.
A row holds whether the copy has a confirmed guard, the declaration itself
(the enrolled models with their definition fingerprints, key choices and the
file, effective and applied digests) and when it was confirmed. The Docker
preview keeps no row and the app reads the declaration file as before.

The enroller, configured with `KEEPLANE_GATEWAY_COPY` and a status connection
(`KEEPLANE_GUARD_STATUS_DATABASE_USER` and `..._PASSWORD_FILE`):

1. writes the copy name into every protected check of its guard (entry, final
   and Personal key exchange; not operator validation), as `gateway_copy`. A
   guard that names another copy, or none, is replaced;
2. before it disables the declaration to move the guard, records that nothing
   is confirmed. If that write fails, the guard isn't touched;
3. only after the new guard reads back and the declaration is enabled, records
   the new declaration as confirmed. An unchanged guard is recorded once, for
   example on the first pass after the operator's enrollment;
4. while a change is held, records the confirmation of the unchanged models
   (step 3 of the [model enroller](#model-enroller)) once it reads back. Until
   then the old confirmation stays. The app refuses the changed model either
   way. If the row can't be written, the next pass tries again;
5. once no model is left, or when a pass fails after it disabled or changed
   the guard (for example a readback that never completes), leaves nothing
   confirmed. A pass that fails before touching the guard, such as an
   unreadable gateway, keeps the last confirmation (ADR 027 "Failure"); the
   app still checks the copy's live state on every call.

Approvals are read on the read-only connection. The status write uses a
second connection, as a role whose only grant is on the status table and
whose row-level security admits only its own copy's row; its transactions are
read-only by default, and the write opens an explicit `BEGIN READ WRITE`. A
mistaken write on the approvals connection still fails. Installers create
these roles as in [the enroller's database roles](../guide/guard-status-roles.md).

In the Helm chart (`gateway.enroller`), the enroller is a second container in
each gateway copy Pod, with no port and no API token. Every copy shares one
Pod template, so an init container receives the installer's Secrets through
`secretKeyRef` and writes only this copy's credentials, picked by Pod name,
into an in-memory folder that only the enroller mounts: the approvals password,
this copy's status role and password, the two gateway keys, the database CA
and a random signing secret of its own. The guard is a Pod-local folder the
enroller writes and the gateway container reads; the app never mounts it.

The init container also installs the protected runtime in that folder, as the
Docker preview's runtime preparation does: a disabled declaration first, then
the callback key (from the installer's gateway keys Secret, shared with the
app, which reads it from its own mount of that Secret), then the trusted base
and the gateway's starting file, byte for byte the same. The base is the
chart's rendered gateway configuration with the admin address on loopback and
only the key-hash variables written out; every other variable, such as the
gateway database password, stays for the gateway's own environment. It removes
what an earlier start of the Pod left (the record of served models and any
candidate), because the gateway starts afresh with the Pod. The gateway starts
from that file, and the enroller's first pass enrols the saved models on the
fresh copy, as the operator's first enrolment does in the Docker preview. The
base is in the Pod template, so any change to the gateway configuration
restarts the copies one at a time from the new base. The chart then sets
`KEEPLANE_GUARD_STATUS_CHECK=1` and the callback key file on the app, admits
the copies' checks to the app in its opt-in network policies, and the
migration Job runs `configure_guard_status_access` for every copy.

With `KEEPLANE_GUARD_STATUS_CHECK=1`, the app's installed entry, final and
Personal key exchange checks require `gateway_copy` and then:

- find that copy's private address among `GATEWAY_COPY_URLS` (the first label
  of the host is the Pod name; exactly one must match);
- read the copy's row as the app role, which can only read the table. A
  missing, unconfirmed or malformed row refuses the call (503);
- apply every existing check to that declaration on that copy: the model must
  be listed (else 403), its fingerprint must match the saved approval, the
  copy's current definition and the fingerprint the final check carries, and
  the copy's file, effective and applied state must still match the recorded
  digests. A row that no longer matches its copy is refused.

Another copy's row never vouches for the sender. A model choice for the CLI,
made before any copy is known, picks a model only when every listed copy's
confirmed row lists it with the saved fingerprint; the serving copy still
checks it in full.

```mermaid
sequenceDiagram
  participant E as Enroller (copy 0 Pod)
  participant G as Gateway (copy 0 Pod)
  participant DB as PostgreSQL
  participant A as App
  E->>DB: Read approvals (read-only approvals role)
  E->>DB: Row for copy 0: nothing confirmed (status role, BEGIN READ WRITE)
  E->>G: Disable declaration, write guard naming copy 0
  E->>G: Read the guard back from applied state
  E->>DB: Row for copy 0: confirmed declaration
  G->>A: Final check: model, fingerprint, gateway_copy = copy 0
  A->>DB: Read copy 0's row (app role, read only)
  A->>G: Read copy 0's definition and applied state (private address)
  A-->>G: Allowed only if the row lists the model with that fingerprint
```

## Managed operator contract

An operator can configure `RUNTIME_GUARD_MANIFEST_FILE` as an absolute path to a
regular JSON file owned by root or the application user. The file must not be
writable by other users or groups. Use mode `0600`. The application reads it
again for every decision. A missing, disabled, malformed or changed declaration
stops the protected request.
A model or topology change stops access while declared and serving state differ.
Restoring identical declared and applied state can restore access. A different
definition needs re-enrollment and guard verification, which
the [model enroller](#model-enroller) does automatically in the Docker preview.
A gateway configuration change still needs operator re-enrollment.

The declaration has exactly these fields:

| Field | Meaning |
| --- | --- |
| `version` | Integer `2`. Older declarations remain disabled. |
| `enabled` | Boolean `true` only after the installation has been verified. |
| `file_digest` | SHA-256 of the complete declared native file configuration. |
| `effective_digest` | SHA-256 of the complete declared effective configuration. |
| `applied_digest` | SHA-256 of the complete applied configuration, excluding only three per-request measurements. |
| `models` | At most 32 exact API-owned model IDs, each with the fields below. |

Each model has `fingerprint`, `key_choice`, `key_name` and `key_digest`.
The fingerprint includes the complete raw resource and its native revision.
`key_choice` is `none`, `shared` or `personal`. For `none` and `personal`, both key
fields are empty strings; a Personal enrollment never registers an owner's key.
For `shared`, the name is the existing managed `key-<32 lowercase hex>` basename;
the digest binds its exact file contents. No provider key value belongs in the
declaration. Configuration digests use UTF-8 JSON with sorted keys, no extra
spacing and no non-finite numbers.

Enrollment is trusted operator configuration. Model approval, developer input
and client headers cannot enroll a model. Only exact OpenAI, Anthropic and local
custom-completions definitions are supported here. Personal enrollment supports
only fixed HTTPS OpenAI/Anthropic definitions without provider authentication.
File-owned models, wildcard names and virtual or fallback aliases stay unavailable.
An enrolled raw model must have an explicit `id` equal to its API model ID.
Name-only models remain unavailable: their compiled backend names contain an
index that can change when unrelated models are added or removed.

Both callbacks also read the current applied configuration through an exact
operator-authenticated private route on port 4000. The read is limited to 1 MiB,
does not follow redirects and never uses developer credentials. If the gateway
answers 503, it is read once more, within the same 3-second socket timeout; no
other answer is tried again. It does not expose the native admin listener to
developers. The applied digest excludes only `requestLatency`, `pendingRequests`
and `totalRequests` inside the native AI provider's endpoint measurement object.
Health, eviction, capacity, provider addresses, policies, creation times and
unknown fields remain bound. Fields with those measurement names elsewhere also
remain bound.

Applied readback is a current snapshot, not a lock across inference. The pinned
gateway can read routing and selected-backend policy at different stages of a
request. Stable model IDs keep the file-owned final guard attached during normal
model updates; its constant definition fingerprint rejects a changed definition.
The installer must disable enrollment before changing those guard policies.
Arbitrary concurrent operator replacement of the guard file is outside this
fixed installation's supported boundary. The enroller puts back a guard file
that differs from the one it wrote.

Shared keys use immutable filenames. Replace a key through model management,
which creates a new filename and resource revision, then enroll the new binding.
An in-place content change, missing file or symbolic link denies access. A file
read proves current content availability; it does not attest the credential
already loaded into a native serving process.

The installer disables enrollment throughout publication and verifies exact
compiled entry/final guards, private operator routes, stable model targets and
provider definitions before enabling. Desired management readback alone is
insufficient. If replacing the enabled manifest fails, it attempts to disable it;
if cleanup also fails, the access state is unconfirmed and the launcher stops the
gateway. Operator re-enrollment always starts a fresh gateway process; the
model enroller replaces guards on a running one, holding changes as described above.
Existing gateways, Kubernetes, replicas and release gateway selection remain
separate work.

Model setup also needs to test a provider before the model is approved. The
private `POST /internal/runtime/installed/operator-validation` callback preserves
that operator workflow. It requires both the current gateway runtime key as its
Bearer credential and the separate private callback key, plus the exact
`X-Keeplane-Installed-Runtime: operator` marker. Its body contains only `model_id`
and `definition_fingerprint`. Success returns `{"allowed": true}`; it does not
attest developer access, approval or enrollment. Developer credentials cannot
use it, and it never contacts a provider itself.
Approved Personal models are denied at this callback before native token exchange;
their administration check uses the separate keyless HTTPS provider probe.

The native installation overwrites the marker on both listeners
before authorization: `operator` on private port 4000 and `1` on protected port
5000. Every selected model still calls authorization. Its native CEL expression
chooses the callback path and constant metadata for that listener; a missing
marker must fail. Client headers cannot select operator validation on port 5000.
The protected route accepts only `POST /v1/chat/completions`. Outbound headers
are replaced after final authorization and native provider authentication:
keyless models retain only Content-Type; shared and Personal models retain their native
provider credential. Unknown Keeplane headers, cookies, developer credentials
and operator credentials never belong upstream. Native administrator tracing
can contain credentials; port 15000 stays on the gateway's loopback interface,
and only the exact authenticated applied-state route is proxied.

## Private Personal key handoff

The admin [Personal setup API](../guide/personal-model-setup.md) registers a fixed
keyless cloud definition and checks provider reachability without borrowing a
developer key. Its approval binds the complete raw definition and revision;
developer-key validation remains a separate operation.

```mermaid
flowchart LR
  A[Admin chooses Personal] --> R[Register keyless definition]
  R --> P[Check provider without a key]
  P --> V[Recheck complete definition]
  V --> S[Save Personal approval]
```

`POST /internal/runtime/provider-token` is an internal adapter for the gateway's
native token exchange. It requires the current private gateway credential and a
bounded form containing the developer's explicit runtime credential, project,
fixed model and full definition fingerprint. Browser cookies do not authenticate
it. Current account/project/model policy and that owner's private key are checked
on every call; the response is never cached.

The provider key is returned only across this trusted server boundary. Keep the
callback credential and response away from developer clients, proxies that log
bodies and public gateway routes. The native transport must disable token caching.
This route does not attest installed routing or enroll models; it preserves the
separate private transport contract. See [the cases](../../tests/integration/personal-transport-cases.md).

The managed installer uses a separate `POST /internal/runtime/installed-provider-token`
route. It requires a fresh matching enrollment and full raw definition fingerprint
before the same current actor/project/model and owner-key checks. The per-model
native token exchange fixes the model/fingerprint and sends the requested project
and current developer credential. It runs before outbound header stripping and
does not recover an operator credential as a developer key.
The installer derives the protocol from the validated complete raw resource:
OpenAI receives injected Authorization, while Anthropic receives injected
`x-api-key` with an empty prefix. Only that native provider credential and
Content-Type survive the outbound replacement; the subject Bearer is removed.

Before starting a coding turn, the CLI asks
`GET /api/runtime/projects/{project_id}/model-choice?model_id=ID` which model to
use. The server keeps the requested model unless it is Personal and the caller's
registration is missing, refused or bound to an earlier definition (the same rule
the key resolver applies). It then returns the first other eligible model, by ID,
that the current mode's gate admits: in managed mode the installed enrollment with
its shared key or the caller's usable registration; otherwise the shared-key
availability check, which never admits Personal models. Gateway-only models,
other classes and withdrawn setup are never returned. The response is
`{"project_id", "requested_model_id", "model_id", "reason"}` with `reason`
`null`, `missing`, `refused` or `outdated`, and `model_id: null` when nothing else
is allowed. A requested model that needs no own key (or whose own key is usable)
but that the mode's gate refuses now, such as one not installed or with its
shared key gone, returns `reason: "unavailable"` and `model_id: null`; nothing
moves to another model, and the CLI stops before sending (Spec 005 ST19). Older
CLIs treat that reason as an invalid choice and also stop. It reads registration metadata and the shared key file's digest only; it never
reads a developer's own key or sends any key, and is advice
rather than a permit: both gateway checks still run for the chosen model.

`GET /api/runtime/projects/{project_id}/task-model` takes an optional
`model_id` (the developer's switch), `persona` and `level`, and applies the
routing order of Spec 004 ST17 (D150): the developer's switch through
`DjangoModelChoice.choose`, then the persona rule's model, then the level's
model, then `next_allowed`. Each rule or level candidate passes the same filter
as `next_allowed` before it is returned; the CLI does not call it yet. Details
are in [task routing](task-routing.md).

`DjangoModelChoice.next_allowed(session, owner, project, skip=...)` is the one
candidate filter for every fallback: registered and set up with its current
definition, allowed for the project's class, admitted by the mode's runtime gate
including shared or own key availability, then rechecked for the developer and
project. A later fallback passes every model it has already tried as `skip`. The
missing-key choice is the only caller that moves a task. An
empty eligible set gives the CLI an empty catalog, and it stops before sending.

### A model that is down or too small

Owner decision of 31 October 2026 (Spec 004 ST16): Keeplane never switches the
model for an outage or a context-length refusal. The managed installer adds a
native route policy to the protected `keeplane-chat` route:

```json
{"retry": {"attempts": 2, "codes": [429, 500, 501, 502, "…", 599], "backoff": "500ms"},
 "timeout": {"backendRequestTimeout": "60s"}}
```

The native policy takes exact codes, so the installer lists 429 and every code
from 500 to 599 (101 codes). A provider that cannot be reached (connection
refused) never started the request, and the native gateway retries that too.

`attempts` counts retries after the first try, so a model is contacted at most
three times. Each retry goes to the same route backend and its native model
selection, and passes the selected-model check again before the provider is
contacted (ADR 018 final destination). The per-attempt timeout covers the time
up to the provider's response headers; it never cuts a stream that has started.
A status decides the retry before any byte reaches the client, so a stream that
has started is never retried. A context-length refusal is a 4xx other than 429
and is returned at once. The native gateway buffers a request body to retry it.
Up to gateway 1.6 it disabled retries for a body over 64 KiB. From 1.8 the limit
is the gateway's request buffer size (2 MiB, or 32 MiB once the request is
handled as a model call; Keeplane does not change it), so a large request is
retried like a small one: the provider can receive it up to three times and
each try passes the selected-model check, which writes one "Model answers"
record per try. The answer, and so the usage the CLI relays, is that of the one
try whose answer reached the developer. The installer's readback requires exactly one entry check, one retry and
one timeout on that route, and compares them with what it generated: the same
attempts, the same set of codes, the same backoff and the same per-attempt
timeout, with no other timeout set. It normalises only the native spelling:
codes as numbers, text or text with a reason phrase, and durations such as
`500ms`, `0.5s`, `1m0s` or seconds and nanoseconds. Anything else is refused.

After the retries, the CLI reads the runtime's error event. A context-length
refusal is recognised by the providers' own wording in that event, such as
`context_length_exceeded`, "maximum context length" or "prompt is too long", and
llama.cpp's "exceeds the available context size" (`exceed_context_size_error`)
for a local model; it wins over the status. A remaining 429 or 5xx, or a
context-length refusal, makes it ask
`GET /api/runtime/projects/{project_id}/model-alternatives?model_id=ID`. The
server authorizes the developer, project and requested model, then calls
`next_allowed` repeatedly, each time skipping every model already listed, so
the list uses the same filter as every fallback: at most 32 model IDs, never the
requested model, never a gateway-only model. The response is
`{"project_id", "model_id", "alternatives"}`; nothing is chosen or moved. The CLI
prints which model is unavailable or too small and the listed models for
`--model`. When the list is empty, a down model gets "… is unavailable right now
and no other model is allowed for this project. Wait and try again, or ask your
admin to set up another model." (governance issue #52), and a task too big for
its model gets "This task is too big for … context and no other model is allowed
for this project. Make the task smaller, or ask your admin to set up a model with
a larger context." (governance issue #57; [CLI coding guide](../guide/cli-coding.md)). Errors are 400, 401, 403 and 503
as for the model choice.

When the gateway's model list or definitions can't be read, the catalog,
task-model, model-choice and model-alternatives routes answer 503
`{"error": "Keeplane's gateway can't be reached", "code": "gateway_unreachable"}`
(`GatewayUnavailable` in the policy), not their general "… is unavailable", so a
client can name the gateway as the cause. `keeplane code` shows "Keeplane's
gateway can't be reached right now, so this task stopped and nothing was sent. …"
when Keeplane answered the sign-in check, then answered 503, and the CLI can't
connect to the gateway either (or the 503 carries that reason).

```mermaid
flowchart LR
  CLI[CLI turn] --> Entry[Entry check]
  Entry --> Selected[Selected-model check]
  Selected --> Provider[Same model]
  Provider -->|5xx, timeout or 429, no byte sent| Retry{Retries left?}
  Retry -->|yes, at most two| Selected
  Retry -->|no| Error[Error to the CLI]
  Provider -->|too big for context| Error
  Error --> List[Model alternatives: next_allowed with skip]
  List --> Message[Wait and try again, or choose a listed model]
```

A stream that fails after its first byte returns the error and contacts no other
model ([protocol cases](../../tests/integration/native-runtime-protocol-cases.md),
[outage cases](../../tests/integration/native-runtime-outage-cases.md)). This
retry is installed by the managed Docker runtime installer and, with
`gateway.enroller`, by the Kubernetes chart's protected runtime on each managed
gateway copy, which builds the same route. A customer-run gateway must
set the same route policy itself; see [gateway modes](../guide/gateway-configuration.md#retry-a-model-that-is-down).

```mermaid
flowchart LR
  CLI[CLI code] --> Choice[Model choice]
  Choice -->|own key usable or not needed| Same[Requested model]
  Choice -->|own key missing/refused| Next[First allowed model by ID passing the runtime gate]
  Choice -->|none left| Stop[Add or replace your provider key]
  Choice -->|requested model not admitted now| Down[Unavailable; nothing sent]
  Same --> Gateway[Entry and selected-model checks]
  Next --> Gateway
```

The installed entry callback first checks that a Personal key is available for
the current owner and definition, returning metadata only. A missing key is denied
before native backend selection. The final private token exchange still resolves
the key afresh. The applied signature omits validated health scores and
consecutive-failure counts only inside active native EndpointInfo records,
alongside the existing request measurements. Normal provider errors can recover
on the next request. Endpoint membership, eviction deadlines/counts, capacity,
destinations, guards, authentication and unknown fields remain bound. Concurrent
withdrawal after entry can still fail at the final boundary; this is not an
in-flight availability guarantee.

This changes the applied signature calculation. Existing installations stay
denied until an operator starts a fresh gateway and reruns enrollment. No previous
signature is accepted automatically. The fixed installation still requires one
provider group, one active endpoint and no rejected endpoints for each model.

Token caching is explicitly disabled in the complete file/effective configuration.
The pinned native applied serializer omits that setting: readback verifies the
visible compiled transport, but cannot attest the cache itself. Fresh-process
enrollment and next-request replacement/withdrawal controls are required; no
in-flight revocation or safe hot policy replacement is claimed.

```mermaid
sequenceDiagram
  participant G as Trusted gateway adapter
  participant K as Private key handoff
  participant I as Installed runtime gate
  participant P as Current account and model policy
  participant S as Owner's private key store
  G->>K: Private credential and fixed model metadata
  opt Installed handoff route
    K->>I: Recheck complete wiring and fixed definition
    I-->>K: Current enrolled binding
  end
  K->>P: Recheck developer and authorized project/model
  K->>S: Resolve current owner's definition-bound key
  K-->>G: Provider key, no-store
```

## Personal-data detection

Detection is off by default and applies only while data classes are on. When
an admin turns it on, both request checks (entry and selected model, in managed
and customer-run modes) inspect the request's `messages` before deciding.

The managed installer adds `messages` to its CEL check bodies only when the app
has `KEEPLANE_PERSONAL_DATA_DETECTION=1`. Without it, the installed gateway
configuration and every check body are exactly as before detection existed,
and the admin switch can't be turned on. The switch also needs the detector
and model to be installed. The expression is
`size(request.body) <= 1048576 ? json(request.body).messages : null`, so a body
over 1 MiB sends `null` and is held, never refused for its size. Whether the
pinned gateway can read `request.body` in the backend-targeted selected check
has not yet been verified against the native gateway; if it can't, the check
fails and, with `failureMode: deny`, every request on an install with this
setting is refused. Run the native runtime cases with the setting on before
using it.

```mermaid
flowchart LR
  Check[Request check with messages] --> On{Detection on?}
  On -- no --> Policy[Project class and model policy]
  On -- yes --> Detect[Detector, 200 ms limit]
  Detect -- personal data, slow, failed, down or not sent --> Held[Also require the detection class]
  Detect -- clean --> Policy
  Held --> Policy
  Policy --> Decision[Allow the model or refuse]
```

A held request may use only models approved for the detection class **and**
for the project's own class, so detection never relaxes a project
restriction. The final model still passes every other check. A refusal says
`This request is handled as <class> and <model> isn't approved for it, so
nothing was sent. Run it with a model approved for <class>, or ask your admin
to approve one.`
The response body is unchanged: actor, project and model IDs only. The CLI's
model choice, alternatives and task routing never see a request, so they do
not apply detection; the gateway checks do.

The detector is Presidio Analyzer with the spaCy `en_core_web_lg` model,
followed by Keeplane's code-aware filter and card and phone rules
(`components/control-plane/personal_data/`). It runs in the app process on two
worker threads, loads in the background the first time a check needs it and
never downloads anything; `KEEPLANE_PERSONAL_DATA_MODEL` names an installed
model package or a model directory. Until it has loaded, if it cannot load,
raises an error, or cannot finish within 200 ms, the request is held. Long
requests are checked in overlapping pieces of about 2 000 characters, stopping
at the first piece with personal data; the code-aware filter and the card and
phone rules see the whole request. Requests longer than about 4 000 characters
often cannot finish in time and are held; over 100 000 characters they are held
without a check. Message fields Keeplane doesn't read (anything but role,
content text and refusal parts, name, refusal, tool calls, tool call IDs and
legacy function calls), image parts and malformed fields make the request
unreadable, so it is held. Detection runs before the policy transaction, so a slow check
does not hold the policy lock. A request that was not inspected because
detection read as off is held if detection is on by the time the policy is read.

Request text is never stored, logged, returned or sent anywhere else. A held
request reaches a no-op hook (`held_request` in `runtime_callback.py`) where
held-request Audit records will be written; nothing is recorded yet. Cases:
[detection rules](../../tests/unit/personal-data-detection-cases.md),
[routing](../../tests/integration/personal-data-routing-cases.md) and
[the model bar](../../tests/integration/personal-data-model-cases.md).

## Provider prompt caching

Owner decision of 11 December 2026 (governance #108): provider prompt caching is
on by default, and a project's data class can switch it off
(`DataClass.prompt_caching`, set through `/api/data-classes`, default true).

agentgateway 1.6.0's `promptCaching` policy reaches only Bedrock, so Keeplane
does not use it. For Anthropic the gateway turns a client-sent
`prompt_cache_breakpoint` (`{"mode": "explicit"}`) on a text content part into an
ephemeral `cache_control`. So:

1. `GET /api/runtime/projects/{project_id}/prompt-caching?model_id=ID` answers
   `{"project_id", "model_id", "prompt_caching": bool}` for the turn's model (plus
   `provider_kind` for a CLI that sends `Keeplane-Provider-Kind: 1`, and
   `context_window`, in tokens or null, for one that sends `Keeplane-Context-Window: 1`). It
   is true only when the model is served by the `anthropic` provider (read from
   the gateway's model definition) and the project's class allows caching (true
   with classes off or no class). For OpenAI and custom providers the gateway
   passes `prompt_cache_breakpoint` upstream, where a strict server may answer
   400, so they get none; an unknown model gets none. `keeplane code` calls it
   once per turn with the model it uses; an older server, or any answer that is
   not exactly true for that project and model, means off. It is a separate
   route, so an older CLI's strict model catalog answer is not changed. With the
   header `Keeplane-Provider-Kind: 1` (the current CLI sends it) the answer also
   has `provider_kind` (ADR 034 section 3), taken from the provider of the model's
   gateway resource: `anthropic`, `openai`, `openai_compatible` (a custom model
   served through an OpenAI-compatible completions route) or `other`. Without the
   header the answer has exactly the fields above, since an older CLI refuses
   an answer with a field it doesn't know. An older server, a missing value or
   one the CLI doesn't know means `other`.
2. When it is true, the CLI's usage relay adds up to three breakpoints to
   chat-completions requests (`with_breakpoints` in `usage_relay.py`): on the
   last system message, the last message, and the last user or assistant
   message with text before it. String content becomes a one-part list and a
   blank part is never marked. Otherwise the body is forwarded byte for byte.
3. In the Docker preview and local install the entry check
   (`/internal/runtime/installed/entry`) sends `"prompt_cache": <bool>`. It is
   true when the request body text contains `prompt_cache_breakpoint`, or a
   `\u004`..`\u007` escape that could spell it (the gateway decodes JSON keys,
   so an escaped key is honoured). It can only be too strict: a body that
   merely mentions the name is also flagged. CEL at 1.6.0 gives text, not a
   parse tree, and a parsed walk that failed on an unexpected shape would deny
   the request. The app refuses (403) a flagged request when the project's class
   (or the class a detected request is handled as) has caching off, before any
   held-request record is written, so a refused request records none. Kubernetes
   copies (named, frozen) do not send the field and are unchanged.

The setting covers only the markers Keeplane adds. OpenAI caches long prompts
by itself, with no markers, and this does not affect that.

### An adapter per provider kind

The relay does what the kind of provider takes (ADR 034 section 3):

| Kind | Request | Answer's cache counts |
| --- | --- | --- |
| `anthropic` | breakpoints, when the class allows | cache read and write |
| `openai` | unchanged | `prompt_tokens_details.cached_tokens` |
| `openai_compatible` | unchanged, plus the header `x-keeplane-session` | `cached_tokens` when reported |
| `other` (and an older server) | unchanged | tried both ways |

A self-hosted server may route by session, so the gateway's outbound header
policy carries `x-keeplane-session` through to custom (OpenAI-compatible) models
and only to them, and only when the request has it (cloud providers get exactly
the headers they always did).

`x-keeplane-session` is the first 32 hex characters of the SHA-256 of a random
id made for the turn. It is sent only for `openai_compatible` and never carries
user data; a header of that name from the runtime is dropped.

Each request is counted as one of: *cache reported* (the answer had a cache count,
even 0), *cache not reported* (it had token counts and no cache field:
`requests_cache_unreported`; all its input counts as new input) or *no usage*
(`requests_without_usage`). `requests_without_kinds` keeps its meaning: counts
whose parts were larger than the whole.

### A stable start

Within one turn the request's start (the system prompt, the tool definitions and
the first user message) is the same bytes in every step, breakpoints aside.
Keeplane's own text (the knowledge note, repository instructions) goes into the
system prompt and is fixed for the turn; nothing is added before the first user
message that changes between steps. The relay turns every message's text into a
one-part list when it adds breakpoints, so that a message marked in one step and
not in the next doesn't change its form.
