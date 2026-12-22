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
(`tests/unit/test_gateway_facade.py`) run against it.

Not all server code calls the facade yet. The test lists each file that still
reaches agentgateway directly, with the feature it belongs to; the list may only
shrink.

## Features and methods

| Gateway feature | Methods of `Gateway` |
| --- | --- |
| Register, list, change and remove models | `list_model_definitions`, `poll_model_definitions`, `register_models`, `change_model`, `remove_model`, `withdraw_model`, `write_back_model` |
| Served models and health | `served_models`, `runtime_health` |
| One model call | `call_model` |
| Read a model's current definition before a developer's key is checked or used | `current_model_definitions` |
| Shared provider keys the gateway reads | `save_provider_key`, `remove_provider_key`, `provider_key_file`, `manages_provider_key` |
| Generated config | `guarded_config` |
| The entry check the gateway calls | `entry_check` |
| The developer-key exchange the gateway calls | `developer_key_exchange` |
| Read-back of the applied config | `read_applied_config`, `verify_applied_config` |
| Preflight and key checks of the gateway itself | `check_compatibility` |
| Gateway copies and guard status | `serving_copies`, `no_other_copies` |
| The gateway's public address given to developers | `developer_address` |
| Publishing a changed model definition, and reading how a model is served | `read_model_serving` |
