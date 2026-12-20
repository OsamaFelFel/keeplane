# Developer usage

The Django `usage` app keeps each developer's own token usage per model, so the
CLI can show today's and this month's totals and an estimated cost (Spec 009
ST31, ADR 029). Open Source has the whole feature; Enterprise adds nothing.

```mermaid
flowchart LR
  Runtime[Coding runtime] -->|model calls| Relay[CLI usage relay<br/>127.0.0.1, one turn]
  Relay -->|the same calls, grant swapped in| Gateway[Gateway]
  Gateway -->|answers with usage| Relay
  Relay -->|counts per model| CLI[Developer CLI]
  CLI -->|POST /api/runtime/usage<br/>one report per model per turn| Auth[Sign-in token<br/>sent as a bearer]
  Auth --> Check[Project access and<br/>models eligible for the project]
  Check --> Caps[Caps]
  Caps --> Totals[(Hourly totals per<br/>developer and model)]
  CLI -->|GET /api/runtime/usage?tz=Area/City| Auth
  Auth --> Read[Signed-in developer's totals<br/>for today and this month]
  Read --> Totals
  Read --> Cost[Estimated cost:<br/>tokens times list price]
  Add[Admin adds a model] -->|provider and provider model name| Approvals[(Model approvals)]
  Cost --> Approvals
  Cost --> Prices[[list-prices.json<br/>shipped with Keeplane]]
  Retention[Delete totals older than<br/>the previous month] --> Totals
```

## Where the numbers come from

Token counts exist only in the model's answer, which passes through the gateway
to the developer's coding runtime. The control plane approves a request before
it is sent and never sees the answer. So `keeplane code` puts a relay on
`127.0.0.1` between the runtime and the gateway for each turn: the runtime's
only provider address is the relay, which sends each request on unchanged
(swapping the runtime's one-turn token for the turn's grant, which the runtime
never holds), and reads the `usage` object of each answer (the last
event of a stream, or the whole answer) as it passes it back. This counts
every model call, including the turn's last answer and subagents' calls, which
the runtime itself doesn't print. A call whose answer has no `usage` counts in
`requests_without_usage`. After each turn the CLI sends one report per model
it used (see [`keeplane usage`](../guide/cli-usage.md)); a build reports after each
request. The CLI writes each request to a local journal when it is sent and when it is
answered, and the next signed-in command reports what a stopped process left behind.
Each report carries a `report_id` and the server adds a report with an ID it has
already had only once. A report that can't be sent stays in the journal for the next
command, so usage is rarely lost; it can still undercount, and is never billing
evidence.

## Recording a report

`POST /api/runtime/usage` takes the fields below and, optionally, `report_id` (a UUID).
The server keeps the IDs it has seen for each developer (the `SeenReport` table: the ID
and the time, nothing else, deleted with the totals' retention); a report whose ID was
already seen answers 204 and adds nothing. A report with no ID is always added.

```json
{"project_id": "…", "model": "coder", "input_tokens": 1200,
 "cache_write_tokens": 100, "cache_read_tokens": 700,
 "output_tokens": 300, "requests": 3, "requests_without_usage": 0,
 "requests_without_kinds": 1}
```

`input_tokens` is all input; the two cache counts are parts of it, and the rest
is new input (ADR 031). `requests_without_kinds` counts the calls whose answer's
parts were larger than the whole, so all their input was counted as new. The
three may be left out, as an older CLI does: the report is then stored as all new
input. A report whose cache write and read together exceed `input_tokens` is
refused (400), and each count is capped like `input_tokens`.

The server:

1. takes the developer from a Keeplane sign-in token sent as a bearer
   (`Authorization: Bearer`), checked the same way as for the model catalog.
   Cookies, account IDs or role headers never authenticate, and any other field in the report, such as an account ID, a
   prompt or a path, is ignored and never stored;
2. checks that the developer may use the project and that the model is
   currently eligible for it, using the same project access and model policy as
   `GET /api/runtime/projects/{id}/models`. Otherwise it answers 403; if the
   policy can't be read, 503. While the gateway's model list or definitions
   can't be read, Keeplane's own data decides instead (`recordable_model_ids`):
   the model must have an approval with a saved gateway definition and be
   allowed for the project's data class, read under the same lock and on the
   primary database. Only the comparison with the gateway's current definition
   is left out, because it can't be made; it guards sending a request, and a
   report sends nothing. A model only in the gateway, never set up, or not
   allowed for the project is still refused, and a database or other policy
   failure is still 503. So a task that ran before the gateway went down is
   still counted;
3. caps the numbers: at most 10,000 requests per report, requests without
   tokens at most the request count, and at most 10 million input and 10
   million output tokens per request that reported tokens. No hourly total grows
   past 10^15;
4. adds the report to the developer's total for that model and the current UTC
   hour, in one transaction. Two app copies adding to the same hour at once
   both count: a lost race to create the row adds to the winner's row.

A request whose answer reported no tokens counts as a request and in
`requests_without_usage`; its tokens are never guessed. The CLI can then say a
model's totals may be low.

A total holds only the account, the model ID, the hour and seven counts. It keeps
no prompts, answers, project, repository path or time of a single request.
Removing an account removes its totals.

## Reading usage

`GET /api/runtime/usage?tz=Europe/Berlin` returns only the signed-in
developer's totals, per model, for today and this month in that time zone. With
no `tz`, UTC is used. An unknown zone, or any other query parameter, is refused
with 400: there is no parameter for another developer, and no admin route reads
these totals (D191).

```json
{"time_zone": "Europe/Berlin", "today": "2026-11-09", "month": "2026-11",
 "price_list": {"date": "2026-11-09", "currency": "USD"},
 "models": [{"model": "coder", "cost_status": "estimate",
   "today": {"input_tokens": 2000, "cache_write_tokens": 300,
             "cache_read_tokens": 1200, "output_tokens": 500, "requests": 7,
             "requests_without_usage": 1, "estimated_cost": "0.003500",
             "cost_partial": false},
   "this_month": {"input_tokens": 9000, "cache_write_tokens": 0,
                  "cache_read_tokens": 0, "output_tokens": 2100, "requests": 31,
                  "requests_without_usage": 1, "estimated_cost": "0.015300",
                  "cost_partial": false}}]}
```

The three kind fields (`cache_write_tokens`, `cache_read_tokens` and
`requests_without_kinds`) are in each period only when the request carries the
header `Keeplane-Usage-Kinds: 1`, which the current CLI always sends. An older CLI
refuses an answer with fields it doesn't know, so without the header the server
answers exactly as before. An older server ignores the header, and the current
CLI reads its answer as all new input.

A report also carries `requests_cache_unreported` (ADR 034 section 3): the calls
whose answer had token counts but no cache field. They count all their input as
new input, and a field of 0 is a report, not a miss. The hourly total keeps the
count in a column that is null for hours recorded before it existed, which read
as "not recorded"; a report without it (an older CLI) leaves the hour as it is,
and a report with it adds to it. It and `cache_read_not_priced` (a period's cache
reads with no cache rate in the price list, so priced at the input rate and with
no saving worked out) are in each period only when the request carries
`Keeplane-Usage-Cache-Reports: 1`; the count is `null` where nothing was recorded.

A turn that timed out is reported like any other, with `timed_out_turns` 1 (task
013-22): the hourly total keeps that count beside the tokens, which add up as
usual. It is in each period only when the request carries
`Keeplane-Usage-Timeouts: 1`, for the same reason as the kind fields.

Models are listed by ID and only if used this month. Each model's cost is
described under [estimated cost](#estimated-cost).

Totals are hourly, so a day or a month starts at the UTC hour nearest local
midnight, at most 30 minutes away. In a zone with a 45-minute offset the
nearest hour is clear: in Nepal (UTC+5:45) the day starts at 18:00 UTC, 15
minutes before midnight. In a zone with a half-hour offset (India, Newfoundland,
parts of Australia) both hours are 30 minutes away and the earlier one is used:
in India (UTC+5:30) the day starts at 18:00 UTC, so the last half hour before
midnight counts in the next day. Usage in that boundary hour shows in whichever
day is "today" when it is read.

## Savings counters (task 015-08, ADR 034 section 10)

A report may also carry, per model, the `provider_kind` and `trim_mode` (`cache` or
`trim`, only when trimming was allowed) of the turn and optional
counts: `trimmed_chars`, `trimmed_results` (from the relay), `recalls`,
`tool_cache_hits`, `tool_cache_misses` (from the turn's tool server, sent once with
the model that made most requests), and `stored_answer_hits`,
`saved_input_tokens`, `saved_output_tokens` (stored answers). Each is a whole number
capped like the others, left out when the turn did not count it, and is a nullable
column of the hourly total: an hour with no report that had it reads as "not
recorded", never 0. The provider kind is one of four fixed words and the latest
report's is kept. An older server ignores all of them.

With `Keeplane-Usage-Savings: 1` the answer has a `savings` list: one entry per
provider kind and model, each with `today` and `this_month`, and in them the layers
`provider_cache`, `trimming`, `recall`, `tool_result_cache`, `stored_answers` and
`knowledge_layers`. A layer has `used`, `tokens_saved`, `cost_saved` (a string in US
dollars, or null) and a `status`: `priced`, `estimate`, `not_priced`,
`not_reported`, `not_recorded`, `not_measured` or `none`; and `cost_partial`, true when some of the usage came before the model's provider was recorded and is left out of the cost (the same cut-off as the model's own cost). A count of stored answers with no saved tokens recorded is `not_recorded`. A turn answered wholly from stored answers has no request: the server accepts a report with `requests` 0 only when `stored_answer_hits` is above 0. Cost is worked out when read,
from the shipped price list (provider cache: cache-read tokens times the input rate
minus the cache-read rate; trimming: characters / 4 times the input rate, an
estimate; stored answers: saved tokens at the input and output rates). Where a rate
is missing the cost is null.

## Retention

Totals older than the previous calendar month are deleted on every report and
every read. The zone furthest behind UTC (UTC-12) is the last to leave a month,
so the cut-off takes the current month there, steps back one month, and uses
that month's start at UTC+14, the zone furthest ahead. The previous month stays
whole for every developer: at 1 December 03:00 UTC it is still November in New
York, so all of October is kept. Nobody
can change this, and there is no "last month" view.

## Estimated cost

Cost is worked out when usage is read, never stored: tokens times the list price
of the provider's model, in US dollars. It is an estimate. Discounts, negotiated
prices and batch, regional or fast-mode prices are never applied; reasoning
tokens count as ordinary output tokens. Input is priced by kind (ADR 031):
new input at the input price, cache write at the row's cache write rate, cache
read at its cache read rate, and output at the output price. A row without cache
rates prices both cache kinds at its input price. `input_tokens` holds all
input, so new input is `input_tokens` less the two cache counts.
Requests that reported no tokens add nothing.

**Which models are priced.** When an admin adds a model, Keeplane records where
it runs on its approval:

- a model from a local runner (any local source) is recorded as `local`;
- a cloud model is recorded as `cloud` with its provider (`openai` or
  `anthropic`) and the provider's own model name, the upstream model ID the
  admin entered.

Each model in the answer has a `cost_status`:

| `cost_status` | When | `estimated_cost` |
| --- | --- | --- |
| `estimate` | A cloud model whose provider and model name exactly match a row in the price list. | A decimal string in US dollars, to a millionth of a dollar, rounded half up. |
| `local` | A model Keeplane added from a local runner. It is never priced, whatever its name. | `null` |
| `no_list_price` | A cloud model with no matching row, a model whose provider Keeplane didn't record (set up before Keeplane recorded it, or registered directly in the gateway), or a model whose approval has since been removed. | `null` |

Matching is exact on the recorded provider and model name: no letter-case
folding, prefixes or aliases.

Usage counted before the provider was recorded is never priced. A total covers
its whole UTC hour, so the hour the model was added in may also hold an earlier
model's tokens under the same name. When Keeplane records the provider it also
records, on the approval (`origin_hour_priced`), whether any developer's total
already holds that model name in that UTC hour:

- **None does** (a new name, the usual case): pricing starts with that hour,
  so a model used right after it is added is priced from its first request.
- **One does** (a reused name): pricing starts with the next full UTC hour, or
  that same hour if the provider was recorded exactly on the hour. If a
  removed local model's name is reused for a cloud model, none of the local
  model's tokens are priced, even ones from earlier in the same hour. The
  cloud model's own tokens in that first part-hour are left out too, so the
  estimate can be low.

The check and the reports are ordered, so a report lands either before the
provider is recorded (and the check sees it) or after (and it is the new
model's own usage). Adding a report takes a shared lock on the model name, and
recording the provider takes it exclusively before it reads the time and checks
the totals; on PostgreSQL these are transaction-scoped advisory locks, and on
SQLite every write transaction already runs one at a time. Approvals recorded
before this check existed keep the next-hour rule.

When a period's cost leaves out some of its tokens this way, that period's
`cost_partial` is `true`, so the CLI can say so. It is `false` otherwise, and
always `false` when there is no cost.

Setting a model up again keeps what was recorded while Keeplane still owns the
model. If its gateway definition was replaced outside Keeplane, setting it up
again clears the recorded provider, and the model shows `no_list_price`.

`price_list` names the list's date and currency, for the label the CLI shows
with every cost. If the shipped list can't be read (a release bug), usage still
answers with `price_list: null` and no model priced.

The price list is only as fresh as the installed Keeplane release. In the local
preview, OpenAI and Anthropic models answer from a local mock provider, but they
are still priced as the real provider's model, so DEV-04 can show a cost.

## Updating the price list

The list is
[`components/control-plane/model_registry/prices/list-prices.json`](../../components/control-plane/model_registry/prices/list-prices.json).
It ships with Keeplane; nothing is fetched at runtime and no third-party price
dataset is copied. Maintainers update it by hand:

1. Open each provider's own public pricing page:
   [OpenAI](https://developers.openai.com/api/docs/pricing) (Standard tier) and
   [Anthropic](https://platform.claude.com/docs/en/about-claude/pricing) (base
   input and output tokens).
2. For each row, copy the standard input and output price per million tokens as
   text (for example `"2.50"`), and set `checked` to today's date. Use the exact
   model name the provider's API takes, such as `gpt-4.1-mini` or
   `claude-sonnet-4-6`. Add a separate row for each name the provider documents
   for the same model (for example a dated ID and its alias).
3. Leave a model out if its price depends on the prompt's length (OpenAI's
   long-context flagship models, Claude Haiku 5.5) or if you can't confirm the
   price on the provider's page. It then shows "no list price", which is better
   than a wrong price.
4. Set the list's `date` to the oldest row's `checked` date. The label shows
   this date, so the list never looks fresher than its oldest price.
5. Run `.venv/bin/python -m pytest tests/unit/test_list_prices.py`; the loader
   refuses a list that breaks a rule (sources must be the provider's own https
   pages, one row per provider and model, prices as text with at most four
   decimals).

Each row holds `provider`, `model`, `input_per_million`, `output_per_million`,
`source` (the pricing page) and `checked`. A row may also hold
`cache_write_per_million` and `cache_read_per_million`: copy the provider's
5-minute cache write and cache read prices exactly as published (they are not
always 1.25 and 0.1 times the input price). A row without them prices cached
input at its input price. Adding another provider also needs
Keeplane's cloud add flow to support it.

The [developer usage cases](../../tests/integration/developer-usage-cases.md)
(DU-01 to DU-18, DU-S1 to DU-S6 and DU-C1 to DU-C9), the
[report rules](../../tests/unit/usage-totals-cases.md) and the
[list-price rules](../../tests/unit/list-prices-cases.md) cover this design.
