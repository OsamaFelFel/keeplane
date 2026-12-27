# Writing a cost source

A cost source tells Keeplane what a request or a model costs. Keeplane ships five,
and a package installed beside Keeplane can add more. Like the other
[extensions](server-extensions.md), an added source is trusted code that runs as
the program that loads it: install only packages you trust. With none installed,
nothing changes.

The shipped readers sit behind the interface. The figures Keeplane shows and stores
are the same as before. The command line program's relay and its knowledge builds read
an answer's tokens and the provider's charge through the shipped sources, and the
server's estimate of a model's cost is worked out by the one `estimate` function in
`cost_source.py`; the sources and the estimate call the same code as before.

## The five questions

A source answers one or more of five questions. Each is optional; a source lists
the ones it answers in `answers`, and gives `None` (or `{}` for the charge fields)
for the others.

| # | Method | Question |
| --- | --- | --- |
| 0 | `usage(answer)` | The tokens of one answer: new input, cache write, cache read, output, whether the kinds added up and whether the answer reported a cache count (`Tokens`). |
| 1 | `charge_fields()`, `charge(usage, headers)` | A per-request charge, where the provider gives one, and the fields to add to a request to get it. |
| 2 | `reading(connection)` | The key's or account's own usage at one moment (`Reading`). |
| 3 | `report(connection, start, end)` | The provider's cost report, as `ReportRow` items. |
| 4 | `rates(connection, model, on)` | A price list, as an estimate (`Rates`, in US dollars per million tokens). |

Money is always `Decimal`, never a float. No method may let an exception out; a
source that cannot answer returns `None`.

The shipped sources are `usage-cost-field` (question 1: the provider's own charge, the
`cost` in an answer's `usage` object, and the request field that asks for it,
`usage: {"include": true}`), `standard-usage` (question 0: the one reader of every
known usage shape in the command line program; it reads an answer or stream event's
`usage` or `response.usage`, as the relay does, and not a bare usage object) and `price-list` (question 4: the
shipped price list and the rates registered for a model on a connection, in the
server) and `key-usage-endpoint` (question 2: a connection key's own usage, read from the provider, in the server;
see below) and `report-file` (question 3: a cost report read from a file an admin uploads, in the server; see below).

### `key-usage-endpoint`: the key's own usage

A provider can say what a key has spent: one `GET` on its own address answers a usage
figure and sometimes a limit. This source reads it. It is off for every connection until
an admin turns it on. A run can count it against its total limit (see below).

Turn it on for a connection with a key and an `https://` address (kinds `openai` and
`openai_compatible`, which send the key as `Authorization: Bearer`; `anthropic` sends it
another way and is refused) in the connection's create or change request, in a request of
its own:

```json
{"usage_reading": {"path": "/api/v1/key", "usage_field": "data.usage", "limit_field": "data.limit"}}
```

`null` turns it off. `path` starts with one `/`, then only letters, digits, `.`, `_`, `-`
and `/`, with no `..`, no `//`, no query or fragment, at most 200 characters. Each field is
a dotted path of at most four parts of letters, digits and `_`; `limit_field` is optional.
The setting is stored on the connection and shown in its public form; the audit record says
only "usage reading: on" or "off".

What is sent, and where. Only when a reading is asked for (`GET /api/usage/reading?connection=<id or name>`,
for a signed-in admin, as the connections API), the server starts a small worker and gives it the
key on its standard input only. The worker sends one `GET` to the connection's own scheme,
host and port plus the configured path, over HTTPS with the certificate and the host
name checked. The request holds only the headers `Host`, `Accept: application/json`,
`Accept-Encoding: identity` and `Authorization: Bearer <key>`; the key is in that one
header and nowhere else. It never follows a redirect, uses no proxy (proxy variables are
ignored), reads at most 64 KiB, and waits at most 8 seconds for each network step; the
server stops the worker after 10 seconds in all. Only an answer with status 200 and JSON
counts. From it the worker takes the two numbers and nothing else: each must be a finite,
non-negative JSON number (not a string, a boolean or `NaN`). Any failure gives no reading,
with one fixed reason that holds no text from the provider, and the route answers 503.
The server asks a connection's provider at most once every 5 seconds, counted in each
server process, so with several replicas each one asks on its own: a call inside that
window gets the last answer (with its own `taken_at`). No reading is stored.

The figure covers the whole key, so it also moves with other people's use of the same key,
not only this installation's.

#### Shown to runs

The setting takes one more optional field, `"shown_to"`: `"admins"` (the default, also when
the field is absent) or `"runs"`. Any other value is refused with "Give shown_to as admins or
runs". The audit record then says "usage reading: on, shown to runs".

`"runs"` lets a developer's run (a benchmark or a backtest, signed in with the runtime
bearer) ask for the reading too: `GET /api/runtime/usage/reading?model=<model id>&project_id=<project>`.
Said plainly: anyone who may use a model on that connection can then see what the whole key
has spent and its limit. Use it only for a key kept for measurement.

The route checks the same things as the model list of a project (`GET /api/runtime/projects/{project_id}/models`):
a runtime bearer, a project the account may open, and a model that project is offered. It answers
`{"key_id", "usage_usd", "limit_usd", "taken_at"}` (money as text; `limit_usd` may be `null`).
`key_id` is 16 hex characters made from the connection and its key's fingerprint with a keyed hash of the
server, so two models on one key can be told apart from two keys without naming the connection; it
changes when the connection's key is replaced (a run must not subtract one key's total from another's)
and stays the same when only the address changes; the connection's
name, address and setting are never in the answer. In every other case (no such model, a model
the account is not offered, no connection, no key, the reading off or shown to admins, an
unknown or unopenable project) the answer is one and the same 404, and nothing is fetched and
no key is read. When the provider gave no reading it is a 503 with a fixed message.

The 5-second window above counts per connection across both routes: a run and an admin
asking together make at most one fetch per window in a server process. A failed fetch counts
toward the window.

`keeplane benchmark run` and the knowledge backtest ask for it, through the hidden command
`keeplane benchmark reading --model <id>`, which prints the route's own four fields (after `project_id=<uuid>` when it had to record the folder's project, which only a run's first ask does; with `--project` it makes the one reading request) and exits 1 when there is no reading, 3 when the server says there is none for the model.
What they do with it is in "The key's own usage" in the benchmark guide and in the backtest guide.
The real-task workflows turn the reading on, shown to runs, for the keyed connection they add
(path: the connection's address path plus `/key`; usage field `data.usage`, limit field
`data.limit`), in a request of its own after the models are added; if that fails the run goes
on without a reading.

What core still does. Which connections ask for the charge is not a source's choice
(today every connection to an OpenAI-compatible provider does). A server that answers
400 to the field is sent the request again without it, and the field is left out for
that server and model for the rest of the process. A source gives the fields to add;
today only `usage` may be added, so a source cannot ask for a field that changes the
request itself.

A turn uses only the shipped sources, loaded through the same loader without reading
the entry-point group: no installed package is imported or consulted while a turn
runs, and nothing is printed, until a connection names its sources (a later step).
Installed sources are still found by the loader and the kit. The shipped sources are
looked up once per process; if that lookup fails or a source fails on an answer, the
built-in reading is used for it and the turn goes on.

## Uploading a cost report

Question 3, the provider's own cost report, has one shipped source, `report-file`. An
admin gives Keeplane a report as a file; Keeplane reads it and keeps its figures per
connection and day. Nothing is sent to a provider.

`POST /api/cost/reports` (an admin, from Keeplane's admin UI) takes
`{"connection": "<id>", "text": "<the file's text>"}`; the browser reads the file. Keeplane's
own CSV shape is the one it reads. The first line names the columns:

```csv
day,model,cost_usd,input_tokens,output_tokens,requests
2026-12-01,claude-sonnet-4-5,12.50,100000,20000,310
```

- `day`, `model` and `cost_usd` are needed; `input_tokens`, `output_tokens` and `requests`
  are optional. The columns may come in any order. A file with any other column is refused.
- `day` is `YYYY-MM-DD`, a UTC day from 2020-01-01 up to today. `model` is the provider's
  model name as the report writes it (1 to 256 printable characters).
- `cost_usd` is US dollars, a plain decimal below 10 000 000 with at most 8 decimal places:
  no sign, exponent, thousands separator, blank or space around it. Counts are whole numbers or empty, with no space around them. A day with a space around it is refused too.
- A day and model may appear once. A file has at most 2 000 rows. A byte order mark and
  CRLF line ends are fine.

A file that is not read gives 400 `{"error": "The report wasn't read", "reason": "..."}`
and nothing is saved. A reason names a line and a column, never what a cell held.

The answer to an accepted file is `{"days": {"first", "last", "count"}, "models": [...],
"rows": n, "unmatched_models": [...]}`. `unmatched_models` are report models that are not
the provider model of any model on the connection; they are saved all the same.

**The same days again.** For every day in the new file, the connection's earlier rows for
that day are replaced by the file's rows, in one step. Days the file does not hold are not
touched. A file that is refused changes nothing.

**What is kept.** For each connection, day and model: the dollars, the counts if given, the
model's name as the report gives it and the time it arrived. No file name, no file text and
no figure per developer. One audit entry records who uploaded, for which connection, the days
covered and the row count. `GET /api/cost/reports` (an admin) lists each connection with the
days its report covers and when it arrived, or `null` when none has.

**Size.** A file of about 60 KiB of text is the most Keeplane takes; a larger file is refused
with the reason "The file is too large; upload fewer days", and nothing is saved.

A report in another shape (a provider's own export) is read by one more reader function,
chosen by the file's first line; none is built yet.

**Not built yet.** The provider's own export reader (it needs a real downloaded export to
see its columns) and a report key with its daily read.

## The estimate against what confirms it

`GET /api/cost?period=today|this_month|last_month` (an admin) compares, per connection and
provider model, Keeplane's estimate with what confirms it. With no `period`, the answer is for `today`. The comparison is worked out when it is read, in
UTC, from the hourly usage totals and the uploaded report days already stored: no table, no job
and no call to a provider. The totals cover every developer, and the answer holds no developer's
ID, name or figure. A model with no connection (a local model) is not in it.
The [Cost screen](cost-screen.md) shows this comparison.

A row is one connection and one provider model. Keeplane models that share the provider model
of a connection are one row, and `models` names them. For each UTC day, what confirms it is, in
this order:

1. a report row of that connection and provider model with `final` true: its figure, for all of
   the day's requests (`provider_report`);
2. otherwise the charges the provider's answers stated, for only the requests that carried one
   (`provider_answer`);
3. otherwise nothing: the day stays an estimate. A report day that is not final is one of these.

The two are never made into one figure. A row holds `estimate_usd` (every request, priced as a
developer's own usage is: own rates first, then the shipped list, hours before the model's
origin was recorded left out and shown as `estimate_partial`; `no_price` only when no model of the
row has a price at all; a row with a priced model whose usage all lies before its first priced
hour has an estimate of 0 and `estimate_partial`), `confirmed_usd` (the confirmed days and requests only, or `null`),
`confirmed_requests` of `requests`, `estimate_of_confirmed_usd` (the estimate of exactly what is
confirmed), `difference_usd` (confirmed minus that estimate, or `null`) and `differs`: true when
the difference is more than one cent and more than 5% of that estimate. An hourly usage row is
compared only when every request in it carried a charge; the estimate of part of a row is not
stored, so a partly charged row's amount and estimate both stay out of the difference.
`status` is `confirmed_by_answers`, `confirmed_by_report`, `partly_confirmed`, `differs` (it wins
over the others) or `estimate_only`; `confirmed_by` lists `provider_answer` and `provider_report`,
and `report_received_at` is the date the newest report that confirmed a day arrived. A report row
whose model is no model's provider name on the connection is a row of its own with no models and
an estimate of 0; it is never dropped. Money is a decimal string with 8 places.

`connections` lists every connection and is the same for every period: `confirmed_by` is
`uploaded_reports` when the connection has any stored report day, else `answers` when any stored
usage of its models carried a charge (the whole retained window, not the period), else `none`.
`covers` is the first and last day of all its report days and `received_at` the newest arrival.
`price_list_date` is the date of the price list.

When a row has no price (`no_price`), only the days that have usage are left out of the comparison; a final report day on which Keeplane saw no requests is compared with an estimate of $0, as a report line that matches no model is.

All of a model's usage in the period is shown under the connection the model has now, so
moving a model to another connection moves its past usage on this screen. The row's estimate
and the estimate of the confirmed days are rounded at different grains (a period, and a model
and day), so they can differ by less than a millionth of a dollar per model and day.
A model with no recorded provider model is a row of its own with an empty `provider_model`;
no report line is matched to it, so only answers can confirm it.

A report confirms totals, not people: no developer's own usage, in `keeplane usage` or in the
runtime route, changes because a report was uploaded.

**Limits.** Past days are priced with today's price list, not the list of their day. The reasons
a difference exists need each request's numbers and are not given. The daily read of a report
key is not built.

## One estimate

`estimate(rates, tokens)` in `cost_source.py` prices the four kinds of token at their
own rates, adds them in the order new input, cache write, cache read, output, divides
by a million and does not round. Every rate must be a `Decimal`: what a missing cache
rate means, the rounding and the labels belong to the caller. The server's cost of a
listed model (`ListPrice.cost`) uses it, rounded half up to a millionth as before.

## Writing one

Put `cost_source.py` (the file in `components/cli/` and its identical copy in
`components/control-plane/common/`) on your path, or implement its `CostSource`
protocol directly; it imports nothing from the rest of Keeplane. Subclass
`Source`, which answers nothing, and override what you answer:

```python
from datetime import date
from decimal import Decimal

from cost_source import Rates, Source


class Flat(Source):
    id = "flat-rates"                # lower case, digits and hyphens, 2 to 40 characters
    answers = frozenset({4})

    def rates(self, connection, model, on):
        if model != "flat-model":
            return None
        return Rates(Decimal("1"), Decimal("2"), None, None, "my card", date(2026, 1, 1))
```

Register it under the entry-point group `keeplane.cost_sources`. The entry point
loads the source object, or a class or function that returns one:

```toml
[project.entry-points."keeplane.cost_sources"]
flat-rates = "my_package.sources:Flat"
```

## How sources are loaded

The shipped sources go through the same loader as an installed one, so there is
no second path. Sources are used in the order of their entry-point names, the
shipped ones first, at most eight (entry points past the limit are not loaded). The ids `standard-usage`, `usage-cost-field`, `price-list`, `key-usage-endpoint` and `report-file` are reserved on both sides. The answer is kept for the life of the process. A source that fails to load, is not valid
(its id is not valid, it names no question, or it lacks a method for a question
it answers), repeats an id that is taken or reserved, or is over the limit is left out. One
warning names its entry point (made plain and cut to 60 characters) and the reason
in fixed words, never the error's text or class name, and Keeplane carries on. A
source that raises or exits with `SystemExit` is left out; an interrupt is not
swallowed.

## The conformance kit

`tests/support/cost_source_kit.py` holds `check(source, samples)`. Run it in your
own tests, giving, for each question the source answers, argument tuples it can
answer. It fails when:

- the id is not valid or changes between reads;
- a question is answered but has no method, or a method answers a question that is
  not listed;
- an answer is not the interface's shape, or money is not a `Decimal`;
- a question the source does not answer gives anything but `None` (`{}` for the
  charge fields);
- any call, with real or junk arguments, raises, changes what it was given, or gives
  two different answers to one question (a reading may move);
- an answer is not an instance of the interface's own frozen dataclass.

`unique(sources)` checks that ids differ across a set of sources. The shipped
sources run the kit in CI (`tests/unit/test_cost_sources.py`), and so does a
test-only source that lives outside `components/` (`tests/support/sample_cost_ext/`),
which is found only through the entry-point group.

## The cost ledger

When a provider charges for a request, that charge is what the provider says it cost. The price list only gives an estimate. The cost ledger (`cost_ledger.py`) turns a set of requests into one figure for a limit and says what it rests on. It has three bases:

- **charged**: every request has a charge from the provider. The figure is their sum.
- **partly charged**: some requests have a charge and some do not. A request without a charge counts at the larger of two figures: the dearest charge of the same task, and its own estimate if it has one. If its task has no charge at all, it counts at its own estimate. If it has no estimate either, it is counted as unpriced and adds nothing. Nothing is priced at zero without being counted.
- **estimated**: no request has a charge. The figure is the sum of the estimates.

A request that was sent and never answered is treated like any request without a charge. The ledger can also compare the figure with a before and an after reading of the account. The signed difference is the part the figure does not explain.

Sums are exact: the order of the requests never changes a figure. Where only totals are kept, the figure is the larger of the charges and the estimate, and requests with no price are counted as unpriced.

## Estimate and Confirmed

No report shows the ledger's figure. `keeplane usage`, the benchmark report and the knowledge base backtest report show two figures, never one made from both:

- **Estimate**: the tokens at the price list, whose date the report says. It covers every request, including one that was sent and never answered.
- **Confirmed**: the sum of the charges the provider's answers stated, for the requests whose answer stated one, with "([k] of [n] requests)" when not every request did. "not confirmed" and no figure when none did. This is a request confirmed by its answer: the `usage-cost-field` source's reading of the charge. Reported cache use and public prices may help explain a difference; they do not confirm a figure.

In data each is one object, `cost`: `estimate_usd`, `price_list_date`, `confirmed_usd`, `confirmed_by` (`"provider_answer"`), `confirmed_requests` and `requests`, the same in `keeplane usage --json`, the benchmark report and the backtest results. A missing or malformed count gives null, never 0 and never a confirmed amount. A backtest case priced at a stand-in price has `estimate_usd` null and the price the limit used in `limit_stand_in_usd`; a malformed or missing price list date is read as unknown. A cost source that confirms in another way than the provider's answer adds its own value of `confirmed_by`. The keys `cost_of_record_usd` and `cost_basis` of an earlier version are gone, and so are the basis words they carried; reports and results written with them are read as before. Limits still count the larger of the estimate and what the provider states, from the same sums, and no limit, cap, stop or verdict changed.
