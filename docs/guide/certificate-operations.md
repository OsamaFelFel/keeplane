# Check and renew certificates

A Kubernetes installation of Keeplane relies on up to four certificates. This
page shows how to see when each one expires, how to renew or replace it, and
what people notice if one expires. It applies to the Helm chart in
`deploy/helm/keeplane` in PostgreSQL mode; see the
[Kubernetes installation reference](kubernetes-installation-reference.md) for
the rest of the install.

| Certificate | Kept in | Who checks it | When a renewal takes effect |
| --- | --- | --- | --- |
| Public HTTPS certificate | Secret `ingress.tlsSecretName` (`tls.crt`, `tls.key`) | Browsers and developers' CLIs, through your ingress controller | When your ingress controller reloads the Secret, usually within seconds; Keeplane does not restart |
| PostgreSQL server certificate | Your database server | App copies and the migration Job, with `verify-full` against the database CA | On the database's next new connection; each app request opens one |
| Database CA | Secret `app.postgres.caSecret` (`ca.crt`) | App copies and the migration Job | On the next database connection, no restart |
| Customer-run gateway's certificate and CA (existing mode with an `https` address) | The gateway's own installation; the CA in Secret `gateway.caSecret` (`ca.crt`) | App copies and the preflight Job | On the next gateway call, no restart |

The managed gateway copies are reached inside the cluster over plain HTTP on
port 4000, protected by the [gateway access keys](kubernetes-installation-reference.md#gateway-access-keys)
and, where your cluster enforces it, the gateway NetworkPolicy. They have no
certificate to renew. Keeplane never creates or renews a certificate itself.

## Before you start

- `kubectl` access to the release namespace. Reading, creating and updating
  Secrets needs the example
  [installer Role](kubernetes-namespace-permissions.md#installer-role).
  Running `check_credentials` with `kubectl exec` in the app pods needs
  `pods/exec`, which only the optional
  [operations Role](kubernetes-namespace-permissions.md#operations-role)
  grants ([which Role each command needs](kubernetes-namespace-permissions.md#which-role-each-command-needs)).
- `openssl` on your workstation.
- The certificate and key you are installing, as PEM files.

Set your namespace and release once:

```sh
NS=<namespace>; RELEASE=<release>
```

## See every expiry date at once

`check_credentials` reports the certificates Keeplane itself checks: every
certificate in the mounted database CA file, the certificate the PostgreSQL
server presents, and, with a customer-run `https` gateway, every certificate in
the mounted gateway CA file and the certificate each gateway copy presents. It
shows each one's subject, issuer, SHA-256 fingerprint, expiry date and days
left. It never prints a key or password.

```sh
kubectl -n "$NS" exec deploy/"$RELEASE"-app -c app -- \
  python /app/manage.py check_credentials > report.json
jq '{certificates, certificate_problems, certificate_warnings}' report.json
```

Expected result on a healthy installation: `"certificate_problems": []` and
`"passed": true`. A certificate's `status` is one of:

| `status` | Meaning | Effect on the check |
| --- | --- | --- |
| `valid` | More than 30 days left | None |
| `expires soon` | 30 days or fewer left; listed under `certificate_warnings` | Still passes. Renew it now |
| `expired` | Past its expiry date; listed under `certificate_problems` | Fails, exit status 1 |
| `not yet valid` | Its start date is in the future, usually a clock problem | Fails |

A server certificate also shows `"trusted"`. `false` fails the check and the
`problem` says why, for example `certificate has expired`, `unable to get local
issuer certificate` (the mounted CA does not cover it) or `the certificate does
not match <host>`. The expiry date is still shown, read without trusting it.

To warn earlier, for example 60 days ahead, add
`--certificate-warning-days 60`. The check only reads; run it as often as
you like, for example from your monitoring, and alert when `passed` is false or
`certificate_warnings` is not empty.

The public HTTPS certificate is served by your ingress controller, not by
Keeplane, so check it directly:

```sh
kubectl -n "$NS" get secret <tls-secret> -o jsonpath='{.data.tls\.crt}' \
  | base64 -d | openssl x509 -noout -subject -enddate
openssl s_client -connect <keeplane-host>:443 -servername <keeplane-host> </dev/null 2>/dev/null \
  | openssl x509 -noout -subject -enddate
```

The second command shows what is actually served. If its date differs from
the Secret's, the controller has not loaded the new certificate yet.

## Renew the public HTTPS certificate

The Ingress only names the Secret; Helm refuses `ingress.enabled` without
`ingress.tlsSecretName`, and the chart never renders the Secret itself. Replace
the Secret's contents in place and keep its name, so no Helm upgrade is needed:

```sh
kubectl -n "$NS" create secret tls <tls-secret> --cert=fullchain.pem --key=privkey.pem \
  --dry-run=client -o yaml | kubectl -n "$NS" apply -f -
```

`fullchain.pem` holds the server certificate followed by any intermediate
certificates. Its names must include `ingress.host`. Expected result: within a
few seconds the `openssl s_client` command above shows the new expiry date.
Sessions, CLI sign-ins and model calls continue; nobody is signed out.

**cert-manager.** Because the chart only references the Secret, cert-manager
can fill it. Create a cert-manager `Certificate` in the release namespace with
`secretName` set to `ingress.tlsSecretName` and `dnsNames` holding
`ingress.host`; cert-manager then renews it before it expires. Alternatively,
add your issuer annotation through `ingress.annotations`; with the model
enroller, keep it out of `gateway.protectedIngress.annotations`, as the
protected path's Ingress uses the same Secret. Keeplane does not
install or require cert-manager, and this has not been tested with it.

**If it expires.** Browsers show a certificate warning and refuse to sign in;
the CLI refuses to connect with "Cannot reach Keeplane securely; check the
server and certificate configuration." Nothing inside Keeplane changes, and
model calls already under way are not affected. Replace the Secret as above;
no restart is needed.

**Developers with a private CA.** If the public certificate comes from your own
CA, developers' machines must trust it. The CLI uses the trust store of the
Python that runs it. Either add the CA to the operating system's trust store,
or point `SSL_CERT_FILE` at a PEM bundle that holds your CA (plus any public
CAs the machine needs) before running `keeplane`:

```sh
export SSL_CERT_FILE="$HOME/.config/keeplane/ca-bundle.pem"
keeplane whoami --profile "$HOME/.config/keeplane/account"
```

The gateway's certificate is checked the same way. During `keeplane code`
the coding tool talks only to the CLI's own usage relay on `127.0.0.1`, and
the CLI, not the coding tool, opens the HTTPS connection to the gateway (see
[where the numbers come from](cli-usage.md#where-the-numbers-come-from)). So
the gateway needs the same trust as the server calls: the operating system's
store of the Python running `keeplane`, or `SSL_CERT_FILE` (a PEM bundle) and
`SSL_CERT_DIR` (a folder of hashed certificates). `REQUESTS_CA_BUNDLE` and
`NODE_EXTRA_CA_CERTS` are not used. If the gateway's certificate isn't trusted,
the turn fails with the runtime's error "Keeplane could not reach the
gateway." When your CA itself is replaced, give developers
the new CA before the server switches to a certificate from it.

## Renew the PostgreSQL server certificate

Your database operator renews this certificate on the database server. Keeplane
needs only two things: its names must still include `app.postgres.host`, since
the app always uses `verify-full`; and it must be issued by a CA in the mounted
database CA file. If the issuing CA stays the same, nothing changes in
Kubernetes. Expected result after the server loads it: `check_credentials`
shows the new expiry date under `database_server`, `"trusted": true`.

If the new certificate comes from a different CA, follow
[rotate the database CA](postgres-accounts.md#rotate-the-database-ca) first, so
that the app trusts both CAs before the server switches.

**If it expires, or the server presents a certificate the app does not trust.**
Each app copy's new database connections fail verification; `/health/ready`
answers 503, the copies leave the Service and people see Keeplane as
unavailable. Copies stay alive (liveness does not depend on the database), so
they recover by themselves, without a restart, as soon as the server presents a
valid certificate. `check_credentials` then reports `"database": "unreachable"`
and, under `database_server`, the reason. The migration Job fails the same way,
which stops a Helm install or upgrade before it changes anything.

## Renew the database CA

`check_credentials` lists every CA in `app.postgres.caSecret` with its expiry
date. Renew it with the overlap steps in
[rotate the database CA](postgres-accounts.md#rotate-the-database-ca): put a
bundle of the old and new CA in the Secret, wait until every app pod reads it,
switch the server, then remove the old CA. No restart and no refused request.

An expired CA in the file fails `check_credentials` even when the server's
certificate comes from another CA in the bundle, so remove a CA you no longer
need. If the only CA that issued the server's certificate expires, the app
can no longer verify the server, with the effect described above.

## Customer-run gateway over HTTPS

In existing mode (`gateway.mode=existing`), `gateway.url` and each
`gateway.copyUrls` entry may use `https`. The app and preflight Job verify the
gateway's certificate and its name against the image's system CAs. If the
gateway's certificate comes from a private CA, put that CA in a Secret and name
it in `gateway.caSecret`; the chart mounts it into the app copies and preflight
Job at `/run/keeplane-gateway-ca/ca.crt`, in addition to the system CAs:

```sh
kubectl -n "$NS" create secret generic customer-gateway-ca --from-file=ca.crt=gateway-ca.crt
```

```yaml
gateway:
  mode: existing
  install: false
  url: https://gateway.example.internal
  caSecret: customer-gateway-ca
```

Helm refuses `gateway.caSecret` with the managed gateway. If the preflight Job
does not trust the gateway, it fails with "Gateway TLS certificate is not
trusted:" and the reason, and Helm stops before changing anything.

**Renew the gateway's certificate** in the gateway's own installation. If the
issuing CA stays the same, nothing changes in Keeplane. **Replace the CA**
with the same overlap as the database CA: write a bundle of the old and new CA
to `ca.crt` in the Secret, wait until every app pod reads it (`mounted_sha
<pod> /run/keeplane-gateway-ca/ca.crt`, from
[before and after every rotation](postgres-accounts.md#before-and-after-every-rotation)),
switch the gateway's certificate, then leave only the new CA. The app reads the
file again whenever it changes, so no restart is needed. `check_credentials`
shows `gateway_ca` and, for each copy, `gateway_servers` with `"trusted": true`.

**If it expires or is not trusted.** Calls from the app to the gateway fail:
model registration and changes report the gateway as unavailable, and the
check reports `"gateway"` keys as `unreachable`. Renew the certificate or fix
the CA Secret; the app recovers without a restart.

## Model endpoints behind a private CA

With [`trust.extraCaBundle`](kubernetes-installation-reference.md#extra-trusted-cas)
the app and the managed gateway copies trust your private CA beside their
system CAs. They read it only when they start, so every change to the bundle
needs a restart of both. Set the names once:

```sh
NS=<namespace>; RELEASE=<release>
```

**Renew an endpoint's certificate** from the same CA: nothing changes in
Keeplane.

**Replace the CA** with an overlap, so no request fails:

1. Put a bundle of the old and new CA in the Secret or ConfigMap, under the
   same key:

   ```sh
   cat old-ca.crt new-ca.crt > ca-bundle.crt
   kubectl -n "$NS" create secret generic model-endpoint-ca --from-file=ca.crt=ca-bundle.crt \
     --dry-run=client -o yaml | kubectl -n "$NS" apply -f -
   ```

   For a ConfigMap, replace it the same way with `create configmap`.
2. Restart the app and gateway copies, and wait for both:

   ```sh
   kubectl -n "$NS" rollout restart deployment/"$RELEASE"-app statefulset/"$RELEASE"-gateway
   kubectl -n "$NS" rollout status deployment/"$RELEASE"-app
   kubectl -n "$NS" rollout status statefulset/"$RELEASE"-gateway
   ```

   Each pod's `prepare-trust-bundle` log says how many CAs it took: the app's
   how many system CAs it kept and how many it added, a gateway copy's how many
   it wrote for the gateway (`kubectl -n "$NS" logs <pod> -c prepare-trust-bundle`).
   In existing mode there is no `statefulset/"$RELEASE"-gateway` to restart.
3. Switch the endpoints to certificates from the new CA, and check a model
   call.
4. Put only `new-ca.crt` in the bundle, and restart both again as in step 2.

**If a pod doesn't start.** An app or gateway pod stuck in `Init` names the
problem in its `prepare-trust-bundle` log: for example "The extra CA bundle
holds a private key." Fix the bundle; the next start reads it. A missing Secret or
ConfigMap, or a key it doesn't have, keeps the pod waiting with a
`FailedMount` event.

**If an endpoint isn't trusted.** Model calls through the gateway fail with
"invalid peer certificate" in the gateway's log, and adding a model for
developers' own keys says the provider didn't answer. Check that the bundle
holds the CA that issued the endpoint's certificate, then restart both.

## The app's TLS listener

The app image can serve the gateway's calls to Keeplane over TLS on port 3443.
**The Docker preview turns it on** ([below](#the-docker-preview)), and on
Kubernetes you turn it on with the chart's `gatewayLink` values
([below](#kubernetes)); don't set these environment settings on the chart
yourself. A customer-run gateway calls the plain port: leave the link off.

| Setting | Effect |
| --- | --- |
| `KEEPLANE_APP_TLS=1` | A second server process serves port 3443 over TLS. It answers only the four installed runtime checks; everything else is 404. No client certificate is asked for |
| `KEEPLANE_APP_TLS_CERT_FILE`, `KEEPLANE_APP_TLS_KEY_FILE` | The certificate (with any intermediates) and its unencrypted key, as PEM files. Keeplane does not create them |
| `KEEPLANE_APP_TLS_CLOSE_PLAIN=1` | For a managed gateway, port 3000 answers 404 to everything under `/internal/runtime/`. For a managed gateway only |

Both `1` settings are off when unset or `0`; any other value stops the start.
Set the closing only after every gateway copy calls port 3443. The app refuses
to start, and says which setting, when the closing is set without the listener,
or either is set for a customer-run gateway.

With the listener on:

- The app does not start if either file is missing or unreadable, the key does
  not match the certificate, or the certificate has expired. A certificate that
  expires while the app runs does not stop it, but the gateway's calls fail and
  the app does not start again until the certificate is replaced. The app logs a
  warning at start from 30 days before the expiry, and `check_credentials` lists
  the certificate with the others. Neither checks that the gateway's CA signed
  it.
- Both servers run in one container, and **the container stops if either one
  stops.**
- `/health/ready` answers only when the TLS server answers too. A broken TLS
  server therefore also takes that copy's admin pages and sign-in out of
  service. `/health/app` does not change.
- The second server and the process that supervises both need about 85 MB of
  memory more, with personal-data detection off. With detection on, the second
  server loads its own detector; that was not measured.

### The Docker preview

`python3 deploy/local/up.py` sets these settings itself and refuses them from
your environment. It keeps a private CA and the app's certificate under
`app-link/` in the credential directory and checks them before it changes any
container: the certificate and key match, the dates, the name `app`, and that
the CA signed it. Port 3000 stays open until you
[close it](local-preview.md#close-port-3000-to-the-gateway) with
`up.py --close-plain-port`; a closed preview is repaired by the same steps and
stays closed.

| What `up.py` says | Step |
| --- | --- |
| The app's certificate expired or does not match its key | Remove `app-link/server` and run `up.py` again: a new certificate under the same CA |
| The app's certificate does not pass against the CA, or could not be signed with it; the CA certificate expired, is missing or cannot be read, or its key is missing | Remove `app-link` and run `up.py` again: a new CA and certificate |
| A certificate is not valid yet | Check the computer's clock |

`ca/ca.pem` must hold the CA's certificate and nothing else. Without the CA's
key the certificate cannot be renewed; `up.py` says so in its last 30 days.

An expired CA stops the start until it is replaced. `--accept-expired-ca` starts
with it for one run. A gateway that is already running keeps answering with an
expired CA, also after a restart of the gateway; only `up.py` refuses it.
`up.py` warns on every run in the CA's last 30 days.

### Kubernetes

With the managed gateway and its [model enroller](kubernetes-installation-reference.md#model-enroller),
the chart can send the gateway's checks to Keeplane over TLS. It is off unless
set, the chart makes no certificate and needs no cert-manager, and port 3000
stays open until `gatewayLink.closePlainPort` is set. A customer-run gateway
refuses these values.

| Value | What it is |
| --- | --- |
| `gatewayLink.certificateSecret` | A Secret you make in the release namespace, with `tls.crt` and `tls.key`: a certificate for `<release>-app-tls.<namespace>.svc` and its unencrypted key. Only the app gets the key |
| `gatewayLink.ca` | The certificate (PEM) of the CA that signed it, and nothing else. The chart puts it in ConfigMap `<release>-app-tls-ca`. **The CA's private key never goes into the cluster** |
| `gatewayLink.gatewayCalls` | `true` moves the gateway's calls to TLS, in the second upgrade |
| `gatewayLink.closePlainPort` | `true` [closes port 3000 to the gateway](#close-port-3000-to-the-gateway), after those two upgrades; `false` leaves it open. Not set is the same as `false` until the port is closed |

Keep a private CA of your own for this link, away from the cluster. For example,
for release `keeplane` in namespace `keeplane`:

```console
openssl req -x509 -newkey rsa:3072 -sha256 -days 1825 -subj "/CN=Keeplane app link CA" \
  -addext "basicConstraints=critical,CA:TRUE,pathlen:0" \
  -addext "keyUsage=critical,keyCertSign,cRLSign" -keyout ca.key -out ca.crt
NAME=keeplane-app-tls.keeplane.svc
printf "subjectAltName=DNS:%s\nbasicConstraints=critical,CA:FALSE\nextendedKeyUsage=serverAuth\n" "$NAME" > leaf.cnf
openssl req -new -newkey rsa:2048 -nodes -subj "/CN=$NAME" -keyout tls.key -out tls.csr
openssl x509 -req -in tls.csr -CA ca.crt -CAkey ca.key -CAcreateserial -days 397 \
  -extfile leaf.cnf -out tls.crt
kubectl -n keeplane create secret generic keeplane-app-tls \
  --from-file=tls.crt --from-file=tls.key
rm tls.key tls.csr
```

#### Turn it on, in two upgrades

One `helm upgrade` does not make the app serve the port before new gateway
copies call it, so use two. Expect some protected calls to be refused for a few
seconds in each upgrade, as in any upgrade that restarts the gateway copies.
Coming from 0.1.2, expect about half a minute in the first one. Keep `--wait` on
both: the check that follows the roll then runs after it.

1. Upgrade with `gatewayLink.certificateSecret` and `gatewayLink.ca`, keeping
   your values file and the chart you install from:

   ```console
   helm upgrade keeplane <chart> -n keeplane -f values.yaml \
     --set gatewayLink.certificateSecret=keeplane-app-tls \
     --set-file gatewayLink.ca=ca.crt --wait --timeout 10m
   ```

   The app serves port 3443 beside 3000, behind its own `ClusterIP` Service
   `<release>-app-tls`, and the network policies allow the gateway to reach it.
   With the same app image, the gateway copies do not change; with a new one
   they restart.
2. Confirm the app has rolled out, then upgrade with
   `gatewayLink.gatewayCalls: true`:

   ```console
   kubectl -n keeplane rollout status deployment/keeplane-app
   helm upgrade keeplane <chart> -n keeplane -f values.yaml \
     --set gatewayLink.certificateSecret=keeplane-app-tls \
     --set-file gatewayLink.ca=ca.crt --set gatewayLink.gatewayCalls=true \
     --wait --timeout 10m
   ```

   The gateway copies restart one at a time and call the new Service.

In the second upgrade Helm reads the app Deployment and the gateway StatefulSet
and refuses it until the app serves the port and has rolled out. The account
that runs Helm needs `get` on Deployments and StatefulSets, which the
[installer Role](kubernetes-namespace-permissions.md#installer-role) has.
**Where the chart is rendered without the cluster** (`helm template`,
`--dry-run`, a GitOps tool that renders for itself) it cannot check: run
`kubectl -n keeplane rollout status deployment/keeplane-app` yourself first. If the gateway is moved while no app pod serves
port 3443, protected calls are refused until one does; they are never sent over
plain HTTP instead.

Before and after each upgrade with the link set, the
[store check](gateway-recovery.md) also reads `tls.crt` and the CA, never the
key, and stops on a certificate that has expired, lacks the name or does not
pass against the CA. An expired CA only warns: the gateway still accepts it. A
key that does not match its certificate is refused when the app starts, so the
new app pods don't become ready and the old ones keep serving.
`gateway.storeCheck.enabled=false` leaves this check out too.

#### Close port 3000 to the gateway

After both upgrades the app still answers the gateway's checks over plain HTTP
on port 3000. `gatewayLink.closePlainPort: true` ends that: the app answers 404
there to everything under `/internal/runtime/`. It takes `gatewayCalls: true`.
Sign-in, the admin pages and model requests work as before.

1. Check that every gateway copy has moved. It needs at least one model that is
   ready, and it must end without an error:

   ```console
   kubectl -n keeplane exec deploy/keeplane-app -c app -- python manage.py check_plain_port_closing
   ```

2. Add `closePlainPort: true` to `gatewayLink` in your values file, beside
   `certificateSecret`, `ca` and `gatewayCalls`, and upgrade. Keep it there:
   every later upgrade needs it.

   ```console
   helm upgrade keeplane <chart> -n keeplane -f values.yaml --wait --timeout 10m
   ```

3. **Models and routing**, **Gateway connection**, then says that port 3000 is
   closed to the gateway.
4. [Replace the callback key](#replace-the-keys-that-crossed-in-plain-http).

With the [network policies](kubernetes-installation-reference.md#network-policies) on, the upgrade
also removes TCP 3000 between the gateway pods and the app; 3443 and your public
entry stay as they are. Where those network rules are off, a copy left on plain
HTTP is refused but still sends its credentials.

For a first closing Helm reads the running release and refuses it until every
gateway copy has been replaced by one that calls over TLS and is ready, so do not
combine it with the upgrade that sets `gatewayCalls`. A release already closed
is not held back, so that a broken rollout can be repaired; an upgrade of it that
leaves `closePlainPort` out is refused.

**Where the chart is rendered without the cluster** the chart cannot check. Run
the command of step 1 first. Closed too early, protected calls are refused until
every gateway copy has been replaced, and they recover by themselves when that
rollout ends; if the rollout is stuck, they stay refused until it is repaired. A
missing value cannot be noticed either, so a render that leaves `closePlainPort`
out opens the port again.

#### Replace the keys that crossed in plain HTTP

Before the closing, the gateway's checks could cross the cluster network in
plain HTTP, with developers' credentials, the callback key and, for models on a
developer's own key, that provider key.

- **Developers' own provider keys** are not replaced by the closing. Each
  developer makes a new key at the provider and saves it with
  `keeplane keys set --model <model>`. Developer credentials crossed too.
- **The callback key.** The chart does not replace it. Make a new
  `callback-key` and put it in the keys Secret as when you
  [first added it](kubernetes-installation-reference.md#model-enroller), then
  restart the gateway copies at once:

  ```console
  kubectl -n keeplane rollout restart statefulset keeplane-gateway
  ```

  Do this when some refused calls are acceptable. In two runs on a one-node test
  cluster with two app and two gateway copies, protected calls were refused for
  about half a minute at a stretch, and about half of those made around the step
  were refused. Restarting only after every app pod had the new key cost more:
  40 to 50 seconds at a stretch.

#### Renew the app's certificate

Under the same CA nothing changes on the gateway and nothing restarts.

1. Make a new certificate and key for the same name, signed by the same CA.
2. Replace both in the Secret at once. The command must match the Secret's
   type, which this prints:

   ```console
   kubectl -n keeplane get secret keeplane-app-tls -o jsonpath='{.type}{"\n"}'
   ```

   For `Opaque`:

   ```console
   kubectl -n keeplane create secret generic keeplane-app-tls \
     --from-file=tls.crt --from-file=tls.key --dry-run=client -o yaml |
     kubectl -n keeplane apply -f -
   ```

   For `kubernetes.io/tls`:

   ```console
   kubectl -n keeplane create secret tls keeplane-app-tls \
     --cert=tls.crt --key=tls.key --dry-run=client -o yaml |
     kubectl -n keeplane apply -f -
   ```

3. Kubernetes updates the mounted files within a minute or two, and the app
   serves the new certificate to new connections. **Models and routing**,
   **Gateway connection**, shows its new date.

The same section warns from 30 days before the certificate or the CA expires,
as do the app's log and `check_credentials`. An app pod that restarts with an
expired certificate does not start. These steps do not replace the CA itself;
the next ones do.

#### Replace the certificate authority

Use these steps when the CA is close to expiry or has expired, or when its key
may be known to someone else. No pod has to restart. Calls keep being answered; a few may be refused. An answer that has started is finished. A request that the gateway is trying again, because the model failed, can be one of the few refused; send it again.

1. Make the new CA and a certificate under it away from the cluster: in a new
   folder, run the `openssl` commands [above](#kubernetes), with another name for
   the CA (`-subj "/CN=Keeplane app link CA 2"`). Leave out their last two
   commands, which make the Secret and remove the key. Then upgrade with `ca` set
   to the old certificate followed by the new one. `values.yaml` holds your other
   `gatewayLink` values:

   ```console
   cat <old folder>/ca.crt ca.crt > both.crt
   helm upgrade keeplane <chart> -n keeplane -f values.yaml \
     --set-file gatewayLink.ca=both.crt --wait --timeout 10m
   ```

   Every later upgrade needs the same `ca`, until step 4 changes it. With the old
   certificate first, **Gateway connection** keeps showing its date until it is
   gone.
2. Wait until **every** gateway copy and **every** app pod has both. Helm returns
   before that. List the pods:

   ```console
   kubectl -n keeplane get pods -l app.kubernetes.io/name=agentgateway-standalone
   kubectl -n keeplane get pods -l app=keeplane-app
   ```

   Run this for each pod until it prints `2`, with container `model-enroller` in
   the gateway pods and `app` in the app pods:

   ```console
   kubectl -n keeplane exec <pod> -c <container> -- python -c "print(open('/run/keeplane-app-tls-ca/ca.crt').read().count('BEGIN CERT'))"
   ```

3. Replace the certificate and key in the Secret together, with the new ones and
   the [command for the Secret's type](#renew-the-apps-certificate). Then wait
   until every app pod serves the new certificate; **Gateway connection** answers
   for one app pod at a time. This prints the new certificate's fingerprint:

   ```console
   openssl x509 -in tls.crt -outform DER | sha256sum
   ```

   Run this for each app pod until it prints the same 64 characters:

   ```console
   kubectl -n keeplane exec <pod> -c app -- python -c "import hashlib, ssl; print(hashlib.sha256(ssl.PEM_cert_to_DER_cert(ssl.get_server_certificate(('127.0.0.1', 3443)))).hexdigest())"
   ```

   Then `rm tls.key tls.csr`.
4. Upgrade with `ca` set to the new certificate only:

   ```console
   helm upgrade keeplane <chart> -n keeplane -f values.yaml \
     --set-file gatewayLink.ca=ca.crt --wait --timeout 10m
   ```

   Wait until the command of step 2 prints `1` for every pod, then destroy the old
   CA's key. If `values.yaml` holds `ca`, put the new certificate there too.

- **Do not use `helm rollback` to a revision from before step 4.** No check stops
  it. The revision of step 1 keeps calls working but trusts the old CA again; only
  the old CA's date in **Gateway connection** shows it. An earlier one with the
  gateway's calls on TLS has only the old `ca`: every protected call is refused,
  because the Secret keeps the new certificate. Repair both with an upgrade that
  has the right `ca`. For a revision from before the gateway's calls moved to TLS,
  see [Go back](#go-back).
- If the old CA's key may be known to someone else, the old CA stays trusted until
  step 4 is finished.
- The callback key does not change in these steps.

#### Go back

Go one step at a time. If port 3000 is closed to the gateway, first upgrade with
`gatewayLink.closePlainPort: false` alone. Then upgrade with
`gatewayLink.gatewayCalls: false` and
wait for `kubectl -n keeplane rollout status statefulset/keeplane-gateway`.
Only then remove `certificateSecret` and `ca`, or go to a chart without them.
A single `helm rollback` over both steps takes the port away while gateway
copies still call it, and protected calls are refused until they have been
replaced. Do not go back to 0.1.2 or earlier with `helm rollback` alone: its gateway does not
start on a database this release has used. Follow
[going back to 0.1.2](kubernetes-installation-reference.md#going-back-to-012).

`helm rollback`, and the automatic rollback of a failed upgrade, run no check and
can open port 3000 to the gateway again: look at **Gateway connection**
afterwards. If the gateway copies called over plain HTTP in between, replace the
callback key again after the next closing.

#### When the gateway cannot reach the app

A gateway copy that starts without a readable CA file exits, and with a wrong or
damaged one its checks are refused. Put the CA's certificate back in
`gatewayLink.ca` and upgrade; with no copy answering, run that one upgrade with
`gateway.storeCheck.enabled=false`, then turn it back on.

### What the admin sees

**Models and routing** has a **Gateway connection** section (the same answer is
at `GET /api/gateway-link` for a signed-in admin). Where you run the gateway
yourself it says that it does not apply. Keeplane reads what each gateway copy
has loaded and asks its own TLS listener with the CA and name the gateway uses.
Opening the page may show an answer up to 30 seconds old; **Check connection**
reads again, and the section says when its answer was read. The app's log repeats a warning once a day in a
certificate's last 30 days.

On Kubernetes, each app copy answers from its own listener and every gateway
copy is listed. Where the table says to run `up.py`, follow
[Kubernetes](#kubernetes) instead.

| It says | Meaning | Step on the Docker preview |
| --- | --- | --- |
| Encrypted, and two expiry dates | The gateway's checks go over TLS | None. Within 30 days of the app certificate's date, run `up.py`: it renews it |
| Port 3000 is still open to the gateway | The app also answers those checks over plain HTTP | [Close it](local-preview.md#close-port-3000-to-the-gateway); on Kubernetes, [this way](#close-port-3000-to-the-gateway) |
| Port 3000 is closed to the gateway | The app answers no gateway check over plain HTTP. The app asks its own port; it does not read the setting | None |
| Port 3000 is closed to the gateway, and a copy still calls over plain HTTP | That copy's checks are refused | On Kubernetes, finish the gateway's rollout |
| Not known: port 3000 did not answer the check | The app's own request to the port got no answer | Check connection again |
| Not known | No copy shows how it calls Keeplane, as while no model is set up | Set up a model |
| Not known: not every gateway copy shows it | A copy cannot be read, or has nothing loaded | Check connection again |
| Not encrypted, with the reason | The link was left off, or a copy still calls over plain HTTP | Run `up.py` and read what it says |
| The app's certificate has expired, or does not pass against the CA, or lacks the name | The gateway's checks are refused. An app restarted with an expired certificate does not start, so this section is gone with it | Remove `app-link/server` and run `up.py`; if the CA is the cause, remove `app-link` |
| The certificate authority has expired or is near its end | The gateway still accepts it | Remove `app-link` and run `up.py`; on Kubernetes, [replace it](#replace-the-certificate-authority) |
| Keeplane does not answer over TLS | The listener is not serving | Run `up.py` again and read the app's log |
| A gateway copy calls over TLS, but Keeplane has no TLS listener | The app was started without the listener; checks are refused | Run `up.py` again |

## Request records

Keeplane can receive the gateway's record of each request and keep its numbers.
The record can hold text as well; Keeplane keeps no prompt, answer, file name or
path from it. **This is off, and nothing in this
release turns it on:** no install script, chart or compose file sets it up, and
no gateway setting sends records.

When it is on, the TLS server alone has an address for the records, and each
allowed request gets an id there. For each id, at most one record is kept: the
developer, project and model Keeplane gave the id to, the time, the provider
kind, token counts, price and HTTP status. No screen, API or export shows the
rows, and they change no usage total. They are kept as long as the usage totals
and go with their user. Old rows are removed a few at a time, when something is
written or a developer's usage is reported or read, so on an install that nobody
uses they wait for the next write.

Records stay off unless all of this holds: the app serves its TLS listener with
port 3000 closed to a managed gateway, it runs as one copy outside Kubernetes,
it has a record credential of its own, and a check not older than 60 seconds
finds port 3000 closed and the listener answering with a certificate of the CA.
The check does not show that every gateway copy has moved; the gateway
connection section does. Where records are turned on and cannot run, that
section says why in one sentence.

- An id lasts 2 hours. A record that arrives later is refused, and its request
  counts as having no record.
- A request can end without an answer and still have a record, with its status.
  A record does not show that a model answered.
- Keeplane counts ids it could not store, ids that got no record and refused
  records by reason. Counts wait in memory until the next write, so a restart
  can lose some.
- If you set a memory limit on the app, leave 400 MB for reading large posts,
  on top of what the app uses.

## What these checks prove

The [certificate operations cases](../../tests/unit/certificate-operations-cases.md)
list what is tested: expiry reporting with real certificates, the checks of a
PostgreSQL-style and an HTTPS server, a gateway CA renewed under a running app,
the CLI's `SSL_CERT_FILE`, the app's extra-CA bundle, and the chart's render
checks. The kind preview runs `trust.extraCaBundle` against an HTTPS fixture
provider ([private CA cases](../../tests/e2e/kubernetes-private-ca-cases.md)). They do not prove a
renewal on a live cluster, an ingress controller's reload time, or cert-manager.
