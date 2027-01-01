# Run the ready-made benchmark

`keeplane benchmark run` runs a suite of coding tasks on one model and tells you
how many it finished, what that cost and how long it took. It uses the same
runtime, relay and gateway as `keeplane code`, so it measures the model as
developers will meet it. It runs on any model you may use.

**It spends real money** (the model's provider bills you). The command prints the
expected cost and its limit before the first task, stops a task's turn when the
cost reaches what is left of the limit, and stops the run when the cost counted for the limit (the larger of the
estimate and the provider's charge) reaches the limit.

## The commands

```sh
keeplane benchmark list
keeplane benchmark run --model <id> [--max-usd N] [--max-task-usd N] [--unpriced] \
  [--suite <name>] [--junit-jar FILE] [--tasks <id>,<id>] [--json FILE] [--key-start KEY_ID=USD]
```

- `list` shows the suites the command can run. On its own Keeplane has two:
  `ready-made`, five small Python tasks with hidden tests, and `ready-made-java`,
  eight harder Java tasks (see below). An installed package may
  add more (see "More suites" below).
- `--model` is a model `keeplane models` lists. The command signs in as `keeplane
  code` does; run `keeplane login` first.
- `--max-usd N` is the most the run may cost, above $0 and at most $20. The default is $2.
- `--key-start KEY_ID=USD` (repeatable) hands in the key's usage reading at the start of a
  larger run, so jobs of one run share one start (see "The key's own usage"). A bad value
  stops the command with status 2.
- `--max-task-usd N` is the most one task may cost, above $0 and at most $20. It is
  optional (see "The limit inside a task").
- `--unpriced` is for a model that has no price (see "Cost").
- `--tasks` runs only those tasks of the suite. `--json FILE` also writes the
  report as JSON.

The tasks run one at a time, each in a fresh temporary folder that holds only the
task's starting files and is its own Keeplane project (`git.example.test` is a
made-up address that is never contacted), through one `keeplane code` turn with the
task's text. Because cost is read from `keeplane usage` before and after each task,
don't use the same account for anything else while it runs.

## Cost

Before the first task the command prints the **expected cost**: the suite's
recorded tokens per task times the model's list rates and the number of tasks, with
no cache discount, and the limit. The rates are the ones `keeplane usage` prices
with. It is a rough figure, not a promise.

The **cost counted for the limit** for a task is the larger of the Estimate and the provider's charge that `keeplane usage` shows for the tokens the task
used. The limit is also checked after each task, and the run stops once it is reached;
the report says so ("Stopped: the limit of $X was reached (the cost counted for the limit $Y)"). If a task used
tokens but its cost can't be read (usage unreadable, a model with no price among
the models used, or the month rolled over), the run stops with "the cost could not
be read", exit 2, because the limit can't be kept.

### The limit inside a task

A single hard task can cost more than the whole limit, so each task's turn is given a
**cost cap**: `keeplane code --max-usd` with the model's own rates, so the turn is
stopped as soon as the cost it has recorded reaches the cap. The cap of a task is the
smaller of

- what is left of the model's limit (`--max-usd`, or the default) when the task starts, and
- `--max-task-usd`, when it is given.

(The measurement workflow gives each model a limit that is already no more than what is
left of the whole run's limit, so a later model cannot spend more than what is left of
the run.) A priced run always has a limit, so it always has a cap; an `--unpriced` run
has a token limit and no cap, and `--max-task-usd` is refused with it.

The cap counts cache reads and writes at the rates the server prices the model with (a
kind with no rate of its own at the input rate), like the cost counted for the limit. Where the provider reports its own charge for a
request, the relay counts the larger of its estimate and that charge, a partial charge
counting as a floor.

A task stopped at its cap is **not finished**: the report marks it "no (cost cap)" and
says "Task X was stopped at its cost cap of $Y"; its cost counts, and its tests are
scored as for a task that ran out of time (work that passes them still counts as
finished, and the line says so). It is not "not run". The run then goes on with the
next task, unless the cap was what was left of the limit, in which case the limit is
reached and the run stops as above.

**A cap is not a hard ceiling.** Requests that are in flight when the cap is reached
are finished and counted, so a task, and with it a limit, can still be passed by the
cost of those.

**Estimate and Confirmed.** Every cost the report shows is an **Estimate**: the tokens at the
price list, whose date the line under the table gives. Where the provider's answers carry a
per-request charge (OpenRouter's `usage.cost`), the report shows it beside the estimate as
**Confirmed**: a column for each task, a total ("Confirmed: $X"), and, when the run used
several models, a line per model with both. Confirmed covers only the requests whose answer
stated a charge: "$0.4000 (3 of 4 requests)" when not every request carried one, and "not
confirmed" with no figure when none did (a request with no usage, a cut stream or a server
error has no charge). The estimate covers every request the task sent, including one that was
never answered. The two figures are never made into one. A model whose requests are all
confirmed and whose Confirmed total differs from its estimate by more than the larger of $0.01
and 5% is named on a line: "m: confirmed is $0.38 more than the estimate of the same
requests." The report does not say which requests were charged at another price; it keeps
sums, not each request. The limit counts the larger of the two figures for a task, a floor
included, exactly as before. A request with no token counts is priced at the dearest request so
far in the same task and counted as estimated (the run itself counts, in `keeplane usage`, the
requests that did not report tokens).

In the JSON, every task row, the totals and each model's entry under `totals.by_model` hold one
object `cost` with the two figures apart: `estimate_usd`, `price_list_date`, `confirmed_usd`
(null unless a provider's answer confirmed at least one request), `confirmed_by`
(`"provider_answer"` beside a confirmed amount), `confirmed_requests` and `requests`; the report
has `price_list_date` for the run. A task's `requests` is every request the usage reading counted over the
task for all models (`sent_requests`, in a row that has it): a model whose requests all went
unanswered has no token counts, so those requests are in `requests` and not in
`confirmed_requests`. A missing or malformed count gives null, never 0, and no confirmed
amount. The older keys stay (`cost_usd`, `provider_charge_usd`, `provider_charge_floor_usd`,
`provider_charge_requests`, `counted_requests`, `sent_requests`, `by_model`): their numbers are
the numbers under the new names. The keys `cost_of_record_usd` and
`cost_basis`, the per-finished figure of it and the `charge_flags` lines of an earlier report
are gone; a report written with them is read as before and written without them when its totals
are built again.

**The key's own usage.** Where the server can read what the provider says the model's key has spent (see [cost sources](cost-sources.md)), the run reads it before its first request, after each task and after the last, never during a turn and with no waiting. The first reading works out the first task's project and records it once; every later reading names that project and makes one request, the reading itself, and a model the server says has no reading (or whose reading was lost) is not asked again. With the reading setting off, a run process makes at most one project registration (the same one a turn makes) and one reading request more than before, at its start, and nothing after. The run's total limit (`--max-usd`) then counts the larger of the cost counted for the limit and the key's movement: the readings now less the start reading of each distinct key the run uses, each never below zero. So a run may stop earlier than before and never later, and the stop line says "The key's own usage since the run began (...) reached the limit of ..., though the run's own requests came to ...". The per-task cap and what is left for the next task are worked out from the run's own figure exactly as before. Without a reading (the setting off, a refusal, an outage, a failed or changed key) every figure and output is what it was; a reading that fails is noted once in the report and never stops the run. `--key-start` replaces the run's own start reading; a key that does not match the handed one is not counted. The key's reading covers the whole key, so other runs on it move it too. The report adds "The key's own usage moved $X during the run." (a single reading on a key is no movement, and so no line). The comparison of that movement with the cost of the run's own requests is not in this change: the JSON stores `unexplained_usd` as null with `not_compared_reason` saying so, and the report says nothing about it. The JSON gains `key_usage` (`start` and `end` readings with `key_id`, `usd` and `taken_at`, each model's own `by_model` readings, `movement_usd`, `unexplained_usd`, `not_compared_reason`, `notes`). A kept report without `key_usage` loads as before. The workflow's own run total (`max_total_usd`) counts, for each task of each model, the larger of the Estimate and the provider's charge, and, for each model, the larger of that and the key's movement.

A model with no price (a local model, or one the list has no row for) is refused,
because no cost can be worked out. `--unpriced` runs it with no cost figures
under a **token limit** instead: twice the suite's expected tokens for all its
tasks, printed first. The run stops when the tokens it used reach that limit, or
when the tokens can't be read. `--unpriced` on a model that has a price is refused;
use `--max-usd`. A price that can't be read stops the run before any task (exit 2).

## What it reports

Markdown on standard output, and with `--json` the same as JSON. For each task:
finished or not, the score (tests passed, or the F1 of a `change` task), seconds,
input and output tokens, Estimate and Confirmed, tool calls and how many failed. In total: tasks
finished of the planned tasks, the Estimate and the Estimate per finished task
(cost of all tasks divided by the tasks finished, or "none finished"), total time,
and the share of failed tool calls. The report names the model id, the provider's
model name when the server gives it, the suite id, version and hash, and the
Keeplane version.

A failed tool call is a tool call that the runtime's event stream marks as an
error.

The command exits with 0 when the run completed, whatever the score, and 2 when it
stopped early, was refused before a task started, or ran no task because none
reached the model.

### Early stops

The run stops, saying "the model's tool calls fail", when the first two tasks that
ran made no successful tool call, or when any task made at least 5 tool calls and at least
80% of them failed. If the first two tasks did not reach the model at all (nothing
was sent), it stops saying so and shows the last message. It also stops at the cost
or token limit. The tasks already run
are in the report, which says it stopped and why.

### When a task never reaches the model

`keeplane code` can end before it makes any request to the model, for example because
it refuses to run beside machine-wide OpenCode settings. It then says so in the numbers
file described below, and the task is reported as **not run**, not as "not finished".
`keeplane code` writes a short code there, never a message, and the report says fixed words
for it:

| Code | The report says |
| --- | --- |
| `signed_out` | no usable Keeplane sign-in on this computer |
| `machine_settings` | machine-wide OpenCode settings are on this computer |
| `project_settings` | a Keeplane settings file could not be used |
| `server_unreachable` | Keeplane or its gateway was not reachable |
| `no_model` | Keeplane has no model for this project |
| `no_runtime` | OpenCode was not found |
| `other`, or a code the benchmark does not know | keeplane code stopped before any request to the model |

After a crash the words are "keeplane code failed before any request to the model". The
line `keeplane code` printed stays out of the report; run the command yourself to read it.
A wrong OpenCode version, or a runtime path that does not start, is found after the relay starts, so such a task still reads "not finished".

Such a task is left out of the tasks that ran, so it does not count against the pass
rate ("2 of 2 tasks that ran; 1 not run"), and the report names each reason. It cost
nothing and made no tool call, and it does not stop the run by itself: the other tasks
go on. If the first two tasks did not reach the model, the run stops as above. A run
in which no task ran exits with 2; when nothing else stopped it, as in a run of one
task, its last line is "Nothing ran: the task did not reach the model."

Without that word from `keeplane code`, for example when the numbers file could not be
written, the task stays "not finished".

### When the provider refuses a task

If a task did not finish and the last answer the gateway gave it was a refusal that is not
the model's doing (HTTP 401, 402, 403 or 429, for example a key that ran into its spending
limit), the task is reported as **not run**, with the status number only (never the
provider's words). A task that finished and passed its tests is finished whatever a late
answer said. A not-run task is left out of the tasks that ran ("2 of 2 tasks that ran; 3
not run"), and the tokens and cost it did use still count (nothing sent costs nothing).
A refusal followed by an answer that worked is judged as usual, and so are server errors
(5xx) and a missing record. After a refusal the run stops and the tasks it did not start
are listed apart. When several models are
measured, the models on the same connection are not started either, with the same reason; models on another
connection go on. A saved task log keeps a refusal's status but none of the provider's words: under any `error` key only a plain type or name and the status stay, and lines of plain runtime text are kept only when the gateway gave no 4xx or 5xx answer and the log has no error event (otherwise "[N lines of runtime text not kept]"). The words of a stop message never come from the runtime's text after trouble: they say only "the gateway answered HTTP nnn" or "the runtime stopped with an error". A task that never reached the model has the fixed words above.

Keeplane's own refusals are told apart. An expired Keeplane sign-in is "not run: the
Keeplane sign-in expired" and stops the whole run, since nothing more can be sent. A model
the project does not allow is "not run: the project does not allow this model" and stops only
that model. A task whose last answer was Keeplane's refusal of a model as not set up for use
(HTTP 403, for example just after an admin changed or removed it) is "not run: the model is not
set up for use right now" and also stops only that model.

Keeplane reads this from numbers only (answers by class, the status and model of the last
one, and whether Keeplane itself stopped the turn). A benchmark names a file in
`KEEPLANE_BENCHMARK_ANSWERS_FILE`, and `keeplane code` writes the numbers there when it ends,
however it ends once it has started the relay that carries its requests to the model. A
command that ends without success before that writes that no request was made. Nothing is
printed, nothing new is sent to the server, and a missing or odd file means "unknown",
never a refusal and never "not run". A task's own code runs as the same user as the coding runtime, so it
could rewrite these numbers before the benchmark reads them: "not run" is a report, not proof,
and scoring always comes first, so a task that finished cannot be hidden by it.

## Task format 1

A suite is a folder. Keeplane reads only suites in format 1 and refuses another
format, naming both ("This suite is in format 2, and this Keeplane reads format
1"). Paths in a suite never leave its folder: no `..`, no absolute paths, no names
starting with `-` in file lists and no links anywhere in it; a suite that breaks this is refused.

```text
my-suite/
  suite.json
  tasks/
    <task id>/
      task.json
      repo/          the starting files the model gets
      scoring/       (kind "tests") the hidden test file; never given to the model
```

`suite.json`:

```json
{"format": 1, "id": "my-suite", "title": "My suite", "version": "1",
 "expected_tokens": {"input": 80000, "output": 8000}}
```

`id` is a short lower-case name. `expected_tokens` is the input and output tokens
one task is expected to use (the ready-made suite's 80,000 input and 8,000 output
are an estimate, not yet measured); it gives the expected cost and the unpriced token limit.

`tasks/<id>/task.json` has `id` (the folder's name), `title`, `prompt` (the task
text; text the runtime would expand, `{env:` or `{file:`, is refused),
`kind` (`tests` or `change`) and `time_limit_s` (10 to 3600). It may also have
the fields of the kind and runner below, and `"runner"`; a field Keeplane does not
know is refused.

- **`tests`** also has `"hidden_tests"`, the test file in `scoring/`, `"tests"`, the
  number of hidden tests it holds, and `"scored_files"`, the files of `repo/` the
  tests judge. Keeplane runs pytest itself; a suite can't give a command. The task
  is finished when every hidden test passes, counted against the larger of the
  number that ran and `tests`, so code that skips or deletes tests does not finish
  the task. Only the scored files the model produced are scored: a file it adds
  elsewhere is not. The `"runner"` says how the tests run: `"pytest"` (the
  default when it is absent) or `"junit"`, described next; any other value is refused.
- **`change`** also has `"files"`, the files the change really touched. The score is
  the F1 of the files the model added, changed or deleted against them, and the
  task is finished when F1 is at least 0.5.

### The `junit` runner and how to write a Java task

A `tests` task with `"runner": "junit"` is scored with `javac` and the JUnit
Platform Console Standalone jar. Besides the `tests` fields it has:

| Field | Meaning |
| --- | --- |
| `java_release` | A whole number, 8 to 30: the `--release` the code and the tests are compiled for. |
| `packages` | The Java packages the production code may hold (a name covers its sub-packages). |
| `scored_files` | Folders or files of `repo/`; for a folder such as `src/main/java`, every `.java` file under it counts. |
| `hidden_tests` | The folder in `scoring/` that holds the hidden test sources (`.java` files, any depth). A test class is a file whose name ends in `Test.java`; other files are helpers. |
| `tests` | The number of tests that run. Count tests that are skipped or disabled as not passed, so leave them out of the hidden tests. |

To score a task, Keeplane:

1. copies the `.java` files under each scored folder without following a link
   (names that are not plain Java names are left out); a copied file that declares a
   package outside `packages`, or none (the default package), finishes nothing: the
   task scores 0;
2. compiles them alone, with `javac --release <java_release> -proc:none`, into one
   folder, and drops any class outside `packages`;
3. compiles the hidden tests into another folder, with the jar first on the class path;
4. runs only the hidden test classes (`--select-class` for each), with the jar first
   and the hidden tests before the model's classes, and counts the results from the
   XML report (`TEST-junit-jupiter.xml`) written into a folder with a random name. A
   test with a failure, an error or a skip is not passed. The report is accepted only
   if it holds exactly `tests` cases, all of the selected hidden classes, and the
   JVM's exit status agrees with it (0 when nothing failed, 1 when something did); a
   compile failure, a missing or odd report, or a run stopped by its time limit passes
   nothing. A command that was killed or timed out is logged as "scoring was
   interrupted", not as a compile failure.

The commands run in a stripped environment, with a time limit and a limit on the size
of any file they write, as the scoring user (as in the container below). The model's
turn may use the JDK on `PATH`, but it never has the jar.

**Model code runs inside the scoring process.** It can rewrite or replace the
launcher's report and choose the exit status, so a pass is a check, not proof. The
same limit applies to the pytest runner. The report checks only catch a model that
writes a second report file or leaves a report that disagrees with the exit status.

**The jar.** It must be junit-platform-console-standalone 1.11.4 from Maven Central,
whose SHA-256 is

```text
b016ef6b1c3454d6d7c2c88ce081dabf289699686af6622d6e4e2e1b54b4a2fc
```

Give it with `--junit-jar FILE` or `KEEPLANE_JUNIT_JAR`. Keeplane refuses a file with
another hash and downloads nothing. A JDK at least as new as the highest `java_release`
must be on `PATH` (`javac -version` is read first); otherwise the run is refused before
any task starts.

To write a junit task: start from a library with no runtime dependencies that compiles
with `javac` alone, remove or break a feature across at least two production files,
write the prompt as an issue (what is wrong or wanted, not which lines), and port the
project's own tests to JUnit 5 (Jupiter) so they need only the JDK and the jar. Keep
the reference solution under `tests/` and check that the start fails its hidden tests,
the solution passes them, and putting any one solution file back to its start makes
them fail.

### The harder Java tier: `ready-made-java`

`keeplane benchmark run --suite ready-made-java --junit-jar FILE` runs eight
multi-file tasks on the `gson` module of [Gson](https://github.com/google/gson),
which is licensed under the Apache License 2.0 and has no runtime dependencies. The
suite is pinned to upstream commit `b222bd63834fe33649c621ecf25b8b1d1f9b0640` and keeps
Gson's `LICENSE`; its `NOTICE` names the commit and the changes needed to compile it
with a JDK alone (the error-prone annotations removed, the generated build-config
class written out). Each task is a copy of the library where a feature is removed or
broken in at least two files, with a prompt that reads like an issue; the hidden tests
are Gson's own, ported to JUnit 5 and trimmed to what the task judges. Five tasks are
medium; three are hard: in each of those the bodies of whole classes are removed,
leaving signatures and Javadoc, and the model writes them again.

| Task | What is wrong |
| --- | --- |
| `pretty-printing` | Pretty printing and formatting styles do nothing. |
| `field-naming` | Field naming policies and `@SerializedName` alternates are wrong. |
| `number-policy` | The number strategies are ignored or wrong. |
| `exclusion` | Excluding fields by version, `@Expose` flags and strategies is wrong. |
| `json-tree` | JSON tree equality, hashing and deep copies are wrong. |
| `stream-reader-writer` | Hard: the streaming `JsonReader` and `JsonWriter` are emptied. |
| `generic-types` | Hard: `GsonTypes`, `TypeToken` and `ConstructorConstructor` are emptied. |
| `tree-map-and-numbers` | Hard: the ordered map, lazily parsed numbers, number limits and ISO 8601 date parsing are emptied. |

The tasks are meant to be hard enough that models fail some, and the three hard ones
are expected to defeat some models. `expected_tokens` of the suite (1,500,000 input and
60,000 output tokens per task) is a stated estimate, not a measurement. If every model
finishes all eight tasks, the measurement report says the
tier was too easy for these models; it is not retuned inside that measurement.

### How the hidden tests stay hidden

The model's folder never holds the scoring files. After the turn ends, any process
the turn's user left running is stopped. Only the scored files the model produced
are copied, never following a link, into a new folder beside the pristine test
file. Keeplane writes its own `pytest.ini`, and pytest runs with `python -I`, no
`conftest.py` and no plugin autoload, so nothing else the model wrote (a
`conftest.py`, a `pytest.py`, a `json.py`) takes part.

**On a developer's machine `keeplane code` is not a sandbox**, and the ready-made
tests are public (they are in the repository and the package). The benchmark is a
check of how a model works through Keeplane, not proof against a model that goes
looking for the tests. The real task set's workflow runs it in a container with the
turn as an unprivileged user and the suite out of its reach
([Run the real task set](real-task-set.md)).

## Measuring several models

The `Benchmark` workflow (`.github/workflows/benchmark.yml`) runs one of the two
shipped suites on several models, one after another, against the real-provider preview.
It starts only when someone runs it by
hand, never on a pull request, a push or a schedule, and it does nothing when the
repository has no provider key secret. It spends real money. Runs in different lanes
(`lane`: `main`, `b` or `c`) can run at the same time; a second run in the same lane waits
for the first. The limits are per run, so several runs add their limits up. The lanes share one provider key and its own limit,
so the key's usage change in the step summary includes any run in another lane at the
same time.

| Input | Meaning |
| --- | --- |
| `models` | Space-separated `id=provider:model` entries, up to 8. The id is the Keeplane model id (lower-case letters, numbers, dots, dashes). The provider is `openrouter` or `anthropic`; the model is the provider's own name, which may hold `/` and `:`. An `anthropic` model uses its own name as its id. For example `ergo=openrouter:amazon/ergo-1.0 claude-haiku-4-5=anthropic:claude-haiku-4-5`. |
| `suite` | `ready-made` (the default) or `ready-made-java`. For the Java tier the workflow sets up a JDK on the host with a pinned action and fetches the jar with its hash checked, in steps that come before the step that reads a secret. The tasks run in an Alpine container, whose JDK is the distribution's OpenJDK 17 package (`openjdk17-jdk`); the pinned action is only on the host. The Java tier runs with a task limit of 900 seconds and a scoring limit of 600 (compiling and running one task takes a few seconds). The jar is mounted read-only for root only, so the model's turn has the JDK on `PATH` but no jar. |
| `tasks` | Optional task ids of the chosen suite to run instead of all of them, separated by commas or spaces (for example `exclusion, generic-types`). Each id is lower-case letters, numbers and dashes, none twice, at most as many as the suite has tasks, and each must be a task of the chosen suite (the plan step reads the suite's own task folders and refuses an unknown id, naming it, before any model request). Empty runs every task. The value reaches the shell only through the environment. The summary and the report say which tasks were chosen; the finished counts use only them, and the "tier was too easy" note is not written for part of the tier. "Five tasks are too few to judge." stays true for a part. |
| `max_usd_per_task` | Optional. The most one task may cost: above 0, at most `max_usd_per_model`. Empty means no cap of its own; a task is still stopped at what is left of its model's limit. |
| `lane` | `main` (the default), `b` or `c`. |
| `max_usd_per_model` | The most one model's run may cost: above 0, at most 5, default 2. |
| `max_total_usd` | The most the whole run may cost, by the cost counted for the limit (for each task, the larger of the Estimate and the provider's charge; for each model, the key's movement where that is larger): above 0, at most 15, default 6. |

How it works:

- The `openrouter` models share one `openai_compatible` provider connection to
  `https://openrouter.ai/api/v1`, with the key from the `LIVE_OPENAI_COMPATIBLE_API_KEY`
  secret. Each model is added on it with its own rates, read on the day from the
  provider's public `/models` list (prompt, completion and cache read, and cache
  write when listed), dated and sourced "openrouter /models". A model the list does
  not price is refused before anything is paid for. A model whose name ends in
  `:free` has rates of 0, so the whole workflow can be run once at no cost to check
  the plumbing. `anthropic` models use the `LIVE_ANTHROPIC_API_KEY` secret and the
  shipped price list. All models are approved for the default class.
- Each key secret is read in the first step that reads a secret (only pinned set-up steps come before it), masked and written to a private
  file; the setup step reads the key files, and they and the usage header file are removed right after it. The coding
  runtime and the tasks run as unprivileged users in a container that holds no key.
  The OpenRouter key's own usage and limit (numbers only) are read before the run;
  a second job, `usage-after`, which has its own first step for the key, reads them
  again after the run and shows before, after and the difference in the step summary. A request
  that carries the key refuses every redirect.
- For each model the workflow runs `keeplane benchmark run --model <id> --max-usd <N>
  --json <file>`. When `max_usd_per_task` is given, the command also gets `--max-task-usd` with that value. `<N>` is the lower of `max_usd_per_model` and what is left of
  `max_total_usd`. No new model starts once the costs counted for the limit add up to
  `max_total_usd`. A task counts the larger of its Estimate and the provider's charge
  (the Estimate where no charge was recorded), and a model counts the key's movement
  where that is larger. A model with no report counts its whole limit; one refused before
  a task started counts nothing. A model whose report has no Estimate counts its whole
  limit, or its charges or the key's movement when higher. One that was refused and used no
  tokens counts only the charges or the movement its report shows.
- The report (step summary and artifact, kept 30 days, with every JSON report) is one
  table: model id, provider model, tasks finished of planned, the Estimate per finished task, the total Estimate, seconds,
  share of failed tool calls, and whether the run stopped
  and why. The cost counted for the limit, for the whole run, is on the line above the table.
- The run's container writes the results as root, and some files are readable by root only.
  Before the upload a step copies the reports, the plan, the usage numbers and the logs
  as root into a fresh folder, with names cut down to `a-z`, `0-9`, `.` and `-` (a model
  id or task id is never changed, only an unsafe name). It skips any file with a name part `key`, `header`, `pem`, `env`, `secret` or `token` (so `x.key.json` too),
  hidden files, links (a linked folder is not followed), sockets, pipes, and files outside
  the top-level `.json`/`.md` files and `logs/`. A file over 20 MB is skipped, as is any
  file that would take the total past 200 MB; each is listed in `skipped.txt` in the
  upload. The upload fails if the folder is empty.

The knowledge base backtest takes the same kind of model: its `provider` input is
`anthropic` (the default) or `openrouter`, and `provider_model` is the provider's
name for it. A model on the connection is priced from its rates read that day, so
the provider's list must give a cache read rate or no case is started; a missing cache write rate is priced at the input rate (exact for a provider that caches implicitly). Its limit is
`max_total_usd`, at most 25 as before, and its report shows the number of trimmed
results for each condition.

In the measurement workflow, the summary also shows the change in the key's own spend over
the run beside Keeplane's provider-charge total for the same run, and flags the two when they differ by more than the larger of $0.01 and 5% of the key's change; a total that not every request had a charge for is not flagged.
Keeplane's total covers the reports that carry a charge, which are the models on the
OpenRouter key.

## More suites and result handlers

Two entry-point groups let an installed package extend the command. Installed
packages are trusted code; with none installed nothing changes.

- `keeplane.benchmark_suites`: a function that returns a list of suite folders.
  At most 3 packages are used, each with 10 seconds, in a child process. A source
  that fails, times out or returns something else is left out with a one-line
  warning. Every suite is checked against format 1 and one that fails is left out
  with a warning. A suite can't take the name `ready-made` or `ready-made-java`, or that of a suite already loaded; it is left out with a warning.
- `keeplane.benchmark_results`: a handler called with the finished run's report (the
  JSON `--json` writes), in a child process with 10 seconds, before the report is
  printed. A failure is a one-line warning, never a failed run.

Both run in a fresh empty folder and without the caller's secret-like environment
variables, and what they print is not used.

What a handler may rely on in the report: each task's `finished` stays true or false, and
its `seconds` and `exit_status` stay numbers. A task that did not run (refused, or never
reached the model) has `finished: false` and a text field `not_run` (null on every other
task); its `refusal` is the kind (`provider`, `sign_in`, `not_allowed`, `not_installed` or `no_request`).
`planned_tasks` counts the tasks of the run and `totals.tasks` the tasks started, ran or
not. `totals.not_run` counts the tasks that did not run plus those never started after a
refusal, and `totals.ran` the started tasks that did run. The new top-level `not_started` lists the tasks never started (task id
and reason), and `stop_kind` (`provider`, `sign_in`, `not_allowed` or `not_installed`) and `provider_refused`
(the status number) appear only on a run that stopped for that reason.
