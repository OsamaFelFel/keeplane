# Real task set

A thin runner for the ready-made benchmark: five small, original Python tasks
scored by hidden tests, now the suite `ready-made` in the CLI package
(`components/cli/benchmark_suites/ready-made/`), run by `keeplane benchmark run`. See the
[guide](../../docs/guide/real-task-set.md) for how to run it and read the
results.

| File | Purpose |
| --- | --- |
| `solutions/<id>/` | A reference solution, used only to prove the tests can pass; not shipped in the wheel |
| `run.py` | The thin caller of `keeplane benchmark run`: `python3 -m tests.real_tasks.run --models M --out DIR` |
| `live_setup.py` | Adds real models and signs a developer in on a real-provider preview, after real-mode, price and server checks; `--teardown` removes them |
| `measure.py` | Helpers of the benchmark workflow: reads each model's rates, checks the limits, runs several models and a pair, writes the report ([guide](../../docs/guide/benchmark.md)) |
| `fake_keeplane.py` | A stand-in `keeplane` for tests and rehearsals |

The unit tests in `tests/unit/test_benchmark.py` check every task (the
starting repo fails its tests, the solution passes them), the scoring, the
cost, the stops and the extension points against the fake command; the ones in
`tests/unit/test_real_task_set.py` check the runner. They need no
key and run with the other unit tests. One task end to end with the
`journey_coder.py` fixture is not added to a CI job: the fixture only fixes
`calc.py` in the journey's own sample repo, and the journey's job already
covers the CLI path it uses.

Plain-English cases for the unit tests: `tests/unit/real-task-set-cases.md`.
