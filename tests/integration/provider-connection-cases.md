# Provider connection cases

ADR 035 section 2 and 3, task 017-03. Tests are in
`test_provider_connections.py`.

| Case | Expected result |
| --- | --- |
| PC-01 One connection, many models | Each model has its own gateway resource with the connection's address and key file, the provider name (with `/` and `:`) and an approval; no second key file. |
| PC-02 OpenAI and Anthropic kinds | The existing provider is used with the connection's address as `baseUrl`. |
| PC-03 Keyed address | Only a clean `https://` address; `http://`, user and password, query, fragment, spaces, braces and other schemes are refused and no key file is written. |
| PC-04 Keyless address | `http://` only for an enabled runner address; the model has no key and is recorded as local. |
| PC-05 Trailing slash | Not stored. |
| PC-06 Customer-run gateway | A keyed connection, and a model on one, are refused before any write; a keyless connection works. |
| PC-07 Model id | A slug only; others are refused before the gateway. |
| PC-08 Provider model name | Plain printable text up to 256 characters, no braces. |
| PC-09 Duplicates | A provider model is added once per connection; a taken id is refused. |
| PC-10 Removal | A connection used by a model is refused (409); removing a model keeps the key; after the last model the connection and key go. |
| PC-11 Key of a model | A model on a connection cannot replace or drop its key on its own. |
| PC-12 Rotation | New key tested, every model points at it in one request, approvals re-pinned, old file deleted, check model gone. |
| PC-13 Failed rotation | Nothing changes: old key, definitions and records stay. |
| PC-14 Address of a keyed connection | Refused unless the key is entered again; the new address is checked. |
| PC-15 Address of a keyless connection | Republishes every model; empty or unknown fields are refused. |
| PC-16 No key leaks | No key in any response, log, audit record or gateway write. |
| PC-17 Audit | Add, change and remove write settings records naming no key. |
| PC-18 Price | Own rates, then the list, then "no list price"; own rates win with no list. |
| PC-19 Keyless price | A keyless model with rates is priced; without, local. |
| PC-20 Rates | Dated, sourced, input and output together, four decimals, no braces. |
| PC-21 Constraint | The database refuses a connection model that is cloud without a shared key, local with one, or incomplete. |
| PC-22 Key with models | A key is not added to a keyless connection that has models (409), and cannot be removed from a keyed one. |
| PC-23 Key on an empty connection | Needs `test_model`; the key is tested on a temporary model before it is kept. |
| PC-24 Failed test on an empty connection | Old key stays; no test model means no key change. |
| PC-25 Provider kind | A connection model reports its connection kind to the prompt-caching route. |
| PC-26 HTTP access | Admin only; changes need the action header and a trusted origin, DELETE included. |
| PC-27 Slug and provider name | A provider name with `/` and `:` is shown; routes carry the slug id. |
| PC-28 Model added during a key change | The model is not approved against the old key: it is undone with "Nothing was saved". |
| PC-29 Key change during a model add | The change is undone and every model keeps the old key file. |
| PC-30 Reasoning model | A one-token check that ends with `length` and no content (a model that must reason first) counts as an answer; an empty reply that ended any other way, or has no message, does not, and nothing is saved. |
| PC-31 Refused key | Add a model on a connection whose key the provider refuses with 401 or 403. | 503 “[Connection] refused the key (status 401).” or 403, then “Nothing was saved.”; no provider text, no gateway entry, no change in the key files. |
