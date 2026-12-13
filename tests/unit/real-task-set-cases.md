# Real task set cases

**Edition:** Open Source. Milestone "A real coding task on a real model", step 3.
Tests: `test_real_task_set.py` (the runner, which now calls `keeplane benchmark run`;
the tasks, scoring and the command are in `benchmark-cases.md`). Nothing here needs
Docker, a key or a model: the runner is driven with a fake `keeplane` command (`tests/real_tasks/fake_keeplane.py`).
Run with `.venv/bin/python -m pytest tests/unit/test_real_task_set.py`.

| ID | Plain-English check | Expected result |
| --- | --- | --- |
| RT-01 | Look at each task's starting repo and reference solution. | The start fails some hidden tests and the solution passes all of them; the model's folder holds no tests or solutions. |
| RT-02 | Read a usage table the CLI itself printed. | The runner reads each model's "This month" tokens; unreadable output is reported as unavailable. |
| RT-03 | Run every task on two models with the fake command. | One row per task and model with tests passed, tokens, cost, seconds and exit status, in results.json and results.md. |
| RT-04 | Run a model with a list price and one without. | The priced model gets tokens times its list price; a model with no price stops the run before any task starts. |
| RT-05 | Run a task whose run recorded no tokens. | The cost is empty with the note "no tokens recorded", never $0. |
| RT-06 | Leave a `pytest.py`, `json.py` or `conftest.py` that fakes a perfect score, or a symlinked source file, in the working copy. | They are not used: the score is what the untouched code earns. |
| RT-06b | Replace the working copy with a link to the reference solution, or put a link in the path above it. | The source files count as missing; nothing is read through the link. |
| RT-06c | Leave a background process (even in its own session) that rewrites the scoring run's junit report. As root only. | Every process of the CLI's user is killed before scoring, scoring runs as a different user, and the score is what the untouched code earns. |
| RT-06d | Let the CLI leave a detached background process. As root only. | No process of that user is left after the task. |
| RT-07 | Overwrite the scoring test inside the working copy. | The pristine test is used; the score is unchanged. |
| RT-08 | Run as root. | `keeplane` and the scoring run as uid and gid 65534 with no extra groups. |
| RT-09 | Let a run fail, or hang past its time. | It is recorded with its exit status or `timeout`; the other tasks still run. |
| RT-10 | Give the runner a secret-looking environment variable, a model name starting with `-`, or an output folder inside the repo. | The variable never reaches the CLI; the name and the folder are refused. |
| RT-11 | Set up with a server that is plain `http` away from this machine, an unpriced model, or a preview whose provider address is not empty or cannot be read. | Setup stops before a key is sent. |
| RT-12 | Tear down with nothing registered, twice. | Both succeed and change nothing. |
| RT-13 | Read the workflow. | Manual start only; each secret named once in the first step, masked, private file, notice when absent; real-provider mode must be confirmed; the tasks get no key, no Docker socket and a read-only checkout; the models and developer are always removed before the preview stops; the artifact holds no key. |
| RT-14 | Run as root without `--sandbox-users` or `--keep-privileges`, or pass `--sandbox-users` as a normal user. | The runner stops with a message and starts nothing; users are only dropped and killed when the container is declared. |
| RT-15 | Swap a task's scratch folder for a link. | The failed removal is logged and the run goes on. |
