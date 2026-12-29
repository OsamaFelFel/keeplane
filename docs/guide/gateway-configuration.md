# Choose where the model gateway runs

Keeplane's Kubernetes integration trial has two installation modes. The mode
is set when installing Keeplane, not on the Models and routing page. The page
is the same in either mode. A **local model runner** is a separate choice: it
serves a model behind whichever gateway the installation uses. Here
`managed` means Keeplane installs the gateway inside the customer's cluster;
it does not mean a Keeplane-hosted cloud service. The hosted service is outside
the current release scope.

| Mode | Keeplane installs | Gateway address | Current trial |
| --- | --- | --- | --- |
| `managed` | Keeplane app and gateway | The chart's gateway Service | Two agentgateway copies (`gateway.copies`) with shared PostgreSQL registration |
| `existing` | Keeplane app only | `gateway.url`, supplied by the operator | A separate agentgateway installation in another namespace |

The gateway product is agentgateway in both modes. The server reads it from
`GATEWAY_PRODUCT`; leave it unset. `agentgateway` is its default and only value,
and with any other value the server doesn't start.

With a customer-run gateway (`existing`), Keeplane currently supports only
models set up with **No key**. Keeplane's shared key and developers' own keys
aren't supported in this mode yet: Keeplane has no way to deliver a key to a
gateway it doesn't run.

In `managed` mode the chart always requires keys on the gateway's model and
management port and refuses to install without `gateway.keysSecret`; see
[gateway access keys](kubernetes-installation-reference.md#gateway-access-keys).
Extra volumes for the managed gateway copies go in `gateway.extraVolumes` and
`gateway.extraVolumeMounts`, not under `agentgateway-standalone`. A Secret
you add through `gateway.extraVolumes` is mounted with mode 0440 unless you
set a stricter one, and needs the pod's `fsGroup`, which PostgreSQL and
local-trial installs keep unset, so they use `secretKeyRef`; see
[Secrets](kubernetes-installation-reference.md#secrets).
In `existing` mode the customer-run gateway keeps its own key setup. To change
the keys later, see [rotate the gateway keys](#rotate-the-gateway-keys).
A customer-run gateway may use an `https` address; if its certificate comes
from a private CA, give that CA in `gateway.caSecret`, as in
[customer-run gateway over HTTPS](certificate-operations.md#customer-run-gateway-over-https).

When the gateway runs as several copies, the app needs every copy's own
management address in `GATEWAY_COPY_URLS`. A model change that adds or widens
access is then confirmed only when every copy reads it back within 5 seconds;
withdrawals apply at once. If any entry is invalid, the app logs a warning and
refuses every change that adds or widens access, telling the admin to ask
whoever installed Keeplane to fix the list. See
[every gateway copy](../architecture/model-registration.md#every-gateway-copy).

- **`managed`:** the chart sets the list. It runs `gateway.copies` gateway
  copies (default 2) with stable private addresses,
  `http://<release>-gateway-<N>.<release>-gateway-copies.<namespace>.svc:4000`,
  and gives the app exactly those addresses.
- **`existing`:** list each copy's own management origin in
  `gateway.copyUrls`, for example
  `http://gateway-0.gateway.ai-gateway.svc:4000`. Helm refuses an entry with
  credentials, a path or another scheme, a repeated entry, or more than 32.
  Leave it empty for a gateway that runs as one copy.

See [gateway copies](kubernetes-installation-reference.md#gateway-copies) for
the values and what Helm refuses.

## Try both modes locally

Follow [the kind setup](kubernetes-local.md) to start the isolated trial. It
installs managed Keeplane in `keeplane` and a protected Keeplane app in
`keeplane-existing`. Inspect what actually runs:

```sh
kubectl --kubeconfig /private/tmp/keeplane-accounts-trial/kind-kubeconfig -n keeplane get deploy,sts,svc
kubectl --kubeconfig /private/tmp/keeplane-accounts-trial/kind-kubeconfig -n keeplane-existing get deploy,svc
kubectl --kubeconfig /private/tmp/keeplane-accounts-trial/kind-kubeconfig -n supplied-gateway get deploy,svc
```

The tested local settings are in `deploy/local/existing-values.yaml`. The kind
setup creates the first-admin and gateway-key Secrets in this namespace. To
reapply the existing-gateway app without installing another gateway:

```sh
helm upgrade --install keeplane-existing deploy/helm/keeplane \
  --kubeconfig /private/tmp/keeplane-accounts-trial/kind-kubeconfig \
  --namespace keeplane-existing \
  -f deploy/local/existing-values.yaml --wait
```

For a temporary browser path, run the command below in another terminal and
open [the existing-gateway app](http://127.0.0.1:13001). Close the port-forward
when finished; the main Docker and managed kind previews stay on ports 3000
and 13000.

```sh
kubectl --kubeconfig /private/tmp/keeplane-accounts-trial/kind-kubeconfig -n keeplane-existing \
  port-forward service/keeplane-existing-app 13001:3000 --address 127.0.0.1
```

The protected app registers new models through the supplied gateway's
management API; it must have permission to change Keeplane-managed models.
The local setup creates a `keeplane-gateway-keys` Secret in each trial
namespace. Its runtime key can list and call models but cannot read gateway
management; its admin key can manage models but cannot call them. The selected
customer gateway must support this separation and supply usable credentials
before installation. The sample Secret is only for the local fixture.
In this local trial, a Helm pre-install or pre-upgrade job checks the pinned
gateway version, model listing, and management read API before installing the
app. When `gateway.preflightModel` is set, it also makes one small inference
call through that registered model. A wrong version or absent model blocks a
fresh install before the app Deployment is created. The probe does not change
gateway configuration; a non-fixture model may charge for the inference call.
The [K8S-10–13 cases](../../tests/e2e/kubernetes-cases.md) record a passing
install and deliberately refused inputs. The [gateway-outage case](../../tests/e2e/kubernetes-cases.md)
starts with a valid install, then simulates an outage and confirms the app UI
stays available. The [versioned run](https://github.com/OsamaFelFel/keeplane/blob/6cf7bfc2a3defce262a2da1fe526a2d37fe33cc6/tests/e2e/runs/2026-10-09-existing-preflight.md)
includes the final full regression and the corrected rollout test.
The trial's `app.runnerUrls` setting allows the Add model form to reach a
specified local runner; it is separate from `gateway.url`. The local app now
requires an admin session. A release still needs production identity and
runner address controls before accepting arbitrary network addresses.
The `K8S-05`, `K8S-17` and `K8S-06` cases check protected registration, a model call and separation
from the managed gateway's catalog. An existing model that the customer added
outside Keeplane must remain untouched and receive no Keeplane work until an
admin sets up its key choice and, if data classes are on, its class approvals.
The local customer-run gateway trial now refuses anonymous app calls, signs in
the first admin, sets up a no-key model and refuses work through an unrelated
unapproved model. Its account and browser cases are versioned under `tests/`.
Run the [plain-English existing-gateway cases](../../tests/e2e/existing-gateway-cases.md)
with the full regression command in [the regression guide](regression-local.md).
To repeat the React browser suite through a temporary port-forward:

```sh
.venv/bin/python -m pytest tests/e2e/test_existing_gateway_browser.py -m live
```

### Provider keys on a customer-run gateway

In `existing` mode Keeplane supports only models that need **No key**, such as
a local runner, until it has a supported way to deliver provider keys to a
customer-run gateway. The supplied gateway runs in a different namespace and
cannot read Keeplane's private provider-key PVC, and Keeplane's runtime does
not hand developers' own keys to it.

So in `existing` mode **Add model**, **Edit** and **Set up** refuse both key
choices for a cloud model, before saving anything or changing the gateway. Add
shows "[Model] wasn't added" with the reason, then "Nothing was saved. Check the
details and try again.", and keeps your entries:

| Key choice | Reason |
| --- | --- |
| One shared key for the organization | Keeplane can't pass a shared key to a gateway it doesn't run yet, so use No key for this model. |
| Each developer adds their own key | Keeplane can't pass developers' own keys to a gateway it doesn't run yet, so use No key for this model. |

Choose **No key needed** instead: a cloud model whose key your own gateway
holds is set up with **No key**; see
[Keeplane's checks on a customer-run gateway](#keeplanes-checks-on-a-customer-run-gateway).
A model set up for developers' own keys before
this rule can only move to No key: in **Edit**, choose **No key needed** and
save, with any change to its approved classes; it saves once the model answers
through your gateway. Saving with **Each developer adds their own key** still
chosen shows the reason above with "Nothing was saved. Check the details and try
again." **Remove model** still works. Choices Edit can't save are greyed out,
with "To use a choice that's greyed out, remove the model and add it again with
that key choice."

Developers can't add or replace their own key for any model either.
`keeplane keys set` asks Keeplane before it prompts for a key and stops with
"Keeplane can't use developers' own keys with this installation's gateway, so
your key for MODEL wasn't saved. Ask your Keeplane admin which models you can
use." They can still list and remove saved keys. The release gateway contract
needs a supported secret-delivery mechanism for customer-run gateways before
this mode handles shared or personal keys.

## Keeplane's checks on a customer-run gateway

Check what your gateway writes to its log and database; with agentgateway 1.8
the settings are `frontendPolicies.accessLog.remove`, `config.logging.level` and
`config.logging.database`.

A customer-run gateway asks Keeplane before each model call. Point every check
at the Keeplane app over the private network, with the request's Bearer
credential (the developer's session, or Keeplane's runtime key on its own
setup request) and the private gateway credential in
`X-Keeplane-Gateway-Credential`
([contract](../architecture/runtime-authorization.md)):

| Where on the gateway | Keeplane check | Writes an Audit record |
| --- | --- | --- |
| The route that carries developer model traffic | `POST /internal/runtime/authorize` | One per request detection holds back, when **Held-back requests** is on |
| Each model backend, after the gateway picks the model | `POST /internal/runtime/authorize/selected` | One per request sent, when **Model answers** is on; and one per request detection holds back here because it was down, too slow or failed, when **Held-back requests** is on |
| Each model backend, for Keeplane's own setup request, which the developer listener never marks | `POST /internal/runtime/authorize/runtime-key`, the [key-only check](#keep-keeplanes-own-model-check-working) | Never |

The two developer checks send only `project_id` and `model_id`, never the prompt, unless the
install is set up for
[personal-data detection](data-classes-local.md#install-detection)
(`KEEPLANE_PERSONAL_DATA_DETECTION=1`). Then both also send the request's
`messages` array, unchanged, which Keeplane reads only to look for personal
data while an admin has detection on, and never stores, logs or forwards. With
detection on, a check without `messages` is held to the detection class. On
agentgateway, add this to each check's CEL body:
`"messages": size(request.body) <= 1048576 ? json(request.body).messages : null`.
The size guard sends `null` for a body over 1 MiB, which Keeplane holds, so a
large request is never refused for its size. A check body may be up to 8 MiB.
Call the route check exactly once per request. It records held-back
requests, so if your gateway calls it more than once for the same request,
Audit records that hold twice. A gateway that
calls only the first check still protects the model, but writes no
**Model answers** records. The backend check runs again for each retry, so a
retried request is recorded once per try, as on the managed gateway. A managed
install refuses the backend check: its own gateway records instead.

### Keep Keeplane's own model check working

When an admin sets up a model, Keeplane sends one short request to that model
through `gateway.url`, with the gateway's runtime key and no developer
session. A backend check that runs for that request as if a developer sent it
refuses it, and setup fails with "The model didn't answer. Nothing was
saved." So mark developer traffic and let the backend check send the two to
different Keeplane checks on the same host:

| Request on the model backend | Keeplane check | Admits |
| --- | --- | --- |
| Marked: a developer's request from the developer listener | `POST /internal/runtime/authorize/selected` | The developer's current access to the project and model, as above |
| Unmarked: Keeplane's own setup request on `gateway.url` | `POST /internal/runtime/authorize/runtime-key` | Only `Authorization: Bearer <runtime key>`, the `runtime-key` in `gateway.keysSecret`, with the gateway credential in `X-Keeplane-Gateway-Credential` |

The key-only check compares the Bearer value with the runtime key Keeplane
holds, and the gateway credential with Keeplane's, both in constant time.
The runtime key must be 32 to 256 letters, digits, `-` or `_`, as in
[gateway access keys](kubernetes-installation-reference.md#gateway-access-keys).
It refuses everything else with 403: no key or the wrong one, a developer's
session, a CLI sign-in or a browser cookie. It reads no body and records
nothing in Audit. It answers only when Keeplane is installed with
`gateway.mode: existing`; a managed install refuses it. If Keeplane can't read
either key it refuses with 503, and the gateway, with `failureMode: deny`,
refuses the request. Follow these rules:

- Set the marker header on **every listener developers can reach**, before
  routing, with `set` (never `add`), so it overwrites any value a developer
  sends.
- Keep the route check on the developer route.
- On each model backend, send marked requests to the final check and
  unmarked requests to the key-only check. Never leave unmarked requests
  without a check.
- Send both the `authorization` header and the gateway credential
  (`backendAuth`) to both checks.
- Developers must not be able to reach the address in `gateway.url`, the
  unmarked path.
- Remove the marker, `authorization`, `x-keeplane-gateway-credential` and
  `x-keeplane-project-id` before the request goes to the provider.

An agentgateway example, the way the
[class mode cases](../../tests/integration/existing-gateway-class-mode-cases.md)
run it. `keeplane-app:3000` is the Keeplane app's private address, and
`/secrets/keeplane-gateway-credential` holds the gateway credential:

```yaml
binds:
  - port: 5000                       # the developer listener
    listeners:
      - name: developer-chat
        protocol: HTTP
        policies:                    # before routing, over any client value
          transformations:
            request:
              set:
                x-keeplane-developer-route: '"1"'
        routes:
          - matches: [{path: {exact: /v1/chat/completions}}]
            backends: [{host: "127.0.0.1:4000"}]
            policies:
              extAuthz:              # the route check
                host: keeplane-app:3000
                failureMode: deny
                includeRequestHeaders: [authorization]
                policies:
                  backendAuth:
                    key:
                      value: {file: /secrets/keeplane-gateway-credential}
                      location: {header: {name: x-keeplane-gateway-credential, prefix: ""}}
                protocol:
                  http:
                    path: '"/internal/runtime/authorize"'
                    addRequestHeaders: {content-type: '"application/json"', ":method": '"POST"'}
                    body: '{"project_id": request.headers["x-keeplane-project-id"], "model_id": json(request.body).model}'
policies:
  - name: {name: final-coder, namespace: ""}
    target: {backend: {backend: {name: "llm:model:coder", namespace: ""}}}
    policy:
      extAuthz:                      # marked: the final check; unmarked: the key-only check
        host: keeplane-app:3000
        failureMode: deny
        includeRequestHeaders: [authorization]
        policies:
          backendAuth:
            key:
              value: {file: /secrets/keeplane-gateway-credential}
              location: {header: {name: x-keeplane-gateway-credential, prefix: ""}}
        protocol:
          http:
            path: >-
              "x-keeplane-developer-route" in request.headers
              && request.headers["x-keeplane-developer-route"] == "1"
              ? "/internal/runtime/authorize/selected"
              : "/internal/runtime/authorize/runtime-key"
            addRequestHeaders: {content-type: '"application/json"', ":method": '"POST"'}
            body: >-
              "x-keeplane-developer-route" in request.headers
              && request.headers["x-keeplane-developer-route"] == "1"
              ? {"project_id": request.headers["x-keeplane-project-id"], "model_id": "coder"} : "{}"
llm:
  models:
    - id: coder
      requestHeaders:                # nothing of Keeplane's reaches the provider
        remove: [authorization, x-keeplane-gateway-credential, x-keeplane-project-id, x-keeplane-developer-route]
```

Repeat the `final-<model>` policy for each model Keeplane sets up, with that
model's ID in the body. Both of Keeplane's developer checks read the
data-class switch, the classes and the approvals on every call, so turning
data classes off or on applies from the next request.

A model an admin adds in Keeplane is written to your gateway by Keeplane, so
its definition has no `requestHeaders` of yours. Remove Keeplane's headers on
its backend instead, with a last transformation that passes on only the
provider's own headers. It runs after the checks and after any provider key
the backend adds:

```yaml
policies:
  - name: {name: strip-coder, namespace: ""}
    target: {backend: {backend: {name: "llm:model:coder", namespace: ""}}}
    policy:
      transformations:
        request:
          replace: '{"content-type": "application/json"}'
```

Add one `strip-<model>` policy for every model Keeplane adds, with that
model's backend as its target, next to its `final-<model>` policy.

> **If you set up your gateway from an earlier version of this guide:** that
> example removed Keeplane's headers only in the `requestHeaders` of models you
> define yourself. Add the `strip-<model>` step above for every model
> Keeplane adds. Without it, developers' sign-in tokens, project IDs and the
> developer marker reach the model.

This mode supports only **No key** models: Keeplane's shared key and
developers' own keys aren't supported with a customer-run gateway yet. For a
cloud model, your gateway can hold the provider key itself: the admin adds
the model in Keeplane with **No key**, and on that model's backend you add the
key and keep its `authorization` header in the last transformation. Keeplane
doesn't hold, check or rotate that key: it lives only in your gateway, and
keeping it valid and rotating it is up to you. This is not Keeplane's
shared-key option. Keeplane still records the provider and model name it
added, so developers' usage shows an Estimate for it:

```yaml
policies:
  - name: {name: key-cloud, namespace: ""}
    target: {backend: {backend: {name: "llm:model:cloud", namespace: ""}}}
    policy:
      backendAuth:
        key: {value: {file: /secrets/provider-key}}
  - name: {name: strip-cloud, namespace: ""}
    target: {backend: {backend: {name: "llm:model:cloud", namespace: ""}}}
    policy:
      transformations:
        request:
          replace: '{"content-type": "application/json", "authorization": request.headers["authorization"]}'
```

The [release journey cases](../../tests/e2e/developer-journey-release-cases.md)
run the developer journey, DEV-01 to DEV-08, through a customer-run gateway set
up this way, on PostgreSQL with two app copies (DJR-01), and through the
managed gateway (DJR-02).

## What the gateway logs and keeps

Keeplane sets these on the Docker preview and on every gateway the chart
installs. On a gateway you run yourself, set them yourself:

```yaml
frontendPolicies:
  accessLog:
    remove: [error]
config:
  logging:
    level: info,agent_llm=error
    database:
      enabled: false
```

The log still has each request's time, route, client address, host, path with its
query, status, reason, model names, finish reason, token counts and duration. The
gateway's own log page stays empty.

Don't run a live install at the `debug` or `trace` log level: the gateway can
then print request text. Don't set `RUST_LOG` in the gateway's environment: any
value, `info` or an empty one too, replaces the log level above.

### Override them

The chart's values hold the three under `agentgateway-standalone.config`, which
is the gateway's whole file: the last two are under `config.config`.

```yaml
agentgateway-standalone:
  config:
    frontendPolicies:
      accessLog:
        remove: [error]
    config:
      logging:
        level: info,agent_llm=error
        database:
          enabled: false
```

With the model enroller, leave them as they are: the trusted base carries them,
and another value is refused. Without it, a value of yours replaces Keeplane's.
Your own `remove` list replaces the whole list, so it must include `error` to
keep Keeplane's setting. Keys you add beside the three are kept.

Without the enroller the chart refuses an install or upgrade in which one of the
three is absent or `null`, and names it. Upgrade with your own values file, or
with the output of `helm get values` and `--reset-values`, as
[preserve settings when upgrading Helm](kubernetes-local.md#preserve-settings-when-upgrading-helm)
shows. `--reuse-values` keeps the previous chart's defaults in place of the new
chart's, so use it only to upgrade to the same chart version.

### Before an upgrade without the model enroller

The gateway takes the access log's setting from its file or from its database,
not both. The chart now sets it in the file. A setting stored in the database,
for example one added in the gateway's own web page, keeps a gateway copy from
starting. So before the upgrade, connect to the gateway's database as in
[a gateway that is cut off](gateway-recovery.md#postgresql-kubernetes-several-gateway-copies),
keeping the copies running, and look for it:

```sql
SELECT value_json FROM agw_config_resources
  WHERE kind = 'frontend.policy' AND id = 'accessLog' AND deleted_at IS NULL;
```

No row means there is nothing to do; that is what an upgrade from 0.1.2 or earlier
normally finds. Otherwise, copy what you want to keep into
your values file under `agentgateway-standalone.config.frontendPolicies.accessLog`,
keeping `error` in its `remove` list. Then delete the row:

```sql
DELETE FROM agw_config_resources
  WHERE kind = 'frontend.policy' AND id = 'accessLog';
```

Upgrade next. From then on, change this setting in your values, not in the
gateway's page: the gateway refuses to store it. If you upgraded before doing
this, see
[a stored access log setting](gateway-recovery.md#a-stored-access-log-setting-without-the-model-enroller).

### Empty the request tables and old logs

Turning the request database off leaves its rows in place. Keeplane never reads
or deletes in the gateway's request tables, so clearing earlier entries is your
step. Do it after the upgrade has finished.

**Container logs.** On the preview, `up.py` replaces the containers, and Docker
removes a replaced container's log. On Kubernetes, check that every gateway copy
and app pod is new. Copies that a log collector or another system took stay
there until you remove them.

**Database rows, Docker preview.** The configuration file is the one `up.py`
prints:

```sh
docker compose --env-file "<printed configuration file>" \
  -f compose.yaml -f deploy/local/runtime.yaml --profile runtime \
  run --rm --no-deps -T --user 65532:65532 volume-init python -c '
import sqlite3
db = sqlite3.connect("/data/agentgateway.db", timeout=20)
db.execute("PRAGMA secure_delete = ON")
with db:
    db.execute("DELETE FROM request_log_payloads")
    db.execute("DELETE FROM request_logs")
db.execute("VACUUM")
busy = db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]
print("Run this again: the database was busy." if busy else "Cleared.")
'
```

**Database rows, PostgreSQL.** Connect to the gateway's database as in
[a gateway that is cut off](gateway-recovery.md#postgresql-kubernetes-several-gateway-copies);
the gateway copies can keep running. Then:

```sql
TRUNCATE request_log_payloads, request_logs;
```

Backups taken earlier still hold the rows.

## Retry a model that is down

When a model answers with a 5xx, times out, or answers 429 before its first
byte, the gateway retries the same model twice, then returns the error. The
developer's CLI then lists the other allowed models; Keeplane never switches the
model itself. Never retry after the first byte of a streamed answer.

| Where | Who sets it |
| --- | --- |
| Docker preview, managed runtime profile | The Keeplane runtime installer adds it to the protected `keeplane-chat` route. |
| Kubernetes chart, `managed` | Not yet: the chart does not install the protected listener. The retry arrives with it. |
| Customer-run gateway, `existing` | The operator, on the route that carries developer model traffic. |

On a customer-run agentgateway, attach this native policy to that route,
next to its entry authorization:

```yaml
policies:
  retry:
    attempts: 2          # retries after the first try: three tries at most
    codes: [429, 500, 501, 502, 503, 504, 505, …, 599]   # 429 and every 5xx, listed
    backoff: 500ms
  timeout:
    backendRequestTimeout: 60s   # per try, up to the response headers
```

Keep the selected-model authorization (`/internal/runtime/authorize/selected`)
on each model backend, not only on the route, so every retry is checked again. Do not add a failover group or virtual
model for an outage: that would switch the model. List every code from 500 to 599: the
policy takes exact codes, not a range. A provider that refuses the connection is
retried natively. Leave 4xx codes other than 429 out of `codes`; a context-length refusal must reach the developer at once.
Another gateway product needs the same behaviour with its own settings.

## Rotate the gateway keys

Keeplane holds two gateway keys in `gateway.keysSecret`: `admin-key` for
model management and `runtime-key` for model calls. The app reads both key
files again for every gateway call, so it picks up new keys without a restart
once Kubernetes refreshes the mounted Secret (usually within a minute or two).
Changing keys never touches the gateway's model store: Keeplane's models, your
own models and Keeplane's approvals, which are tied to each model's
definition, stay exactly as they were
([CR-01](../../tests/integration/credential-rotation-cases.md)).

Use `check_credentials` before and after, and compare the model and approval
lists, as described in
[before and after every rotation](postgres-accounts.md#before-and-after-every-rotation),
which also sets the `NS`, `RELEASE` and `mounted_sha` used below. Those checks
run with `kubectl exec` and need `pods/exec` from the optional
[operations Role](kubernetes-namespace-permissions.md#operations-role);
patching the keys Secret and restarting the copies need the
[installer Role](kubernetes-namespace-permissions.md#installer-role).
`check_credentials` shows each gateway copy's answer to each key: `accepted`,
`refused`, `unreachable`, or `unreadable` for a missing key file. While the Secret also
holds next keys (`admin-key-next`, `runtime-key-next`, used in a managed
rotation below), it shows each copy's answer to them as `admin_key_next` and
`runtime_key_next`, and passes only when they are accepted too. While a copy refuses
Keeplane's admin key, the admin status API answers 503 "The gateway refused
Keeplane's admin key…" and the app logs the same line
([CR-02](../../tests/integration/credential-rotation-cases.md)).

Pick a quiet time and don't add, change or remove models until the rotation is
finished: a model change is confirmed only when every copy reads it back, and
a copy that refuses the key leaves it unconfirmed.

### Managed gateway

The gateway copies load the key hashes from the keys Secret when they start.
Each key policy accepts the current key and, only while a rotation runs, one
next key. Its hash comes from `admin-key-hash-next` or `runtime-key-hash-next`
in the same Secret, never from your values. So the old and new keys are both
accepted while Keeplane switches, and no call is refused for its key
([CR-11](../../tests/integration/credential-rotation-cases.md)). Rotate in three
moves: add the new keys as the next keys, switch Keeplane to them, then remove
the old ones.

1. Make the new keys and their hashes:

   ```sh
   umask 077
   openssl rand -hex 32 | tr -d '\n' > runtime-key-next
   openssl rand -hex 32 | tr -d '\n' > admin-key-next
   for name in runtime admin; do
     printf 'sha256:%s' "$(shasum -a 256 < $name-key-next | cut -d ' ' -f 1)" > $name-key-hash-next
   done
   ```

2. Add the four files to the Secret next to the current keys, which stay as
   they are:

   ```sh
   printf '{"stringData":{"runtime-key-next":"%s","admin-key-next":"%s","runtime-key-hash-next":"%s","admin-key-hash-next":"%s"}}' \
     "$(cat runtime-key-next)" "$(cat admin-key-next)" \
     "$(cat runtime-key-hash-next)" "$(cat admin-key-hash-next)" > next.json
   kubectl -n "$NS" patch secret <keys-secret> --type merge --patch-file next.json
   rm next.json
   ```

3. Let the gateway accept the next keys. Add these lines to your values file,
   keeping your existing `extraEnv` entries, and run your usual `helm upgrade`
   with it and `--wait`:

   ```yaml
   agentgateway-standalone:
     extraEnv:
       # ...your existing entries stay here...
       - name: GATEWAY_RUNTIME_KEY_HASH_NEXT
         valueFrom:
           secretKeyRef:
             name: keeplane-gateway-keys
             key: runtime-key-hash-next
       - name: GATEWAY_ADMIN_KEY_HASH_NEXT
         valueFrom:
           secretKeyRef:
             name: keeplane-gateway-keys
             key: admin-key-hash-next
     config:
       ui:
         policies:
           apiKey:
             keys:
               - keyHash: ${GATEWAY_ADMIN_KEY_HASH}
               - keyHash: ${GATEWAY_ADMIN_KEY_HASH_NEXT}
       llm:
         policies:
           apiKey:
             keys:
               - keyHash: ${GATEWAY_RUNTIME_KEY_HASH}
               - keyHash: ${GATEWAY_RUNTIME_KEY_HASH_NEXT}
   ```

   The copies restart one at a time and still accept the current keys. Run
   `check_credentials` until every copy shows `"admin_key_next": "accepted"`
   and `"runtime_key_next": "accepted"` and the report says
   `"passed": true`. The two lines appear once the app pod has received the
   next key files (usually within two minutes); until they appear, the next
   keys haven't been checked. Don't go on while any copy shows `refused`.

4. Switch Keeplane to the new keys. Both keys are accepted, so this refuses
   nothing:

   ```sh
   printf '{"stringData":{"runtime-key":"%s","admin-key":"%s"}}' \
     "$(cat runtime-key-next)" "$(cat admin-key-next)" > switch.json
   kubectl -n "$NS" patch secret <keys-secret> --type merge --patch-file switch.json
   rm switch.json
   ```

   Wait until every app pod reads the new files; compare file hashes, since the
   check passes with either key:

   ```sh
   for pod in $(kubectl -n "$NS" get pods -l app="$RELEASE"-app -o name); do
     echo "$pod $(mounted_sha "$pod" /run/gateway-keys/admin-key) $(mounted_sha "$pod" /run/gateway-keys/runtime-key)"
   done
   shasum -a 256 < admin-key-next; shasum -a 256 < runtime-key-next
   ```

5. Make the new keys the only ones. First make the next hashes current:

   ```sh
   printf '{"stringData":{"runtime-key-hash":"%s","admin-key-hash":"%s"}}' \
     "$(cat runtime-key-hash-next)" "$(cat admin-key-hash-next)" > current.json
   kubectl -n "$NS" patch secret <keys-secret> --type merge --patch-file current.json
   rm current.json
   ```

   Then remove step 3's lines from your values file and run `helm upgrade`
   with `--wait` again. The copies restart one at a time and load only the new
   hashes. Until this upgrade finishes, the old keys still open the gateway.

6. Remove the next entries from the Secret and delete the local files:

   ```sh
   kubectl -n "$NS" patch secret <keys-secret> --type json -p '[
     {"op":"remove","path":"/data/runtime-key-next"},
     {"op":"remove","path":"/data/admin-key-next"},
     {"op":"remove","path":"/data/runtime-key-hash-next"},
     {"op":"remove","path":"/data/admin-key-hash-next"}]'
   rm runtime-key-next admin-key-next runtime-key-hash-next admin-key-hash-next
   ```

   Run `check_credentials` until the `_next` lines are gone and it passes, then
   save `after.json` and compare the lists: same models, same fingerprints,
   same approvals.

Helm refuses step 3 and step 5 when the lines don't match: a policy with a
second hash needs its `_NEXT` entry, read with `secretKeyRef` from
`gateway.keysSecret` under its own key, not marked `optional` and listed once;
a `_NEXT` entry needs its policy's second hash; and the second hash must be
the `_NEXT` variable, after the current one. You can rotate one key alone by
adding only its entry and its policy lines. Each restart in steps 3 and 5 is an
ordinary rolling restart: a call a copy has already accepted carries on until
that copy stops, its 30-second shutdown cuts anything longer, and the
developer sends it again.

If something goes wrong:

- **A copy shows `"admin_key_next": "refused"` or `"runtime_key_next":
  "refused"` after step 3.** Its next hash doesn't match the next key, often
  because a hash was made from a file with a trailing newline. Make the hash
  again from step 1's files, repeat step 2, then restart the copies with
  `kubectl -n "$NS" rollout restart statefulset/"$RELEASE"-gateway`. Keeplane
  still uses the current keys, so nothing is refused meanwhile.
- **A copy doesn't start after step 3** (`CreateContainerConfigError`). The
  Secret lacks a `-hash-next` key; repeat step 2. The other copies keep serving
  on the current keys.
- **An app pod is still refused after step 5.** It hadn't received the new
  files when the copies restarted; restart the app with
  `kubectl -n "$NS" rollout restart deployment/"$RELEASE"-app`.
- **To go back before step 4**, remove step 3's lines, run `helm upgrade`,
  then do step 6. Nothing changed for Keeplane. After step 4, finish the
  rotation instead: Keeplane already uses the new keys.

If you can't change your values file, you can still replace the four current
keys and restart the copies (`rollout restart`), but between the Secret change
and the end of the restart some gateway calls are refused with 401.

### Customer-run gateway

Your gateway decides which keys it accepts, and Keeplane only holds
`runtime-key` and `admin-key` (no hashes). If your gateway accepts several
keys per policy, as agentgateway's `apiKey` key list does, rotate with no
refused calls:

1. Add the new keys to your gateway next to the old ones, keeping the same
   separation: the admin key manages Keeplane's models, the runtime key lists
   and calls models.
2. Replace Keeplane's two keys in the Secret:

   ```sh
   kubectl -n "$NS" create secret generic <keys-secret> \
     --from-file=runtime-key --from-file=admin-key \
     --dry-run=client -o yaml | kubectl -n "$NS" apply -f -
   ```

3. Wait until every app pod reads the new files. Both keys still work, so
   compare file hashes rather than relying on the check. Until every pod has
   the new runtime key, the
   [key-only check](#keep-keeplanes-own-model-check-working) on one pod can
   refuse another pod's setup request, so an admin's model setup may fail
   once; it works again when the pods agree:

   ```sh
   for pod in $(kubectl -n "$NS" get pods -l app="$RELEASE"-app -o name); do
     echo "$pod $(mounted_sha "$pod" /run/gateway-keys/admin-key) $(mounted_sha "$pod" /run/gateway-keys/runtime-key)"
   done
   tr -d '\n' < admin-key | shasum -a 256; tr -d '\n' < runtime-key | shasum -a 256
   ```

4. Remove the old keys from your gateway, run `check_credentials` until it
   passes, and compare the lists with `before.json`.

If your gateway accepts only one key per policy, change it and the Secret back
to back, as for the managed gateway, and expect refused calls until both are
done. The next `helm upgrade` runs the compatibility preflight with the keys
then in the Secret. The private credential your gateway sends to Keeplane's
checks (`X-Keeplane-Gateway-Credential`) is configured outside this chart.

## Release configuration plan

The release gateway has not been selected. The agentgateway v1.8.1 chart is
only the current integration trial. Before exposing the two modes as a release
contract, we need to:

1. Select a gateway artifact that passes the license and capability checks.
   Record its supported versions in the
   [component manifest](../architecture/component-manifest.md).
2. Extend the local existing-gateway preflight for the selected release gateway:
   check registration permission, TLS and authentication, and fail before
   changing the customer's gateway if any check fails. The current trial checks
   the version and read APIs; its inference check is enabled when an operator
   supplies a known model. It does not prove management write permission.
3. Carry the protected trial's model ownership and approval rules into both
   production modes, including shared and developer-owned key delivery.
   Preserve unrelated gateway models and settings.
4. Supply production PostgreSQL and secret configuration for `managed`, enforce
   the internal network boundary, then repeat the full regression suite in
   both modes on each supported version. The local key trial closes the tested
   credential-free calls, not project-class bypass or alternate routes.

These mode settings choose the **gateway deployment**. They do not choose a
model. After installation, an admin adds an external endpoint or a local
runner's address through Keeplane's Models and routing flow.
