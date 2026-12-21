# Check a real model in CI

Keeplane's normal checks never call a paid model. The **Real-model developer
journey** workflow (`.github/workflows/real-model.yml`) does it once, on
purpose: an admin adds a real cloud model on a shared key, a developer signs in
from the CLI and runs `keeplane code "Make the failing test pass"` on a small
sample repo, and the run checks that the test passes, the CLI says
`Answered by <model>.`, and `keeplane usage` shows tokens, an Estimate and, where the provider states it, a Confirmed cost.
It starts the preview with `KEEPLANE_REAL_PROVIDERS=1 python3 deploy/local/up.py`
(see [Run Keeplane locally](local-preview.md)).

## Turn it on

The repository owner adds one provider key as an Actions secret:

1. In GitHub, open the repository's **Settings**, then **Secrets and variables**,
   then **Actions**, then **New repository secret**.
2. Name it `LIVE_ANTHROPIC_API_KEY` (a key from console.anthropic.com) or
   `LIVE_OPENAI_API_KEY` (a key from platform.openai.com), paste the key and save.
   If both exist, Anthropic is used.
3. Use a key made only for this, with a low spending limit at the provider.

The workflow reads the secret in one step, keeps it in a private file on the
runner, and deletes the file at the end. It is never in a later step's
environment, on a command line or in an uploaded file. Without either secret the
run still passes and shows the notice `Real-model journey skipped: no
LIVE_ANTHROPIC_API_KEY or LIVE_OPENAI_API_KEY secret`.

## When it runs

- Only on request: **Actions**, **Real-model developer journey**, **Run workflow**.
  The optional **model** box takes another model ID instead of the default
  (`claude-sonnet-5-5` for Anthropic, `gpt-5-mini` for OpenAI). Use an ID that has
  a row in the shipped price list; otherwise the run fails at once, before
  spending anything.
- Never on a push, a pull request or a schedule, and never from a fork: it has
  only the manual trigger, because it spends your money.

## What it costs

One short coding task is a handful of model calls on a tiny repo: roughly 10,000
to 60,000 input tokens and a few thousand output tokens. At today's list prices
that is a few cents with `gpt-5-mini` and usually under 20 cents with
`claude-sonnet-5-5`, per run. Each manual request is one run.

## Read the result

Open the run's summary. Near the bottom, a notice says what happened:

- `Real-model journey skipped: …` means no secret was set; nothing was spent.
- `Real-model journey passed (anthropic, model claude-sonnet-5-5): input tokens …,
  output tokens …, estimated cost $…` is the pass, with the usage the journey
  itself read back from `keeplane usage`.
- `Real-model journey failed …` or a red step: the report
  `test-results/real-model/cases/real-model-journey.json` in the run's
  `real-model-<sha>` artifact says which of the five cases (RM-01 to RM-05) failed.
  It holds no key. The job also prints the last lines of the app, gateway and
  model enroller logs.

A skipped or missing test fails the run when a key was set, so a green run with
a key means the journey really ran. The cases are in
[tests/e2e/real-model-journey-cases.md](../../tests/e2e/real-model-journey-cases.md).
