# Run the real task set

The real task set is five small Python tasks with hidden tests. It runs each
task through `keeplane code` on a real model and records, for each model and
task, how many hidden tests passed, the tokens used, the estimated cost and the
time taken. Use it to see what a model really does through Keeplane, and what it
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

Each task is a starting repository and a prompt. The scoring tests are kept
outside the repository the model sees. After the run the runner copies the
pristine tests over anything the model changed and runs pytest, so the score
counts only the model's code, not edits to the tests.

## Run it on your computer

1. Start the preview with real providers: `KEEPLANE_REAL_PROVIDERS=1 python3
   deploy/local/up.py`.
2. Put your provider key in a file only you can read (`chmod 600`), then add the
   model and sign a developer in:

   ```sh
   PYTHONPATH=.:components/control-plane .venv/bin/python -m tests.real_tasks.live_setup \
     --model claude-sonnet-5-5 --anthropic-key-file ~/keys/anthropic --home /tmp/real-task-home
   ```

   The key goes from the file to your own Keeplane app only. It is never printed.
3. Run the tasks as that developer, with the coding runtime on `PATH`, writing
   results outside the repository:

   ```sh
   HOME=/tmp/real-task-home PATH=/tmp/real-task-home/bin:$PATH \
     python3 -m tests.real_tasks.run --models claude-sonnet-5-5 --out /tmp/real-task-results
   ```

   `--tasks fix-chunk-bug` runs one task. `--list` lists the tasks. Install
   `pytest` for the Python that `--python` names (the default is the one running
   the runner). Without a real model, `--keeplane "python3
   $PWD/tests/real_tasks/fake_keeplane.py"` rehearses the whole run.

The tasks run one at a time, because the CLI prints usage only as a table: the
runner reads `keeplane usage` before and after each task and takes the change
in the model's "This month" row. Don't use the same account for anything else
while it runs.

## Run it in CI

The **Real task set** workflow (`.github/workflows/real-task-set.yml`) runs only
when started by hand from the Actions tab. Give it a comma-separated list of
models; by default it uses `claude-sonnet-5-5` when the `LIVE_ANTHROPIC_API_KEY`
secret exists and `gpt-5-mini` when `LIVE_OPENAI_API_KEY` does. With neither
secret it prints a notice and stops. The key is masked, kept in a file only the
runner can read, and removed before the tasks start. `keeplane code` never has
it in its environment.

## Read the results

The run writes three things to the output folder, none of them committed:

- `results.md`, a table with one row per task and model: tests passed out of
  the total, input and output tokens, estimated cost, seconds and the exit
  status of `keeplane code` (`timeout` when it ran past `--timeout`);
- `results.json`, the same rows with the per-model token and cost detail;
- `logs/`, each run's CLI output.

`n/a` tokens mean `keeplane usage` could not be read before or after the run.
"no list price" means the model has no row in the price list, so no cost is
claimed. In CI the same table is in the job summary and a notice, and
`results.json`, `results.md` and the logs are the uploaded artifact.
