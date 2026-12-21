# Read the allowed model catalog

This experimental endpoint lets a developer client discover the models allowed
for a registered project. An operator supplies a test session credential; browser
PKCE sign-in and credential issuance remain separate work. Use HTTPS, or a
loopback HTTP development installation. Keep the credential out of URLs and logs.

```text
GET /api/runtime/projects/{project_id}/models
Authorization: Bearer <opaque session credential>
```

A successful response contains a canonical project UUID and sorted model IDs:

```json
{"project_id":"00000000-0000-0000-0000-000000000001","models":[{"id":"coder"}]}
```

An empty list means no currently set-up model is eligible. The server resolves
the stored project class and current gateway definitions on every read. Classes
off or a project without a class permits every currently set-up model.

Open Source runs as one organization: active accounts can use its registered
projects. Previous usage does not grant access; admin status does not bypass
model restrictions. Cookies and client user, role or class claims are ignored.

| Status | Meaning |
| --- | --- |
| 200 | Current catalog, including an empty list |
| 401 | Missing, invalid, expired or revoked session; sign in again |
| 403 | Project context is unknown or unavailable |
| 503 | Current identity, gateway or policy cannot be verified |

When the gateway is the cause, the 503 says so, here and on the task-model,
model-choice and model-alternatives routes:
`{"error": "Keeplane's gateway can't be reached", "code": "gateway_unreachable"}`.
`keeplane code` then says the gateway can't be reached, not that Keeplane is
unavailable.

`GET /api/runtime/projects/{project_id}/prompt-caching?model_id=ID` answers
`{"project_id": "...", "model_id": "ID", "prompt_caching": true}` for the
signed-in developer's project and the model a turn uses, with the same 401, 403
and 503 meanings (400 without exactly one model). It is true only for a model on
the Anthropic provider, and false when data classes are on and the project's
class turned provider prompt caching off. With the request header
`Keeplane-Provider-Kind: 1` the answer also has `provider_kind`: `anthropic`,
`openai`, `openai_compatible` (a custom model served through an OpenAI-compatible
route) or `other`, taken from the model's gateway provider (an older CLI does not
send the header, so it never meets the field). An older server has no such route,
and `keeplane code` then adds no cache markers; a server that does not say the
kind, or a kind the CLI does not know, means `other`. With the header
`Keeplane-Context-Window: 1` the answer also has `context_window`, the model's
context window in tokens from the model catalog, or `null` when it is not known (the
CLI then uses 128,000). Trimming uses it; see [caching switches](cli-caching.md#provider-kinds).

`GET /api/runtime/projects/{project_id}/caching-settings` answers
`{"project_id": "...", "ceilings": {"provider_caching": true, "stored_answers": false}, "organisation": null}`
with the same 401, 403 and 503 meanings. The ceilings follow the project's data
class (a project with no class, or data classes turned off, allows both), and
`organisation` is null unless a settings layer is installed. An older server has
no such route: `keeplane code` then decides provider caching as before (by the
prompt-caching answer above) and does not allow stored answers. See
[caching switches](cli-caching.md).

`GET /api/runtime/usage/reading?model=ID&project_id=PROJECT` answers the usage reading of the
key behind a model, only when an admin set that connection's reading to be shown to runs; it
is a 404 (one and the same body) in every other case, and nothing is fetched. See
[cost sources](cost-sources.md#shown-to-runs).

Responses are not cached. The credential currently resolves through Django's
database session support. No provider key is returned, and this endpoint sends
no model traffic. Final gateway enforcement remains separate work.

```mermaid
flowchart LR
  Client[Developer client] --> Session[Current Django session]
  Session --> Access[Organization project access]
  Access --> Policy[Stored class and current model setup]
  Policy --> Catalog[Allowed model IDs]
```

Header authentication follows [DRF's custom authentication contract](https://www.django-rest-framework.org/api-guide/authentication/#custom-authentication).
[Isolated HTTP cases](../../tests/integration/runtime-catalog-cases.md) cover
revocation, class restrictions, unknown contexts and outages.

## Read the signed-in account

Send `GET /api/runtime/session` with the Bearer credential. Success returns 200,
not cached, with `id`, `username`, `role` and `gateway_url`: the gateway address
for coding, ending in `/v1`, that the installer set in
`KEEPLANE_GATEWAY_PUBLIC_URL`, or `null` when it isn't set. The address never
comes from the request's headers. Cookies, a missing or invalid credential, or
a signed-out one return 401. [Cases](../../tests/integration/runtime-gateway-address-cases.md).

## Revoke a test session

Send `DELETE /api/runtime/session` with the same Bearer credential and an empty
body. Success returns 204. Reusing that credential returns 401; other sessions
remain valid. The route accepts no account ID and never authenticates cookies.
It needs no CSRF cookie because authorization comes only from the explicit
header. Browser sign-in, account changes and browser sign-out keep their normal
[Django CSRF protection](https://docs.djangoproject.com/en/5.2/ref/csrf/).

## Register first use

Send `POST /api/runtime/projects` with the Bearer credential and JSON containing
exactly `project_id` (an explicit UUID) and `name` (1–120 printable characters).
Success returns 200 with the canonical `project_id` and server-preserved name.
Repeated use records the current account without renaming the project or changing
its class. Invalid bodies or extra fields return 400; unavailable storage returns
503. The account always comes from the session, never the body.

This records use before onboarding. It does not infer Git identity, write repo
files, assign a class or grant access. The developer client supplies the project
context explicitly; repository/content provenance remains outside this check.

## Report and read your own usage

After each turn a developer client sends one usage report per model it used:

```text
POST /api/runtime/usage
Authorization: Bearer <credential>

{"project_id":"…","model":"coder","input_tokens":1200,"cache_write_tokens":100,"cache_read_tokens":700,"output_tokens":300,"requests":3,"requests_without_usage":0}
```

`input_tokens` is all input; `cache_write_tokens`, `cache_read_tokens` and
`requests_without_kinds` may be left out (an older CLI), and then all of it is
new input. Success returns 204. A report whose cache write and read together
exceed `input_tokens` returns 400.
The account comes from the credential; any other field,
such as an account ID, prompt or path, is ignored and never stored. A model that
isn't eligible for the project, or a project you can't use, returns 403; counts
that aren't whole numbers of 0 or more, or zero requests (a report that has
stored answers is the exception, see the
[savings counters](../architecture/developer-usage.md#savings-counters-task-015-08-adr-034-section-10)),
return 400; an
unavailable model policy returns 503. While the gateway is down, Keeplane's own
model setup and project classes decide, so usage is still recorded. Large
numbers are capped.

Read your totals for today and this month in your own time zone:

```text
GET /api/runtime/usage?tz=Europe/Berlin
Authorization: Bearer <credential>
```

The answer lists each model you used this month with `input_tokens`,
`cache_write_tokens`, `cache_read_tokens`, `output_tokens`, `requests`, `requests_without_usage` and `estimated_cost` for
`today` and `this_month`, plus the model's `cost_status`:

- `estimate`: a cloud model with a list price; `estimated_cost` is in US
  dollars, such as `"0.012345"`;
- `local`: a model from a local runner, never priced; `estimated_cost` is
  `null`;
- `no_list_price`: a cloud model Keeplane has no list price for, or one whose
  provider it didn't record; `estimated_cost` is `null`.

`cost_partial` is `true` for a period whose cost leaves out tokens counted
before Keeplane recorded the model's provider (including the rest of the hour
it was added in, when the model's name already had usage in that hour);
otherwise `false`. A model whose name had no usage yet is priced from the hour
it was added.

`cache_write_tokens` and `cache_read_tokens` are parts of `input_tokens`. The
answer holds them and `requests_without_kinds` only when the request carries the
header `Keeplane-Usage-Kinds: 1`; an older server leaves them out. Costs are
priced by kind, with cached input at its own rate.

A report may also carry `timed_out_turns` (0 or 1; left out means 0), set to 1
when the turn hit its time limit; its tokens count like any turn's. The answer
holds `timed_out_turns` in each period only when the request carries the header
`Keeplane-Usage-Timeouts: 1`; an older server leaves it out.

`price_list` gives the shipped price list's `date` and `currency` (`USD`). Costs
are estimates from each provider's public list price; discounts and negotiated
prices are never applied.

Without `tz` it uses UTC. Totals are hourly, so a day or month starts at the
UTC hour nearest your local midnight, at most 30 minutes away. A
storage failure returns 503. An unknown zone or any other parameter
returns 400. You only ever see your own usage; admins have no route to read it.
Totals older than the previous calendar month are deleted. Usage can undercount
when a report is lost and is never billing evidence. See
[developer usage](../architecture/developer-usage.md) for the details.
