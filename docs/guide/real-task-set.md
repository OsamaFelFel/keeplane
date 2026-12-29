# Run the real task set

The real task set is the ready-made benchmark: five small Python tasks with
hidden tests, in the CLI package as the suite `ready-made`. Its runner,
`tests/real_tasks/run.py`, is a thin caller of
[`keeplane benchmark run`](benchmark.md): it runs each task through `keeplane
code` on a real model and records, for each model and task, how many hidden tests
passed, the tokens used, the Estimate and the time taken. Use it to see what a model really does through Keeplane, and what it
costs. It is not part of the pull-request checks.

**It spends real money.** Each task is small, but a run sends real requests to a
provider. Start with one cheap model and `--tasks` for one task, and read the
estimate before running more. The cost shown is an estimate from the shipped
list price, never a bill.

## The tasks

| Task | What the model is asked to do |
| --- | --- |
| `fix-chunk-bug` | Fix a bug that drops the end of a list in `chunk()` |
| `roman-numerals` | Implement `to_roman()` from its docstring |
| `inventory-validation` | Add input validation to a small stock keeper |
| `report-refactor` | Remove repeated code without changing the output |
| `leaderboard-top` | Add `top(n)` and `rank()`, including ties and edge cases |

Each task is a starting repository and a prompt (`components/cli/benchmark_suites/ready-made/`).
The scoring tests are kept outside the repository the model sees, and the reference
solutions stay under `tests/real_tasks/solutions/`, which the CLI package does not
ship. After the run the scored files the model produced are scored with the pristine
tests, so the score counts only the model's code, not edits to the tests.

## Run it on your computer

1. Start the preview with real providers: `KEEPLANE_REAL_PROVIDERS=1 python3
   deploy/local/up.py`. It prints a "Real providers" notice; if it doesn't, stop.
2. Put your provider key in a file only you can read (`chmod 600`), then add the
   model and sign a developer in:

   ```sh
   PYTHONPATH=.:components/control-plane .venv/bin/python -m tests.real_tasks.live_setup \
     --state /tmp/real-task-state.json --model claude-sonnet-5-5 \
     --anthropic-key-file ~/keys/anthropic --home /tmp/real-task-home
   ```

   Before it sends the key it checks that the server is `https` or on this
   machine, that every model has a row in the price list, and that the preview's
   app really has an empty fixture address (the provider's own). Anything else
   stops it with no key sent. The key goes from the file to your own Keeplane app
   only and is never printed.
3. Run the tasks as that developer, with the coding runtime in `bin` of the home
   folder, writing results outside the repository:

   ```sh
   mkdir -p /tmp/real-task-home/bin
   ln -s "$(command -v opencode)" /tmp/real-task-home/bin/opencode   # once
   python3 -m tests.real_tasks.run --models claude-sonnet-5-5 \
     --developer-home /tmp/real-task-home --out /tmp/real-task-results
   ```

   `--tasks fix-chunk-bug` runs one task. `--list` lists the tasks. Install
   `pytest` for the Python that `--python` names (the default is the one running
   the runner). A model with no price is refused by `keeplane benchmark run` before
   the first task, and every run has a cost limit (`--max-usd`, $2 by default). Without a real model, `--keeplane "python3
   $PWD/tests/real_tasks/fake_keeplane.py" --keep-privileges` rehearses the whole
   run.
4. **Always remove what step 2 created**, even if a step failed:

   ```sh
   PYTHONPATH=.:components/control-plane .venv/bin/python -m tests.real_tasks.live_setup \
     --state /tmp/real-task-state.json --teardown
   ```

   It removes the models (and so the key Keeplane kept for them) and the
   developer. Setup writes each name to the state file before creating it, and
   removes everything itself if it fails. Teardown is safe to repeat.

The tasks run one at a time: the command reads `keeplane usage --json` before and
after each task and takes the change in the model's "This month" row. Don't use the same account for anything else
while it runs. A run that recorded no tokens (killed or failed) shows "no tokens
recorded" and no cost, never $0.

## Run it in CI

The **Real task set** workflow (`.github/workflows/real-task-set.yml`) runs only
when started by hand from the Actions tab. Give it a comma-separated list of
models; by default it uses `claude-sonnet-5-5` when the `LIVE_ANTHROPIC_API_KEY`
secret exists and `gpt-5-mini` when `LIVE_OPENAI_API_KEY` does. With neither
secret it prints a notice and stops. The key is masked, kept in a file only the
runner can read, and removed before the tasks start. The workflow fails unless
the preview says it started in real-provider mode, and an **always-run** last
step removes the models, the key with them, and the developer.

The tasks run in a container as root only for setup and for `keeplane benchmark
run` itself. `keeplane code` and the coding runtime run as uid and gid
65534 and the scoring as 65533, both with no extra groups; the turn sees only the developer's home folder and the
working copy of the task. The checkout (with the hidden tests, the reference
solutions and the preview's credentials) is mounted read-only where that user
cannot read it; the copy of the CLI that the turn runs from has the benchmark suite
left out, and the command reads the suite from the checkout. The container has no
Docker socket, and `keeplane code` never has a key in its environment.

`--sandbox-users` is for the disposable container only. As root it runs the turn
as uid 65534 and scoring as 65533 and **kills every process of those two users**
after each task, so never use it on a machine with other users or other work.
As root without it (or `--keep-privileges`, which runs everything as root for a
rehearsal with the fake command) the runner stops with a message. A scratch
folder the model swapped for a link or left unremovable is logged and skipped,
and the run goes on.

## How scoring is protected

After the run, every process the model's user still has is killed, so nothing it
started can outlive the task. The command then reads each scored file as root
only through real directories, never following a link (a working copy swapped for
a link to somewhere else counts as missing), and copies only those files into a
new folder beside the pristine hidden tests. pytest runs there with Keeplane's
own `pytest.ini`, `python -I`, `--noconftest`, no plugin autoload and a JUnit
report with a random name, as a second unprivileged user (uid 65533) the model
never ran as, so a `pytest.py`, `conftest.py` or `json.py` the model left cannot
take the place of the test tools. The command never runs git or tests inside the
working copy after the model has finished. A test run that never finished, or
tests the code deleted, count as failed: the total is never below the expected
number of tests.

What remains: the model's own code runs inside that pytest process, so a
deliberately hostile solution could still print or write a false result for its
own run. It cannot reach the other tasks, the key or the checkout. Read the
logs and the diffs when a score looks too good. A task whose answer needs a file
other than the ones its scored files name scores that extra file as missing.

## Read the results

The run writes these to the output folder, none of them committed:

- `results.md`, a table with one row per task and model: tests passed out of
  the total, input and output tokens, Estimate, seconds and the exit
  status of `keeplane code` (`timeout` when it ran past `--timeout`), and a line
  for a model whose run stopped early (the cost limit, or "the model's tool calls
  fail");
- `results.json`, the same rows with the tool calls and how many failed, and the
  reason a run stopped;
- one `<model>.report.json` for each model: the full benchmark report;
- `logs/`, each run's CLI output.

`n/a` tokens mean `keeplane usage` could not be read before or after the run.
"no list price" means the model has no row in the price list, so no cost is
claimed. In CI the same table is in the job summary and a notice, and
`results.json`, `results.md`, the model reports and the logs are the uploaded artifact. They are copied as root
into a fresh folder with safe names first, so the uploader can read them.
