# The gateway facade

This package is the only server code that should know the gateway (ADR 038
decision 8).

- `interface.py`: `Gateway`, one method for each thing Keeplane needs from a
  gateway. Read it first.
- `selection.py`: which product runs, named by `GATEWAY_PRODUCT`.
- `agentgateway/`: the only product. `agentgateway/strategy.py` is its
  `Gateway`.

A second product is another sub-package with its own `Gateway`, one more entry
in `selection.py`, and the conformance test
(`tests/unit/test_gateway_facade.py`) run against it. The files still to move
and the shapes named in `interface.py` are part of that work too.

Not all server code calls the facade yet. The test lists each file that still
reaches agentgateway directly, with the feature it belongs to. The list is meant
only to shrink. What the test cannot see is in
`tests/unit/gateway-facade-cases.md`.

## Features and methods

"Not yet" means no server code outside this package calls the method. Why
differs by row:

- `guarded_config`, `read_applied_config` and `verify_applied_config`: the
  files the test lists still use agentgateway's modules directly.
- `entry_check` and `developer_key_exchange`: only agentgateway's own config
  generation calls what these methods call, as part of the guarded config. The
  server code that answers those two calls from the gateway does not build them.
- `check_compatibility`: the preflight Job runs the product's check through
  `selection.preflight_main`. The files the test lists check the gateway's
  certificate and key directly.
- `read_model_serving`: the running app has no caller. `gateway_publications/`,
  also listed, publishes a changed definition with its own requests. Its write
  is not in use: the gateway's admin limit refuses it, and wiring it up needs
  the limit extended and reviewed first.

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
| Generated config | `guarded_config` | not yet |
| The entry check the gateway calls | `entry_check` | not yet |
| The developer-key exchange the gateway calls | `developer_key_exchange` | not yet |
| Read-back of the applied config | `read_applied_config` | not yet |
| Read-back of the applied config | `verify_applied_config` | not yet |
| Preflight and key checks of the gateway itself | `check_compatibility` | not yet |
| The limit on the gateway's admin interface | `limit_admin_writes` | yes |
| The limit on the gateway's admin interface | `require_admin_limit` | yes |
| The limit on the gateway's admin interface | `admin_write_limit` | yes |
| The limit on the gateway's admin interface | `list_stored_rows` | yes |
| The limit on the gateway's admin interface | `stored_row_problems` | yes |
| Gateway copies and guard status | `serving_copies` | yes |
| Gateway copies and guard status | `no_other_copies` | yes |
| The gateway's public address given to developers | `developer_address` | yes |
| Publishing a changed model definition, and reading how a model is served | `read_model_serving` | not yet |
