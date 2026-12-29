# See your own usage

`keeplane usage` shows the tokens you used with each model, today and this
month, and what it cost: an **Estimate**, with the **Confirmed** figure beside it where
the provider gave one (Spec 009 ST31, Spec 020). It shows only your own usage:
there is no option for another developer, and admins have no way to read it
either.

```sh
keeplane usage
```

```text
Your usage for today, 9 November 2026, and this month, November 2026.

Model  Period      Input tokens  Output tokens  New input  Cache write  Cache read  Estimate  Confirmed
cloud  Today              2,000            500        500          300       1,200  $0.0035   not confirmed
       This month     1,250,000        210,000    300,000       50,000     900,000  $4.57     not confirmed
local  Today              1,200            300      1,200            0           0  —         —
       This month         1,200            300      1,200            0           0  —         —

Estimate: your tokens at the price list of 3 November 2026. Confirmed: the provider's own charge, where it gives one.

cloud: 3 requests didn't report tokens, so its totals may be low.
```

Each model you used this month has two rows. Input tokens are all your input.
The next three columns split it: new input, input stored for reuse by the
provider (cache write) and input read again from the provider's cache (cache
read). They add up to Input tokens. Output tokens include reasoning. Usage
recorded by an older CLI has no split and shows as all new input, and so does
a model call whose answer gave parts larger than the whole.

**Estimate and Confirmed.** Every cost Keeplane shows is an **Estimate**: your tokens at the
price list whose date the line under the table gives. It always covers every request,
including one that was sent and never answered. **Confirmed** is the provider's own charge,
where the provider's answer states one. It holds a figure only for the requests whose answer
stated the charge: the sum of those charges, with "([k] of [n] requests)" when not every
request carried one, and "not confirmed" with no figure when none did. The two figures are
never made into one: the Confirmed amount covers only the confirmed requests, the Estimate
all of them. A model with no price shows no Estimate ("—" for a local model, "no list price"
otherwise). The sums the server keeps are the same as before; only their names and the layout
changed.

## As JSON

`keeplane usage --json` prints the same answer as JSON, for scripts, instead of
the table. Every period holds `input_tokens` (all input), `cache_write_tokens`,
`cache_read_tokens`, `output_tokens`, `requests`, `requests_without_usage`,
`requests_without_kinds`, `requests_cache_unreported`, `cache_read_not_priced`,
`timed_out_turns`, `estimated_cost` and `cost_partial`; new input is
`input_tokens` less the two cache counts. A server that is older than this gives
0 for the three kind fields, and the top-level `kinds_reported` is then `false`
(it is `true` when the server gave them, and `false` when you have no models).

```sh
keeplane usage --json
```

`requests_cache_unreported` counts the requests whose answer had token counts
but no cache field at all, because the provider or server in front of the model
does not report its cache. Their input is counted as new input, so the cache
read you see for such a model is **not reported**, not zero. A field of 0 counts
as reported. It is `null` where it was not recorded: usage from before Keeplane
counted it, or from an older server or CLI. A period that mixes recorded and
unrecorded hours counts only the recorded ones.

`cache_read_not_priced` is `true` for a period with cache reads whose model has
no cache rate in the price list: those tokens are priced at the input rate, and
no saving is worked out for them. In the table, the Provider cache row
under Savings then says **not priced**.

## Savings by layer, provider and model

Under the usage table, `keeplane usage` shows what each caching layer saved this
month, for each provider and model (task 015-08). `--json` has the same, for today
and this month, as `savings`.

```text
Savings this month, by provider and model.

Provider   Model   Layer                      Used  Tokens saved  Cost saved
anthropic  cloud   Provider cache               40       900,000  $0.81
                   Trimming                     12        25,000  $0.025 (estimate)
                   Recall                        3             —  not measured
                   Tool-result cache  7 (2 misses)             —  not measured
                   Stored answers                —             —  not recorded
                   Knowledge layers              —             —  not reported
openai     local   Provider cache                5           300  not priced
```

- **Provider cache**: the tokens read from the provider's cache, saved at the
  difference between the input price and the cache-read price. **Used** is the
  number of requests whose answer carried a cache report (even a report of zero),
  counted only over the hours that recorded it. A model whose price row has no
  cache-read rate shows **not priced**: the tokens count, the cost is never
  guessed. A provider that sends no cache field in its answers shows **not
  reported**.
- **Trimming**: the characters the relay trimmed from old tool output, counted at
  four characters a token, on each request that carried them. Its cost is an
  **estimate** at the input price, or **not priced** when the model has no price.
- **Recall** and **Tool-result cache**: how often they were used (and, for the
  cache, missed). A count is not tokens saved, so the cost shows **not measured**.
- **Stored answers** (CI): the usage a replayed answer first cost, priced at the
  model's input and output prices. Replays with no saved tokens recorded show
  **not recorded**, not a saving of 0.
- **Knowledge layers**: **not reported**, because the CLI does not count their
  calls yet.
- **not recorded** is a layer that was used before it was counted, or by a CLI that
  does not report it. It is not the same as none. The provider is the kind the
  server named for the model (`anthropic`, `openai`, `openai_compatible` or
  `other`), or "not recorded" for usage from before it was kept.

Known limits:

- Usage from before Keeplane recorded a model's provider is not priced, as in the
  model's own cost: its tokens count, its cost is left out and `cost_partial` is
  true in `--json`. Totals are hourly, so the hour in which the provider was
  recorded is priced only when no earlier usage of that model name was in it;
  otherwise pricing starts with the next hour. This applies to every saving that
  has a cost, not only to the model's own.
- A report that has only replayed answers (no model call) is refused with a 400 by
  a server older than this feature, so those counts are lost. The CLI then adds
  the "couldn't record this task's usage" line, as for any report that fails. A
  report that also has model calls is not affected.
- The turn's provider kind is attached to every model the turn used, whichever
  model it came from. Totals are kept for each model and hour, and the latest
  report in an hour sets the kind: a model that changes provider within an hour
  shows all of that hour under the later kind.
- The turn's tool-server counts (recalls, tool-result cache hits and misses) are
  per turn, not per model. They are recorded with the model that made the most
  requests in the turn (the last name in the alphabet when two made the same
  number). The turn's other models get no tool count from it. Trimming counts and
  stored-answer counts are per model.
- A month can mix hours recorded before and after the cache counts and savings
  counters were added. Totals and **Tokens saved** cover the whole month. **Used**
  for the provider cache counts only the hours that recorded it, so it can be lower
  than the requests of the month, and shows **—** when no hour did. A layer
  that no hour recorded shows **not recorded**, never 0. Hours recorded before a
  counter existed add nothing to that counter, so a month's count can be low.
- The mode trimming ran in (`cache` or `trim`) is sent with each model's report and
  kept for the hour, the latest report's, like the provider kind. It is left out when
  trimming was off. `keeplane usage` does not show it yet.
- A layer that was on and did nothing is a recorded 0, not "not recorded". When
  trimming is on and nothing was trimmed, the report says 0 used and 0 saved. The
  tool server's counts are recorded the same way whenever it ran. Stored answers
  count 0 hits when they were on and nothing repeated. This holds only for a turn
  that finished: a turn that timed out or was interrupted sends its model-call
  counts but none of these zeros and no tool-server counts, so those layers show
  **not recorded** for it.
- Trimming is counted on each request that carried a trimmed result, so a long turn
  counts the same trimmed output once per step, as ADR 034 says; it is an estimate
  of tokens, not of what the provider billed.

## What the cost means

- **A dollar amount** is an estimate: your tokens times the provider's public
  list price, from the price list shipped with your Keeplane server. The line
  under the table names that list's date. Discounts and negotiated prices are
  never applied. New input is priced at the input price, cache write and
  cache read at their own rates (the provider's published 5-minute cache write
  and cache read prices), and output at the output price; reasoning tokens
  are priced as output. A model whose price row has no cache rates prices cached
  input at its input price, and its saving is **not priced** (never guessed).
  It is never a bill. Amounts under $1 show to the millionth of a
  dollar; from $1 they are rounded to the cent.
- **—** is a model your admin added from a local runner, or one on a connection with no key that has no rates of its own. It has no cost.
- **no list price** is a cloud model Keeplane has no price for. Its tokens
  still show.

A cloud model is priced from the moment your admin adds it. When some of a
model's tokens couldn't be priced (for example a name reused for a new model,
whose tokens earlier that hour may belong to the old one), a line says so:

```text
cloud: some of its tokens couldn't be priced, so its cost may be low.
```

## The provider's own charge

Some providers put their own charge for each request in the answer. OpenRouter's
OpenAI-style answers carry it as `usage.cost`, in US dollars (in a streamed answer, in the
last chunk that has usage). When the answers carry it, Keeplane keeps it beside its own
figure and shows it in the **Confirmed** column. It is the provider's own figure; Keeplane's
cost is an Estimate. A provider that states no charge, an Anthropic connection for example,
leaves Confirmed at "not confirmed".

- A figure followed by "(3 of 5 requests)" covers only the requests that carried a charge
  (a request with no usage never does). Limits count what the provider stated too, as before.
- The line under the table that names a model appears when every request of a model is
  confirmed and its Confirmed total differs from its Estimate by more than the larger of
  $0.01 and 5%: "cloud: confirmed is $0.50 more than the estimate of the same requests."
  Keeplane keeps sums, not each request's own estimate and charge, so it cannot say which
  requests were charged at another price; it does not guess.
- A charge with no count of the requests that carried it (an answer of an older server)
  is never shown as confirmed, and neither is a count that does not fit the period: the
  Confirmed column says "not confirmed" and the data holds null.
- For an `openai_compatible` connection `keeplane code` asks the provider for the figures:
  `usage: {"include": true}` on every chat request and `stream_options.include_usage` on a
  streamed one. A server that ignores them is fine. A server that answers 400 to
  such a request is sent it once more without the fields, and is not asked again until the
  process ends if that second request works.
- `keeplane usage --json` has, in each period, one object `cost` with the two figures apart:
  `estimate_usd` (a dollar text, or null with no price), `price_list_date` (the date of the
  price list the estimate rests on, or null), `confirmed_usd` (the sum of the confirmed
  charges, or null unless a provider's answer confirmed at least one request),
  `confirmed_by` (`"provider_answer"` beside a confirmed amount, else null),
  `confirmed_requests` (how many requests the amount covers, 0 for none, null when not
  known) and `requests` (how many requests the estimate covers, null when not known). The
  period keeps `provider_charge_usd`, `provider_charge_requests`, `provider_charge_complete`
  and `requests_estimated` as the server gave them. The benchmark report and the backtest
  results use the same `cost` object. An older server needs no change: the CLI works the
  object out from the sums the server already sends, and a server that sends no charge gives
  "not confirmed" and `confirmed_requests` 0.

Every request the relay or `keeplane knowledge build` sends counts, including an answer
Keeplane then refused for its shape and a build request that timed out. A request with no
usage is still counted as one of the requests that did not report tokens. Its tokens are
those of the dearest request so far in the same turn or build for that model, and the line
"N requests with no usage were priced at the dearest request so far (estimated)" says so;
with no earlier request it adds no tokens. Each kind of answer counts like this:

| What happened | Counted |
| --- | --- |
| The answer has usage | One request, with its tokens and, when it has one, its charge. |
| The answer is 2xx but has no usage, or a stream ends before its usage chunk | One request with no usage, priced as above. A cut stream has no charge. |
| The gateway or provider answered 5xx (502, 504 and the like) | One request with no usage, priced as above: the model may have run. |
| A build request that timed out after it was sent | One request with no usage. |
| A request was sent and the process stopped before any answer (killed, crashed, cut off by an outer time limit, or the turn was cancelled while it waited) | One request with no usage, priced as above, found in the journal (see "Every request is written down"). |
| The provider refused with 4xx (401, 403, 429 and the like) | Not counted: the model did not run. |
| Keeplane could not reach the gateway at all | Not counted. |

Only 4xx refusals and a gateway that cannot be reached are not counted. A charge above
$1,000 for one request is not trusted and is read as no charge. For an `openai_compatible`
connection, a 400 to a request that carried the fields Keeplane added is sent once more
without them; the server is left alone afterwards only if that second request works.

## Today and this month

"Today" and "this month" follow your computer's time zone (from `TZ`, or the
system setting). If the CLI can't read it, or your Keeplane server doesn't know
the zone, it uses UTC and says so at the end of the heading:

```text
Your usage for today, 9 November 2026, and this month, November 2026 (UTC).
```

In a zone with a half- or quarter-hour offset, a day starts at the hour
nearest your local midnight.

Totals are kept for this month and last month, then deleted. There is no "last
month" view. If you haven't used a model this month, `keeplane usage` shows
the heading, no table and no estimate label, then:

```text
You haven't used any models this month.
```

## Old tool output and kept tool results

`keeplane code` keeps a long task cheap in two ways. Both are on by default and
work with any model provider. Trimming follows the provider (see below).

- **Trimming.** The relay replaces the text of older tool results with one line:
  `[Keeplane trimmed this tool output (N characters). Call keeplane_recall with id
  "<id>" to see it again.]`. The id is the first 16 hex characters of the SHA-256
  of the text, so the same output always gives the same line. Nothing is trimmed
  in the system prompt, the tool list, your first message or the last 6 tool
  results, and no message is removed or moved. Trimming moves forward in steps of
  8 results, so between two steps the start of the conversation stays the same
  and a provider's prompt cache is still used. Results shorter than the line are
  left alone. If the coding runtime compacts the conversation itself, the trimmed
  start can move back; that costs only a provider cache write, never a wrong answer.

  *When it trims depends on the provider.* Where a provider cache is in use (an
  Anthropic model with prompt caching on, or an OpenAI model), old output is kept
  and the request is sent as it is, because changing the start would make the
  provider write its cache again. Only when the request nears the model's limit
  (more than 0.75 of its context window, counting three characters to a token; 128,000
  tokens when the server doesn't know the window) does the relay trim, most of the old
  output at once, and then move forward in steps of 8 results, or 32 once 32 can be
  trimmed. Otherwise (a custom model, any other provider, or Anthropic with caching
  off) the rule above applies: more than 24,000 characters, in steps of 8. The mode is
  chosen at the start of the turn and recorded in the turn's usage report.
- **Recall.** Before a result is trimmed, its full text is saved on your computer.
  The model asks for it again with `keeplane_recall` and gets it without running
  the tool again. If the output came from a file that has changed since, recall
  says so and the model reads the file again instead of using old text.
- **Kept answers.** Keeplane's own tools `keeplane_read` (a file in the repo, with
  an optional line range) and `keeplane_search` (a literal or regular expression, over the files Git lists:
  tracked files and untracked ones that are not ignored, so an ignored `.env` is never searched),
  and the knowledge tools, keep their answers. An answer is reused only for the same
  commit, the same uncommitted changes and (for knowledge tools) the same index, so
  a changed file, a new commit or a rebuilt index always gives a fresh answer. The
  coding runtime's own read, search and shell tools are not kept. These tools
  start even when the repo has no knowledge base, and offer nothing else in that
  case. They read only files inside the repo's working tree: never a path outside
  it, a link that leads out of it, or Git's own folder.

Where it lives: `$XDG_CACHE_HOME/keeplane/results/<project id>/` (an absolute
`$XDG_CACHE_HOME`, else `~/.cache`; `KEEPLANE_RESULT_CACHE` names the folder
directly). Folders are readable by you only (mode 0700) and files too (0600). An
entry is removed after 7 days without use, and the folder is kept under 256 MiB by
removing the least recently used first. It holds tool output from your repo, so
treat it like the repo. It is never sent to Keeplane or the gateway except as the
model's own conversation, as before. The one exception is a result store that you
installed yourself (see [the coding guide](cli-coding.md#adding-a-result-store-from-an-installed-package)):
it is given the answers of `keeplane_read`, `keeplane_search` and question tools,
never the recalled output.

To turn everything here off, run `keeplane code --no-trim` or set `KEEPLANE_TRIM=0`.
Then the requests are exactly as they were and the extra tools are not offered.
`--trim` is still accepted and changes nothing the default does not already do (it
turns trimming on for one run where the project file or the organisation had chosen
it off, and does not override a level that does not allow it; see
[the caching switches](cli-caching.md#trimming-for-one-run)). The tool server
starts when trimming is on or the tool-result cache is on; with the cache off and
trimming on, it offers only `keeplane_recall`. The relay
counts the trimmed characters and results of each model's requests (and the
tool server counts recalls, kept-answer hits and misses) locally for the turn.

To not keep the answers of read, search and question tools, run `keeplane code
--no-result-cache`. Trimming, where it is on, and recall of trimmed output are not
changed, and the tool server offers recall only. `--no-trim` turns trimming off.

## Where the numbers come from

After each `keeplane code` turn, the CLI sends your Keeplane server one report
per model the turn used: the project, the model, input tokens (all kinds),
cache write and cache read tokens, output tokens, the number of model calls and how many came back without token counts. A report
holds no prompt, answer, file or path, and the server takes the account from
your sign-in, never from the report. `keeplane knowledge build` reports after
each request returns, so a build that stops part way has already recorded what it
spent. Every report also carries a `report_id`, worked out from the journal's random ID, the model and the numbers of the requests the report covers, so it is the same on every resend, and
the server adds a report whose ID it has already had only once (a report with no ID,
from an older CLI, is always added).

### Every request is written down

While a turn or a build runs, the CLI writes each request to a small journal file, once
when the request is sent and once when it is answered. The journal is in a
`usage-journal` folder next to your credential profile (by default
`~/.config/keeplane/usage-journal`): the folder is mode 0700 and each file 0600, both
owned by you, and a link or a file of another owner is refused. A line holds the server
and project and account IDs, the request's number, time and model, the token counts by
kind, whether the answer had usage, the provider's charge, the class of the HTTP status
(2xx, 4xx or 5xx), and report IDs. It never holds a token, a key, a prompt, an answer
or a provider's error text. A turn removes its journal once the server has accepted
its reports. A knowledge build that is interrupted while a request is in flight (an
interrupt, or a reply that ends early) reports that request as one request with no usage,
(priced at the dearest earlier request and counted as estimated when an earlier request
was answered, with no tokens otherwise) in a report of its own, before it removes the journal and ends the way it would have. The journal is removed
only when every request is in a report the server accepted; otherwise it stays and the next
signed-in command sends what is left, once.

If a process is killed, crashes or is cut off before it reports (for example a case
that hits its time limit), its journal stays. The next signed-in command that talks to
the server (`keeplane code`, `keeplane usage`, `keeplane knowledge build`, and so the
benchmark and the backtest, which read `keeplane usage` after each case) first
reports it and removes it, so `keeplane usage` shows every request that was sent. A request is in one report for
ever: a report is written to the journal, with exactly what is sent, before it is sent,
and if it is sent again (the server's answer was lost, or it was down) it is sent again
as that same report with the same ID, never as part of a larger one. This takes at most
5 seconds for each report and 15 seconds in all; what is left stays for the next
command. A
request that was sent and never answered is reported as one request with no usage,
priced at the dearest request of its model and counted as estimated. A journal of
another server or another account is left alone. One more than 30 days old is
removed after sending only the requests no report covers; a report that was written and
never accepted is not sent again that late, because the server may have forgotten its
ID. A count or charge in a journal that can't be used is dropped from that request
(it counts with no usage, or no charge). A turn that is still running keeps its journal
locked, so it is never reported early. If the journal can't be written (for example the
disk is full) the turn carries on and reports at its end, as before.

The counts come from the gateway's own answers. For one turn, `keeplane code`
starts a small relay on `127.0.0.1` and points the coding runtime at it. The
relay sends the runtime's requests on to your gateway with your sign-in in place
of the one-turn token. It may shorten old tool output and ask
for the usage figures, as described above, and add cache marks for the provider.
It passes each answer back and, for your usage, keeps only its token counts, the
provider's charge and the status class. So every model call is counted, including the turn's last
answer and calls made by subagents. See
[Developers' computers](outbound-connections.md#developers-computers).

The relay only sends on requests that carry this turn's own one-turn token (the runtime never holds your Keeplane grant).
Other users and programs on the same computer can reach its port while a turn
runs, but they can't use it: any other request is refused (403), never sent to
the gateway and never counted. The relay stops when the turn ends.

Because the CLI, not the coding tool, now connects to the gateway, it checks
the gateway's HTTPS certificate with the same trust as its calls to your
Keeplane server: `SSL_CERT_FILE` and `SSL_CERT_DIR`, or the system store. See
[developers with a private CA](certificate-operations.md#renew-the-public-https-certificate).

A model call whose answer had no token counts still counts as a call, and its
tokens are never guessed. The table then says the model's totals may be low:

```text
cloud: 3 requests didn't report tokens, so its totals may be low.
```

Recording usage doesn't need the gateway: while it is down, Keeplane checks the
model against its own setup (set up in Keeplane and allowed for the project's
class), so the calls the gateway answered before it went down still count.

If a report can't be sent (the server can't be reached, or your sign-in
expired during the turn), the turn still finishes as usual and `code` adds:

```text
Keeplane couldn't record this task's usage of cloud, so `keeplane usage` may show less than you used.
```

The journal then stays, and the next signed-in command sends the report again with
the same ID, so it is counted once. A turn that stops because your sign-in expired is
not reported at that point; the requests it had already had answered stay in the
journal, and the next command you run after signing in again reports them.

## A turn that times out or is cancelled

A turn that reaches its time limit (`--timeout`, 300 seconds unless you set it)
is stopped, and the model calls it made before then are still counted and
reported, so `keeplane usage` and any spending limit that reads it include
them. The exit status (124) and the message
("Coding turn timed out; review any edits before retrying.") are the same as
before. What the coding tool had written to its output before it was stopped is
printed first, so the partial event stream is not lost.

`keeplane usage` marks the model when it has such turns this month:

```text
cloud: 2 turns timed out; the usage they recorded is included.
```

With `--json`, every period also holds `timed_out_turns` (0 from a server that
doesn't give it). A turn you cancel (Ctrl-C) or that is terminated is reported
the same way, without the mark. If the turn made no model call, nothing is
reported.

## When you're signed out or your sign-in has expired

Like `models`, `keeplane usage` sends nothing when you're signed out:

```text
You're signed out of Keeplane, so nothing was sent. Run `keeplane login` to sign in.
```

When your sign-in has expired it exits 1 with:

```text
Your Keeplane sign-in has expired. Run `keeplane login` to sign in again.
```

An older Keeplane server that doesn't keep usage exits 1 with:

```text
This Keeplane server doesn't show usage yet. Ask your admin to update it.
```

How the server keeps and prices usage is in
[developer usage](../architecture/developer-usage.md); the routes are in the
[runtime catalog](runtime-catalog.md#report-and-read-your-own-usage).
