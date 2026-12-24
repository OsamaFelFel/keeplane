# Model registration identity

New Keeplane registrations carry the same explicit ID in the management API and
native model value. Local and cloud models keep their usual names, provider
settings and validation. A temporary shared-key verification model receives its
own unique name and ID so it cannot overwrite the original native backend.

The evaluated native compiler uses an explicit ID for a stable backend name;
name-only values include a mutable sorted position. See the pinned
[native compiler](https://github.com/agentgateway/agentgateway/blob/ea5608642b9d5c94c5baf5fd9f2f9849b808e963/crates/agentgateway/src/types/local.rs#L4488).
This field is wiring, not proof of a deployed protected listener.

Approvals still cover the complete value and revision, including the ID. Editing
or replacing a key retains an existing ID and requires the same revalidation and
fresh approval. Existing name-only definitions are not rewritten by setup,
repeat registration or key replacement. Protected enrollment must handle those
explicitly; no old fingerprint transfers to a different definition.

## Provider connections

A `ProviderConnection` (`model_registry`, migration `0012`) holds a name, a kind
(`openai_compatible`, `openai` or `anthropic`), an address, the file name of at
most one key under `PROVIDER_KEY_DIR` and a short fingerprint of it. The key is
written like a shared key (one file, mode 0600) and is never returned, logged or
audited. `ModelApproval` has a nullable, protected `connection` and the model's
own dated rates (`rate_input`, `rate_output`, `rate_cache_read`,
`rate_cache_write`, `rate_date`, `rate_source`).

A model on a connection records its connection's kind as its `provider` and the
provider's name in `provider_model`; the Keeplane id is a slug, so routes, key
file names and price lookups never see `/` or `:`. A connection with a key gives
`origin` `cloud` and `key_choice` `shared`; one with no key gives `origin`
`local` and `key_choice` `none`. The `model_origin_complete` constraint holds
this. Its gateway resource uses the kind's provider with the connection's
address (`openai_compatible` is the custom completions provider that local
runners use) and, with a key, the connection's key file.

The address is `https://`, or `http://` only for a keyless connection at an
enabled runner address. Changing a keyed connection's address needs its key
again in the same request. A key is replaced as a shared key is: new file, a
temporary `keeplane-keycheck-*` model, every copy reads it, every model of the
connection is published in one request and its approval re-pinned, then the old
file is deleted; on a failure the earlier definitions are put back. Removing a
model leaves the connection's key, and removing a connection needs no model on
it.

Cost uses the model's own rates first, then the shipped list matched on the
provider kind and `provider_model` exactly (the provider's name, which may hold
`/` and `:`; never the Keeplane id), then "no list price". `openai_compatible` is a provider with no
cache discount, so trimming is on for it.

## Removal

Removing a model Keeplane added is one settings transaction around the gateway
step. Keeplane deletes the approval and writes its settings-change record
first, then asks the gateway to delete the definition, and commits only after
the gateway confirms. If the record write fails, the gateway is never asked. If
the gateway refuses, the transaction rolls back and nothing is recorded.

The commit itself can still fail after the gateway deletion. Keeplane then
writes the same definition back and binds the unchanged approval to its new
gateway revision, without a settings-change record, as it does when a key
replacement is undone. Before writing back, Keeplane reads the approval again:
if it is gone, the commit was kept despite the error and the removal is
reported as done; if it changed, nothing is written back and the admin is
asked to check Models. If the write back or its readback fails, the admin is
also asked to check Models. Developers' personal keys for that model are bound
to the old revision, so the admin is told they need checking again. A shared
key file is deleted only after the removal commits. If another request already
removed the setup, the removal answers "Model setup not found".

A gateway that deletes the model but loses its answer, for example to a
timeout, still leaves the approval in place while the model is gone; Keeplane
cannot tell this from a refusal. The leftover approval matches no gateway
definition, so it grants nothing and is not listed.

Removing setup for a model added outside Keeplane never contacts the gateway.

A model that an admin chose for a [complexity level](complexity-levels.md) is
refused with `409` and the levels that use it, before the gateway is read. The
same check runs again under the settings lock inside `DjangoModelCatalog.remove`.
The settings transaction holds the settings lock while the gateway answers, so
other settings changes wait for that call.

## Every gateway copy

A gateway can run as several serving copies that share one model store, such
as the managed chart's two replicas. A write through the gateway address
reaches each copy on its own schedule. An operator lists every copy's own
management address in `GATEWAY_COPY_URLS` (comma-separated `http` or `https`
origins, at most 32, no credentials or paths). The app reads each copy with
the gateway's management key; it never writes to a copy or asks it for a model
answer. Without the setting, the gateway address is the only copy and its own
readback is the confirmation, as before.

Keeplane reads every copy in parallel, again on each pass, half a second
apart. The whole check has one 5-second deadline across all passes and
copies, and no read outlives it, so a hung copy can't keep the admin waiting
past the dialog's 10-second limit. A copy confirms when it reads the same
definition and revision as the approval (for a removal, when it no longer
lists the model). A file-owned preview model comes from the gateway's mounted
file, not the shared store, so a copy confirms it when it answers and holds no
store entry that would replace the file's definition.

Each refusal answers `503` with a `title` and the `error` text the dialog
shows; `[N] of [M]` counts the copies.

- **Adding a model** (local, runner or cloud): after the gateway address
  confirms and the model answers, every copy must confirm. If one doesn't,
  nothing is approved and the new definition is removed (with its shared key
  file): "[Model] wasn't added", "Not every gateway copy confirmed it: [N] of
  [M] did. Nothing was saved. Check the gateway and try again." If the removal
  fails too: "… It may still be listed in the gateway, but it gets no work.
  Check Models."
- **Editing setup** (a new definition, wider classes, or a key choice that
  gives access): the same readback runs before anything is saved. If a copy
  doesn't confirm: "[Model] wasn't changed", "Not every gateway copy confirmed
  the change: [N] of [M] did. Nothing was saved, and its earlier setup stays.
  Check the gateway and try again." A changed definition never matches the
  earlier approval, so it stays unavailable until every copy confirms.
- **Replacing a shared key**: if a copy doesn't read the new definition, the
  previous key and definition go back: "Not every gateway copy confirmed the
  new key: [N] of [M] did. Nothing was saved, and the earlier key stays. Check
  the gateway and try again." If they can't go back: "… The model may need
  attention. Check Models."
- **Withdrawing access** on an unchanged definition (fewer classes, or moving
  from no key to each developer's own key): saved at once with no copy
  readback. Every copy's checks read the saved setup, so it applies on all
  copies when saved; a copy that is down never holds it back.
- **Removing a model Keeplane added**: the approval is removed first, so every
  copy's checks refuse the model before the admin is answered, and the shared
  key file is deleted. Keeplane then waits for every copy to stop listing the
  model. If one still lists it or doesn't answer, the removal stands:
  "[Model] was removed", "Developers can't use it, but Keeplane couldn't
  confirm it's gone from [N] of [M] gateway copies. Check the gateway." This
  also holds when the database reports a failed commit
  that was in fact kept. Removing a model added outside Keeplane reads no copy.

An unusable `GATEWAY_COPY_URLS` (any bad entry) is logged as a warning when
the app starts and on each refused change. Adding a model or widening access
is then refused with "[Model] wasn't added" (or "wasn't changed") and "Keeplane
can't check every gateway copy because the gateway copy list in its settings
isn't valid. Nothing was saved. Ask whoever installed Keeplane to fix it."
Withdrawing access still applies, and a removal still stands, with "Developers
can't use it, but Keeplane can't check every gateway copy …".

Only the changed model is read and written. Other models keep their
definitions, approvals and access whatever a copy answers. The
[copy cases](../../tests/unit/gateway-copy-cases.md) cover these rules with
fake copies that lag, stay stale, hang or are down. On a kind cluster with two
managed copies, CI stops one copy and checks the narrowing, removal, add and
widening rules above against the real gateway, and that the copy reads the
current models when it comes back (K8S-19 to K8S-22 in the
[local Kubernetes cases](../../tests/e2e/kubernetes-cases.md)).

## What each copy has loaded

The readback above reads the shared model store. A copy can read a change there
and not have loaded it. So on the managed gateway, after that readback, Keeplane
also reads what each copy itself has loaded: its model list (`/v1/models`) and,
once models are enrolled, its applied configuration. Keeplane reads again for up
to 4 seconds from the first of these reads, while a copy still contradicts the
change; one read takes at most 3 seconds.

This step runs on Kubernetes with the per-copy guard check
(`app.guardStatusCheck`) on, and in the Docker preview, which has one gateway
and its private declaration file. It does not run for a customer-run gateway,
or on a managed gateway with neither: there, changes and answers are as before.

A copy has not shown a change when it lacks an added model, still has a removed
one, has an added or changed model's old definition, or can't be read. A name
in a copy's list shows nothing about its definition, so definitions are
compared where the applied configuration can be read. An applied
configuration in an unexpected shape counts as not read. For a change to an
existing model, a copy that shows names only while another copy shows its
applied configuration also counts as not read.

No read shows which key a copy holds. Where a change carries a key, or only
names can be read, the proof is the copy's own confirmed guard declaration: the
expected fingerprint, for the applied configuration the copy has at that
moment. A declaration appears only after the approval is saved, and Keeplane
reads again for it up to 6 seconds from the first read.

| Change | A copy that contradicts it | No read can show it yet |
| --- | --- | --- |
| Add a model, or change its setup or classes | "[Model] wasn't added" (or "wasn't changed"); nothing is saved | Saved; "[Model] was saved, not yet confirmed" |
| Replace a shared key | Undone; the earlier key stays | Always saved as "Stored; confirmed on each copy when its fingerprint moves." |
| Change a connection's address or key | The change is put back | The address: "saved, not yet confirmed". The key: "Stored; confirmed …" |
| Move a model to developers' own keys | Saved at once, as it only withdraws access | Saved, with "not yet confirmed" |
| Remove a model | The removal stands: "[Model] was removed", "Developers can't use it, but Copy [name] has not shown this change. …" | Not applicable: the model list shows it |

The answer names the copy ("Copy keeplane-gateway-1 has not shown this change.
It has not loaded the model."), never its address; the preview says "The
gateway". A saved change that is not yet confirmed carries `unconfirmed`, with
`title`, `detail` and `copies`, and the admin page shows it in a dialog.
Developers are refused on a copy until it shows the change. Keeplane keeps no
record per copy; the gateway copies view below reads them again on request.

The [loaded-state cases](../../tests/unit/loaded-confirm-cases.md) cover these
rules with in-memory copies, and CW-08 in the
[copy wake cases](../../tests/e2e/kubernetes-copy-wake-cases.md) cuts one copy
off on a kind cluster.

## Ask and the gateway copies view

On the same install, **Ask** sends a request only when every copy, read through
its own address, reads the approved definition from the store, lists the model
and has a confirmed guard that carries the approved fingerprint and key choice
for its applied digest now. This is stricter than model choice for runs, which
is unchanged and reads the guard rows only. A model only the gateway's file
defines is never enrolled, so a copy has to read the store and list it.

`GET /api/gateway-copies` (admin only) gives the state of each copy from the
same reads; see [gateway copies](../guide/gateway-copies.md). Keeplane saves
only when each model's setup last changed (`accounts_modelchange`), for "since
when" and the 300-second wait, which counts from the latest change of any model
because the enroller's hold starts again at every change. A wait with no saved
change, or on a copy with no confirmed guard just now, also counts from when
this app process first saw it waiting for that same state. A removed model's time is dropped a
day later, once every copy shows it gone. The [cases](../../tests/integration/gateway-copies-cases.md)
cover both.

A key replacement checks the new key with a `keeplane-keycheck-<32 hex>` model,
whose first 8 characters after the prefix are its start time. Its removal and
the writing back of an earlier definition are tried several times. Check models
with no approval, over 15 minutes old or the caller's own, are removed at the
start of the next replacement and at the end of a failed one. A replacement goes
on only when its own delete removed its check model.

