# Knowledge base backtest cases

**Edition:** Open Source. Spec 013 K4, ADR 031 section 5, task 013-03. Tests:
`test_knowledge_backtest.py`. Nothing here needs Docker, a key, a model or a
network: the runner is driven with a stand-in `keeplane` command
(`tests/support/fake_backtest_keeplane.py`) on a small fixture Git history. Run
with `.venv/bin/python -m pytest tests/unit/test_knowledge_backtest.py`.

| ID | Plain-English check | Expected result |
| --- | --- | --- |
| KBT-01 | Choose cases from a fixture history of merged pull requests, with a cutoff before the last one. | The most recent qualifying pull requests up to the cutoff, newest first; one that changes only tests, docs, workflows or Markdown, one that changes 13 scored files, and one merged after the cutoff are left out. The base commit is the parent of the earliest case. |
| KBT-02 | Look at the expected files of a change that adds one file and deletes another. | Only modified and added files count, not deleted ones, and never files under `tests/`, `docs/`, `.github/` or Markdown. They are read from Git when scoring; the cases file lists none. |
| KBT-03 | Make a requirement from a title that has a `type(scope):` prefix, paths, file names, a link and backticked text. | The prefix, paths, file names, links and backticked text are gone; the description is never used; at most 600 characters. |
| KBT-04 | Make a case folder from a commit whose later history holds a knowledge base. | It holds the parent commit's files, one commit and no other history, no `docs/knowledge` and nothing of the change. |
| KBT-05 | Run the with condition. | The knowledge base path is outside the case folder, the model's copy has no `backtest` folder and no links, the case folder holds no knowledge base, and the cases file is never passed. |
| KBT-06 | Run the without condition. | `--knowledge` is not passed, no knowledge base is found in the folder, and the prompt is the same as with the knowledge base. |
| KBT-07 | Score an answer against the expected files. | F1, recall and precision are right; an empty or wrong answer scores 0; an exact answer scores 1. |
| KBT-08 | Answer with tests or docs paths, or with more than 15 paths. | Excluded paths are dropped before scoring; more than 15 paths, none, or no JSON block scores 0 and is marked as no answer. The last JSON block counts, also inside the runtime's JSON events. |
| KBT-09 | Run both conditions on three cases. | Each case runs once per condition in its own folder with one commit; tokens come from the change in `keeplane usage`; cost is tokens times the list price. |
| KBT-10 | Read the report. | Totals and a per-case table for each condition, the build's tokens and cost when given, "n = 2, single run", and the verdict. Cases run under only one condition are left out of the comparison. |
| KBT-11 | Read the verdict for no gain, a gain under 0.05 and a gain of 0.05 or more. | "The knowledge base did not improve the score."; "...improved the mean F1 from X to Y, a gain within the noise of 20 cases from one run."; "...improved the mean F1 from X to Y." |
| KBT-12 | Set `--max-cost` below the cost of the cases. | The run stops before the next case once the estimate reaches it, says so in the results and the report, and keeps what it has. |
| KBT-13 | Put a secret-looking variable in the runner's environment. | It never reaches `keeplane`, and no results file holds it. |
| KBT-14 | Read the workflow. | Manual start only with model, max_cost and cutoff inputs; the key is named in the first step of each job only, masked and in a private file; the runs get no key, no Docker socket and a read-only checkout; the two conditions run in parallel on their own previews; models are always removed before the preview stops; artifacts hold no key. |
| KBT-15 | Make every case's `keeplane code` exit with an error, or answer with a JSON block only inside a tool's output. | Each run shows its exit status in the per-case table, the report says "N runs failed, so there is no verdict." in place of the verdict, and only the model's final text is read for the answer, never a tool's output. |
| KBT-16 | Run the with condition against a `keeplane code` with no `--knowledge`, a knowledge server that doesn't answer, or a knowledge base built at another commit; and run it with a working server. | The first three stop before any case is run. With a working one, knowledge tool calls are counted once per call and the report says "Knowledge tools used in N of M cases". |
| KBT-17 | Set `--max-cost` and make one run's cost impossible to estimate. | The run stops after that case and says the cost could not be estimated. |
| KBT-18 | Read the workflow's network steps. | The model's user is rejected on every interface except loopback (IPv4 and IPv6) before the build or any case, and a container as that user proves a canary connection fails and the preview is reachable, or the job fails. |
