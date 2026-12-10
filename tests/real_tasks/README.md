# Real task set

Five small, original Python tasks scored by hidden tests, and the runner that
sends them through `keeplane code`. See the
[guide](../../docs/guide/real-task-set.md) for how to run it and read the
results.

| File | Purpose |
| --- | --- |
| `tasks/<id>/task.json` | The prompt, title and the number of hidden tests |
| `tasks/<id>/repo/` | The starting repository the model gets |
| `tasks/<id>/scoring/hidden_tests.py` | The scoring tests; never copied before the run |
| `tasks/<id>/solution/` | A reference solution, used only to prove the tests can pass |
| `run.py` | The runner: `python3 -m tests.real_tasks.run --models M --out DIR` |
| `live_setup.py` | Adds real models and signs a developer in on a real-provider preview, after real-mode, price and server checks; `--teardown` removes them |
| `fake_keeplane.py` | A stand-in `keeplane` for tests and rehearsals |

The unit tests in `tests/unit/test_real_task_set.py` check every task (the
starting repo fails its tests, the solution passes them), the scoring, the
token and cost records and the runner against the fake command. They need no
key and run with the other unit tests. One task end to end with the
`journey_coder.py` fixture is not added to a CI job: the fixture only fixes
`calc.py` in the journey's own sample repo, and the journey's job already
covers the CLI path it uses.

Plain-English cases for the unit tests: `tests/unit/real-task-set-cases.md`.
