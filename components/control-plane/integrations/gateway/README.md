# The gateway facade

This package is the only server code that should know the gateway (ADR 038
decision 8).

- `interface.py`: `Gateway`, one method for each thing Keeplane needs from a
  gateway. Read it first.
- `selection.py`: which product runs, named by `GATEWAY_PRODUCT`.
- `key_files.py`: the key-name rule and the permission repair, with no other
  imports. The chart's init container runs as root and loads only this. Its
  script takes the key-file rule from `key_files.py` directly, not through the
  product selection, so a second gateway with other key names changes
  `key_files.py` or that script.
- `agentgateway/`: the only product. `agentgateway/strategy.py` is its
  `Gateway`.

A second product is another sub-package with its own `Gateway`, one more entry
in `selection.py`, and the conformance test
(`tests/unit/test_gateway_facade.py`) run against it. The files still to move
and the shapes named in `interface.py` are part of that work too.

The running server reaches the gateway only through the facade. The test keeps
a list of files that still reach it directly, meant only to shrink. One file is
on it:

- `common/certificates.py` opens the TLS connection that reads a certificate.
  The same code serves the database, so it stays outside the package. It holds
  no gateway address, path or key: the gateway's `server_certificate` hands it
  the address and the trust.

What the test cannot see is in `tests/unit/gateway-facade-cases.md`.

## The limit on the gateway's admin interface

Keeplane depends on three things of the gateway's here, all in
`agentgateway/admin_limit.py`:

- an authorization rule on the admin interface
  (`ui.policies.authorization`), written for the layout of its admin routes;
- four frontend policies pinned in the config so no stored row can replace
  them: `accessLog`, `connect`, `networkAuthorization` and `http`;
- the layout of the gateway's store, listed row by row with its `kind` and
  `source`.

## Features and methods

"Not yet" means no server code outside this package calls the method:

- `entry_check` and `developer_key_exchange`: only agentgateway's own config
  generation calls what these methods call, as part of the guarded config. The
  server code that answers those two calls from the gateway does not build them.
- `check_compatibility`: the preflight Job runs the product's check through
  `selection.preflight_main`.
- `read_model_serving`: the running app has no caller.
- `repair_provider_key_permissions`: the init container's
  `prepare_provider_volume.py` imports `key_files.py` itself, so that it does not
  load the whole gateway as root.

`gateway_publications/` calls the facade but is not in use: the gateway's admin
limit refuses its write, and wiring it up needs the limit extended and reviewed
first.

| Gateway feature | Method of `Gateway` | Server calls it through the facade |
| --- | --- | --- |
| Register, list, change and remove models | `list_model_definitions` | yes |
| Register, list, change and remove models | `poll_model_definitions` | yes |
| Register, list, change and remove models | `register_models` | yes |
| Register, list, change and remove models | `change_model` | yes |
| Register, list, change and remove models | `remove_model` | yes |
| Register, list, change and remove models | `withdraw_model` | yes |
| Register, list, change and remove models | `write_back_model` | yes |
| Served models and health | `served_models` | yes |
| Served models and health | `runtime_health` | yes |
| One model call | `call_model` | yes |
| Read a model's current definition before a developer's key is checked or used | `current_model_definitions` | yes |
| Shared provider keys the gateway reads | `save_provider_key` | yes |
| Shared provider keys the gateway reads | `remove_provider_key` | yes |
| Shared provider keys the gateway reads | `provider_key_file` | yes |
| Shared provider keys the gateway reads | `manages_provider_key` | yes |
| Shared provider keys the gateway reads | `names_provider_key` | yes |
| Shared provider keys the gateway reads | `read_private_provider_key` | yes |
| Shared provider keys the gateway reads | `read_managed_provider_key` | yes |
| Shared provider keys the gateway reads | `discard_provider_key` | yes |
| Shared provider keys the gateway reads | `repair_provider_key_permissions` | not yet |
| Generated config | `guarded_config` | yes |
| Generated config | `require_private_admin` | yes |
| Generated config | `retry_policy` | yes |
| The entry check the gateway calls | `entry_check` | not yet |
| The entry check the gateway calls | `checked_copies` | yes |
| The entry check the gateway calls | `checked_models` | yes |
| The entry check the gateway calls | `app_tls_port` | yes |
| The developer-key exchange the gateway calls | `developer_key_exchange` | not yet |
| Read-back of the applied config | `read_applied_config` | yes |
| Read-back of the applied config | `verify_applied_config` | yes |
| Read-back of the applied config | `verify_applied_models` | yes |
| Read-back of the applied config | `model_targets` | yes |
| Read-back of the applied config | `applied_config_digest` | yes |
| Read-back of the applied config | `applied_guard_digest` | yes |
| Read-back of the applied config | `serves_protected` | yes |
| Read-back of the applied config | `read_own_applied_config` | yes |
| Read-back of the applied config | `loaded_config` | yes |
| Read-back of the applied config | `effective_config` | yes |
| Read-back of the applied config | `read_loaded_models` | yes |
| Read-back of the applied config | `loaded_app_calls` | yes |
| Read-back of the applied config | `loaded_definition_matches` | yes |
| Preflight and key checks of the gateway itself | `check_compatibility` | not yet |
| Preflight and key checks of the gateway itself | `server_address` | yes |
| Preflight and key checks of the gateway itself | `next_key_answer` | yes |
| Preflight and key checks of the gateway itself | `certificate_authority_file` | yes |
| Preflight and key checks of the gateway itself | `server_certificate` | yes |
| The limit on the gateway's admin interface | `limit_admin_writes` | yes |
| The limit on the gateway's admin interface | `require_admin_limit` | yes |
| The limit on the gateway's admin interface | `admin_write_limit` | yes |
| The limit on the gateway's admin interface | `list_stored_rows` | yes |
| The limit on the gateway's admin interface | `stored_row_problems` | yes |
| Gateway copies and guard status | `serving_copies` | yes |
| Gateway copies and guard status | `no_other_copies` | yes |
| Gateway copies and guard status | `names_copy` | yes |
| Gateway copies and guard status | `is_own_loopback` | yes |
| The gateway's public address given to developers | `developer_address` | yes |
| Publishing a changed model definition, and reading how a model is served | `read_model_serving` | not yet |
| Publishing a changed model definition, and reading how a model is served | `definition_to_publish` | yes |
| Publishing a changed model definition, and reading how a model is served | `publish_definition` | yes |
