# The gateway's admin limit, and recovery

On the gateway Keeplane installs and protects (the Docker preview, and
Kubernetes with `gateway.enroller.enabled=true`), the gateway's admin interface
on port 4000 accepts, with the admin key:

- reading anything;
- adding or changing a model in the shape Keeplane writes: its id (equal to its
  name), an OpenAI, Anthropic or OpenAI-compatible completions provider, the
  upstream model name, an optional address and an optional key;
- removing a model.

Everything else is answered with 403, the gateway's own web page included: it
can no longer write other settings. Use Keeplane's **Models and routing** to
remove a model. The rule and four pinned frontend settings (`accessLog`,
`connect`, `networkAuthorization`, `http`) are part of the trusted base, so a
stored row cannot replace them. The raw admin interface on the gateway's loopback port
15000 is not covered by the rule; it is reachable only inside the gateway's own
network.

A gateway you run yourself is not changed by Keeplane.

## Model addresses

An `https://` address needs no listing, unless its port is one the gateway uses
itself (3128, 4000, 5000, 15000, 15020 or 15021) or is 3443, which is kept for
the TLS port of Keeplane's app. An `http://` address must be on the install's
list, and can never be on loopback or one of those ports.

Port 3443 is refused on every host, not only on Keeplane's own. So an outside
provider on port 3443 can no longer be added, and a model already stored on
that port stops the upgrade until it is moved to another port.

The check before an upgrade reads the list too. A listed `http` address on
loopback or on one of those ports stops the upgrade, even when nothing is stored:
change or remove it first. With that check off
(`gateway.storeCheck.enabled=false`), the new gateway does not start instead.

| Install | The list | After a change |
| --- | --- | --- |
| Docker preview | `deploy/local/gateway-limit.env` | Run `python3 deploy/local/up.py`. |
| Kubernetes | `app.runnerUrls` | Run `helm upgrade`; the gateway copies restart and enrol again. |

Keeplane refuses an address that is not on the list of the running gateway
before it writes anything.

## Before an upgrade

`python manage.py check_gateway_store` reads the gateway's stored rows through
its admin interface and changes nothing. It fails, naming each row by kind and
id, when a row is one the limit would not accept, when a listed `http` address
is one the new gateway would refuse, and when it cannot read the store. It never
prints a value or a key.

- Docker preview: `deploy/local/up.py` runs it before it recreates anything.
- Kubernetes: the chart runs it as a `pre-upgrade` Job. A failing Job stops
  `helm upgrade` before the migration and before any copy restarts. Read its
  output with
  `kubectl -n <namespace> logs job/<release>-gateway-store-check`. It runs only
  with the enroller on. It does not run on `helm rollback`. In a cluster, the
  project's own tests run a check that stops an upgrade, recovery by
  [the PostgreSQL steps](#postgresql-kubernetes-several-gateway-copies), and an
  upgrade from a release without the limit with two gateway copies. They also
  replace both gateway keys with
  [the managed gateway's steps](gateway-configuration.md#rotate-the-gateway-keys).
  During that upgrade from before the limit, model calls went unanswered for
  about half a minute.
- While the gateway cannot be reached, `helm upgrade` fails at this check. If
  stored rows cut the gateway off, follow
  [A gateway that is cut off](#a-gateway-that-is-cut-off). If it is down for a
  setting your upgrade corrects, follow
  [A gateway that is not answering for another reason](#a-gateway-that-is-not-answering-for-another-reason).
- A stored `http://` address that is not in `app.runnerUrls` stops an upgrade.
- With `networkPolicy.gatewayIngressEnabled` or `networkPolicy.egressEnabled`,
  the check has its own NetworkPolicies. Helm removes them once the check and
  the other steps before the upgrade have passed. After a failed check, Helm
  3.19.0 removes them too; Helm 3.12 to 3.18 leaves them (tested), and then
  model calls can be refused where the chart's own rule is not in place. Use
  Helm 3.19 or newer, or delete them with the command below. While the check
  runs, the ingress one lets any pod in the namespace labelled
  `app: <release>-gateway-store-check` reach gateway port 4000; a gateway key is
  still needed there. The upgrade that first turns `gatewayIngressEnabled` on
  refuses model calls while the check and the migration run: about 10 to 15
  seconds in our runs. It takes longer if the check or the migration does.
- **An earlier chart left both rules in place.** With the network rules turned
  off, the ingress one is the only rule left on the gateway, and where the
  cluster enforces network rules every model call is refused. The next
  `helm upgrade` removes both. It asks the cluster for them, so the account that
  upgrades needs `get` on `networkpolicies`
  ([the installer Role](kubernetes-namespace-permissions.md) has it).
- **Remove them yourself** if the store check or the enroller is off, or if the
  chart is rendered without the cluster (`helm template`, a GitOps tool), or if
  Helm was stopped while the check ran, or if an upgrade failed with Helm older
  than 3.19.

  ```sh
  kubectl -n <namespace> delete networkpolicy --ignore-not-found \
    <release>-gateway-store-check-ingress <release>-gateway-store-check-egress
  ```

  **Turning `networkPolicy.gatewayIngressEnabled` off when the chart is rendered
  without the cluster.** The check then has no rule that lets it reach the
  gateway, so it fails and nothing is upgraded. Keep the check on. Just before
  that upgrade, delete the gateway's rule, which the upgrade removes anyway:

  ```sh
  kubectl -n <namespace> delete networkpolicy <release>-gateway-ingress
  ```

  From then on other pods can connect to the gateway's ports 4000 and 5000; a
  key or a sign-in is still needed there. If the upgrade fails, put the rule back
  by applying your earlier render again. If your tool restores deleted objects
  by itself, pause that until the upgrade is done.

  Do not turn the check off for this. Without it nothing looks at the stored
  rows, the listed model addresses or, with the TLS link, the certificate before
  the gateway copies restart. A stored row that the admin limit would refuse can
  then stay in use without anyone being told, and other problems can cut off
  every model call.

Until an install that was upgraded runs a new trusted base, it keeps serving what
it had enrolled, Keeplane enrols nothing new, and **Models and routing** says
"The gateway's admin interface is not limited yet: finish the upgrade".

## Rows the check lists

Remove each listed row, then upgrade.

- A model Keeplane added: remove it in **Models and routing**, then add it again
  after the upgrade.
- A model on port 3443: move it to another port. Serve it on that port, remove
  it in **Models and routing** and add it again with the new address.
- Any other row: delete it with the gateway's admin interface while the gateway
  still accepts that (before the upgrade), or follow the database steps below.

If the gateway already runs the limit, a model row can still be removed in
**Models and routing** or with the admin interface's delete. Any other kind of
row can be removed only in the database.

## A gateway that is cut off

A stored row can stop the gateway from starting, or stop its admin interface
and model port from answering. The admin interface cannot repair that; the
gateway's database can. Keeplane refuses protected requests meanwhile.

1. Stop every gateway copy.
2. List the stored rows. This shows no values, which can hold keys. A removed
   row stays in the table with `deleted_at` set and is not read:

   ```sql
   SELECT kind, id FROM agw_config_resources WHERE deleted_at IS NULL ORDER BY kind, id;
   ```

3. Keeplane writes only `llm.model` rows. The gateway writes `session.key`
   itself: keep it. Delete every other row you did not put there on purpose,
   and every `llm.model` row Keeplane did not add:

   ```sql
   DELETE FROM agw_config_resources WHERE kind = 'KIND' AND id = 'ID';
   ```

4. Start the gateway, replace its admin key, start it on a new trusted base and
   enrol again. Treat the old admin key, and any key a deleted row could have
   reached, as exposed.

### SQLite (Docker preview, one gateway)

```sh
compose() { docker compose --env-file "<printed configuration file>" \
  -f compose.yaml -f deploy/local/runtime.yaml --profile runtime "$@"; }
compose stop model-enroller gateway
compose run --rm --no-deps -T --user 65532:65532 volume-init python -c '
import sqlite3
with sqlite3.connect("/data/agentgateway.db") as db:
    for row in db.execute("SELECT kind, id FROM agw_config_resources"
                          " WHERE deleted_at IS NULL ORDER BY kind, id"):
        print(*row)
'
```

Delete a row with the same command and
`db.execute("DELETE FROM agw_config_resources WHERE kind = ? AND id = ?", ("KIND", "ID"))`
in place of the loop. To replace the admin key, delete the `gateway-admin-key`
file in the runtime folder, then run `python3 deploy/local/up.py`.

### PostgreSQL (Kubernetes, several gateway copies)

The gateway's database is the one in your values at
`agentgateway-standalone.database.postgres.url`, written as
`postgresql://<user>:${NAME}@<host>:<port>/<database>`. Its password is in the
Secret that the `agentgateway-standalone.extraEnv` entry called `NAME` reads,
under that entry's `key` (see
[gateway database Secret](gateway-database-secret.md)). Read both from the
release:

```sh
helm get values <release> -n <namespace> --all
```

On a machine or pod that can reach the database and has `psql` and `kubectl`,
connect while the gateway is still as it was, so that a password or network
problem shows before you stop anything. Put the password in a private
[password file](https://www.postgresql.org/docs/current/libpq-pgpass.html), so it
is neither shown nor typed. The file takes the decoded password, with a `\`
before each `:` and `\`, which the `sed` below adds. If the Secret's value is
URL-encoded (`%` followed by two hexadecimal digits, such as `%2F`), write the
file by hand instead.

```sh
umask 077
printf '%s:%s:%s:%s:%s\n' <host> <port> <database> <user> \
  "$(kubectl -n <namespace> get secret <database-secret> -o jsonpath='{.data.<key>}' | base64 -d | sed 's/[\\:]/\\&/g')" \
  > gateway.pgpass
```

Connect. The address is the URL without its `:${NAME}` part; keep anything after
`?` (a file it names, such as `sslrootcert`, is then your own copy):

```sh
PGPASSFILE=gateway.pgpass psql "postgresql://<user>@<host>:<port>/<database>"
```

Leave that prompt open and stop every gateway copy from another terminal:

```sh
kubectl -n <namespace> scale statefulset <release>-gateway --replicas=0
```

Back at the `psql` prompt, run the two statements above. The copies share the database, so
one delete serves all. Leave `psql`, remove the password file:

```sh
rm gateway.pgpass
```

Then start the copies again:

```sh
kubectl -n <namespace> scale statefulset <release>-gateway --replicas=<gateway.copies>
kubectl -n <namespace> rollout status statefulset/<release>-gateway
```

The gateway's address can refuse connections for a second or two after this; try again.

Each copy's enroller enrols again. Replace the admin key as in
[rotate the gateway keys](gateway-configuration.md#rotate-the-gateway-keys),
which keeps the copies answering while the key changes. Only then run the
`helm upgrade` you were making: its store check needs a copy that answers.

### A stored access log setting, without the model enroller

An upgrade without the model enroller can stop on an access log setting stored
in the gateway's database: the new gateway copy does not start, and its log says
`config resource frontend.policy/accessLog conflicts with file-owned resource`.
`helm upgrade --wait` then fails, and the copies not yet replaced keep running.

Don't stop the copies. Connect to the database as above and follow
[before an upgrade without the model enroller](gateway-configuration.md#before-an-upgrade-without-the-model-enroller)
to look for the row, keep what you want in your values, and delete it. Then run
the same `helm upgrade` again, with `--wait --timeout 10m`: the copy that did
not start does so at its next restart, which can take five minutes, and the rest
follow. Steps 3 and 4 above don't apply: there is no trusted base or enrolment,
and the admin key stays.

## A gateway that is not answering for another reason

A working install can stop answering for a reason no stored row causes: a wrong
or moved database address, an image that does not start, or a missing setting
such as `IPV6_ENABLED=false`. The upgrade that would correct it is stopped by the
store check, which needs a gateway that answers.

### Kubernetes

If one copy still answers, the check passes and an ordinary upgrade with the
corrected setting works. That is the usual result of one wrong chart value,
because a rolling update stops at the first copy that does not start. When no
copy answers, leave the check out of that one upgrade. Do not use `--no-hooks`:
it also skips the database migration.

The risk: without the check, a stored row that the new base refuses is found
only after the copies restart, and then
[A gateway that is cut off](#a-gateway-that-is-cut-off) applies. Change only
what repairs the gateway in that upgrade, and do not move to another release
with it. With the check off, NetworkPolicies an earlier chart left for it stay
in the cluster; [Before an upgrade](#before-an-upgrade) gives the
`kubectl delete networkpolicy` command that removes them.

1. Confirm the cause from the copies' status and log, and from the check's own
   log if an upgrade has already failed:

   ```sh
   kubectl -n <namespace> get pods
   kubectl -n <namespace> logs <release>-gateway-0 -c agentgateway --tail=20
   kubectl -n <namespace> logs job/<release>-gateway-store-check
   ```

2. Correct the setting in your values file and upgrade once with the check off:

   ```sh
   helm upgrade <release> <chart> -n <namespace> -f <values-file> \
     --set gateway.storeCheck.enabled=false --wait
   ```

3. Wait until every copy answers:

   ```sh
   kubectl -n <namespace> rollout status statefulset/<release>-gateway
   ```

4. Run the same check by hand, in an app pod, which has the same image,
   gateway address, admin key and model addresses as the check's Job. It needs
   the [operations Role](kubernetes-namespace-permissions.md#operations-role):

   ```sh
   kubectl -n <namespace> exec deploy/<release>-app -c app -- python manage.py check_gateway_store
   ```

   If it lists rows, see [Rows the check lists](#rows-the-check-lists).

5. Turn the check back on. Say so in the command: an upgrade that is given no
   values keeps those of the one before.

   ```sh
   helm upgrade <release> <chart> -n <namespace> -f <values-file> \
     --set gateway.storeCheck.enabled=true --wait
   ```

### Docker preview

After you have corrected the setting, `python3 deploy/local/up.py` can still stop
at "Checking the gateway's store", because it checks through the gateway
container that does not answer. Remove only that container, then start again with
the options you use:

```sh
docker compose --env-file "<printed configuration file>" rm --stop --force gateway
python3 deploy/local/up.py
```

The volumes stay, and with them the accounts, models and keys. `up.py` starts a
new gateway and then runs the check, so the new gateway starts before its rows
are checked, as with the check off on Kubernetes. If the check then lists rows or
cannot read the store, see [Rows the check lists](#rows-the-check-lists) and
[A gateway that is cut off](#a-gateway-that-is-cut-off).

### The second check of a preview

With the gateway's TLS link on, `up.py` checks the stored rows a second time
once the old gateway is gone. If it stops there, Keeplane and the gateway are
stopped. Start them without the TLS listener, so that nothing answers on port
3443:

```sh
KEEPLANE_APP_TLS=0 docker compose --env-file "<printed configuration file>" \
  -f compose.yaml -f deploy/local/runtime.yaml up -d --no-deps gateway app
```

Developers are refused meanwhile. Sign in, remove each listed model as
[Rows the check lists](#rows-the-check-lists) says, then run
`python3 deploy/local/up.py` again.

## A change a copy has not shown

"Copy [name] has not shown this change." means that gateway copy does not yet
have the change loaded, or Keeplane can't read it. The app asks this on an
install it protects (see
[what each copy has loaded](../architecture/model-registration.md#what-each-copy-has-loaded)).
Developers are refused on a copy until it shows an added or changed model.

On Kubernetes the name is the copy's Pod: check that it is ready and read its
logs. The model enroller has a copy that fell behind read the stored models
again, without a restart. If a copy still does not show the change, restart the
copies (`kubectl rollout restart statefulset <release>-gateway`); they read the
current models as they start. In the Docker preview, restart the gateway with the command in
[guarded model access](guarded-runtime.md), naming `gateway`:

```sh
docker compose --env-file "<printed configuration file>" \
  -f compose.yaml -f deploy/local/runtime.yaml --profile runtime restart gateway
```

Where nothing was saved, repeat the change. A removal stands and needs no
repeat.

The [gateway copies](gateway-copies.md) section of **Models and routing** shows
which copy is behind and why, and when it has caught up.

## A model that must be set up again after a failed key replacement

When a key replacement fails and Keeplane also cannot put the earlier definition
back, for example because a copy could not write the store, it says "The model
may need admin attention". The gateway then holds another definition than the
one Keeplane approved. Ask and developers are refused that model. Replacing the
key answers "This model changed in the gateway and must be set up again", and
removing the model is refused too. A new setup of the same model does not help.

To get out, first make every copy healthy. Then remove the model in the gateway
itself, and add it again in **Models and routing** under the same name, with the
key and classes it should have. On Kubernetes, with the model's name in place of
`NAME`:

```sh
kubectl -n <namespace> exec deploy/<release>-app -c app -- python manage.py shell -c \
  'from common.api import MODEL_GATEWAY as g; print(g.remove_model("NAME")[0])'
```

In the Docker preview:

```sh
docker compose --env-file "<printed configuration file>" \
  -f compose.yaml -f deploy/local/runtime.yaml --profile runtime exec app \
  python manage.py shell -c \
  'from common.api import MODEL_GATEWAY as g; print(g.remove_model("NAME")[0])'
```

The last line it prints is `200` when the model is removed.

## Going back to an earlier release

An earlier release's trusted base has no admin limit and no pins, so the stored
model rows stay as they are. Run the earlier release (`helm rollback`, or check
out the earlier version and run `up.py`); its gateway starts on the earlier base
and enrols again. Removing the limit removes this protection.

**Release 0.1.2 and earlier are an exception** with the managed gateway: their
gateway does not start on a database a newer release has used. See
[going back to 0.1.2](kubernetes-installation-reference.md#going-back-to-012)
for Kubernetes and [the preview guide](local-preview.md#going-back-to-012) for
the Docker preview.
