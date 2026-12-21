# A run asks for its model's key usage reading

Follows [`key-usage-reading-cases.md`](../unit/key-usage-reading-cases.md). No provider is
contacted: the fetch is replaced by a counting stand-in that reads the key the way the real
one does. Run
`python -m pytest tests/integration/test_usage_reading_for_runs.py tests/integration/test_usage_reading_shown_to.py tests/unit/test_cost_reading.py`.
The guide is [`cost-sources.md`](../../docs/guide/cost-sources.md#shown-to-runs).

| Case | Expected result |
| --- | --- |
| SH-01 to SH-04 The setting | `shown_to` is `admins` or `runs`; any other value is refused with "Give shown_to as admins or runs" on add and on change; a setting without it reads as `admins`; the other fields are still checked. |
| SH-05 Audit | "usage reading: on, shown to runs" when it is, "usage reading: on" otherwise, "off" when off; no value of the setting. |
| SH-06 The fetch | The worker is given the setting without `shown_to`. |
| RR-01 The answer | A signed-in developer who is offered the model gets `key_id`, `usage_usd`, `limit_usd` (text, or null) and `taken_at`, and nothing else. |
| RR-02 Not allowed | A model the project is not offered, or a project the account cannot open, gives the 404 below; no key is read, nothing is fetched. |
| RR-03 Sign-in | Signed out or a bad bearer gives the status the neighbouring runtime route gives; an admin's session cookie without a bearer is refused. |
| RR-04 to RR-06 One 404 | Shown to admins, setting off, no key, unknown model, a model with no connection and the cases of RR-02 all give the same status and the same bytes; no key is read and nothing is fetched. |
| RR-07 Request | Not exactly one model and one project, an over-long or control-character model, or a body gives 400. |
| RR-08 Methods | Only GET. |
| RR-09 No reading | The provider giving no reading gives 503 with one fixed message; no key or provider text in the answer or the log. |
| RR-10 One window | A run and an admin share one window per connection: one fetch for both routes, also with both racing in threads; a failed fetch counts toward the window. |
| RR-11 key_id | 16 hex characters; stable for a connection, equal for two models on it, different across connections, not a plain hash of the id, and different under another server secret. |
| RR-12 Nothing named | No connection name, address, id, path or key in an answer or the log. |
| RR-13 Changed setting | A changed setting is read afresh. |
| RR-14 Outage | While the gateway is down every model the account is not offered, whatever its setting, gives the same answer. |
| CR-01 to CR-07 The command line | A good answer gives `RunReading` with `Decimal` money; a refusal, an outage, a transport error, a malformed, non-finite, negative or float value, a missing or extra field or a bad session gives None and never raises; no float in the module; nothing imports it yet. |
