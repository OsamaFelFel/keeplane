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
| BX-09 | Run three models with a run limit. | They run in order, each with the lower of its own limit and what is left; none starts once the real costs reach the limit. |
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
