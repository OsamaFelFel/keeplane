# The gateway facade cases

The server reaches the gateway through one interface
(`components/control-plane/integrations/gateway`, ADR 038 decision 8).

| ID | Action | Expected |
| --- | --- | --- |
| GWF-01 | Generate the guarded config for a fixture and take its digests. | The bytes and digests are the ones recorded before the modules moved, the applied digest of a dump with routed models apart; that dump without its router still gives the recorded one. |
| GWF-02 | Read the interface, the package's README table and the server code. | Every method belongs to exactly one feature and is documented; the table names the same features and methods, and says "yes" for exactly the methods the server calls. |
| GWF-03 | Register, list, call, change, remove and write back a model, on agentgateway's strategy (its HTTP answered in memory) and on the in-memory gateway. | Both behave the same. |
| GWF-04 | Store, recognise and delete a shared key, ask for health, read a public address and confirm with no other copies, on both. | Both behave the same. |
| GWF-05 | Run Ask and model removal on both. | The use cases work without knowing which gateway answers. |
| GWF-06 | Start with no `GATEWAY_PRODUCT`, with `agentgateway` and with another value. | The first two run agentgateway; another value stops the start with a plain sentence. |
| GWF-07 | Scan the server code outside the package for imports of a product's package or of `key_files.py` and for gateway addresses, paths and requests. | Only the listed files do, each under its feature; a new one fails, and so does a listed file that no longer needs its entry. |
| GWF-08 | Scan sources that break the rule, and sources that use the facade. | Each offence is found; facade use is not. |
| GWF-09 | Limit a loaded config's admin writes for one install, check it, load it and read it back; then check stored rows, on both. | Only that install's values pass; the running limit and its `http` addresses are reported; a row Keeplane writes has no problem, another has, and what the file says is not checked. |
| GWF-10 | Read the loaded and effective config, publish a changed definition and ask the checks about this instance (own address, copy names, next keys, certificate), on both. | Both behave the same. |
| GWF-11 | Read a stored key file and discard it twice; repair a wrong mode on a key and on its folder; repair and remove beside a file Keeplane does not manage; discard one key among other files; act on a missing key and folder; repair a linked key, on both. | Both behave the same: a discarded key cannot be read, only managed keys are changed, and an unsafe entry is refused and left alone. |

Not covered here:

- Sixteen methods are in no conformance case: `guarded_config` (GWF-01 compares
  its bytes), `entry_check`, `checked_copies`, `checked_models`,
  `developer_key_exchange`,
  `read_applied_config`, `verify_applied_config`, `verify_applied_models`,
  `model_targets`, `applied_config_digest`, `applied_guard_digest`,
  `serves_protected`, `read_own_applied_config`,
  `check_compatibility`, `serving_copies` and `read_model_serving`. Each needs a
  product's own applied config or a live gateway.
- The conformance cases prove the verb, path and body agentgateway's strategy
  sends against an in-memory stand-in, not how a real gateway behaves. Time
  limits and retries are not checked there.
- GWF-07 does not see:
  - `prepare_provider_volume.py` importing `key_files.py`, which it lets through
    by name;
  - the shape of a model definition, built or read outside the package;
  - shapes of the gateway's configs read outside the package: `llm.models` in
    `runtime_installation.py`, `model_enroller.py` and `publication.py`, the
    protected listener `bind/5000` in `runtime_installation.py` and
    `model_enroller.py`, and the store rows' `kind` in the same two;
  - the build version `common/web.py` reads from the health answer;
  - the gateway's config file (`GATEWAY_FILE_CONFIG`, read in
    `model_registry/views.py`, `use_cases.py` and `runtime_views.py`, and hashed
    in `fingerprints.py`);
  - the features where the gateway calls Keeplane;
  - a key file's name joined to its folder outside the package
    (`installed_runtime.py`, `developer_keys.py`, `connections.py`);
  - a connection reached through another name (an alias) or through `getattr`;
  - an address or path put together from parts.
- A listed file may gain more requests of a kind it already has.
- "The list may only shrink" is checked as an exact match between the list and
  the code, so an added entry is stopped only by review.
