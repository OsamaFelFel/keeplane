# The gateway facade cases

The server reaches the gateway through one interface
(`components/control-plane/integrations/gateway`, ADR 038 decision 8).

| ID | Action | Expected |
| --- | --- | --- |
| GWF-01 | Generate the guarded config for a fixture and take its digests. | The bytes and digests are the ones recorded before the modules moved. |
| GWF-02 | Read the interface and the package's README table. | Every method belongs to exactly one feature, is documented, and the table names the same features and methods. |
| GWF-03 | Register, list, call, change, remove and write back a model, on agentgateway's strategy (its HTTP answered in memory) and on the in-memory gateway. | Both behave the same. |
| GWF-04 | Store and delete a shared key, ask for health, read a public address and confirm with no other copies, on both. | Both behave the same. |
| GWF-05 | Run Ask and model removal on both. | The use cases work without knowing which gateway answers. |
| GWF-06 | Start with no `GATEWAY_PRODUCT`, with `agentgateway` and with another value. | The first two run agentgateway; another value stops the start with a plain sentence. |
| GWF-07 | Scan the server code outside the package for imports of a product's package and for gateway addresses, paths and requests. | Only the listed files do, each under its feature; a new one fails, and so does a listed file that no longer needs its entry. |
| GWF-08 | Scan sources that break the rule, and sources that use the facade. | Each offence is found; facade use is not. |
