# Score a knowledge base with a backtest

The backtest asks one question: does the knowledge base cut the input tokens a
task uses, at a score that is no worse? It runs 20 past changes of Apache
DolphinScheduler twice, with and without the knowledge base, and reports
whether the pass mark was met. A difference this small over 20 cases from one
run is not proof, and the report says so every time.

**It spends real money**, but only when you start it, and never more than the
limit you give it (at most $15).

## What it measures

- **The repo** is [Apache DolphinScheduler](https://github.com/apache/dolphinscheduler)
  (Apache-2.0): a large Java repo with a long history, wired through Spring
  annotations, MyBatis mappers and YAML settings. The cutoff is its `dev`
  commit `46d3716f09850139544a80c5a809d28d825c5570`.
- **Cases** are chosen by rule from Git alone, with no API: the 20 most recent
  commits on the first-parent history of `dev` at or before the cutoff whose
  subject ends with `(#N)` (a squash-merged pull request), whose author is not a
  bot, and that change 1 to 12 scored files. Scored files are the modified or
  added `.java`, `.py`, `.xml`, `.yaml`, `.yml`, `.properties` and `.sql` files
  outside test folders (`/src/test/`, `/test/`, `/tests/`, `*Test.java`,
  `*Tests.java`, `*IT.java`, `test_*.py`), `docs/`, `.github/` and
  `dolphinscheduler-ui/`. If fewer than 20 qualify the selection fails. Those
  test-name exclusions are part of the rule, and so is dropping a case whose
  requirement is empty after stripping.
- **The requirement** is the commit subject without the `(#N)` suffix and the
  leading `[...]` tags, with paths, file names, backticked text and code
  identifiers (words with an inner capital letter, or containing `#`, `.` or
  `_`) removed. A case whose requirement still holds the base name of one of its
  scored files is dropped by the rule and the next one is taken; drops are
  written in the cases file. The report prints every requirement so you can see
  whether one is too thin or gives the answer away.
- **No leakage.** The index and the reviewed knowledge are built at the parent of
  the earliest case. Each case runs in a fresh folder with that case's parent
  commit's files, no Git history and no `docs/knowledge`. The model's user has no
  outside network and no key, and cannot enter the folder that holds the cases
  file, the DolphinScheduler clone and the results. DolphinScheduler's own
  `AGENTS.md` and `CLAUDE.md` are loaded by the runtime in both conditions
  alike.
- **The baseline** is the same model, prompt, runtime, folder and per-case
  limit (300 seconds) without the knowledge base. The with condition adds only
  `keeplane code --knowledge ... --index ...` and the five question tools.
- **The answer** is a JSON list of at most 15 paths, filtered like the truth. An
  empty, invalid or longer answer scores 0. The truth is read from Git: the
  scored files of the commit against its parent.
- **Input tokens** are the usage totals `keeplane usage` reports for each case.
  The gateway (agentgateway v1.6.0) counts cache reads and cache creation in
  prompt tokens, so they are included. The overview's build tokens are
  reported separately and are not part of the pass mark. If `keeplane usage`
  says some requests did not report tokens, the totals may be low and there is
  no verdict.

## The pass mark

Fixed before any result. The knowledge base **passes** when its total input
tokens are lower than without it **and** its mean F1 is at least the mean F1
without it (both rounded to three decimals). The report says one of:

- "Pass: the knowledge base used N% fewer input tokens at a score that is no
  worse (mean F1 X with, Y without)."
- "Fail: ..." naming the part that failed: more input tokens, a worse score, or
  both.

Both end with "A difference this small over 20 cases from one run is not
proof." There is **no verdict** when both mean F1 values are below 0.10, when
any case in either condition errored or hit its time limit, when a token count
is missing, when fewer cases ran than were chosen, or when the spending limit
stopped the run.

The report also shows **questions used**: for each of the five tools
(`kb_uses`, `kb_entry_points`, `kb_tests_for`, `kb_touches`, `kb_changes_with`)
how many calls the model made and the characters of the answers, with tokens
estimated as characters divided by 4 (an estimate). The harness reads these from
the runtime's event stream after each case.

## Run it in CI

Start the **Knowledge base backtest** workflow by hand (Actions, Run workflow).
It never runs on pull requests, pushes or a schedule, and does nothing when the
repository has no `LIVE_ANTHROPIC_API_KEY` secret.

| Input | Default | Meaning |
| --- | --- | --- |
| `model` | `claude-haiku-4-5` | The model that writes the overview and is scored |
| `max_total_usd` | `15` | The spending limit for the whole run; more than 15 is refused |
| `cutoff` | the commit above | The full 40-character SHA the cases are chosen at or before |
| `baseline_run` | empty | The ID of an earlier run whose kept result without the knowledge base is reused |

**Cost.** A first step prints the expected cost and the limit before anything is
paid for. The knowledge base build gets a fixed reserve of $0.50 (it is one
call of at most 800 tokens) and is stopped if it costs more. The jobs that run
the cases split the rest equally, rounded down to 50 cents: with the default
limit the with job and the without job each have $7.00. The limit is enforced
before each case with a 25% margin over the dearest case: a job stops before a
case when what it has spent plus 1.25 times the dearest case so far (at least
$0.50, which the first case is assumed to cost) would pass its share, and also
stops if a case's cost cannot be estimated; either way there is no verdict. A
case cannot be stopped mid-run (its 300 second limit bounds it); the unused
build reserve is the remaining margin under $15. Cache writes are priced at
1.25 times and cache reads at 0.1 times the input price when the usage gives
them separately; otherwise all input is priced at the list price. The
expected cost is about 250,000 input tokens per case (measured with another
model on a smaller repo, so only an estimate): about $11.10 for both
conditions with Haiku 4.5, about $5.80 when the baseline is reused (the with job keeps its $7.00 share). The cost
shown is always an estimate from the shipped list price, never a bill.

**The kept baseline.** The without job uploads its results as an artifact with
90-day retention, with a key: the model and the model ID the usage table
reported, the cases file's hash, the prompt's hash, the runtime version and
hash, a hash of the code that writes the runtime's settings, the per-case limit,
the commit of this harness and the cutoff. Start a later run with
`baseline_run` set to that run's ID and the workflow skips the without job,
first checks through the API that the run is this workflow, started by hand,
on this commit of this repo, then downloads the artifact and refuses it unless
the key (including the run's own ID) matches in every field, the kept results
name the same model, cases, base commit and time limit, and all 20 cases
finished. It then pays only for the with run. The report names the
baseline run and lists earlier paid runs on the same cases, because repeated
runs tune towards them.

The runtime and `keeplane code` run as an unprivileged user with no key and no
Docker socket; the key lives only in the first step, in a private file that is
deleted before the cases run. DolphinScheduler is cloned (full blobs of the last
3,000 commits up to the cutoff) outside the workspace and mounted read-only under
a 0700 folder the model's user cannot enter. The build user gets a Git folder
holding only the base commit and its ancestors.

The workflow needs the second version's `keeplane knowledge build --index`,
`keeplane code --index`, `keeplane knowledge serve --index` and the five
question tools; its plan job checks the three `--help` texts first and no paid
job starts if one is missing.

## Run it yourself

```sh
# 1. Clone DolphinScheduler with full blobs and choose the cases
git init /tmp/ds && git -C /tmp/ds remote add origin https://github.com/apache/dolphinscheduler
git -C /tmp/ds fetch --no-tags --depth 3000 origin 46d3716f09850139544a80c5a809d28d825c5570
PYTHONPATH=. python3 -m tests.support.select_backtest_cases \
  --repo /tmp/ds --cutoff 46d3716f09850139544a80c5a809d28d825c5570 --cases /tmp/backtest/cases.md

# 2. Build the index and the reviewed knowledge at the base commit printed above,
#    then run (the module has options `keeplane knowledge backtest` does not yet)
python3 components/cli/knowledge_backtest.py --cases /tmp/backtest/cases.md \
  --knowledge /tmp/kb --index /tmp/index --repo /tmp/ds \
  --model claude-haiku-4-5 --out /tmp/backtest/out --max-cost 7
```

`--condition with|without|both` picks the condition (default `both`).
`--max-cost` (required, at most 15) is this run's whole limit. `--out` must be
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
  exactly the five tools.
- **Failed runs give no verdict.** Each case's exit status is in the per-case
  table; any failed or timed-out case in either condition means no verdict.
- **Only the model's final text is read for the answer,** never a tool's output.
- **The requirement text** has braces removed, so it can't use the runtime's
  `{env:}` or `{file:}` expansion.

## Limits

- **n = 20, single run.** A difference of a few points is noise. The model can
  answer differently on the same case.
- A change that adds a file can't be matched by a model that reads only the
  existing files; it lowers recall for both conditions alike.
- Scores compare file names only, not whether the plan is right.
- Stripping identifiers also removes upper-case acronyms (`API`, `CI`), which can
  leave a requirement thin; the report prints each requirement.
- Tokens come from `keeplane usage` before and after each case, so cases run one
  at a time and nobody else should use the account meanwhile.
- A job's spending limit can't stop a case that is already running; the 300
  second limit per case bounds it, and the 25% margin covers the usual spread.
