# Gateway copies

On the gateway Keeplane installs and protects (the Docker preview, and
Kubernetes with `gateway.enroller.enabled=true`), **Models and routing** has a
**Gateway copies** section for admins. It shows what each gateway copy shows
now. A customer-run gateway has no such section.

Keeplane reads each copy when the page opens and when you choose **Check
again**. A copy is named by its Pod; the Docker preview has one, shown as "The
gateway". The same answer is at `GET /api/gateway-copies` for a signed-in admin.

## What each state means

| State | Meaning | What to do |
| --- | --- | --- |
| Up to date | The copy has loaded what the gateway's store and configuration file define, and its guard carries every model Keeplane set up. | Nothing. |
| A change not yet shown | A model was added, changed or removed, and the copy's guard does not carry that yet. The section names the model, the change and since when, or "since unknown" for a change Keeplane did not make. | Nothing. This is normal for up to 5 minutes after the latest change of any model; check again then. |
| Behind | The copy has not loaded a change, reports a failed reload, cannot read the store (3 reads in a row failed), or still does not carry a change 5 minutes after the latest change of any model (for a change Keeplane did not make, or while a copy has no confirmed guard, also not before the view has seen that same wait for 5 minutes). | Developers are refused on this copy. See [a change a copy has not shown](gateway-recovery.md#a-change-a-copy-has-not-shown). |
| Cannot be read | Keeplane got no answer from the copy. | Check that the copy is running and ready, and read its logs. |

When a wait was first seen is kept by each app replica, in its memory. It starts
again when what the copy is waiting for changes, and when the replica restarts.
So two replicas can differ for a few minutes.

Holders of the gateway runtime key on the gateway's private port can still be
answered by a copy that is behind until it heals.

## Ask

**Ask** in Keeplane uses a model only when every copy shows it as set up.
Otherwise it answers that the model is not ready on every gateway copy and sends
no request. After a model that is set up is changed or removed, this can be so
for that model for a few minutes; a further change, an add too, starts that
wait again. The other models are ready again within a few seconds. An add on its own starts no such wait: models can
be not ready only for the moment it takes to write the new guard. A model that
only the gateway's configuration file defines needs each copy to list it.

Some states do not heal by waiting. Ask stays refused until they are repaired:

- the model's format or provider address is one the protected gateway does not
  support;
- its name has characters the gateway's guard does not accept, such as a space
  (letters, digits, `.`, `_`, `:` and `-`, starting with a letter or digit, are
  accepted);
- its shared key file is missing: replace the key, or set the model up again;
- more than 32 models are set up: then nothing new is enrolled, so remove
  models;
- the gateway still runs a trusted base without the admin limit: finish the
  upgrade ([the admin limit and recovery](gateway-recovery.md)).

## Below the copies

- **Every copy has shown**: changes of the last day that are now shown
  everywhere, including one that was saved as "not yet confirmed".
- **Never enrolled**: a model set up in Keeplane whose format or name the
  gateway's guard cannot protect. It is not waited for.
- **Temporary key check models**: a key replacement checks the new key with a
  model named `keeplane-keycheck-...` and removes it again. If that fails, a
  later replacement removes it once it is over 15 minutes old. It has no setup,
  so it gets no work.
