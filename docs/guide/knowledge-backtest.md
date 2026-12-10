# Score a knowledge base with a backtest

The backtest measures one thing: whether a model names the right files for a
past change more often when it can ask the repo's knowledge base. It runs the
same 20 past changes twice, with and without the knowledge base, and reports
the mean F1 score, the tokens each run used and an estimated cost. If the
knowledge base doesn't help, the report says so.

**It spends real money.** Each case is one coding turn on a real model, 40 in
all, plus the one-off cost of building the knowledge base. The cost shown is an
estimate from the shipped list price, never a bill.

## What it measures

- **Cases** are chosen by a rule, not by hand: the 20 most recent pull requests
  merged into `main` up to a fixed cutoff commit that change 1 to 12 scored
  files. Scored files are the files a change modifies or adds, except those
  under `tests/`, `docs/` and `.github/` and Markdown files. The cutoff the
  project uses is `8c7e7520ac657b0ad9a978433291210bccef42e5` (the merge of #298,
  before any knowledge base code).
- **The requirement** is the pull request's title without its `type(scope):`
  prefix, with paths, file names, links and backticked text removed. The
  description is not used. The cases file lists the requirements so a person can
  check that none gives the answer away.
- **No leakage.** The knowledge base is built once from the commit before the
  earliest case. Each case runs in a fresh folder holding the files of its parent
  commit, committed once, with no history, so the model can't look up the real
  change. A knowledge base in a later commit is removed from the folder.
- **The baseline** is the same model, task prompt, runtime and folder without the
  knowledge base. The knowledge condition adds only the knowledge note and the
  knowledge server's tools. The model's copy of the knowledge base has no
  `backtest` folder, and the cases file, which lists nothing the model needs, is
  never given to the runtime's user.
- **The answer** is a JSON list of at most 15 paths. Tests, docs, workflow and
  Markdown paths are dropped (the prompt says they don't count); an empty answer,
  one without a JSON block or one with more than 15 paths scores 0. The expected
  files are read from Git (the merge commit against its first parent) when the
  case is scored.

## Run it in CI

Start the **Knowledge base backtest** workflow by hand (Actions, Run workflow).
It never runs on pull requests, pushes or a schedule, and does nothing when the
repository has no `LIVE_ANTHROPIC_API_KEY` secret.

| Input | Default | Meaning |
| --- | --- | --- |
| `model` | `claude-sonnet-5-5` | The model that writes the knowledge base and is scored |
| `max_cost` | `20` | US dollars each condition's cases may spend; the knowledge base build is reported separately |
| `cutoff` | the commit above | The full 40-character SHA the cases are chosen before |

Two jobs run in parallel, each on its own disposable preview. Both choose the
cases by the same rule from the same pinned cutoff. The `with` job also builds
the knowledge base at the base commit (the parent of the earliest case) with
`keeplane knowledge build --commit` and runs the with condition; the `without`
job runs the baseline. Each prints its results in its job log and uploads them.
The coding runtime and `keeplane code` run as an unprivileged user with no key
in their environment and no Docker socket; the provider key lives only in the
first step of each job, in a private file that is deleted before the cases run.
A final job downloads both results, fails if the two jobs chose different cases
(it compares the cases files' hashes), writes `report.md`, prints it in the job
log and the run summary, and uploads the report, the combined results, the
cases file and the knowledge base as one artifact (never a key).

## Run it yourself

```sh
# 1. Choose the cases (needs the full Git history; set GITHUB_TOKEN to avoid the rate limit)
PYTHONPATH=. python3 -m tests.support.select_backtest_cases \
  --cutoff 8c7e7520ac657b0ad9a978433291210bccef42e5 --cases /tmp/backtest/cases.md

# 2. Build the knowledge base at the base commit printed above, then run
keeplane knowledge backtest --cases /tmp/backtest/cases.md --knowledge /tmp/kb \
  --model claude-sonnet-5-5 --out /tmp/backtest/out --max-cost 10
```

`--condition with|without|both` picks the condition (default `both`). `--out`
must be outside the repository. `--max-cost` stops the run before the next case
once the estimated cost in US dollars reaches it. Run it in a disposable
container as root with `--sandbox-users` so `keeplane code` runs as an
unprivileged user; on your own machine it runs as you, so the model could read
the cases file if it is readable by you.

## Read the report

`report.md` has the verdict first, then totals per condition (mean F1, recall
and precision, input and output tokens, estimated cost), the knowledge base's
build tokens and cost, and a row per case and condition. The verdict is one of:

- "The knowledge base did not improve the score." when the mean F1 with it is not
  higher.
- "The knowledge base improved the mean F1 from X to Y, a gain within the noise of
  20 cases from one run." when the gain is under 0.05.
- "The knowledge base improved the mean F1 from X to Y." otherwise.

## Safeguards

- **No outside network for the model.** Before the build and the cases, the
  workflow rejects every connection of the runtime's unprivileged user except
  over loopback, then proves from a container as that user that an internet
  address can't be reached and the preview can; the job fails otherwise. The
  preview's own calls to the provider come from its container and are not
  affected. The limit: the model can still reach anything else listening on the
  runner's loopback.
- **The knowledge base must match.** The backtest refuses a knowledge base whose
  `state.json` commit isn't the cases' base commit.
- **The with condition is proven before it is paid for.** Before any case it
  checks that `keeplane code` offers `--knowledge` and that
  `keeplane knowledge serve` answers MCP `initialize` and `tools/list`. The
  report says how many cases used the knowledge tools.
- **Failed runs give no verdict.** Each case's exit status is in the per-case
  table; if any run in either condition failed or timed out (300 seconds per case
  by default), the report says how many runs failed and gives no verdict.
- **`--max-cost` fails closed.** If a case's cost can't be estimated, the run
  stops and says why.
- **Only the model's final text is read for the answer,** never a tool's output.
- The case selection fails if fewer than 20 pull requests qualify or the 500-pull-request
  listing limit is reached.

## Limits

- **n = 20, single run.** A difference of a few points is noise. The model can
  answer differently on the same case.
- A change that adds a file can't be matched by a model that reads only the
  existing files; it lowers recall for both conditions alike.
- Scores compare file names only, not whether the plan is right.
- Tokens come from `keeplane usage` before and after each case, so cases run one
  at a time and nobody else should use the account meanwhile.
- If `--max-cost` stops the run early, the report shows fewer cases and says why.
