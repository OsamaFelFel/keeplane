# The server and the gateway's admin limit

Run: `python -m pytest tests/integration/test_gateway_admin_limit_app.py`.

| Case | Given | Expected |
| --- | --- | --- |
| GAA-01 | Add or change a model on an `http` address the running gateway does not list. | Refused with the sentence saying what to do, before any write. |
| GAA-02 | Open Models on a protected install whose gateway has no admin limit, then one that has it, then a customer-run gateway. | The warning flag is set only for the first. |
| GAA-03 | Offer the enroller a base without the limit after a model was enrolled. | Nothing is enrolled or withdrawn; what served keeps serving. |
| GAA-04 | Run `check_gateway_store` over allowed and other rows, one of them on the app's TLS port. | Passes; else fails naming each row by kind and id, never a value, and saying that no model can use that port. |
| GAA-05 | Run it when the store cannot be read. | Fails and says not to upgrade. |
| GAA-06 | Run it when the gateway does not answer. | The fixed message names the two recovery sections of the guide and the chart value, and repeats nothing of the answer. |
| GAA-07 | Pass a password holding `:` and `\` through the recovery guide's `sed`. | A `\` stands before each, and nothing else changes. |
| GAA-08 | Run it over an empty store with a listed `http` address the gateway would refuse (the app's TLS port, a gateway port, loopback, credentials), then with a good list. | The bad list fails, naming the setting and what to do, never the address; the good one passes. |
