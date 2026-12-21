# A connection key's own usage reading

ADR 037 section 3.1, question 2. No provider is contacted: the worker runs against a
local HTTPS stub whose certificate only the worker's own process trusts. Run
`python -m pytest tests/unit/test_key_usage_reading.py tests/integration/test_key_usage_reading_api.py`.
The guide is [`cost-sources.md`](../../docs/guide/cost-sources.md).

| Case | Expected result |
| --- | --- |
| KUR-01 The setting | A path that does not start with one `/`, holds `//`, `..`, a space, a query, a fragment or more than 200 characters, a field path of more than four parts or with other characters, an extra key or a value that is not an object is refused, with plain words; a keyless connection, an `http://` address and a kind that sends its key another way (`anthropic`) are refused. |
| KUR-02 A reading | One GET on the connection's own host and port plus the path, with `Authorization: Bearer` only, gives the usage and the limit as `Decimal`; a limit that is absent, null or not asked for is `None`; `lag_seconds` is `None`. |
| KUR-03 No redirect | A redirect is not followed, and the redirect target receives no request. |
| KUR-04 A bad answer | A status other than 200, an answer over 64 KiB, a body that is not JSON (or has `NaN`), another content type, a missing, nested-missing, negative, boolean, text, null, list or out-of-range number, a slow answer and nothing listening each give no reading and one fixed reason. |
| KUR-05 One host | A path with `//`, `@`, `..`, a query, a fragment or a full address is refused at fetch time with no contact (and again inside the worker); an address that is not `https://`, or holds a user or password, is not used. |
| KUR-06 Missing pieces | No setting, no key function or a key that can not be read gives no reading and no contact. |
| KUR-07 The key stays | The key is in no output, log, repr, `str`, answer, argv or environment of the worker, and is not part of `Connection` equality. |
| KUR-08 The kit | `key-usage-endpoint` passes `tests/support/cost_source_kit.py`. |
| KUR-09 Registered | The server's loader finds it; the id is reserved on both sides. |
| KUR-10 Compatible | `Connection` and `Reading` keep every older call. |
| KUR-13 Add | The setting is stored, shown in the connection's public form, off by default, and audited as "usage reading: on" with no value. |
| KUR-14 Add refused | Each refusal of KUR-01 on add; nothing is saved, no key file is written; the older refusals are unchanged. |
| KUR-15 Change | The setting is turned on, changed and off in a request of its own, audited as on or off; mixed with an address or key change, or on a keyless connection, it is refused. |
| KUR-16 Migration | `0013` applies and reverses and leaves existing rows with no setting. |
| KUR-17 Who may read | A signed-in admin reads; a developer gets 403 and a signed-out caller 401, with no fetch. |
| KUR-18 The answer | `connection`, `usage_usd`, `limit_usd`, `taken_at`, money as text; the connection by id or by name; the key is read from the shared key file. |
| KUR-19 404 | An unknown connection, an unknown name, no `connection` and a connection with no reading give the same answer. |
| KUR-20 503 | A failed reading gives 503 with one fixed message and no key. |
| KUR-21 The window | A second call within five seconds gets the last answer (a failure too), each connection has its own window and a changed setting is read afresh. |
| KUR-22 Nothing stored | A read changes no row. |
