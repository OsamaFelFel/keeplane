# Kubernetes installation reference

This page lists what the Keeplane Helm chart (`deploy/helm/keeplane`) expects
from an installer and what it creates. It describes the chart of the release
named in the [release notes](release-notes.md). Production storage, backup
policy and the release gateway are **not decided**. The bundled agentgateway
chart is an integration trial, not the selected release gateway.

For setup steps, see [PostgreSQL](postgres-accounts.md),
[gateway database credentials](gateway-database-secret.md),
[gateway modes](gateway-configuration.md) and the [local kind trial](kubernetes-local.md).
To check certificate expiry dates and renew certificates, see
[check and renew certificates](certificate-operations.md).
The [installation shape cases](../../tests/integration/chart-installation-shape-cases.md)
check this page against rendered manifests.

## Install a published release

Each [release](release-notes.md) publishes the app image and the chart on
GitHub Container Registry, from one commit:

| What | Where |
| --- | --- |
| App image (PostgreSQL accounts and CLI sign-in) | `ghcr.io/osamafelfel/keeplane-server@sha256:<digest>`; the digest is in the release notes and the [component manifest](../architecture/component-manifest.md) attached to the release |
| Chart | `oci://ghcr.io/osamafelfel/charts/keeplane`, version as the release |
| Gateway image | `cr.agentgateway.dev/agentgateway@sha256:…`, from its upstream; the chart's default, pinned by digest |

The published chart's default `app.image` is that digest, so you set only
your own values (Secrets, database, ingress):

```sh
helm install keeplane oci://ghcr.io/osamafelfel/charts/keeplane \
  --version 0.1.2 --namespace keeplane -f values.yaml
```

Every image the chart uses has one value: `app.image` (the app, its init
steps, the migration Job and the preflight Job) and
`agentgateway-standalone.image` (the managed gateway copies). Nothing else is
pulled. `app.imagePullSecrets` is given to **every** pod the chart makes,
the gateway copies included, so one pull secret covers images mirrored into
one private registry. (The gateway chart's own Deployment runs no pod; the
chart runs the copies itself.) A cluster that cannot reach `ghcr.io` or `cr.agentgateway.dev` needs the
copies below.

### Copy the images into a private registry

Copy each image **by digest** so that the digest stays the same, then point
the two values at your copies. With `crane`:

```sh
crane copy ghcr.io/osamafelfel/keeplane-server@sha256:<digest> \
  registry.internal.example/keeplane/app:0.1.2
crane copy cr.agentgateway.dev/agentgateway@sha256:<digest> \
  registry.internal.example/keeplane/gateway:1.8.1
```

`skopeo copy --all --preserve-digests docker://… docker://…` does the same.
Without either tool, `docker pull`, `docker tag` and `docker push` copy an
image, but Docker may push a different manifest and so give the copy a new
digest: read the digest `docker push` prints and use that one. Then:

```yaml
app:
  image: registry.internal.example/keeplane/app@sha256:<app digest>
  imagePullSecrets:
    - name: registry-credentials
agentgateway-standalone:
  image: registry.internal.example/keeplane/gateway@sha256:<gateway digest>
```

`helm template … | grep 'image:'` must list only your registry. For nodes with
no outside access at all, see [use an internal registry](#use-an-internal-registry).

### Upgrade and roll back

```sh
helm upgrade keeplane oci://ghcr.io/osamafelfel/charts/keeplane \
  --version 0.1.2 --namespace keeplane -f values.yaml --wait
helm history keeplane --namespace keeplane
helm rollback keeplane <revision> --namespace keeplane --wait
```

> **Do not go back to 0.1.2 or earlier with `helm rollback` alone.** With the
> managed gateway, a newer release changes the gateway's database, and the older
> gateway does not start on it: the copy being replaced restarts in a loop,
> `helm rollback --wait` fails when its time limit passes, and protected calls
> are refused until you upgrade forward again. To keep a way back,
> [back up the gateway's database before the upgrade](#going-back-to-012).

The chart's migration Job runs before each upgrade. An upgrade that changes the
pinned gateway version (for example 1.6.0 to 1.8.1) also changes what the
gateway reports about itself, so the guard recorded for each copy no longer
matches: protected calls are refused ("Gateway authorization is unavailable")
until each copy's model enroller has written the guard again and read it back.
Check that the gateway copies are confirmed before you tell developers the
upgrade is done. Nothing is served on the old record.

An upgrade from 0.1.2 or earlier with the protected runtime
(`gateway.enroller.enabled=true`) needs a new trusted base, a restart of every
gateway copy and a new enrolment. Upgrade the chart and the app image together:
the chart renders the new base, the copies restart, and each copy's enroller
enrols it. Protected model requests are refused until a copy is confirmed
again. The base lists `authorization`, `x-api-key` and
`x-keeplane-gateway-credential` in `config.sensitiveHeaders`, beside any header
your gateway values list; an app image with an older chart does not enrol it.

With `gateway.enroller.enabled=true` the trusted base also limits the gateway's
admin interface to Keeplane's model writes, and an `http://` model address must
be in `app.runnerUrls`. Before an upgrade a `pre-upgrade` Job checks the
gateway's stored rows; if it fails, nothing is upgraded. It needs an app image
of the chart's own release, and a gateway that answers:
`gateway.storeCheck.enabled=false` leaves it out of
[one upgrade that repairs a gateway that does not](gateway-recovery.md#a-gateway-that-is-not-answering-for-another-reason). Upgrade from an earlier release as above: new base,
restart, new enrolment. See [the admin limit and recovery](gateway-recovery.md).

A rollback restores the
Kubernetes objects of the earlier revision (the earlier image and values); it
does **not** undo database changes. Take a [backup](backup-and-restore.md)
before an upgrade, and restore it if the release notes say the database
changed in a way the earlier version cannot read. The gateway's database is one
such case for 0.1.2 and earlier. Each pull request upgrades
and goes back on the chart in a kind cluster (UPG-01 to UPG-03 in the
[upgrade cases](../../tests/e2e/kubernetes-upgrade-cases.md)), also from 0.1.2; a
release installs the previous release, upgrades it to the new chart and image
and goes back, before anything is published. Going back is `helm rollback`, and
where the gateway's version changed, also a restore of the gateway's database
from a dump taken before the upgrade.

#### Going back to 0.1.2

Before the upgrade from 0.1.2, dump the managed gateway's database
(`pg_dump --format=custom`, with the gateway database's own role), as in
[Back up and restore](backup-and-restore.md#4-back-up-the-gateway-database). The
dump can hold keys: write it to a private folder (`umask 077`), keep it
encrypted, give the password in a password file and not on the command line, and
delete the dump when you no longer need a way back. To go back:

First find the gateway's database in
`agentgateway-standalone.database.postgres.url`. If the app uses the same
database (`app.postgres.host` and `app.postgres.database`), do not start: these
steps would delete accounts and projects.

1. `helm rollback keeplane <revision> --namespace keeplane`, without `--wait`.
2. Stop every gateway copy, so nothing is connected to its database:

   ```sh
   kubectl -n keeplane scale statefulset/keeplane-gateway --replicas=0
   ```

3. Dump the gateway's database as it is now to a second private file, and keep
   that until calls answer again. Then empty it (drop it and create it again,
   owned by the gateway's role) and restore the first dump into it with
   `pg_restore --exit-on-error --single-transaction`. Restoring over the newer
   database leaves what the newer gateway added.
4. Start the copies again, with the number you had, and wait for them:

   ```sh
   kubectl -n keeplane scale statefulset/keeplane-gateway --replicas=2
   kubectl -n keeplane rollout status statefulset/keeplane-gateway
   ```

Whatever the gateway stored after the dump, such as a model added or changed
since, is gone. This was run once on a local kind cluster, from 0.1.2 and back,
with two app and two gateway copies, the trial's PostgreSQL and no change to the
models in between: protected calls answered again on 0.1.2 and the app's
database was not restored. A later upgrade forward was run too: calls were
answered again, both gateway copies carried the admin rule and pins, and a model
deleted and added again was answered after the
[wait that follows a change](guard-status-roles.md#what-youll-see). 0.1.0 and 0.1.1 were not run;
they have the same gateway version as 0.1.2. Try it on a copy of your
installation first.

Without a dump, upgrade forward again: run `helm upgrade` to the newer release
with the values you upgraded with. If that upgrade stops because the gateway's
store cannot be read, no gateway copy is answering; follow
[a gateway that is not answering](gateway-recovery.md#a-gateway-that-is-not-answering-for-another-reason).

#### If the install started on this version

An install that started on a release newer than 0.1.2 has no dump taken on
0.1.2. `helm upgrade` to 0.1.2 alone does not work: with `--wait` it fails when
the time limit passes, one gateway copy restarts in a loop and protected calls
are refused. It works with the gateway's database emptied, at this cost: **what
the gateway stored is lost.** Add every model again, with its shared provider
key, and anything else you had added to the gateway. Developers' sign-ins and
their own saved keys, which the app keeps, stayed. Protected calls are refused
from the upgrade until the models are added again.

First find the gateway's database in
`agentgateway-standalone.database.postgres.url`. If the app uses the same
database (`app.postgres.host` and `app.postgres.database`), do not start: these
steps would delete accounts and projects.

1. Upgrade to 0.1.2, without `--wait`, with your values and `app.image` set to
   the 0.1.2 app image. If your values set `agentgateway-standalone.image`, set
   it to your copy of the gateway image that 0.1.2 uses.

   ```sh
   helm upgrade keeplane oci://ghcr.io/osamafelfel/charts/keeplane \
     --version 0.1.2 --namespace keeplane -f values.yaml
   ```

2. Stop every gateway copy, as in step 2 above.
3. Dump the gateway's database to a private file, with the care described above
   for a dump. Then empty it: drop it and create it again, owned by the
   gateway's role.
4. Start the copies again and wait for them, as in step 4 above.
5. Add each model again on **Models and routing**, under the same name.
6. When calls answer again, delete the dump.

This was run on a local kind cluster, with two app and two gateway copies, the
trial's PostgreSQL, one model on a shared key and one on the developer's own
key, with data classes and the gateway link off. Each pull request runs it
again (UPG-09 in the
[upgrade cases](../../tests/e2e/kubernetes-upgrade-cases.md)). Upgrading
forward again afterwards, with `helm upgrade` to the newer release, was run too:
calls were answered again, both gateway copies carried the admin rule and pins,
and a model deleted and added again was answered after the
[wait that follows a change](guard-status-roles.md#what-youll-see). Try it on a copy of your
installation first.

## Images

| Installation | App image | Managed gateway image |
| --- | --- | --- |
| PostgreSQL (`app.postgres.enabled=true`) | Must be `repository@sha256:<digest>`; Helm refuses a tag. The published chart's default is the release's image; the chart in Git names a local tag | Must be `repository@sha256:<digest>`; the default is pinned |
| Local SQLite trial (`app.localTrial.enabled=true`) | A local tag is allowed | Pinned by default |

The app copies, the provider-key init container, the migration Job and the
existing-gateway preflight Job all use the same `app.image`. To install
[personal-data detection](#personal-data-detection), build that image from a
detection target. The gateway chart
dependency is pinned to an exact version and vendored under `charts/`; the
[component manifest](../architecture/component-manifest.md) records the tested set.
Copy every image to your internal registry before closing registry access.

### Use an internal registry

On an isolated network, a node that has never held an image (a new node, or
one whose disk was replaced) can only start Keeplane from a registry inside
your network. Before you close any temporary access to outside registries:

1. **List the images.** Set `app.image` to your app image by digest
   (`repository@sha256:<digest>`); the chart's default is a local tag. Then
   render the chart with your values and read every `image:` line, together
   with those of anything else you install with it (network plugin, ingress
   controller, database):

   ```sh
   helm template keeplane deploy/helm/keeplane -f values.yaml | grep 'image:'
   ```

   The gateway and the other images the chart bundles are pinned by digest.
   Pin the others the same way.
2. **Copy each image by digest** into your internal registry, with a tool that
   keeps the digest, such as `crane copy` or
   `skopeo copy --all --preserve-digests`. A copy that converts or rebuilds an
   image gets a new digest, and the pods would not find it. To use the
   containerd setting in step 3, keep each image under its source registry's
   host as the first part of its path, as the CI run does: for example
   `cr.agentgateway.dev/agentgateway@sha256:…` goes to
   `registry.internal.example/cr.agentgateway.dev/agentgateway@sha256:…`.
   Docker Hub images go under `docker.io` (for example
   `registry.internal.example/docker.io/library/postgres@sha256:…`); their
   upstream server is `registry-1.docker.io`.
3. **Point your nodes at it.** Either set `app.image` and
   `agentgateway-standalone.image` to the internal registry's names (same
   digests) and add `app.imagePullSecrets` if it needs credentials, or keep
   the names and configure each node's container runtime to pull those
   registries through the internal one. For containerd that is a
   `hosts.toml` for each registry under `/etc/containerd/certs.d/`, for
   example:

   ```toml
   # /etc/containerd/certs.d/cr.agentgateway.dev/hosts.toml
   server = "https://cr.agentgateway.dev"

   [host."https://registry.internal.example/v2/cr.agentgateway.dev"]
     capabilities = ["pull", "resolve"]
     override_path = true
     ca = "/etc/containerd/certs.d/cr.agentgateway.dev/internal-ca.crt"
   ```

   For Docker Hub the folder is `docker.io`, `server` is
   `https://registry-1.docker.io` and the host path ends in `/v2/docker.io`.
   Each node must trust your internal registry's certificate: put its CA on
   the node and name it with `ca`, as above, unless the node's system trust
   already includes it. The CI run uses a plain-HTTP registry inside its
   test network; it does not cover a production registry's TLS or
   credentials.
4. **Check a fresh node before closing.** On one node, drain it or stop its
   kubelet first, so nothing pulls an image back meanwhile, then remove the
   copied images (`crictl rmi`) and restart it. Check every pod starts and
   the internal registry's log shows the pulls.

Once the images are on your nodes, Keeplane needs no registry to run: the
gateway pull policy is `IfNotPresent` and every pinned image is named by
digest, so a pod that restarts, or a node that restarts, starts from the
images it already holds. Keep `app.pullPolicy` at `IfNotPresent` (or `Never`
for an image you load onto the nodes yourself); `Always` contacts the
registry on every start.

CI checks this on every revision: the
[isolated-network cases](../../tests/e2e/kubernetes-isolated-cases.md) copy
every image the install uses into a registry on the cluster's network, point
the node's containerd at it and install the chart from it twice: the
local-trial release, and the PostgreSQL release with CLI sign-in and the
model enroller, whose app image is pushed there and named by digest. They then close
every outside connection but one model provider, and outside name lookups
too, restart every Keeplane pod and the node, and finally remove every image
the install brought from the node and start it again: every pod pulls its
image from the internal registry, and an admin signs in and asks both models
(ISO-10 to ISO-12). The PostgreSQL release comes back on that node too, and a
developer signs in from the CLI and calls a protected model through its
public address (ISO-13 to ISO-17). Names inside the cluster still resolve.

## Secrets

The chart creates no Secret objects. Create these in the release namespace and
put their names in your values. Names are your choice; the local trial uses the
names shown in brackets.

| Values field | Keys | Used by | Delivered as |
| --- | --- | --- | --- |
| `app.postgres.credentialsSecret` | `password` (restricted app role) | App copies | Read-only file, mode 0440 |
| `app.postgres.migration.credentialsSecret` | `password` (migration role) | Migration Job only | Read-only file, mode 0440 |
| `app.postgres.identitySecret` | `signing-secret`, `first-admin-password` | App copies; the Job receives only `signing-secret` | Read-only files, mode 0440 |
| `app.postgres.caSecret` | `ca.crt` | App copies and migration Job | Read-only file, mode 0440 |
| `gateway.keysSecret` (`keeplane-gateway-keys`) | `runtime-key`, `admin-key`; with the managed gateway also `runtime-key-hash`, `admin-key-hash`; with the [model enroller](#model-enroller) also `callback-key` | App copies and preflight Job; the managed gateway reads only the two hashes; with the enroller, its init step also reads the keys, the hashes and `callback-key` | Read-only directory `/run/gateway-keys`, files mode 0440; the gateway gets the hashes through `secretKeyRef`; the enroller's init step gets its values through `secretKeyRef` |
| `app.localTrial.firstAdminSecret` (`keeplane-first-admin`) | `first-admin-password` | Local trial app | Read-only file, mode 0440 |
| `gateway.caSecret` (existing mode, optional) | `ca.crt`: the CA of an `https` customer-run gateway | App copies and preflight Job, in addition to the image's system CAs | Read-only file, mode 0440 |
| `trust.extraCaBundle.secretName` (optional) | `trust.extraCaBundle.key` (default `ca.crt`): CA certificates for outbound HTTPS, such as a model endpoint behind a private CA; or a ConfigMap with `configMapName` | An init step in the app pods and the managed gateway pods checks it; the app and gateway then trust the checked CAs in addition to their images' system CAs; see [extra trusted CAs](#extra-trusted-cas) | Only that key, as file `ca.crt`, into the init step only: mode 0440 in the app pods, 0444 in the gateway pods |
| `ingress.tlsSecretName` | Standard TLS certificate and key | Your ingress controller | Referenced by the Ingress; see [renew the public HTTPS certificate](certificate-operations.md#renew-the-public-https-certificate) |
| `app.imagePullSecrets` | Registry credentials | Every pod the chart makes: the app, the Jobs and the gateway copies | Kubernetes pull secret |
| `gateway.enroller.approvalsSecret` (optional) | `password` (enroller approvals role) | [Model enroller](#model-enroller) init step only | `secretKeyRef` environment value, written for the enroller to an in-memory file |
| `gateway.enroller.statusSecret` (optional) | `copy-0-password`, `copy-1-password`, … (one status role per gateway copy) | [Model enroller](#model-enroller) init step only; each copy's enroller gets only its own | `secretKeyRef` environment values, written for the enroller to an in-memory file |

The PostgreSQL app and migration Job need separate users and Secrets; Helm
refuses a shared one. The app always connects with database TLS `verify-full`.
Every Secret is mounted without `subPath`, so a renewed CA or rotated password
reaches running pods. Every mounted Secret file has mode 0440: Kubernetes makes
it owned by root, with the pod's group 65532 (`fsGroup`), so Keeplane's
non-root user 65532 can read it, other users cannot, and nobody can change it
([CM-01, CM-02](../../tests/integration/chart-credential-mounts-cases.md)). `manage.py check_credentials` reports the expiry date of
each certificate Keeplane checks; see
[check and renew certificates](certificate-operations.md).

The managed gateway reads its database password and key hashes only through
`extraEnv` entries with `secretKeyRef` under `agentgateway-standalone`. Keep
the `${NAME}` placeholder in its database URL and load `NAME` that way; the
local values load `password` from
`keeplane-gateway-db`. Its key policies are part of the chart: see
[gateway access keys](#gateway-access-keys). In the local trial the app's
signing key is generated on the state volume.

Prefer `secretKeyRef` for anything else the managed gateway needs. If it must
read a Secret as files, add a `secret` volume (or a `projected` volume with a
`secret` source) to `gateway.extraVolumes`, and mount it with
`gateway.extraVolumeMounts`. Only the gateway copies get these volumes. Helm
refuses `agentgateway-standalone.extraVolumes` and `extraVolumeMounts`: the
bundled gateway chart's own Deployment, which runs zero copies, would list them
without the checks below, so a Secret there would carry Kubernetes' usual
0644 if that Deployment were ever scaled up.

The gateway copies get Secret files with mode 0440 when the volume sets no
mode. Helm keeps a stricter mode, such as 0400, and refuses a looser one: any
write or execute bit, or any access for other users, such as Kubernetes' usual
0644. Write a mode as an octal number with a leading 0, such as `0440`;
without it YAML reads a decimal number, so `440` means 0670 and is refused,
and a quoted `"0440"` is text and is refused too. Because the files belong to
root, the non-root gateway can read 0440 files only through the pod's group,
so Helm also refuses a Secret volume unless
`agentgateway-standalone.podSecurityContext.fsGroup` is set (for example to
65532); Kubernetes then adds group read, so 0400 files are written 0440. With
`app.postgres` or `app.localTrial` the gateway shares the provider-key volume
and Helm refuses any gateway `fsGroup`, so those installs cannot mount Secret
files into the gateway and use `secretKeyRef` instead
([CM-04 to CM-06, CM-08, CM-09](../../tests/integration/chart-credential-mounts-cases.md)).
With `gateway.mode=existing` the chart runs no gateway, so it ignores these
settings. The chart offers no extra volumes for the app.

```yaml
gateway:
  extraVolumes:
    - name: provider-ca
      secret:
        secretName: provider-ca   # mounted with mode 0440
  extraVolumeMounts:
    - name: provider-ca
      mountPath: /run/provider-ca
      readOnly: true
agentgateway-standalone:
  podSecurityContext:
    fsGroup: 65532
```

## Extra trusted CAs

If your model endpoints, or a proxy in front of them, present certificates
from a private CA, give Keeplane that CA with `trust.extraCaBundle`. It is off
by default. The app copies (which check provider keys and providers) and the
managed gateway copies (which send model requests) then trust those CAs **in
addition to** their images' system CAs, never instead of them. It changes
nothing else: a provider address must still be HTTPS, so a provider key, a
developer's own included, is never sent over plain HTTP.

Put one PEM certificate, or a bundle, in a Secret or a ConfigMap in the release
namespace, and name it with the key that holds it. Set `secretName` or
`configMapName`, not both:

```sh
kubectl -n "$NS" create secret generic model-endpoint-ca --from-file=ca.crt=private-ca.crt
```

```yaml
trust:
  extraCaBundle:
    secretName: model-endpoint-ca   # or configMapName: for a ConfigMap
    key: ca.crt
```

A CA certificate is public, so a ConfigMap with the same key works as well.

```mermaid
flowchart LR
  B[Secret or ConfigMap<br/>key ca.crt] --> I[App pod init step<br/>prepare-trust-bundle]
  S[App image's system CAs] --> I
  I --> F[In-memory ca-bundle.pem<br/>SSL_CERT_FILE] --> A[App container]
  B --> J[Gateway pod init step<br/>prepare-trust-bundle --extra-only]
  J --> D["In-memory /run/keeplane-extra-ca<br/>SSL_CERT_DIR"] --> G[Gateway container]
  GS["Gateway image's system CAs<br/>/etc/ssl/certs/ca-certificates.crt<br/>SSL_CERT_FILE"] --> G
  A -- HTTPS --> P[Model endpoint<br/>private CA]
  G -- HTTPS --> P
```

Your bundle is checked in each pod before Keeplane starts, and the raw Secret
or ConfigMap is mounted only into that check, never into the app or gateway
container. The check is an init container, `prepare-trust-bundle`, from
`app.image`, running as the non-root app user with a read-only root file
system. It stops the pod, with one line in its log starting "Keeplane can't
use trust.extraCaBundle:", if the bundle holds no certificate, a damaged one or
a private key, or is over 1 MiB.

- **App copies.** The check writes the app image's system CA file followed by
  your CAs to an in-memory folder, and the app's `SSL_CERT_FILE` names that
  file.
- **Managed gateway copies.** The check writes only your checked CA
  certificates to an in-memory folder, which the gateway reads through
  `SSL_CERT_DIR`. The chart also sets the gateway's `SSL_CERT_FILE` to the
  pinned image's system CA file, `/etc/ssl/certs/ca-certificates.crt`, rather
  than relying on the image's own setting, so the gateway reads both. The
  Kubernetes live checks confirm the pinned image has that file and reads it
  beside a private CA (KCA-04 in the
  [private CA cases](../../tests/e2e/kubernetes-private-ca-cases.md)). Helm
  refuses `SSL_CERT_FILE` or `SSL_CERT_DIR` in
  `agentgateway-standalone.extraEnv` while the bundle is set. The gateway pods
  have no `fsGroup`, so the source is mounted world-readable (0444) into the
  check; it is a public certificate, and only the named key is mounted.
- **Existing mode.** Only the app uses the bundle: the chart runs no gateway.
  `gateway.caSecret` stays the setting for the customer-run gateway's own CA.

Helm refuses a malformed reference: both names, a name that isn't a Kubernetes
object name, or a key that isn't a Secret or ConfigMap key
([CO-H6 to CO-H11](../../tests/integration/chart-certificates-cases.md)). Both
the app and the gateway read the CAs when they start, so after you change the
bundle, restart them; see
[model endpoints behind a private CA](certificate-operations.md#model-endpoints-behind-a-private-ca)
for a CA rotation without failed requests. With `networkPolicy.egressEnabled`,
list the endpoints in `egress.modelEndpoints` as for any provider.

## Gateway access keys

The managed gateway always requires a key on port 4000. Management calls need
the admin key and model calls need the runtime key. The chart sets both policies
itself and refuses to install the managed gateway without them. The keys stay in
a Secret you create; the chart only references it and never renders a key or
key hash.

1. Create the keys and their hashes, then the Secret, in the release namespace:

   ```sh
   umask 077
   openssl rand -hex 32 | tr -d '\n' > runtime-key
   openssl rand -hex 32 | tr -d '\n' > admin-key
   for name in runtime admin; do
     printf 'sha256:%s' "$(shasum -a 256 < $name-key | cut -d ' ' -f 1)" > $name-key-hash
   done
   kubectl -n <namespace> create secret generic keeplane-gateway-keys \
     --from-file=runtime-key --from-file=admin-key \
     --from-file=runtime-key-hash --from-file=admin-key-hash
   ```

   A key may hold only letters, digits, `-` and `_`, 32 to 256 of them; Keeplane
   refuses any other runtime key. `openssl rand -hex 32` makes 64 such
   characters. Don't use `openssl rand -base64`: its keys can hold `+`, `/` and
   `=`. Keep the two keys separate. Delete the local files once the Secret
   exists, or store them only where your other installation secrets live.
2. Set `gateway.keysSecret` to the Secret's name.
3. Load both hashes into the gateway. Helm cannot pass the Secret name into the
   bundled gateway chart, so add these entries to `agentgateway-standalone.extraEnv`
   next to your database password entry. The chart checks that they name the
   Secret in `gateway.keysSecret`:

   ```yaml
   agentgateway-standalone:
     extraEnv:
       - name: GATEWAY_RUNTIME_KEY_HASH
         valueFrom:
           secretKeyRef:
             name: keeplane-gateway-keys
             key: runtime-key-hash
       - name: GATEWAY_ADMIN_KEY_HASH
         valueFrom:
           secretKeyRef:
             name: keeplane-gateway-keys
             key: admin-key-hash
   ```

Helm refuses the managed install, before creating anything, when
`gateway.keysSecret` is empty, when either hash variable is missing, repeated,
given a literal value or read from another Secret, and when your values remove
or loosen `agentgateway-standalone.config.ui.policies.apiKey` or
`agentgateway-standalone.config.llm.policies.apiKey`. Do not set those two
policies in your values; the chart's are used. The one exception is a key
rotation, which may add a second hash, `${GATEWAY_ADMIN_KEY_HASH_NEXT}` or
`${GATEWAY_RUNTIME_KEY_HASH_NEXT}`, read from the same Secret; see
[rotate the gateway keys](gateway-configuration.md#rotate-the-gateway-keys).
The
[`deploy/local/values.yaml`](../../deploy/local/values.yaml) file shows the full
form. These keys apply to the managed gateway alongside the gateway
NetworkPolicy below, so the gateway stays closed even where a cluster does not
enforce NetworkPolicy. In existing-gateway mode none of this applies: the
customer-run gateway keeps its own key setup, and `gateway.keysSecret` gives the
app and preflight Job the keys that gateway accepts.

## Readiness

| Container | Readiness | Other checks |
| --- | --- | --- |
| App, PostgreSQL mode | `GET /health/ready` on 3000 every 5 s; returns 503 while the database is unavailable or a known migration is pending | Liveness `GET /health/app` every 20 s, which does not depend on the database |
| App, local trial | `GET /health/app` on 3000 every 5 s | Same liveness check |
| App, with [`gatewayLink`](certificate-operations.md#kubernetes) | `/health/ready` also needs the TLS server on 3443 to answer, and the readiness check's timeout is 3 s | The container stops if either server stops |
| App, with `app.personalDataDetection.enabled` | `GET /health/ready` in both modes; also returns 503 while the detector's language model loads for the first time, for at most 300 s | Same liveness check, which never waits for the model |
| Managed gateway | `GET /healthz/ready` on 15021 every 10 s | Startup probe allows up to 60 s. A stopping copy keeps accepting new calls for 5 s after it is told to stop, while its readiness check already fails (`CONNECTION_MIN_TERMINATION_DEADLINE`, `5s`), so calls your nodes still route to it while they catch up are answered |

The migration Job runs before install and upgrade, with no retry and a 180 s
limit; a failure stops the Helm operation. In existing-gateway mode a preflight
Job checks the supplied gateway first, with a 90 s limit. No PodDisruptionBudget
is rendered.

## Personal-data detection

Detection is off by default and stays an admin choice: the chart only
installs it, and an admin then turns it on under **Data classes** (see
[data classes](data-classes-local.md#detect-personal-data-in-requests)).
Request text is checked inside the app; nothing is downloaded at install or at
run time.

1. Build the app image from a detection target of
   `components/control-plane/Dockerfile`, push it to your registry and pin it
   by digest:

   | Installation | Image target |
   | --- | --- |
   | PostgreSQL | `postgres-detection` |
   | PostgreSQL with `app.cliSignIn.enabled` | `postgres-cli-auth-detection` |
   | Local SQLite trial | `detection` |

   ```sh
   docker build -f components/control-plane/Dockerfile --target postgres-detection \
     -t registry.example.com/keeplane-app:detection .
   ```

   The build is the only step that downloads the detector: its packages and
   the `en_core_web_lg` language model are installed with pinned hashes and
   baked into the image, with their notices under `/usr/share/keeplane/licenses`.
   The image is about 750 MiB larger.

2. Set the chart value. It adds `KEEPLANE_PERSONAL_DATA_DETECTION=1` to the
   app container and changes nothing else:

   ```yaml
   app:
     image: registry.example.com/keeplane-app@sha256:<digest>
     personalDataDetection:
       enabled: true
     resources:
       requests:
         memory: 1Gi
       limits:
         memory: 1536Mi
   ```

3. Set up Keeplane's checks on your gateway so that they send each request's
   messages, as in
   [Keeplane's checks on a customer-run gateway](gateway-configuration.md#keeplanes-checks-on-a-customer-run-gateway).

Helm refuses an install that:

- turns detection on without `app.postgres` or `app.localTrial`. The app is
  ready only once its database and the language model are, and without either
  setting the chart gives it no database, so it would never become ready;
- turns detection on with the managed gateway. Requests reach Keeplane's
  checks only on a customer-run gateway for now (`gateway.mode=existing`); the
  managed gateway in this chart doesn't run them yet, so no request would be
  checked;
- sets `app.resources.limits.memory` below 1Gi, or writes it in a form other
  than bytes or a unit such as `1536Mi` or `2Gi`. The language model alone uses
  about 750 MiB once loaded. We suggest a 1Gi request and a 1536Mi limit;
- sets `app.personalDataDetection.enabled` to anything but `true` or `false`.

Helm can't see what an image contains, so it can't refuse an `app.image`
built without the detector. That install still starts: the app logs
"KEEPLANE_PERSONAL_DATA_DETECTION=1 is set, but this app image has no
personal-data detector or model" and the Data classes page says "Personal-data
detection isn't installed. Install it, then turn this on.", so detection can't
be turned on. Check the log after the first install or upgrade with
`kubectl logs deployment/<release>-app`.

At run time:

- **Start-up.** Each app copy loads the model from the image as it starts,
  whenever detection is installed, even while the admin switch under Data
  classes is off, so it uses about 750 MiB from the start; set the memory as
  above (1536Mi limit suggested). Readiness
  (`/health/ready`) answers 503 until that first load finishes, so a new copy
  takes no requests during a rollout until it can check them; liveness doesn't
  wait. If the load fails or takes longer than 300 s, the copy becomes ready
  anyway and, while detection is on, holds every request it can't check to the
  detection class.
- **Memory and CPU.** About 750 MiB of memory per app copy for the model. Each
  check must finish within 200 ms, so on a busy or CPU-limited copy more long
  requests are held; give the app at least one full CPU if requests are held
  for being slow.
- **Read-only root filesystem.** The app keeps `readOnlyRootFilesystem`,
  user 65532, no added capabilities and no Kubernetes API token. The model is
  read from the image and the detector writes no files, so it needs no extra
  volume.
- **No download.** The detector never fetches a model or a public-suffix list;
  if the model is missing it reports itself unavailable. With
  [network policies](#network-policies) on, it needs no destination beyond
  those the app already has.

## What keeps state

| State | Where it lives |
| --- | --- |
| Accounts, sessions, settings, approvals, data classes and Audit (PostgreSQL mode) | Your PostgreSQL database |
| Provider-key files (PostgreSQL mode) | Your existing claim in `app.postgres.providerKeysClaim`; the app writes it. A managed gateway mounts it read-only only if you add it to `gateway.extraVolumes` and `gateway.extraVolumeMounts`. With the [model enroller](#model-enroller) the gateway copy Pods always mount it read-only, so it must be mountable wherever they run |
| Accounts, settings and signing key (local trial) | Claim `<release>-state`, `ReadWriteOnce`, `app.localTrial.storageSize` (1Gi) |
| Provider-key files (local trial) | Claim `<release>-provider-keys`, same size and access mode |
| Managed gateway model catalog | PostgreSQL at `agentgateway-standalone.database.postgres.url`; the starting configuration is in ConfigMap `<release>-config` |
| A gateway copy's guard (with the [model enroller](#model-enroller)) | Pod-local `emptyDir` `keeplane-guard`, lost when the Pod is replaced; what each copy confirmed is in the guard-status table in your PostgreSQL database |

All long-running app and gateway containers run with a read-only root
filesystem. The local trial's `migrate-local-database` init container is the
exception. The gateway also writes temporary files to an `emptyDir` at `/tmp`. The PostgreSQL mode
renders no volume claims. The local trial allows one app copy; PostgreSQL mode
allows several, and the managed gateway defaults to two copies
(`gateway.copies`; see [gateway copies](#gateway-copies)).

Storage class, access mode across nodes, database operation, backup schedule and
retention for a production installation are **not decided**.

## Ports

| Port | Component | Reachable through |
| --- | --- | --- |
| 3000 | App | Service `<release>-app` (`ClusterIP` by default) and the optional Ingress |
| 3443 | App, TLS, for the gateway's checks, only with [`gatewayLink`](certificate-operations.md#kubernetes) | Service `<release>-app-tls` (`ClusterIP`); never a `NodePort` or an Ingress backend |
| 4000 | Managed gateway: model calls and management | Service `<release>` (`ClusterIP`), and each copy's own address through the headless Service `<release>-gateway-copies` |
| 5000 | Managed gateway's protected model access, with the [model enroller](#model-enroller) only | Service `<release>-gateway-runtime` (`ClusterIP`, port 5000 only) and the optional Ingress path `/v1/chat/completions`; with `gatewayIngressEnabled` the gateway ingress policy admits only `publicEntry` there |
| 15000 | Gateway admin | No Service; the chart keeps the gateway's loopback default |
| 15020 | Gateway stats | No Service or declared container port; pod annotations only suggest scraping |
| 15021 | Gateway readiness | No Service; used by the kubelet probe |

The optional Ingress (`ingress.enabled`) has one host, requires TLS and routes
to the app Service. It requires a `ClusterIP` app Service and refuses every
other type, including `NodePort` and `LoadBalancer`. Without the model
enroller the gateway is never an Ingress backend. With it, a second Ingress
on the same host routes the one exact path `/v1/chat/completions` to the
protected model port, with its own annotations
(see [how developers reach protected models](#how-developers-reach-protected-models));
no other gateway port or path is published.

The chart can also limit who reaches these ports and where Keeplane's pods
connect; see [network policies](#network-policies).

## Network policies

All policies are off by default. They need a network plugin that enforces
NetworkPolicy; the local kind preview (kindnet) does not, so keep them off
there. **The chart's render checks prove which policies Helm creates and which
pods they select. They do not prove that your cluster enforces them.** After
installing, check from a pod that should be refused, for example with a call
that must time out. The [network policy cases](../../tests/integration/chart-network-policies-cases.md)
list what the render checks cover.

CI also installs the chart with every policy on, in managed mode, on a kind
cluster with Calico and ingress-nginx, and checks they are enforced: only the
ingress controller reaches the app, only the app reaches the gateway copies,
and the app and gateway copies reach the listed model endpoints and nothing
else (the [isolated-network cases](../../tests/e2e/kubernetes-isolated-cases.md),
ISO-07 and ISO-08). The same run installs the PostgreSQL release with CLI
sign-in and the [model enroller](#model-enroller) beside it with every policy
on, and checks that its app reaches only the provider, its account database
and its gateway copies, that the copies (and the enroller in each copy's Pod)
reach only the provider, both databases and the app, and that only the
ingress controller reaches the app and the protected model port, also after
the node restarts (ISO-18 to ISO-20). That is one network plugin and one
controller; check yours the same way. Set `publicEntry` to both your controller's namespace and
its pod labels, as that run does, so other pods in the controller's namespace
are not admitted.

| Setting | Policy | Pods selected | Allows only |
| --- | --- | --- | --- |
| `gatewayIngressEnabled` (managed mode) | `<release>-gateway-ingress` | Gateway copies | In: this release's app pods, TCP 4000; with the [model enroller](#model-enroller) also the pods matching `publicEntry`, TCP 5000 only |
| `appIngressEnabled` | `<release>-app-ingress` | App pods | In: the pods matching `publicEntry`, TCP 3000; with the [model enroller](#model-enroller) also the gateway copies, TCP 3000, and 3443 with [`gatewayLink`](certificate-operations.md#kubernetes); with `gatewayLink.closePlainPort`, 3443 only |
| `egressEnabled` | `<release>-app-egress` | App pods | Out (also, when an admin approves [web destinations](web-access.md), TCP 443 to each, which needs a policy of your own: the chart has no setting for it): DNS; the gateway copies on TCP 4000 (managed) or `egress.suppliedGateway` (existing); `egress.postgres`; `egress.modelEndpoints`; `egress.runners` |
| `egressEnabled` (managed mode) | `<release>-gateway-egress` | Gateway copies | Out: DNS; `egress.gatewayDatabase` (database mode); `egress.modelEndpoints`; with the [model enroller](#model-enroller), `egress.postgres` and this release's app pods on TCP 3000, and 3443 with `gatewayLink`; with `gatewayLink.closePlainPort`, 3443 only |
| `egressEnabled` (PostgreSQL with the chart's migration Job) | `<release>-accounts-migrate-egress` | Migration Job | Out: DNS; `egress.postgres` |
| `egressEnabled` (existing mode) | `<release>-gateway-preflight-egress` | Preflight Job | Out: DNS; `egress.suppliedGateway` |

All settings sit under `networkPolicy`. Each selected pod is denied every
connection in that direction that its policy does not list.
[Outbound connections](outbound-connections.md) lists every destination
Keeplane's own code connects to and when, for choosing these destinations on
an isolated network.

**Public entry.** `publicEntry.namespaceSelector` and `publicEntry.podSelector`
are label maps for your ingress controller, for example
`kubernetes.io/metadata.name: ingress-nginx` and
`app.kubernetes.io/name: ingress-nginx`. Give at least one; a namespace map
alone admits every pod in that namespace, and a pod map alone means pods in the
release namespace. Helm refuses `appIngressEnabled` without either, and with an
app Service other than `ClusterIP`. With the [model enroller](#model-enroller)
the policy also admits the gateway copies on TCP 3000, whose protected runtime
sends its checks to the app. Once
[port 3000 is closed to the gateway](certificate-operations.md#close-port-3000-to-the-gateway),
it admits them on TCP 3443 only. No other Keeplane pod calls the app: without the
enroller the gateway copies make no call to it, and the Jobs call only
PostgreSQL or the supplied gateway. With the model enroller and
`gatewayIngressEnabled`, the gateway ingress policy admits the same public
entry to the gateway copies on TCP 5000 (the protected model port) and nowhere
else on them, so Helm then refuses an empty `publicEntry` too. The kubelet's
readiness and liveness checks come from the node, which most network plugins
admit regardless of policy; check yours.

**Destinations.** Each entry in an `egress` list is either an address range or
labels, with the TCP ports to allow:

```yaml
networkPolicy:
  appIngressEnabled: true
  publicEntry:
    namespaceSelector:
      kubernetes.io/metadata.name: ingress-nginx
  egressEnabled: true
  egress:
    modelEndpoints:
      - cidr: 203.0.113.0/24        # a provider outside the cluster
        ports: [443]
      - namespaceSelector:          # a runner inside the cluster
          kubernetes.io/metadata.name: models
        podSelector:
          app: qwen
        ports: [8080]
    postgres:
      - cidr: 10.20.0.5/32
        ports: [5432]
    gatewayDatabase:
      - namespaceSelector:
          kubernetes.io/metadata.name: database
        podSelector:
          app: gateway-db
        ports: [5432]
```

Use labels for anything that runs in the cluster: an address range for a pod or
Service address is not reliable, because pod addresses change and most plugins
check the pod address behind a Service, not the Service address. Use `cidr` for
destinations outside the cluster. NetworkPolicy cannot match host names: if a
model provider has no fixed addresses, you must either allow a wide range on
port 443 or send the gateway copies' traffic through an egress proxy you run,
and list the proxy instead. The pods still look the provider up by its name
(`api.openai.com` for an OpenAI model on the PostgreSQL install), so on a
network with no outside name lookups your cluster DNS must answer that name
with the address you listed; the CI run gives CoreDNS a `hosts` entry for it
and answers no other outside name. A proxy is not enough for the app: its
provider-key checks and Personal provider probes always connect directly to
the provider, so the app egress policy still needs that provider's addresses
(see [proxies](outbound-connections.md#proxies)).

`dns` defaults to the cluster DNS pods (`k8s-app: kube-dns` in `kube-system`)
on UDP and TCP 53. Replace both label maps, or set them to `null` and give
`dns.cidr` instead, for example for a node-local DNS cache.

`egress.modelEndpoints` lists every model provider and runner the gateway
copies call. The app also gets these endpoints because it checks provider keys
and probes providers itself. `egress.runners` is optional and lists the runner
addresses in `app.runnerUrls` that the app checks directly.

Helm refuses `egressEnabled`, before creating anything, when:

- `egress.modelEndpoints` is empty;
- PostgreSQL is on (`app.postgres.enabled`) and `egress.postgres` is empty;
- the managed gateway runs in database mode and `egress.gatewayDatabase` is empty;
- the gateway is customer-run (existing mode) and `egress.suppliedGateway` is empty.

Helm also refuses settings for objects the chart does not install, whether or
not the policies are on: `gatewayIngressEnabled` or `egress.gatewayDatabase` in
existing mode, `egress.suppliedGateway` in managed mode, `egress.gatewayDatabase`
with a read-only gateway, and `egress.postgres` without PostgreSQL. An entry
with both `cidr` and labels, or with an empty label map, is refused too, since
an empty selector would match everything. `values.schema.json` refuses unknown
settings, address ranges that are not CIDRs, and ports outside 1–65535.

**Customer-run gateway.** In existing mode the chart creates no policy for the
gateway. It restricts only Keeplane's pods: list the supplied gateway in
`egress.suppliedGateway`, covering `gateway.url` and every `gateway.copyUrls`
host, by labels if it runs in the cluster or by address range otherwise.
Protect the gateway itself in its own installation.

**Install Jobs.** The migration and preflight Jobs run before install and
upgrade, so their policies are install hooks that Helm creates first. Helm
does not remove hook objects on uninstall, or when you later turn
`egressEnabled` off: delete `<release>-accounts-migrate-egress` and
`<release>-gateway-preflight-egress` with `kubectl delete networkpolicy` then.

Any pod that can carry the app's pod label (`app: <release>-app`) is treated as
the app by the gateway ingress policy. Restricting who may set that label is
outside this chart.

## Gateway modes

| | `managed` (default) | `existing` |
| --- | --- | --- |
| Values | `gateway.mode=managed`, `gateway.install=true` | `gateway.mode=existing`, `gateway.install=false`, `gateway.url` |
| Installs a gateway | Yes: the gateway copies (StatefulSet `<release>-gateway` and headless Service `<release>-gateway-copies`), plus Service, ConfigMap, ServiceAccount and a zero-replica Deployment from the bundled chart | No gateway objects at all; `agentgateway-standalone` values are ignored |
| Gateway copies | `gateway.copies` (1–32, default 2); the app's copy list is rendered from it | Optional `gateway.copyUrls`, supplied by the installer |
| App reaches the gateway at | `http://<release>:4000` | `gateway.url` |
| Before install | Create the [gateway key Secret](#gateway-access-keys); Helm refuses the install without it | Preflight Job checks the gateway version, model listing and management read access, and makes one call if `gateway.preflightModel` is set |
| Gateway database credential | Yours, through `agentgateway-standalone` | None given to Keeplane |

Helm refuses mismatched `mode` and `install` values. In existing mode the chart
writes no gateway configuration. The app registers models through the
gateway's management API and leaves models added outside Keeplane unchanged.
In existing mode Keeplane currently supports only models set up with
**No key**: its shared key and developers' own keys aren't supported with a
customer-run gateway yet. See [gateway modes](gateway-configuration.md) for
the tested cases and these limits.

## Gateway copies

After a model change that adds or widens access, the app reads the model back
from every gateway copy before it saves the change (see
[every gateway copy](../architecture/model-registration.md#every-gateway-copy)).
The chart sets the app's copy list, `GATEWAY_COPY_URLS`, as follows.

**Managed mode.** The bundled gateway chart runs its pods as a Deployment,
whose pods have no stable address. The chart therefore runs the managed
gateway copies itself as StatefulSet `<release>-gateway`, from the same
`agentgateway-standalone` values and ConfigMap, with headless Service
`<release>-gateway-copies`. Copy *N* is reached at
`http://<release>-gateway-<N>.<release>-gateway-copies.<namespace>.svc:4000`.
Set the number of copies with `gateway.copies` (1–32, default 2); the app's
list always has exactly that many entries. The bundled chart's own Deployment
stays at zero replicas. Helm refuses an install that:

- sets `agentgateway-standalone.replicaCount` to anything but 0, or turns on
  `agentgateway-standalone.autoscaling` (the list would no longer match the
  copies that serve);
- sets `gateway.copies` outside 1–32, or sets `gateway.copyUrls`;
- sets `agentgateway-standalone.nameOverride`, `fullnameOverride`,
  `namespaceOverride`, `extraContainers`, `extraInitContainers` or `oidc`;
- turns on `agentgateway-standalone.monitoring`. The copies declare no
  metrics port, so the gateway's metrics stay private.

The copies take the image and pull policy exactly as the bundled chart writes
them: a registry/repository map with a bare version tag such as `1.8.1` becomes
`v1.8.1`, and a map without a tag uses the bundled chart's version. Like the
bundled chart, the copies restart only when a setting agentgateway reads at
startup changes (the nested `config` section other than `config.modelCatalog`,
and the database address); model and route changes are reloaded without a
restart. With `agentgateway-standalone.podDisruptionBudget.enabled` and more
than one copy, the chart adds the disruption budget `<release>-gateway` over
the copies, using that setting's `minAvailable` or `maxUnavailable`. With one
copy no budget renders, so a node drain is never blocked.

The gateway makes a session key on first start and keeps it in its shared
database, so every copy uses the same one and Keeplane supplies none. Keeplane
does not use the sessions it protects. To set your own key, name a Secret with
a `key` entry in `agentgateway-standalone.session.secretName`; the copies read
it as `SESSION_KEY`, as the bundled chart does.

The headless Service carries only port 4000, so the gateway's admin, stats and
readiness ports stay private. The copies carry the bundled chart's pod labels,
so the gateway Service and the gateway NetworkPolicy cover them unchanged. A
copy that is not ready has no address yet; until it is ready, changes that add
or widen access are not confirmed.

Each copy's Pod name is also its name in the gateway guard-status table, which
the private model enroller for that copy writes; see
[model enroller](#model-enroller).

### A gateway copy that exits at start on a host without IPv6

On a node whose kernel has no IPv6, the gateway container exits as it starts and
keeps restarting. Its log
(`kubectl -n <namespace> logs <release>-gateway-0 -c agentgateway --previous`)
says `Address family not supported by protocol`. Tell the gateway not to use
IPv6, by adding one entry to the list you already have under
`agentgateway-standalone.extraEnv`, before you install:

```yaml
agentgateway-standalone:
  extraEnv:
    # ...your existing entries stay here...
    - name: IPV6_ENABLED
      value: "false"
```

While no copy answers, `helm upgrade` cannot add the entry with the
[store check](gateway-recovery.md#before-an-upgrade) on. For an install that
already has data, follow
[A gateway that is not answering for another reason](gateway-recovery.md#a-gateway-that-is-not-answering-for-another-reason).
For a failed first install only, you can instead run
`helm uninstall <release> -n <namespace>` and install again with the entry:
uninstalling keeps the databases, Secrets and claims you created for it.

### When a gateway copy stops

With two or more managed copies, one copy stopping (a crash, a deleted Pod, a
node drain) doesn't stop model calls:

- **New model calls** go to the other copies once the gateway Service stops
  offering the stopped copy, normally within seconds. A call sent to it
  in that moment may fail; send it again.
- **A reply already streaming from that copy** is cut off. The developer's tool
  sees a connection error, or the stream ends without its final `[DONE]`; it is
  never handed a shorter answer marked complete. Keeplane and the gateway don't
  resume or resend it, because part of the answer has already been delivered.
  The developer sends the request again and another copy answers it in full.
  In a rolling restart a copy can finish what it has started within
  Kubernetes' default shutdown period (30 seconds; the chart doesn't change
  it), so only longer replies are cut. The tests stop copies abruptly and
  don't check this period.
- **Admin changes** while the copy is down: narrowing a model's data classes,
  moving it to each developer's own key and removing it apply at once. Adding
  a model is refused with "Not every gateway copy confirmed it: 1 of 2 did.
  Nothing was saved. Check the gateway and try again." Widening a model's
  access is refused with "Not every gateway copy confirmed the change: 1 of 2
  did. Nothing was saved, and its earlier setup stays. Check the gateway and
  try again." Try again once every copy is ready. A removal stands but says
  Keeplane couldn't confirm it's gone from every copy. With the model
  enroller on, these messages name the copy instead ("Copy
  keeplane-gateway-1 has not shown this change."), also for a copy that answers
  but has not loaded the change (see
  [what each copy has loaded](../architecture/model-registration.md#what-each-copy-has-loaded)).
- **When the copy comes back**, Kubernetes starts a new copy in its place, and
  it reads the models from the gateway database the copies share. It serves
  the current setup, including changes made while the old copy was down.
  Nothing needs to be redone.

Check which copies are ready with
`kubectl -n "$NS" get pods -l app.kubernetes.io/component=standalone`. CI runs
these cases on a kind cluster on every change (K8S-03, K8S-18 to K8S-22 in the
[local Kubernetes cases](../../tests/e2e/kubernetes-cases.md)): new calls, a
cut-off stream, narrowing, removal, refused adds and widenings, and the
returned copy. Moving a model to each developer's own key while a copy is down
is covered by the unit case GC-17 in the
[gateway copy cases](../../tests/unit/gateway-copy-cases.md), not on a cluster.

**Existing mode.** If the customer-run gateway serves through several copies,
list each copy's own management origin in `gateway.copyUrls`:

```yaml
gateway:
  mode: existing
  install: false
  url: http://customer-gateway.gateway.svc.cluster.local:4000
  copyUrls:
    - http://customer-gateway-0.customer-gateway.gateway.svc.cluster.local:4000
    - http://customer-gateway-1.customer-gateway.gateway.svc.cluster.local:4000
```

Each entry is an `http` or `https` origin: a host name or address and an
optional port, with no credentials, path, query or trailing slash. The list
holds at most 32 distinct entries. `values.schema.json` refuses anything else
before installation. Keep the list in step with the copies that serve; a copy
missing from it is never checked. Leave it empty when the gateway runs as one
copy: the gateway address is then the only copy checked.

## Model enroller

With the managed gateway and PostgreSQL, the chart holds Keeplane's private
model enroller ([ADR 027](../architecture/runtime-authorization.md#model-enroller)),
which runs beside every gateway copy. It is off by default
(`gateway.enroller.enabled: false`).

Turning it on also installs Keeplane's protected runtime on every gateway
copy, the same way in substance as the Docker preview's
[guarded model access](guarded-runtime.md): each copy's guard holds a disabled
declaration, the callback key and a trusted base, the gateway starts from that
base, and the enroller enrols the saved models on it (see **Protected
runtime** below).

`app.guardStatusCheck` (`KEEPLANE_GUARD_STATUS_CHECK=1`) can be on only
together with the enroller, and is always on with it.

**What runs.** Each gateway copy Pod of StatefulSet `<release>-gateway` gets:

- an init container, `prepare-model-enroller`, that writes this copy's
  credentials into an in-memory folder and the protected runtime into the
  copy's guard, then exits (see Secrets and Protected runtime below);
- a `model-enroller` container running `manage.py run_model_enroller` from
  `app.image`. It shares the copy's network namespace, so it reads the copy's
  loopback-only applied state at `127.0.0.1`, and it opens no port: no Service,
  probe or Ingress reaches it. Both containers run as user 65532 with a
  read-only root file system, no privilege escalation and every capability
  dropped. The Pod still gets no Kubernetes API token and the chart adds no
  ServiceAccount, Role or other kind.

The copy's guard lives in a Pod-local `emptyDir` (`keeplane-guard`) at
`/installed`: the enroller mounts it read-write, the gateway container
read-only, and the app never mounts it. The folder belongs to user 65532 with
mode 0700, as in the Docker preview, so the gateway reads it only as that
user: Helm refuses an `agentgateway-standalone` `securityContext` or
`podSecurityContext` that sets another `runAsUser`. The enroller also mounts
`app.postgres.providerKeysClaim` read-only at `/provider-keys` to check
shared-key files, so that claim must be mountable on every node where the
gateway copies run. Its resources come from `gateway.enroller.resources`; Helm
refuses an install without both a CPU and a memory limit (defaults: requests
25m and 128Mi, limits 500m and 384Mi). With `app.imagePullSecrets`, the
gateway copy Pods get them too, since the enroller uses the app image.

**Protected runtime.** Before the gateway container starts, the init container
writes into the copy's guard at `/installed`, in this order:

1. `manifest.json`, a disabled declaration, so the app admits no protected
   call from this copy until its enroller has read the guard back;
2. `callback-key`, from key `callback-key` of `gateway.keysSecret`: the key
   this copy's protected checks send to the app. Every copy and the app use
   the same one; the app reads it from its own mount of the Secret
   (`/run/gateway-keys/callback-key`) and never mounts a guard;
3. `trusted.json` and `gateway.json`, byte for byte the same: the gateway
   configuration this chart renders into ConfigMap `<release>-config` (your
   `agentgateway-standalone.config`, the database storage and address), with
   the admin address on loopback (`127.0.0.1:15000`) and the key-hash
   variables written out from `gateway.keysSecret`. Every other variable, such
   as the gateway database password, stays for the gateway to read from its
   own environment, so no other credential reaches the guard.

The init container gets this configuration as one plain setting,
`KEEPLANE_ENROLLER_RUNTIME_BASE`, in the StatefulSet. Two limits follow:

- **The gateway database password must be a variable.** Write
  `agentgateway-standalone.database.postgres.url` as the
  [gateway database Secret guide](gateway-database-secret.md) shows,
  `postgresql://keeplane:${KEEPLANE_DB_PASSWORD}@<host>:5432/keeplane`, with
  `KEEPLANE_DB_PASSWORD` from a Secret in `agentgateway-standalone.extraEnv`.
  A password written literally in the URL, or in a `password` or
  `sslpassword` parameter, would land in the StatefulSet and the guard files,
  so Helm refuses it while the enroller is on. A URL with no password is
  allowed. Connection libraries differ in which `@` ends the user name and
  password: some stop looking at the first `/`, others take the first `@`
  anywhere in the URL. So when the URL holds an `@` at all, the text before
  the first one must be a user name with no `:`, `/`, `?` or `#`, and at most
  a `${...}` password. A second `@` is allowed only in a query value after
  the database name, such as `?application_name=team@site`, when the URL
  starts as the guides show: the user name and optional
  `${...}` password, `@`, a host name or bracketed IPv6 address, an optional
  numeric port, then `/` and the database name (with no `@`). Any other URL
  may hold only the one `@`. A URL with no user name may hold no `@`; write
  one in a query value as `%40`. PostgreSQL connection URLs have no
  fragment, so a `#` is ordinary text: every `password` or `sslpassword`
  parameter after the first `?` is checked, even one after a `#`, and an `@`
  after a `#` in the database name is refused. A query parameter name with
  `%` in it is refused too.
- **The configuration must stay under 120 KiB.** Linux will not start a
  container with a single setting over 128 KiB, so Helm refuses a rendered
  gateway configuration over 122880 bytes (120 KiB) and names its size, and
  the init container refuses one too. Keep `agentgateway-standalone.config`
  shorter, for example by listing fewer models there.

It also removes what an earlier start of the Pod left there (the record of
served models, any candidate declaration and the enroller's kept copy of the
guard). The gateway container then
starts from `/installed/gateway.json` instead of the ConfigMap, and the
enroller's first pass enrols every saved model whose approval matches the
gateway's definition, reads the guard back from the copy's applied state,
enables the declaration and records it in the copy's guard-status row. Each
copy starts afresh this way whenever its Pod starts; nothing about the guard
survives a Pod replacement.

While the copy runs, the enroller puts back a guard file that differs from the
one it wrote. If the log of a copy's `model-enroller` container then says that
this gateway copy must be restarted, restart the copies
(`kubectl rollout restart statefulset <release>-gateway`); each new Pod starts
afresh.

Add the callback key to the keys Secret before turning the enroller on. Make
it as you made the runtime and admin keys in
[gateway access keys](#gateway-access-keys) (32 to 256 letters, digits, `-` or
`_`), into a file `callback-key`, then add it beside them:

```sh
printf '{"stringData":{"callback-key":"%s"}}' "$(cat callback-key)" > callback.json
kubectl -n "$NS" patch secret keeplane-gateway-keys --type merge --patch-file callback.json
rm callback.json
```

The copies don't read the ConfigMap, so any change to the gateway
configuration (a model in `agentgateway-standalone.config`, a key policy
during a rotation) changes the init container's settings and restarts the
copies one at a time, each from the new base. While a copy restarts, its
protected models are refused until its enroller confirms them again. A
rotated `callback-key` reaches the app within about two minutes and a copy
only when it restarts, so protected calls through copies not yet restarted
are refused until you restart them
(`kubectl rollout restart statefulset <release>-gateway`).

**Database roles.** Create the roles first, as in
[the enroller's database roles](guard-status-roles.md): one read-only
approvals role for every enroller, and one status role per gateway copy.

```yaml
gateway:
  copies: 2
  enroller:
    enabled: true
    approvalsUser: keeplane_enroller
    approvalsSecret: keeplane-enroller-db     # key: password
    statusRoles:                              # entry N is <release>-gateway-N
      - keeplane_status_0
      - keeplane_status_1
    statusSecret: keeplane-guard-status-db    # keys: copy-0-password, copy-1-password
```

`statusRoles` lists exactly `gateway.copies` roles, in copy order. Role names
use lowercase letters, digits and underscores, and every role differs from the
others and from `app.postgres.user` and `app.postgres.migration.user`. With
the chart's migration Job (`app.postgres.migration.enabled`), the Job runs
`manage.py configure_guard_status_access` after every `migrate`, naming the app
role, the approvals role and each copy's Pod name with its status role, so the
grants and row-level security follow `gateway.copies` on every upgrade. If you
run migrations yourself, run that command too, as in the roles guide. When you
change `gateway.copies`, create the new roles and add their passwords first.

**Secrets.** Both Secrets are made by you and only referenced by the chart:

| Values field | Keys |
| --- | --- |
| `gateway.enroller.approvalsSecret` | `password`: the approvals role's password |
| `gateway.enroller.statusSecret` | `copy-0-password`, `copy-1-password` and so on: each status role's password |

The gateway Pod has no `fsGroup` with PostgreSQL, so Secret files mounted there
could be read only by root (see [Secrets](#secrets)). The credentials therefore
reach only the init container, as `secretKeyRef` environment values, none of
them optional: the two passwords above, `app.postgres.caSecret` (`ca.crt`) and
`gateway.keysSecret` (`admin-key`, `runtime-key`). The init container picks
this copy's status role and password by its Pod name, so an enroller never
holds another copy's status password, and writes them, mode 0400, into an
in-memory `emptyDir` that only the enroller mounts, read-only. It also writes a
random signing secret of the enroller's own: the enroller signs nothing and
never gets `app.postgres.identitySecret`. The gateway container gets none of
these, and the app's and migration's Secrets never reach the gateway Pod. Helm
refuses an enroller Secret that is also the app's, the migration's, the
identity or the gateway keys Secret.

Because the init container copies the credentials when the Pod starts, a
rotated password, key or CA reaches the enroller only after you restart the
copies (`kubectl rollout restart statefulset <release>-gateway`). Restart them
after updating a Secret and before retiring the old credential.

**A copy that falls behind.** A gateway copy that has not loaded a model
change can go on running with the models it had. Its enroller keeps it in step:

- After every change of the stored models, and when it starts, it replaces the
  copy's guard file with exactly the same bytes, at least twice and a second
  apart, so that the copy loads the stored models again. It does the same while
  the copy does not show the stored models or reports a failed reload. Nothing
  restarts and the guard itself does not change.
- While it cannot read the stored models through the copy, it rewrites nothing
  and tries again every 2 seconds. When it can again, it starts over.
- After 5 rewrites without result its log says `This gateway copy is behind`,
  and it goes on every 30 seconds until the copy has caught up.
- It keeps a copy's guard as it is while the copy has not loaded every model to
  be enrolled.
- It connects to Keeplane's database again by itself after the connection is
  lost. A connection whose other end can no longer
  be reached is given up after about 30 seconds at most.

It reads a copy's loaded models and their definitions; which shared key a copy
loaded cannot be read. Follow it with
`kubectl logs <release>-gateway-0 -c model-enroller`.

**The app's check.** While the enroller runs, the app also gets
`KEEPLANE_GUARD_STATUS_CHECK=1`: a protected check from a gateway copy counts
only when that copy's guard-status row lists the model (see
[per-copy guard status](../architecture/runtime-authorization.md#per-copy-guard-status)).
It can't be turned off while the enroller runs, and Helm refuses
`app.guardStatusCheck: true` without the enroller: no copy would confirm a
model, so every protected check would be refused.

**Network policies.** With `networkPolicy.egressEnabled`, the gateway copies'
egress policy also allows `networkPolicy.egress.postgres` while the enroller
runs. A policy covers the whole Pod, so the gateway container gets that path
too, but no database credential. The copies' protected runtime sends its
checks to the app, so the gateway egress policy also allows this release's app
pods on TCP 3000, and with `networkPolicy.appIngressEnabled` the app ingress
policy also admits the gateway copies on TCP 3000. The enroller itself opens
no port; from outside, only the protected model path is reachable (see
[how developers reach protected models](#how-developers-reach-protected-models)),
and with `networkPolicy.gatewayIngressEnabled` the gateway ingress policy
admits `networkPolicy.publicEntry` to it on TCP 5000.

Helm refuses, before creating anything:

- `gateway.enroller.enabled` with `gateway.mode=existing`: Keeplane writes no
  guard on a customer-run gateway, whose checks read the saved approvals on
  every request;
- `gateway.enroller.enabled` without `app.postgres`, or with
  `agentgateway-standalone.mode` other than `database` (`agentgateway-standalone.mode=database`
  gives every copy the same saved models);
- an `agentgateway-standalone.config.config.adminAddr` other than
  `127.0.0.1:15000`;
- an `agentgateway-standalone.database.postgres.url` with the password
  written literally instead of as a `${...}` variable, or a rendered gateway
  configuration over 120 KiB (see **Protected runtime** above);
- `app.guardStatusCheck` without the enroller, or with `gateway.mode=existing`;
- `networkPolicy.gatewayIngressEnabled` with an empty
  `networkPolicy.publicEntry`, which would leave the protected port
  unreachable;
- a gateway `runAsUser` other than 65532;
- a missing or malformed `approvalsUser`, a `statusRoles` list that doesn't
  match `gateway.copies`, a shared role, a missing `approvalsSecret` or
  `statusSecret`, or a missing CPU or memory limit;
- a Pod name over 63 characters (`<release>-gateway-<N>`), which can't name a
  copy;
- a `gateway.extraVolumes` entry named `keeplane-guard`,
  `keeplane-enroller-files` or `keeplane-enroller-provider-keys`, or a
  `gateway.extraVolumeMounts` entry at or under `/installed`.

The [model enroller chart cases](../../tests/integration/chart-model-enroller-cases.md)
check this section against rendered manifests, and the
[model enroller files cases](../../tests/unit/model-enroller-files-cases.md)
check the init step. They prove what the chart asks Kubernetes to run and what
the init step writes. The
[Kubernetes developer cases](../../tests/e2e/kubernetes-developer-cases.md)
run the enroller live in CI, with the real gateway image, on a kind cluster:
two copies with PostgreSQL and the roles above, the chart's migration Job, and
developers' calls through the protected path. That cluster doesn't enforce
NetworkPolicy, so the network policies above stay off there. The
[isolated-network cases](../../tests/e2e/kubernetes-isolated-cases.md) run the
same release with every policy on and outside access closed, with browser and
device sign-in from the CLI and protected calls through the public address,
before and after a node restart (ISO-13 to ISO-20).

### How developers reach protected models

The protected listener is the guarded runtime's port 5000 inside each copy
Pod. It serves one route, `POST /v1/chat/completions`, and checks every call
with the app before any model is called. Developers reach it through
Keeplane's one public address, as
[ADR 016](https://github.com/OsamaFelFel/keeplane-governance/blob/main/adrs/0016-control-plane-stack.md)
sets out: one host, with the UI and admin API on the app and model calls on
the gateway's protected path, and every management path private.

- **Service.** With the enroller on, the chart adds Service
  `<release>-gateway-runtime`: `ClusterIP`, port 5000 only (`protected`),
  across every gateway copy. It is never `NodePort` or `LoadBalancer`; publish
  it only through your ingress. The copies' port 4000 stays on the internal
  gateway Service and `<release>-gateway-copies`, and the admin (15000), stats
  (15020) and readiness (15021) ports stay on no Service. The containers
  declare no new port.
- **Ingress.** With `ingress.enabled`, the protected path has its own
  Ingress, `<release>-gateway-runtime`, on `ingress.host` with the same
  `ingress.className` and `ingress.tlsSecretName`. It routes only the exact
  path `/v1/chat/completions` (`pathType: Exact`) to that Service; the app's
  Ingress, `<release>-app`, routes everything else to the app as before and
  carries no gateway path, so only one Ingress claims the protected path.
  Nothing else of the gateway is routed. Developers' CLIs use
  `https://<host>/v1` as their gateway, which they save when they sign in to
  the same Keeplane. If you run your own edge instead, route only that exact path, over
  TLS, to `<release>-gateway-runtime:5000`.
- **Network policy.** With `networkPolicy.gatewayIngressEnabled`, the gateway
  ingress policy also admits `networkPolicy.publicEntry` (your ingress
  controller) on TCP 5000, and only it; the app alone still reaches port
  4000. Helm refuses the enroller with that policy and no public entry, which
  would leave protected models unreachable.
- **Your ingress controller.** `ingress.annotations` apply only to the
  app's Ingress, and `gateway.protectedIngress.annotations` (empty by
  default) only to the protected path's, so you can tune model calls without
  loosening the app. Model requests can be larger and slower than the app's:
  the protected route waits up to three 60-second attempts for a model that
  is down, so on the protected path allow request bodies of the size your
  developers send and a read timeout of at least about 190 seconds. The chart
  sets neither. For ingress-nginx:

  ```yaml
  gateway:
    protectedIngress:
      annotations:
        nginx.ingress.kubernetes.io/proxy-body-size: "16m"
        nginx.ingress.kubernetes.io/proxy-read-timeout: "190"
  ```

  Annotation values are strings, so quote numbers. Don't add a rewrite to
  either Ingress. Both use the same TLS Secret: if a certificate issuer
  annotation fills it, put that annotation in `ingress.annotations` only, so
  one Ingress owns the certificate. Some controllers apply a few annotations
  to the whole host rather than one Ingress's paths; check your controller's
  documentation for any you set.

**What to give developers.** With the enroller and the chart's Ingress, the
chart sets the app's `KEEPLANE_GATEWAY_PUBLIC_URL` to `https://<ingress.host>/v1`,
and the server gives that address to a signed-in CLI as `gateway_url` on
`GET /api/runtime/session`. It is always the address the installer set, never
one worked out from a request's headers; with no address set, `gateway_url` is
`null`, which says Keeplane doesn't know it. The server refuses to start with an
address that doesn't end in `/v1`, has a user name, password, query or
fragment, or uses `http` to another computer. The CLI checks the address and
saves it in the developer's profile at sign-in and at `keeplane refresh`, so
`keeplane code` needs no `--gateway`; `--gateway` still overrides it, and a
resumed session must use the same address it started with. With the chart's
Ingress, developers need only the first of these two addresses on
`ingress.host`:

| For | Address | Where the developer uses it |
| --- | --- | --- |
| Sign-in and account commands | `https://<host>` | `keeplane login --server` |
| Coding | `https://<host>/v1` | Saved at sign-in; `keeplane code --gateway` overrides it |

The coding runtime adds `/chat/completions` to the gateway address, so its
model calls land on the one path the protected Ingress routes. The CLI refuses
a gateway address whose path isn't `/v1` or that has a query, and refuses
`http` for anything but the developer's own computer. Each model call carries
the developer's Keeplane session, which the app checks, so developers code
through the gateway of the same Keeplane they signed in to. If you run your
own edge, the coding address is `https://` with the host you publish the path
on, followed by `/v1`, which developers pass as `--gateway`.

The chart publishes a coding address, and sets `KEEPLANE_GATEWAY_PUBLIC_URL`,
only with the enroller and the chart's Ingress on. Without them, or with a
customer-run gateway (`gateway.mode=existing`), it routes nothing to a gateway
and the server answers that it doesn't know the address, so developers pass it
to `keeplane code --gateway`: the managed gateway's port 4000 takes only the
gateway keys, not a developer's session, and a customer-run gateway's coding address is the `/v1`
address of the route you set up for developer model traffic (see
[Keeplane's checks on a customer-run gateway](gateway-configuration.md#keeplanes-checks-on-a-customer-run-gateway)).

Each request reaches one copy. A copy whose enroller hasn't confirmed a model
refuses it, so right after a copy starts or a model changes, a protected call
can be refused by one copy while another serves it. The chart's render checks
cover this shape
([protected access cases](../../tests/integration/chart-protected-access-cases.md)).
CI also runs it live through ingress-nginx on a kind cluster, with
`gateway.protectedIngress.annotations` set as above: developers sign in with
the CLI at `https://<host>`, the CLI saves `https://<host>/v1`, and
`keeplane code` reaches protected models there on a shared key and on
developers' own keys, while a call without a sign-in is refused
([Kubernetes developer cases](../../tests/e2e/kubernetes-developer-cases.md);
to try it, see
[the protected developer path](kubernetes-local.md#try-the-protected-developer-path)).
