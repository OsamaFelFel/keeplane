# Run the ready-made benchmark

`keeplane benchmark run` runs a suite of coding tasks on one model and tells you
how many it finished, what that cost and how long it took. It uses the same
runtime, relay and gateway as `keeplane code`, so it measures the model as
developers will meet it. It runs on any model you may use.

**It spends real money** (the model's provider bills you). The command prints the
expected cost and its limit before the first task, and stops when the real cost
reaches the limit.

## The commands

```sh
keeplane benchmark list
keeplane benchmark run (--model <id> | --pair <name>) [--max-usd N] [--unpriced] \
  [--suite <name>] [--tasks <id>,<id>] [--json FILE]
```

- `list` shows the suites the command can run. On its own Keeplane has one,
  `ready-made`: five small Python tasks with hidden tests. An installed package may
  add more (see "More suites" below).
- `--model` is a model `keeplane models` lists. The command signs in as `keeplane
  code` does; run `keeplane login` first.
- `--max-usd N` is the most the run may cost, above $0 and at most $20. The default is $2.
- `--unpriced` is for a model that has no price (see "Cost").
- `--tasks` runs only those tasks of the suite. `--json FILE` also writes the
  report as JSON.
- `--pair NAME` runs every task on a [pair](pairs.md): an executor model advised by
  another. `--pair` alone is enough; `--model` may be given with it only if it is the
  pair's executor, and any other model stops the command with status 2. A pair the
  server does not have, or that you may not use, stops it with status 2 before any task.
  Each task runs `keeplane code --pair NAME`.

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

The **real cost** of a task is what `keeplane usage` shows for the tokens the task
used. The limit is checked after each task, so the last task can end above it by
up to one task's cost. The run then stops and the report says so. If a task used
tokens but its cost can't be read (usage unreadable, a model with no price among
the models used, or the month rolled over), the run stops with "the cost could not
be read", exit 2, because the limit can't be kept.

A model with no price (a local model, or one the list has no row for) is refused,
because no cost can be worked out. `--unpriced` runs it with no cost figures
under a **token limit** instead: twice the suite's expected tokens for all its
tasks, printed first. The run stops when the tokens it used reach that limit, or
when the tokens can't be read. `--unpriced` on a model that has a price is refused;
use `--max-usd`. A price that can't be read stops the run before any task (exit 2).

## What it reports

Markdown on standard output, and with `--json` the same as JSON. For each task:
finished or not, the score (tests passed, or the F1 of a `change` task), seconds,
input and output tokens, real cost, tool calls and how many failed. In total: tasks
finished of the planned tasks, the real cost and the real cost per finished task
(cost of all tasks divided by the tasks finished, or "none finished"), total time,
and the share of failed tool calls. The report names the model id, the provider's
model name when the server gives it, the suite id, version and hash, and the
Keeplane version.

A failed tool call is a tool call that the runtime's event stream marks as an
error.

The command exits with 0 when the run completed, whatever the score, and 2 when it
stopped early or was refused before a task started.

### Early stops

The run stops, saying "the model's tool calls fail", when the first two tasks made
no successful tool call, or when any task made at least 5 tool calls and at least
80% of them failed. If the first two tasks did not reach the model at all (nothing
was sent), it stops saying so and shows the last message. It also stops at the cost
or token limit. The tasks already run
are in the report, which says it stopped and why.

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
`kind` (`tests` or `change`) and `time_limit_s` (10 to 3600).

- **`tests`** also has `"hidden_tests"`, the test file in `scoring/`, `"tests"`, the
  number of hidden tests it holds, and `"scored_files"`, the files of `repo/` the
  tests judge. Keeplane runs pytest itself; a suite can't give a command. The task
  is finished when every hidden test passes, counted against the larger of the
  number that ran and `tests`, so code that skips or deletes tests does not finish
  the task. Only the scored files the model produced are scored: a file it adds
  elsewhere is not.
- **`change`** also has `"files"`, the files the change really touched. The score is
  the F1 of the files the model added, changed or deleted against them, and the
  task is finished when F1 is at least 0.5.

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

The `Benchmark` workflow (`.github/workflows/benchmark.yml`) runs the ready-made
benchmark on several models, one after another, against the real-provider preview,
and then on an advisor and executor pair. It starts only when someone runs it by
hand, never on a pull request, a push or a schedule, and it does nothing when the
repository has no provider key secret. It spends real money.

| Input | Meaning |
| --- | --- |
| `models` | Space-separated `id=provider:model` entries, up to 8. The id is the Keeplane model id (lower-case letters, numbers, dots, dashes). The provider is `openrouter` or `anthropic`; the model is the provider's own name, which may hold `/` and `:`. An `anthropic` model uses its own name as its id. For example `ergo=openrouter:amazon/ergo-1.0 claude-haiku-4-5=anthropic:claude-haiku-4-5`. |
| `pair` | Optional `name=executor:advisor`, both ids from `models`. It runs only if `keeplane benchmark run --help` lists `--pair` and the server sets pairs; otherwise its rows say "not run: pairs not available". |
| `max_usd_per_model` | The most one model's run may cost: above 0, at most 5, default 2. |
| `max_total_usd` | The most the whole run may cost: above 0, at most 15, default 6. |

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
- Each key secret is read in the first step only, masked and written to a private
  file; the setup step reads the key files, and they and the usage header file are removed right after it. The coding
  runtime and the tasks run as unprivileged users in a container that holds no key.
  The OpenRouter key's own usage and limit (numbers only) are read before the run;
  a second job, `usage-after`, which has its own first step for the key, reads them
  again after the run and shows before, after and the difference in the step summary. A request
  that carries the key refuses every redirect.
- For each model the workflow runs `keeplane benchmark run --model <id> --max-usd <N>
  --json <file>`. `<N>` is the lower of `max_usd_per_model` and what is left of
  `max_total_usd`. No new model (or the pair) starts once the real costs add up to
  `max_total_usd`; a model with no report counts its whole limit.
- The report (step summary and artifact, kept 30 days, with every JSON report) is one
  table: model id, provider model, tasks finished of planned, real cost per finished
  task, total cost, seconds, share of failed tool calls, and whether the run stopped
  and why. The pair has its own row. Two yes/no lines follow: did the pair finish more
  tasks than its executor alone, and did it cost less in total than its advisor model
  alone. Each ends "Five tasks are too few to judge." and says "not run" or "not
  known" instead of guessing.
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

## More suites and result handlers

Two entry-point groups let an installed package extend the command. Installed
packages are trusted code; with none installed nothing changes.

- `keeplane.benchmark_suites`: a function that returns a list of suite folders.
  At most 3 packages are used, each with 10 seconds, in a child process. A source
  that fails, times out or returns something else is left out with a one-line
  warning. Every suite is checked against format 1 and one that fails is left out
  with a warning. A suite can't take the name `ready-made`.
- `keeplane.benchmark_results`: a handler called with the finished run's report (the
  JSON `--json` writes), in a child process with 10 seconds, before the report is
  printed. A failure is a one-line warning, never a failed run.

Both run in a fresh empty folder and without the caller's secret-like environment
variables, and what they print is not used.

## Running a pair

The price limit counts the real cost of both models of the pair together. Both models
need a price: if either has none the command stops unless `--unpriced` is given, and
`--unpriced` is refused when both have prices. The expected cost printed first is worked
out from the executor's recorded tokens, so the advisor's cost comes on top of it.

The report names the pair and its two models, and shows each task's tokens and cost by
role (`executor`, `advisor`) and, in the totals, the real cost of each role. In the JSON
these are `pair`, `executor_model`, `advisor_model`, each task's `roles` and the totals'
`cost_by_role`. A role's cost is `null` when its model has no price.
