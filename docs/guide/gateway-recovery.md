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
remove a model. The rule and three pinned frontend settings (`connect`,
`networkAuthorization`, `http`) are part of the trusted base, so a stored row
cannot replace them. The raw admin interface on the gateway's loopback port
15000 is not covered by the rule; it is reachable only inside the gateway's own
network.

A gateway you run yourself is not changed by Keeplane.

## Model addresses

An `https://` address needs no listing, unless its port is one the gateway uses
itself (3128, 4000, 5000, 15000, 15020 or 15021). An `http://` address must be
on the install's list, and can never be on loopback or one of those ports.

| Install | The list | After a change |
| --- | --- | --- |
| Docker preview | `deploy/local/gateway-limit.env` | Run `python3 deploy/local/up.py`. |
| Kubernetes | `app.runnerUrls` | Run `helm upgrade`; the gateway copies restart and enrol again. |

Keeplane refuses an address that is not on the list of the running gateway
before it writes anything.

## Before an upgrade

`python manage.py check_gateway_store` reads the gateway's stored rows through
its admin interface and changes nothing. It fails, naming each row by kind and
id, when a row is one the limit would not accept, and when it cannot read the
store. It never prints a value or a key.

- Docker preview: `deploy/local/up.py` runs it before it recreates anything.
- Kubernetes: the chart runs it as a `pre-upgrade` Job. A failing Job stops
  `helm upgrade` before the migration and before any copy restarts. Read its
  output with `kubectl logs job/<release>-gateway-store-check`. It runs only
  with the enroller on. It does not run on `helm rollback`. In a cluster, only a
  check that passes has been run so far, in the project's own tests; one that
  stops an upgrade has not.
- While the gateway cannot be reached, `helm upgrade` fails until you have
  followed [A gateway that is cut off](#a-gateway-that-is-cut-off).
- A stored `http://` address that is not in `app.runnerUrls` stops an upgrade.
- With `networkPolicy.gatewayIngressEnabled` or `networkPolicy.egressEnabled`,
  the check has its own NetworkPolicies, and they stay after the upgrade. The
  ingress one lets any pod in the namespace labelled
  `app: <release>-gateway-store-check` reach gateway port 4000; a gateway key is
  still needed there. To remove both after an upgrade (the next upgrade makes
  them again):

  ```sh
  kubectl -n keeplane delete networkpolicy --ignore-not-found \
    <release>-gateway-store-check-ingress <release>-gateway-store-check-egress
  ```

Until an install that was upgraded runs a new trusted base, it keeps serving what
it had enrolled, Keeplane enrols nothing new, and **Models and routing** says
"The gateway's admin interface is not limited yet: finish the upgrade".

## Rows the check lists

Remove each listed row, then upgrade.

- A model Keeplane added: remove it in **Models and routing**, then add it again
  after the upgrade.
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

```sh
kubectl -n keeplane scale statefulset <release>-gateway --replicas=0
```

Run the two statements above with `psql` against the gateway's database (the one
`gateway.databaseSecret` names). The copies share it, so one delete serves all.
Then, in this order:

```sh
kubectl -n keeplane scale statefulset <release>-gateway --replicas=<gateway.copies>
kubectl -n keeplane rollout status statefulset/<release>-gateway
```

Each copy's enroller enrols again. Replace the admin key as in
[rotate the gateway keys](gateway-configuration.md#rotate-the-gateway-keys),
which keeps the copies answering while the key changes. Only then run the
`helm upgrade` you were making: its store check needs a copy that answers.

## Going back to an earlier release

An earlier release's trusted base has no admin limit and no pins, so the stored
model rows stay as they are. Run the earlier release (`helm rollback`, or check
out the earlier version and run `up.py`); its gateway starts on the earlier base
and enrols again. Removing the limit removes this protection.
