# Score a knowledge base with a backtest

The backtest asks one question: does the knowledge base cut what a task
costs, at a score that is no worse? It runs 20 past changes of Apache
DolphinScheduler twice, with and without the knowledge base, and reports
whether the pass mark was met. A difference this small over 20 cases from one
run is not proof, and the report says so every time.

**It spends real money**, but only when you start it, and never more than the
limit you give it (at most $25).

## What it measures

- **The repo** is [Apache DolphinScheduler](https://github.com/apache/dolphinscheduler)
  (Apache-2.0): a large Java repo with a long history, wired through Spring
  annotations, MyBatis mappers and YAML settings. The cutoff is its `dev`
  commit `46d3716f09850139544a80c5a809d28d825c5570`.
- **Cases** are chosen by rule from Git: the 20 most recent commits on the
  first-parent history of `dev` at or before the cutoff whose subject ends with
  `(#N)` (a squash-merged pull request), whose author is not a bot, that change
  1 to 12 scored files, and whose requirement (below) is not empty. Scored files
  are the modified or added `.java`, `.py`, `.xml`, `.yaml`, `.yml`,
  `.properties` and `.sql` files outside test folders (`/src/test/`, `/test/`,
  `/tests/`, `*Test.java`, `*Tests.java`, `*IT.java`, `test_*.py`), `docs/`,
  `.github/` and `dolphinscheduler-ui/`. If fewer than 20 qualify the selection
  fails. A case left with no requirement text is dropped by the rule, the next
  one is taken, and the cases file records the drop.
- **The requirement** is the pull request's title, then its description, as
  GitHub shows them for the case's PR number. The secret-free plan job fetches
  them from `api.github.com` with the workflow's own token (a failed fetch fails
  the plan before anything is paid for, except a number that is not a pull
  request, which GitHub answers with 404: that case is dropped, the next one is
  taken and the drop is recorded). A title is cut at 300 characters and a
  description at 20,000 when read, before they are cleaned or stored; the model never reaches the network.
  The text is untrusted, so it is cleaned by rule, with no hand step:
  - HTML comments, fenced code (also when the fence is indented), images, check-list lines, headings (also underlined ones), link targets
    and the lines of DolphinScheduler's pull request template (read from the
    repo at the cutoff) are dropped; a link's text stays unless it is a path;
  - the rest is split into sentences (a wrapped line stays whole, each list item
    is its own) and every sentence that holds a file path is dropped: a word
    with `/` between name characters (so `and/or` counts), or holding a scored
    extension or `.md`, `.json`, `.ts`, `.tsx`, `.js`, `.sh`, `.txt`, `.gradle`
    or `.kts` followed by anything but a name character or the end of the word
    (`Foo.java:120`, `"a.yaml"`, `Foo.java's`);
    bare web addresses are link targets and are dropped without the sentence;
  - `{env:` and `{file:` are neutralised, because the coding runtime would
    expand them;
  - the text is cut at a sentence end within 2,000 characters.

  A title's trailing `(#N)` and leading `[...]` tags are dropped. Class and method names stay. A title that loses every sentence leaves only
  the description. The cases file holds each title and description as fetched,
  so its hash covers them, and the report prints every requirement in full,
  inert: in an indented code block, with HTML escaped and a zero-width space
  after each `@`, and every line of the report starts with spaces wherever it is
  printed (the job log, the step summary), so no line can be a workflow command.
- **No leakage.** The index and the reviewed knowledge are built at the parent of
  the earliest case. Each case runs in a fresh folder with that case's parent
  commit's files, no Git history and no `docs/knowledge`. The model's user has no
  outside network and no key, and cannot enter the folder that holds the cases
  file, the DolphinScheduler clone and the results. DolphinScheduler's own
  `AGENTS.md` and `CLAUDE.md` are loaded by the runtime in both conditions
  alike.
- **The baseline** is the same model, prompt, runtime, folder and per-case
  limit (300 seconds) without the knowledge base. The with condition adds only
  `keeplane code --knowledge ... --index ...` and the knowledge tools.
- **The answer** is a JSON list of at most 15 paths, filtered like the truth. An
  empty, invalid or longer answer scores 0. The truth is read from Git: the
  scored files of the commit against its parent.
- **Input by kind.** The backtest reads `keeplane usage --json` before and
  after each case and keeps the change as *new input*, *cache write* (input
  stored for reuse), *cache read* (input read again) and output. New input is all
  input minus the other two. The overview's build tokens are reported
  separately and are not part of the pass mark.
- **Estimate** is each kind at its own rate from the model's row of the shipped
  price list (`cache_write_per_million`, `cache_read_per_million`); it is never
  a bill. A model whose row lacks a cache read rate is refused before anything
  is paid for; a row with a cache read rate and no cache write rate prices cache
  write at the row's input rate (exact for a provider that caches implicitly). If any case has requests that lacked the kinds
  (`requests_without_kinds` above zero), or the usage has no kinds (an older CLI
  or server), that case has no cost and the run has no verdict: list price is
  never used instead. If `keeplane usage` says some requests did not report
  tokens, the totals may be low: the case's counted requests keep their estimate
  and each request without a count is priced at the dearest request so far and
  marked estimated. The run only records a case's total and its request count, so
  "the dearest request" is the highest cost per request of a counted case (this
  one included), not a single request's own cost; with no such figure the case is
  charged like a timed-out one. The case is shown as "partly estimated", counts
  towards the spending limit, the job carries on, and the run has no verdict. A
  case whose cost is unknown for another reason (no list price, kinds not
  reported) is not estimated and stops the job. A knowledge base build with such a
  request is priced the same way (the dearest figure in the build, else of the
  model earlier this month) and reported as estimated; with no figure its cost is
  unknown and the run stops. For a streaming request to an OpenAI-compatible
  connection the relay asks the provider to send the counts
  (`stream_options.include_usage`) when the request does not say.

## Estimate and Confirmed

Every cost the report shows is an **Estimate**: tokens by kind at the shipped price list, whose
date the line under the totals gives (it is never a bill). Where the provider's answers carry a
per-request charge (OpenRouter's `usage.cost`), the report shows it beside the estimate as
**Confirmed**, in a column for each case, in the totals, in the cases not run and in the
knowledge base build. Confirmed covers only the counted requests whose answer stated a charge:
"$0.2000 (4 of 6 requests)" when not every request carried one, "not confirmed" with no figure
when none did. A request that was sent and never answered is counted in the estimate and is not
confirmed. The two figures are never made into one. A model of a condition whose requests are
all confirmed and whose Confirmed total differs from its Estimate by more than the larger of
$0.01 and 5% is named on a line: "m (with): confirmed is $1.00 less than the estimate of the
same requests." The report keeps sums, not each request's own estimate and charge, so it does
not say which requests were charged at another price. The spending limit counts, for each
case, the larger of the estimate and the provider's charge, a floor included, exactly as before.
Every request counts, including a knowledge base build answer that was refused for its shape.
A case priced at a stand-in price (a case that timed out or was stopped with no usage to price
it from, or one whose requests had no token counts; see the cases below) has **no Estimate**: its
row says "no estimate: $X (stand-in price)", and `cost.estimate_usd` is null with the price in
`cost.limit_stand_in_usd`. The limit and the verdict count that price exactly as before. The
totals add up the Estimate of the other cases only, and a sentence under the totals says so:
"With knowledge base: the Estimate covers 1 of 2 cases; 1 case with no usage is counted at a
stand-in price of $0.3000 for the limit and the verdict." The condition's `cost` then also holds
`cases`, `estimate_cases`, `stand_in_cases` and `limit_stand_in_usd`. With such a case in either
half the ranking line says it does not rank by Estimate or Confirmed, since neither figure
covers every case. Requests sent and not counted are not confirmed: with more `requests` than
`counted_requests` the Confirmed figure shows "(k of n requests)".

`results.json` has, for each case, each condition (`condition_costs`) and the build, one object
`cost` with the two figures apart: `estimate_usd`, `price_list_date`, `confirmed_usd` (null
unless a provider's answer confirmed at least one request), `confirmed_by`
(`"provider_answer"` beside a confirmed amount), `confirmed_requests` and `requests`, the same
object `keeplane usage --json` and the benchmark report have. `cost_usd`,
`provider_charge_usd`, `provider_charge_floor_usd`, `provider_charge_requests` and
`counted_requests` stay and give the numbers under the new names. The keys
`cost_of_record_usd` and `cost_basis` are gone: a results file that has them is read as
before and written without them. A condition covers the cases the report's cost lines use: those that ran, and, when
both halves were run, only those that ran in both. A figure that is not known is null: a case with no
request count has no confirmed amount, and a missing or malformed value is never read as 0.

**Ranking.** After a verdict (not after a "no verdict" sentence) one line ranks the two halves by
cost and says which figure it used: "Ranked by Confirmed (every request of both halves is
confirmed): the knowledge base cost N.N% less." when every request of both halves is confirmed,
and "Ranked by Estimate (not every request of both halves is confirmed): ..." otherwise (or "the
same", or "more"). The verdict itself is unchanged: it always compares the two estimates, and
its sentence says "estimate". The pass mark, its thresholds and its arithmetic are as they were,
so the ranking line can differ from the verdict when the halves are fully confirmed and the
provider's figures rank them the other way. Results written before this change have none of the
new keys; the report works the figures out from their sums.

## A case the provider refused

When the last answer the gateway gave for a case was a refusal (HTTP 401, 402, 403 or
429: the key or sign-in, the account's spending, or a rate limit), the case is not a
failed answer but one that was **not run**. The report's per-case table shows it as
"not run: provider refused the request (HTTP nnn)" with no score, and the case is left
out of every mean, count and comparison, in both conditions. A condition with no scored
case shows n/a in the totals. The refused request itself usually costs nothing; what the
case spent before it still counts toward the "Cases not run" list and the spending limit.
The run stops there with "Stopped after PR #n: the provider refused the request (HTTP
nnn)" and gives no verdict, because the same connection would meet the same refusal.

The reading is a report, never proof: the numbers come from a file the case's own code
could rewrite, so scoring comes first. A case that gave a readable answer before a late
refusal keeps its score. A case stopped on its time limit whose last answer was a refusal
is reported as not run, not as a timeout. A server error (5xx) or a timeout with no
refusal is still a scored failure. Keeplane's own stops are named as such and are never
called a provider refusal: an expired Keeplane sign-in ("the Keeplane sign-in expired"),
a model the project does not allow ("the project does not allow this model") and a model
not set up for use ("the model is not set up for use right now") also stop the run and
leave the case unscored. A run holding a case that was not run is never reused as a kept
run.

The saved case logs keep a refusal's status and none of the provider's words. Under any
`error` key only a plain type or name and the status stay. Lines of plain runtime text
are kept only when the gateway gave no 4xx or 5xx answer and the log has no error event;
otherwise each run of them is replaced by "[N lines of runtime text not kept]".

## A cost cap for each case

The spending limit looks only at the money between cases, so one case that gets stuck
(an agent that keeps sending requests and never answers) can use a large part of a job's
share before the 300 second limit stops it. `--max-case-usd` (the workflow input
`max_usd_per_case`) sets a small cap on each case. Empty or left out, there is no cap and a
run behaves as it did.

The cap is enforced inside the relay that counts the case's requests. Each case is started
with `keeplane code --max-usd <cap>` and the run's own price list by kind (new input, cache
write, cache read, output), and the relay adds up the case's cost as each request returns:
the larger of Keeplane's estimate and the provider's charge, a partial charge counting as a
floor (the same figure the spending limit uses). Once that reaches the cap no further
request of the case is sent to the model (the relay refuses it), and `keeplane code` stops
the runtime the way it does at its time limit, with its own exit status, 125, and the words
"stopped at its cost cap".

**The cap is not exact.** The request in flight when the cap is reached is finished and
counted, and a case that sends several requests at once finishes each one in flight, so a
case can pass its cap by the cost of the requests that were in flight. Do not read the
cap as a ceiling on what a case costs.

A case stopped at its cap is reported as that, not as `not run` (that is for a case the
provider refused). The per-case table says "no files (stopped at its cost cap of $X)", and a
section "Cases stopped at their cost cap" lists it with its exit, seconds, cap, cost and how
the cost was worked out. It is scored by the same rule as a case that timed out: an answer
with no files (F1 0), priced from the usage it recorded, else charged like a timed-out case.
Its cost counts in the totals and the spending limit, and the job goes on to the next case.
A kept run whose only non-zero exits are cases stopped at their cap is reused as the run
without the knowledge base, because a stopped case is a measured result under that cap and
the cap is part of the key. A case counts as stopped only with its recorded capped mark,
exit 125 and its cap, and is reused only under the same cap and with its recorded usage (a
record with no usage, or with a cap that is not a number, is refused). The new run must use
the same cap; the check says how many cases were stopped ("The kept run has N case(s)
stopped at the cost cap."). A kept run with a failed or timed-out case, or with a capped
case under another cap or none, is refused.

The cap is part of the run's key, as trimming is. A kept run is reused only when it had the
same cap (none counts as a value), so a capped run is never compared with an uncapped kept
run without the comparison table saying the cap differs. Changing the relay changes the
key's relay hash, so a kept run made before this option existed is not reused by a run with
a different relay either.

In the plan, a cap above the limit (or above a job's share of it) is refused, and the
expected cost counts no case above its cap, so a run that would not fit the share with
cases at the usual cost can fit with a cap. The expected cost is still an estimate: with a
cap no case is expected to cost more than the cap plus the requests in flight.

`keeplane code --max-usd` works on its own too: with no `--cost-rates` it takes the model's
list rates from the server, which have no cache discount, so the estimate can only be too
high and a turn that reads a lot from a provider cache may stop earlier than the cost counted for the limit
would; where the provider's answers carry a charge, that charge counts as well.

## The pass mark

Fixed before any result. The knowledge base **passes** when its total estimate
is lower than without it **and** its mean F1 is at least the mean F1 without it
(F1 rounded to three decimals), over the cases that ran in both conditions. The
report says one of:

- "Pass: the knowledge base cost N% less (estimate $X with, $Y without) at a
  score that is no worse (mean F1 X with, Y without)."
- "Fail: ..." naming the part that failed: a higher cost, a worse score, or both.

Both end with "A difference this small over 20 cases from one run is not
proof." There is **no verdict** when both mean F1 values are below 0.10, when
any case in either condition errored (a case that hit its time limit and was
priced as below still counts, as an answer with no files), when a token count
or a token kind is missing, when fewer cases ran in both conditions than were
chosen, or when the spending limit stopped the run.

The totals row adds up only the cases that ran in both conditions, for the
scores, tokens and cost alike. Cases that ran in one condition only are listed
apart with no totals. The report shows new input, cache write and cache read
apart, per case and in the totals, with the rate used for each.

Before any case is spent, the job starts the tool server with the flags a case's
turn uses in this run (they depend on trimming and the result cache) and lists the
tool names it got. It also reads the `knowledge_layers` setting of the target clone
with `keeplane caching show`: when it can read the setting and it is off, the job
stops before any request; when it cannot read it, it prints "The knowledge layers
setting could not be read before the run; each case checks it before anything is
sent", and the first case with the knowledge base refuses (through
`--require-knowledge-tools`) before a request is sent. Each case with the knowledge base runs
with `--require-knowledge-tools`: the first request the model gets carries the
tools, or, if they do not come within 20 seconds, the turn stops with "the knowledge
tools were not offered to the model" and so does the job. The report says
"Knowledge tools offered in N of M cases" next to "Knowledge tools used in N of M
cases". The count is the one `keeplane code` prints, which it does at every kind of end
(a normal one, the cost cap and the time limit), so a case stopped at its cap is counted
too; a case that called a knowledge tool is never counted as not offered.

When both conditions were asked for and one half wrote no results (it failed before
its results were written), the report starts with "The with-knowledge half did not
finish: no results were written. See its job log." (or the same for the half without),
does not say that only one condition was run, and still shows the knowledge base
build's usage and cost when the build ran. The failing half uploads a small marker
and the build's usage files (no secret), and the report job ends red after it has
written and kept the report.

Results with the knowledge base from before this change are not comparable with later
ones: the note, the turn text and the model's first step changed (earlier, the first
step was sent without the knowledge tools).

The report also shows **questions used**: for each of the tools
(`kb_locate`, `kb_overview`, `kb_uses`, `kb_entry_points`, `kb_tests_for`, `kb_touches`, `kb_changes_with`)
how many calls the model made and the characters of the answers, with tokens
estimated as characters divided by 4 (an estimate). The harness reads these from
the runtime's event stream after each case.

## Run it in CI

Start the **Knowledge base backtest** workflow by hand (Actions, Run workflow).
It never runs on pull requests, pushes or a schedule, and does nothing when the
repository has no `LIVE_ANTHROPIC_API_KEY` secret.

| Input | Default | Meaning |
| --- | --- | --- |
| `model` | `claude-haiku-4-5` | The Keeplane id of the model that writes the overview and is scored |
| `provider` | `anthropic` | `anthropic` uses the Anthropic key and the shipped price list; `openrouter` adds the model on a provider connection to `https://openrouter.ai/api/v1` (key: the `LIVE_OPENAI_COMPATIBLE_API_KEY` secret) and prices it from its own rates, read that day from the provider's `/models` list. The list must give a cache read rate, or no case is started; a missing cache write rate is priced at the input rate (exact for a provider that caches implicitly). The id is then lower-case letters, numbers, dots and dashes |
| `provider_model` | empty | With `openrouter`, the provider's own model name (for example `qwen/qwen3-coder-next`); empty with `anthropic` |
| `max_total_usd` | `25` | The spending limit for the whole run; more than 25 is refused |
| `max_usd_per_case` | empty | An optional cost cap for each case in US dollars (more than 0 and not more than a job's share of the limit; empty means no cap, as before). See "A cost cap for each case" below |
| `cutoff` | the commit above | The full 40-character SHA the cases are chosen at or before |
| `baseline_run` | empty | The ID of an earlier run whose kept result without the knowledge base is reused (refused with `conditions` without; with `cases`, the kept run must have run exactly those cases) |
| `trimming` | `off` | `on` passes `--trim` to every case (trimming is on by default in the CLI, by provider); `off` passes `--no-trim` to every case, so a run without the new inputs is as it was |
| `result_cache` | `off` | `on` keeps the answers of read, search and question tools in each case's own cache (needs `trimming` on); `off` keeps none |
| `cases` | empty | Optional PR numbers to run instead of all 20, space- or comma-separated, digits only, at most 20, none twice, each one the normal choice picks at the cutoff; they run in this order |
| `conditions` | `both` | `without` runs only the condition without the knowledge base: no build, no with job, and the whole limit goes to the one job |
| `compare_run` | empty | The ID of a kept earlier run whose result without the knowledge base the report is compared with (report only) |

**The key's usage around a run** (provider `openrouter` only). A small job, `key-before`, reads the
OpenRouter key's own usage and limit before the first job that can send a model request (the build and
both case jobs wait for it), and a last job, `key-after`, reads them again once those jobs are done. It
shows before, after and the difference in the run summary (the same lines the Benchmark workflow shows), and
keeps the numbers in a small `key-usage.json` (before, after and the difference; numbers only, never the key,
an account or user id or a response body) in an artifact named `key-usage-<run ID>`, kept 30 days. Each of the
two jobs reads the `LIVE_OPENAI_COMPATIBLE_API_KEY` secret only in its first step, masked, into a private file
that is removed at the end and by an always-run step. A missing secret, or a reading that fails, skips the reading
with a notice and never fails the run; the difference then is not shown. The difference includes any other use of
the same key during the run, such as a run in another workflow.

The report has a "Trimmed results by condition" table: the number of cases and of
trimmed results for the condition with and the one without the knowledge base.

**Measuring trimming and the result cache** (ADR 034 section 11). `trimming` on with
`result_cache` off is allowed: the case gets `keeplane code --no-result-cache`, so
old output is still trimmed and can be recalled, but the answers of read, search
and question tools are not kept. The cache on with trimming off is refused by the
plan job before anything is paid for, because the CLI has no switch for it
(`--no-trim` turns both off). With `trimming` on, each case gets its own folder
beside its repo checkout for recall entries (mode 0700, owned by the unprivileged
user, removed with the case), never inside the checkout and never shared between
cases. With it off no folder is given and none is inherited. The run's results and key record both
switches, which conditions ran, the sandbox and a hash of the relay and tool-server
code, so a later `baseline_run` refuses a kept run made with other switches or
another relay. The per-case record also keeps the totals of recalls and result cache
hits and misses the tool server counted (whole numbers only; the file is written by
the model's user, so nothing else is read from it, and a pipe or link in its place
reads as zeros), the change in `keeplane usage --json` requests, and, with trimming
on, whether the case ran trimmed (a case whose CLI could not use its cache runs
untrimmed, with a notice, and is not counted). Each case also records
`trimmed_results` and `trimmed_chars` from the trimming line of the usage answer
(0 when none or when the answer has none; the characters are the saved tokens times
four, so they are exact to the nearest four), and the per-case table shows the
trimmed results.

With `conditions` without, the plan has no build reserve and the one job has the
whole limit. Its expected cost is rebased on run 48822882056's measured real
cost without the knowledge base ($3.37 for 20 cases, about $0.1685 a case); trimming
and the cache are expected to lower it. The key of the run is uploaded as
`backtest-key-<run id>` from that job, so the run is listed among the earlier paid
runs.

**The comparison.** With `compare_run` set, the plan job checks through the API,
before anything is paid for, that the run is this workflow, started by hand, in this
repo, and that its kept `backtest-without-<id>` artifact has not expired; it refuses
`compare_run` together with `baseline_run`. The report job checks the run again,
downloads the artifact and adds a section to the report. It never reuses a result
and never skips a paid job. The section has a table of key fields (model, cases
hash, cutoff, sandbox, runtime version, runtime settings, relay and tool server,
prompt, per-case limit, trimming, result cache), each `matches`, `differs (a vs b)`
or `not recorded`. What an older key lacks (relay, sandbox, trimming and cache) is
worked out from the files of the kept run's commit and marked derived: the relay
hash over the relay files at that commit (a missing file is a fixed marker), the
sandbox from that commit's workflow, and both switches off when trimming did not
exist there. Then, for both runs: cost and tokens by kind (new input, cache write,
cache read, output), the Estimate, mean F1, timeouts, how many cases ran trimmed,
requests, recalls and result cache hits (`not recorded` where a run has no such
count), and a table of F1 per case with the change, joined on the pull request
number. A kept case with a pull request number that is not whole, a score that is
not a number or a cost that is not a decimal string is refused. The cases hash may
honestly differ if a pull request's text was edited since.

Only the cases both runs have are totalled: the pull requests with a result without
the knowledge base in both, whether this run ran all its cases or the limit stopped
it. The section says "Compared on N cases both runs have (this run X, kept run Y)",
lists the cases only one run has, and gives cost by kind, Estimate, mean F1,
timeouts, seconds, requests and trimmed results for both on the shared cases. With
no shared case it says there is nothing to compare and gives no verdict. One line
ends it: "Estimate on the shared cases: this run $A, kept run $B: not above / above"
(exact decimals; equal is not above). It is report only and does not fail the job.
There is no verdict when this run was stopped by the limit, when it was compared on
fewer cases than it planned (the number named, or its case count), when a shared case
has no estimate or was priced at a stand-in price, or when a shared case has another
requirement or scored files in the two runs.

**Named cases.** With `cases` set, the plan job checks the list (digits, spaces and
commas; no leading zero; at most 20; none twice), chooses the cases as usual at the
cutoff, and refuses a number the normal choice does not pick, naming it. The cases
file stays the normal choice, so its hash is the whole set's and the key field
"Cases hash" still matches a kept run of all 20; the list goes to the runner
separately and is rechecked in the case jobs. Only those cases run, in that order.
The expected cost and the shares use the number named. The results and the key
record the list. A run of named cases can be a `baseline_run` only for a run with
the same named cases: the job that fetches the kept run compares the set of pull
requests in the kept run's key, results and case records with the set this run
names, before the preview starts, the build or any case is sent to a model. The
order does not matter. A missing case, an extra case, or a kept run of all 20 with
`cases` set (or a kept run of named cases with `cases` empty) is refused, with the
counts and the pull request numbers that differ. Everything else the reuse checks
(model, cutoff, trimming, result cache, the key) is checked as before.

**Cost.** The plan job prints the expected cost and the limit before anything
is paid for. The knowledge base build gets a fixed reserve of $0.50 and is stopped if it costs more. Its overview
is asked for at 800 output tokens. A model that reasons before it answers can spend all
of that on reasoning and send no text; the request is then repeated at four times the limit
(3,200) asking for less reasoning (`reasoning_effort` "low", unless the developer's settings
name one; a server that refuses the field is asked again without it and remembered), and once
more at four times that (12,800) if there is still no text, never above the developer's own
limit. All the overview's requests together may ask for at most 16,800 output tokens
(800 + 3,200 + 12,800, at $3 per million output tokens about $0.05); a request that would
pass that is not sent, which keeps the build inside the reserve. Every request is journaled
and reported once. If there is still no text, the build does not fail: the overview is put
together from the index (a plain listing of the top-level areas and the documents already
written), the build says on one line "The model gave no overview text (<code>), so the
overview was put together from the index.", `index.json` is marked (`overview_source`), and
the next build asks the model again. The report then says "The overview was put together
from the index: the model gave no text for it." A gateway that is down, a refused model
or a request that is too big still stop the build. The job without the knowledge base does not depend on the build. The jobs that run
the cases split the rest equally, rounded down to the cent: with the default
limit the with job and the without job each have $12.25; when the baseline is
reused the with job has the whole remainder. The plan prices the expected cost from the
last measured run: about $0.85 a case with the knowledge base and $1.24 without,
with prompt caching assumed: 85% of the input read again, 10% stored for reuse
and 5% new, each at its own list rate (the constants `EXPECTED_COST_WITH` and
`EXPECTED_COST_WITHOUT`, priced with the model's three rates: new input, cache
write and cache read; the shares are an assumption from ADR 031 section 7). A
model whose price row lacks a cache read rate is refused (a missing cache write rate is priced at the input rate). The projection stop after
each case uses the cost counted for the limit. A plan whose expected cost for a condition passes
its share is refused before anything is paid for. Two rules stop a job early:

- before each case, when what it has spent plus the room held back for that case
  would pass its share. Without a cost cap the room is 1.25 times the dearest case so
  far (at least $0.50, which the first case is assumed to cost). With a cost cap per case
  the room is the cap plus an allowance for the requests in flight when a case is stopped.
  The allowance is not a bound: the relay refuses only the requests that start after the cap
  is reached, and the ones already sent finish and are counted, so a case can pass its cap by
  more. It is therefore the larger of 25% of the cap and the most any earlier case of the
  job passed its cap by, so a job whose cases overshoot holds back more for the next one.
  The floor and a dearer earlier case are not assumed. The message names the rule and the
  numbers. The plan budgets every case at its cap with the same room and refuses a run whose
  `(cases - 1)` caps plus the room for the last case would pass the job's share, so a run the
  plan accepts is not stopped by this rule while every case stays inside its cap (a share of
  $0.65 takes three cases capped at $0.20: 2 x 0.20 + 0.25). The plan also refuses a model whose
  list rates could let the build's allowance (16,800 output tokens and three requests of about
  4,000 input tokens) pass its $0.50 reserve;
- after each case, when what it has spent plus its mean cost per case so far
  times the cases left would pass its share: it stops at once with "can't finish
  inside the limit".

Either way, and also when a case's cost cannot be estimated, the run stops
and there is no verdict. A case cannot be stopped mid-run (its 300 second limit
bounds it; with a cost cap it also stops soon after its own cost reaches the cap). The cost shown is always an estimate from the shipped list rates,
never a bill.

**The kept baseline.** The without job uploads its results as an artifact with
90-day retention, with a key: the model and the model ID the usage table
reported, the cases file's hash, the prompt's hash, the runtime version and
hash, a hash of the code that writes the runtime's settings, the per-case limit,
the commit of this harness and the cutoff. Start a later run with
`baseline_run` set to that run's ID and the workflow skips the without job,
first checks through the API that the run is this workflow, started by hand, in
this repo, then downloads the artifact and refuses it unless the key (including
the run's own ID) matches in every field except the harness commit, the kept
results name the same model, cases, base commit and time limit, and all 20
cases finished with their token kinds.

The harness commit does not have to be this one. The kept run's commit comes
from the run API, and `git diff --no-renames --numstat` between it and this
commit may change only `components/cli/knowledge_*.py`, anything under `docs/`
or `tests/`, Markdown files, this workflow file, and `components/cli/keeplane.py`
with added lines only. Any other path, a kept commit this checkout does not
hold (the job fetches the full history), or one that is not an ancestor of this
commit, refuses the reuse, and the message
names the first few paths and says to run without `baseline_run` to pay for a
new one. The check also scores and prices every kept case again with the
current code: each answer is parsed again from its kept log, scored against the
stored scored files, and priced from the stored tokens by kind. The F1 and the
cost counted for the limit must equal what was stored.

On reuse the plan counts only the condition with the knowledge base: the whole
limit less the $0.50 build reserve is that job's share, and its expected cost
is the measured cost counted for the limit of run 48822882056 with the knowledge base ($3.458
for 20 cases, about $0.1729 a case). The report names the baseline run and
lists earlier paid runs on the same cases, because repeated runs tune towards
them.

The runtime and `keeplane code` run as an unprivileged user with no key and no
Docker socket; the key lives only in the first step, in a private file that is
deleted before the cases run. DolphinScheduler is cloned (full blobs of the last
3,000 commits up to the cutoff) outside the workspace and mounted read-only under
a 0700 folder the model's user cannot enter. The build user gets a Git folder
holding only the base commit and its ancestors.

The workflow needs the second version's `keeplane knowledge build --index`,
`keeplane code --index`, `keeplane knowledge serve --index` and the seven
question tools; its plan job checks the three `--help` texts first and no paid
job starts if one is missing. The plan job also clones DolphinScheduler, chooses
the cases and fetches each candidate pull request's text (with `contents: read`
only, and no secret); both case jobs download that one cases file.

## Run it yourself

```sh
# 1. Clone DolphinScheduler with full blobs and choose the cases. The script opens
#    no connection: when it needs a pull request's text it stops with status 3 and
#    "Needs pull request N". Save {"title": ..., "body": ...} as /tmp/pulls/N.json
#    (for example with `gh api repos/apache/dolphinscheduler/pulls/N --jq
#    '{title: .title, body: .body}'`) and run it again.
git init /tmp/ds && git -C /tmp/ds remote add origin https://github.com/apache/dolphinscheduler
git -C /tmp/ds fetch --no-tags --depth 3000 origin 46d3716f09850139544a80c5a809d28d825c5570
PYTHONPATH=. python3 -m tests.support.select_backtest_cases \
  --repo /tmp/ds --cutoff 46d3716f09850139544a80c5a809d28d825c5570 \
  --pulls /tmp/pulls --cases /tmp/backtest/cases.md

# 2. Build the index and the reviewed knowledge at the base commit printed above,
#    then run (the module has options `keeplane knowledge backtest` does not yet)
python3 components/cli/knowledge_backtest.py --cases /tmp/backtest/cases.md \
  --knowledge /tmp/kb --index /tmp/index --repo /tmp/ds \
  --model claude-haiku-4-5 --out /tmp/backtest/out --max-cost 12
```

`--condition with|without|both` picks the condition (default `both`).
`--max-cost` (required, at most 25) is this run's whole limit. `--max-case-usd` is an
optional cap on each case (more than 0, not more than `--max-cost`; see "A cost cap for
each case"). `--out` must be
outside the repository. Run it in a disposable container as root with
`--sandbox-users` so `keeplane code` runs as an unprivileged user; on your own
machine it runs as you, so the model could read the cases file.

## Safeguards

- **No outside network for the model.** Before the build and the cases the
  workflow rejects every connection of the runtime's unprivileged user except
  over loopback, then proves from a container as that user that an internet
  address can't be reached and the preview can; the job fails otherwise. The
  limit: the model can still reach anything else listening on the runner's
  loopback.
- **The index must match.** The backtest refuses an index whose manifest commit
  is not exactly the cases' base commit.
- **The with condition is proven before it is paid for.** Before any case it
  checks that `keeplane code` offers `--knowledge` and `--index` and that
  `keeplane knowledge serve` answers MCP `initialize` and `tools/list` with
  exactly the seven tools.
- **Failed runs give no verdict.** Each case's exit status is in the per-case
  table; any failed case in either condition means no verdict. A case that
  timed out is the one exception (see below).
- **A case that times out is priced, scored as no files, and the job goes on.**
  `keeplane code` stops a case after its limit (300 seconds, the same in both
  conditions) and exits 124, and the runtime's output is lost with it. The case
  scores as an answer with no files (F1 0). Its cost is, in this order: the
  usage it recorded before it was stopped; else the dearest case so far in that
  job; else, for the first case, the plan's expected cost per case. The charge
  counts towards the job's spending and the projection stop like any cost, and
  the report lists the case under "Cases that timed out" with the amount and
  how it was priced. A charge is not a measured cost, so a run with a timed-out
  case is never kept as the run without the knowledge base: reuse refuses it.
  A kept case that finished with no answer the parser could read is not a
  timeout; it is reused as stored (no files, F1 0, its real tokens and cost).
- **Only the model's final text is read for the answer,** never a tool's output.
- **The requirement text** has `{env:` and `{file:` neutralised, so it can't use
  the runtime's expansion, and is printed inert in the report.
- **A failed fetch of a pull request's text fails the plan,** so nothing is paid
  for.

## Limits

- **n = 20, single run.** A difference of a few points is noise. The model can
  answer differently on the same case.
- A change that adds a file can't be matched by a model that reads only the
  existing files; it lowers recall for both conditions alike.
- Scores compare file names only, not whether the plan is right.
- A sentence with a path is dropped whole, so a description that names files in
  most of its sentences leaves a thin requirement; the report prints each one.
  Words like `and/or` count as paths by the rule.
- Tokens come from `keeplane usage --json` before and after each case, so cases run one
  at a time and nobody else should use the account meanwhile.
- A job's spending limit can't stop a case that is already running; the 300
  second limit per case bounds it, and the 25% margin covers the usual spread. With
  `max_usd_per_case` a case also stops soon after its own cost reaches the cap; the requests
  in flight finish, and nothing limits what they cost, so a case can pass the cap by more
  than the allowance (the job then holds back more for the next case).
- A case that times out now has its model calls reported, so the before and after
  reading shows them and it is priced from that usage. Only when it made no
  model call, or the report couldn't be sent, is it charged by the rule above,
  and then the real spend may differ from the charge.
- With prompt caching assumed, a $25 run of 20 cases per condition on
  `claude-haiku-4-5` is expected to cost about $4.42 with the knowledge base and
  $6.45 without, $11.37 with the $0.50 build reserve, so the plan accepts it. A
  limit too small for one condition's expected cost is still refused.

## The key's own usage

Where the server can read what the provider says the model's key has spent (see [cost sources](cost-sources.md)), each job reads it before its first request, after each case and after the last (never during a turn, no waiting). `--key-start KEY_ID=USD` (repeatable) hands in a start reading instead. The first reading works out the case's project and records it once; every later reading names that project and makes one request, the reading itself. A model the server says has no reading (the setting off) is asked once, at the start, and never again; a model whose reading was lost (its key changed, or the start failed) is not asked again either. With the reading setting off, a run process makes at most one project registration (the same one a turn makes) and one reading request more than before, at its start, and nothing after. The job's spending limit (`--max-cost`) counts the larger of the cost counted for the limit and the key's movement since its start, in the stop before a case and the projection after one, so a job may stop earlier than before and never later; the stop line says the key's own usage reached it, which differs from the other stop lines. The cost caps and holds of each case are as before. The two halves of a run share one key and run at the same time, so each half's movement also holds the other half's spending: a half can stop earlier than its own figures say.

The report shows the movement of the whole key ("including other runs on it"): for each key, from the lowest start reading to the highest end reading among the halves (a key's usage never goes down, so time does not pick a reading). A single reading on a key is no movement, and so no line. The comparison of that movement with the cost of this run's requests is not in this change: the results store `unexplained_usd` as null with `not_compared_reason` saying so, and the report says nothing about it. The results gain `key_usage` (with `by_model` and `not_compared_reason`); an older results file without it loads as before. With no reading everything is as it was.
