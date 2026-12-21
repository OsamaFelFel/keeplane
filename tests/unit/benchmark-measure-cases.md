# Benchmark measurement cases

**Edition:** Open Source. ADR 035 section 8, task 017-09. Tests:
`test_benchmark_measure.py` (the helpers in `tests/real_tasks/measure.py`, the
connection mode of `live_setup.py`, and the text of `benchmark.yml` and
`knowledge-backtest.yml`), and `test_knowledge_backtest.py` for the trimmed results
by condition. Nothing here needs Docker, a key, a model or the network: the
provider's list is given as data and the runs are a stand-in that writes reports.
Run with `.venv/bin/python -m pytest tests/unit/test_benchmark_measure.py`.

| ID | Plain-English check | Expected result |
| --- | --- | --- |
| BX-01 | Give `models` as `id=provider:model` entries, including a `:free` name. | Each is split into the Keeplane id, the provider and the provider's own name. |
| BX-02 | Give an empty list, a missing `=` or `:`, an unknown provider, an upper-case id, text with `{env:` or `{file:`, a model twice, or more than 8. | The input is refused before anything is paid for. |
| BX-03 | Give a pair whose models are not both listed, are the same, or whose name is not lower case. | It is refused; a good pair is accepted. |
| BX-04 | Give limits of 0, below 0, above 5 per model or 15 in all, or not a number. | They are refused; empty means 2 and 6. |
| BX-05 | Read per-token prices from the provider's list. | Input, output and cache read (and cache write when listed) become dollars per million with at most four places, dated, with the source "openrouter /models". |
| BX-06 | Give a `:free` model, listed or not. | Its rates are 0. A model that is not listed, or has no prompt and completion price, or a negative one, is refused. |
| BX-07 | Read the list from a non-https address, one with a user, a query or braces, or let the read fail. | It is refused; a failure names only its kind, never the text. |
| BX-08 | Read the key's usage, or a document, from an address that redirects. | The key is read from a private header file and goes only into the first request; every redirect is refused, so the key never reaches the redirect target; the output holds numbers only. |
| BX-09 | Run three models with a run limit. | They run in order, each with the lower of its own limit and what is left; none starts once the costs counted for the limit reach it. |
| BX-10 | A model's report has no cost, or it left no report. | Its whole limit counts, so the run's limit still holds; a refusal before any task counts nothing. |
| BX-11 | Give a pair when the command has no `--pair`, when the server sets no pair, or when the command itself refuses pairs. | The pair row says "not run: pairs not available"; the models still run. |
| BX-12 | Give a pair that can run. | It runs after the models with the executor as its model, and its report is kept as its own file. |
| BX-13 | Build the report. | One table row per model (id, provider model, finished/planned, cost per finished task, total cost, seconds, failed tool-call share, stopped), "Five tasks are too few to judge." right after the table, the pair rows, and the two yes/no lines, each ending with the same sentence. |
| BX-14 | The pair's rows or a needed cost are missing. | The yes/no lines say "not run" or "not known"; they never guess. |
| BX-15 | Set up a connection. | One `openai_compatible` connection with the key read from a file, then each model on it with its own rates, approved for the default class; the key never appears in an error. |
| BX-16 | Give connection options that are not https, have no key file or models, or hold a model name with braces. | Setup stops before a key is sent. |
| BX-17 | Set a pair on a server that has no pairs. | The setup goes on and records why; the pair is reported as not run. |
| BX-18 | Tear down with nothing registered, or with an older state file. | It succeeds and changes nothing. |
| BX-19 | Read `benchmark.yml`. | Manual start only; five inputs (with the `suite` choice); limits default 2 and 6; each secret named once, in the first step, masked and in a 0600 file; the tasks get no key; the key files and the usage header file are removed right after setup (a second job reads the key usage after the run); timeout 150 minutes; the pair, models, developer and connection are always removed before the preview stops; artifact for 30 days with no key. |
| BX-20 | Read `knowledge-backtest.yml`. | A `provider` and a `provider_model` input; both secrets named once each; the connection model is set up from a key file path; every price list use follows the model's own rates; the limit rule is unchanged. |
| BX-21 | Read the backtest's report. | A "Trimmed results by condition" table shows the number of trimmed results and cases for each condition. |
| BX-22 | Read `benchmark.yml` for the Java tier. | Before the step that reads a secret: a JDK set-up pinned by commit and a jar fetch with its SHA-256 checked, neither with a secret; the jar is mounted read-only for root and the run gets `--suite ready-made-java --junit-jar ... --timeout 900 --score-timeout 600`. |
| BX-23 | A harder-tier measurement where every model finished every task. | The report says the tier was too easy for these models; with one model short of all tasks, or another suite, it does not. |
| BX-24 | Give `tasks` as ids of the chosen suite, separated by commas or spaces. | The ids are kept in the order given and passed to `keeplane benchmark run --tasks`; empty means every task. |
| BX-25 | Give a task id the suite does not have, an id twice, an id with upper-case letters, braces or other characters, or more ids than the suite has tasks. | The run is refused before any model request; an unknown id is named, a bad one is never echoed. |
| BX-26 | Run only some tasks. | The report says which tasks ran, the finished counts use only them, and the "tier was too easy" note is not written for a part of the tier. |
| BX-27 | Set `pair_only` to yes with a pair on a server with pairs. | The models are registered as usual but none runs alone; only the pair runs inside the same limits. |
| BX-28 | Set `pair_only` to yes with no pair, or when the benchmark command offers no pairs. | It is refused with a plain message before any model request; a pair that cannot run at run time fails the run. |
| BX-29 | Read the report of a `pair_only` run. | The members are not shown as "not run" rows, and the two pair answers say the members were not run alone in this run, with no yes or no. |
| BX-30 | Read `knowledge-backtest.yml` for provider openrouter. | A job before the case jobs reads the key's usage and limit; a last job reads them again, shows before, after and the difference and keeps the numbers in a small artifact; each sees the secret in its first step only, masked, in a 0600 file, removed at the end; a missing secret skips with a notice and never fails the run. |
| BX-31 | Give `max_usd_per_task` (empty, valid, 0, above the model's limit, not a number). | Empty means no cap of a task's own; a bad one is refused before anything is paid for; it reaches the benchmark command as `--max-task-usd` only when given, and only through `env:`. |
| BX-32 | A model spent most of the run's limit. | The next model's limit is what is left, and each of its tasks is capped at what is left of that. |
