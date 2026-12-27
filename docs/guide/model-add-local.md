# Add and manage models

Start Keeplane using the [local setup guide](local-preview.md), open the printed
address and choose **Models and routing**. Add, Set up, Edit and Remove work.
The [complexity levels](complexity-levels.md) show and change each level's
model, and [persona rules](persona-rules.md) send a persona's work to a chosen
model; judging a task's complexity is still being built.

Choose **Add model**, enter `http://qwen:8080`, choose **Find models**, select `qwen2.5-coder:0.5b`, then choose **Add model**. If data classes are on, you may also select **Approved for** classes. Keeplane checks the runner and registered gateway route before saving setup. The model row shows any selected classes while the mode is on. If that model already appears in the list because of earlier preview tests, use its **Set up** action; Add model reports duplicates without changing them.

To remove a model added through Keeplane, choose **Edit**, then **Remove model**.
The confirmation tells you that Keeplane also removes its gateway registration.
For a model registered directly in the gateway, the action is **Remove Keeplane
setup** and leaves the gateway registration in place. The
[removal cases](../../tests/e2e/model-removal-cases.md) check both paths.
A model an admin chose for a complexity level can't be removed until that
level uses another model; see [complexity levels](complexity-levels.md).

With the managed gateway, Keeplane also checks what each gateway copy has
loaded before it reports an add, a change or a key replacement as done. If a
copy has not shown the change, the message names it: "Copy [name] has not shown
this change." Nothing was saved unless the message says otherwise; check the
gateway and try again. "[Model] was saved, not yet confirmed" means the change
is saved and developers are refused on a copy until it shows the change. See
[what each copy has loaded](../architecture/model-registration.md#what-each-copy-has-loaded).

The [plain-English cases](../../tests/e2e/model-add-cases.md) and `.venv/bin/python -m pytest tests/e2e/test_model_add.py -m live` test the same protected endpoint with a fresh fixture model, a separate alias of the real Qwen runner, empty or invalid class selections, duplicate registration, and an intentional no-answer rollback. The test removes its trial models afterward. Its [JSON run](https://github.com/OsamaFelFel/keeplane/blob/de0aba5f8052fbbec55a2060309812812f09588e/tests/e2e/runs/2026-10-10-optional-data-classes-full-final.json) is versioned.

Both managed protected previews also let you select **OpenAI** or **Anthropic** in
Add model, enter a model ID and a shared provider key, and optionally approve data classes when the mode is on.
By default the preview answers with a local authenticated mock and does **not** call a live provider. Started with `--real-providers` (or `KEEPLANE_REAL_PROVIDERS=1`) it sends the key you enter to the real provider, and usage is billed; see [Use real model providers](local-preview.md#use-real-model-providers). The route still goes
through agentgateway, and Keeplane checks one answer before saving approval.
The shared key is stored in a restricted file mounted read-only into the
gateway. Only a file reference is held in its model definition. Choose **Each developer adds their own key** to have developers save their own with `keeplane keys`; a customer-run gateway refuses it.
The [cloud registration cases](../../tests/e2e/cloud-add-cases.md) and
`.venv/bin/python -m pytest tests/e2e/test_cloud_add.py -m live` verify both provider formats, key
handling, rejection, class editing, and removal. In **Edit**, leave **Replace
shared key** empty to keep the key, or enter a new one. Keeplane validates a
replacement through a temporary gateway model before changing the approved
route. The [rotation cases](../../tests/e2e/key-rotation-cases.md) and
`.venv/bin/python -m pytest tests/e2e/test_key_rotation.py -m live` check invalid, wrong, unchanged and
working replacements. The [cloud add run](https://github.com/OsamaFelFel/keeplane/blob/de0aba5f8052fbbec55a2060309812812f09588e/tests/e2e/runs/2026-10-09-cloud-add.json)
and [key rotation run](https://github.com/OsamaFelFel/keeplane/blob/de0aba5f8052fbbec55a2060309812812f09588e/tests/e2e/runs/2026-10-09-key-rotation.json)
are versioned.

The separate customer-run gateway trial supports only no-key models. It
rejects a shared cloud key, and a model set to each developer's own key, before
saving anything, because Keeplane has no supported way yet to deliver provider
keys to the customer-run gateway. The error stays in the Add dialog. See the
[gateway mode guide](gateway-configuration.md#provider-keys-on-a-customer-run-gateway)
for the messages and the remaining key-delivery requirement.

A gateway write that cannot be verified may leave an unapproved model visible;
the error names that possibility so an admin can inspect it.

When Keeplane adds a model it records where it runs, so developers' usage can
show an Estimate: a model from a local runner is never priced, and for an
OpenAI or Anthropic model it keeps the provider and the model ID you entered.
Enter the provider's exact model ID, such as `gpt-4.1-mini` or
`claude-sonnet-4-6`, for it to match a row in the shipped price list; otherwise
its cost reads "no list price". Models set up before Keeplane recorded this, and
models registered directly in the gateway, also show no list price. See
[developer usage](../architecture/developer-usage.md#estimated-cost).

## Registration and request settings

Keeplane registers models through the gateway's management API, confirms the
stored definition and checks an answer through the gateway before reporting
success. Customer-managed runners keep their own configuration.

Active context is the limit configured for the running model. Training-context
metadata is informational. Changing the gateway registration does not increase
a runner's allocated context. The [local guide](local-preview.md#model-limits)
shows how to configure the bundled demo runner.

Temperature and output limits are request parameters. `keeplane code` passes those
through the gateway; Add model does not edit or restart a customer's runner.

## Provider connections

A provider connection is one address and at most one key that many models
share. Use one for a provider such as OpenRouter, or for your own model server,
instead of entering the address and key for every model. The admin API has
`api/connections` (list and add) and `api/connections/<id>` (read, change and
remove). Each is for admins only, and no route, log or audit record ever shows a
key. A connection reports only whether it has a key.

A connection has:

- a name;
- a kind: `openai_compatible` (any server that speaks the OpenAI-style
  chat-completions interface, such as OpenRouter or your own server), `openai`
  or `anthropic`;
- an address, such as `https://openrouter.ai/api/v1`;
- an optional key, kept in a file with the other shared keys.

**The address.** A connection with a key must use `https://`, so the key is only
sent over a protected connection. A connection with no key may use `http://`
only when its address is an enabled runner address, as local runners are. The
address holds no user or password, query or fragment, and is stored without a
trailing `/`. A customer-run gateway takes no keys, so it refuses a connection
with a key.

**Adding a model on a connection.** Add the model with `connection` set to the
connection's id and `model` set to the provider's own model name, which may hold
`/` and `:` (for example `amazon/ergo-1.0`). The Keeplane model id (`name`) is
lowercase letters, numbers, dots and dashes, up to 63 characters; routes, key
files and prices use it, never the provider's name. Each model has its own
approval, data classes and choice, like any other model. The same provider model
name is added once per connection.

**Price per model.** Add `rates` to a model on a connection: `input` and `output`
(US dollars per million tokens), optionally `cache_read` and `cache_write`, with
the `date` you copied them and their `source`. A model's own rates are used
first, then the shipped list, then "no list price". The list is matched on the
connection's kind and the provider model name exactly as you entered it
(including any `/` or `:`), not on the Keeplane model id. Two models on one
connection are priced each by its own rates.

**Changing a connection.** Send `base_url` and/or `key` to `PATCH
api/connections/<id>`.

- Changing the address of a connection that has a key needs the key entered again
  in the same request, so a key never follows a changed address to a new host. The
  new address gets the same checks as a new connection.
- A key cannot be added to a connection with no key while models use it (they
  were approved without one), and a key cannot be removed from a connection.
  On a connection with no models, give `test_model` (a provider model name) with
  a new key so it is tested the same way.
- Replacing a key writes the new file, tests it on a temporary
  `keeplane-keycheck-*` model on the connection, points every model on the
  connection at it in one request, checks that every gateway copy reads it, then
  deletes the old file. If a step fails, Keeplane puts everything back and says
  "Nothing was changed." Any other message says what to check, for example "Some
  models may need admin attention. Check Models." The message "New key saved, but
  the previous key file needs cleanup" means the new key is in use and the old
  key's file is still on the server. Withdraw the old key at the provider, so
  that the file is of no use.

**Removing.** A connection is refused (409) while any model uses it. Removing a
model never deletes its connection's key.

**On the Models screen.** The *Provider connections* section lists each connection
with its name, kind, address, whether it has a key and the models using it. It adds a
connection (the key goes in a password field, is sent once and is never shown
again), changes an address (for a connection with a key the screen asks for the key
again), replaces a key and removes a connection. *Remove* is off, with the reason
shown, while models use the connection. *Add model* offers *On a connection* once a connection exists: choose
the connection, give the Keeplane model id and the provider's model name, and
optionally the rates with their date and source.
