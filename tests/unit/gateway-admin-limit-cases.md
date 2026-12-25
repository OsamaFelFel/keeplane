# The limit on the gateway's admin interface

Run: `python -m pytest tests/unit/test_gateway_admin_limit.py`. The same rows
are sent to a real gateway in `tests/e2e/test_gateway_admin_limit_live.py`.

| Case | Given | Expected |
| --- | --- | --- |
| GAL-01 | Build the rule and pins for one set of install values. | Exactly the recorded text: GET anything; DELETE a model; PUT only model rows of the shape Keeplane writes. `connect` denies, `networkAuthorization` allows all, `http` is empty, `accessLog` leaves out `error`. The log level is `info,agent_llm=error` and the request database is off. |
| GAL-02 | Read the install values from the environment. | Each enabled runner with and without `/v1`, and each fixed address; only `http` ones are listed; the key folder defaults to `/provider-keys`. |
| GAL-03 | List an `http` address on loopback, on one of the gateway's ports or the app's TLS port (3443), or with a user or query. | Refused. |
| GAL-04 | Check the rows Keeplane writes. | No problem. |
| GAL-05 | Check any other row. | Named problems, holding no address or key. |
| GAL-06 | Offer bases for enrolment. | Only one with this install's rule and pins; a base that already sets one of them otherwise is not overwritten. |
| GAL-07 | Read back a gateway with the pinned settings. | Exactly one row per pin; a missing, changed or unexpected one fails. |
| GAL-08 | Check the rows of the gateway's listing. | A stored setting is named; what the listing says comes from the configuration file is not checked. |
| GAL-09 | Build the row the unused publish code would write, for each kind of model. | The publish write is outside the admin limit: it adds `authorization` and `requestHeaders`, which the limit does not allow. |
| GAL-10 | Write an address on the app's TLS port (3443), on any host, in each way of writing a host and a port. | Each is refused without repeating the address, and the problem for an address on that port says no model can use it. |
| GAL-11 | Offer a base with another or no log level or request database. | Not enrolled; a base that already sets one otherwise is not overwritten. Other logging settings are kept. |
| GAL-12 | Read back a gateway whose running state shows another or no log level, or a request database. | Fails. |
| GAL-13 | Read the preview gateway's file `integrations/gateway/local.yaml` | Its access log and logging settings are exactly the ones built into the trusted base |
