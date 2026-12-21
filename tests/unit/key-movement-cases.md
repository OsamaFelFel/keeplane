# A run's total limit counts the key's own usage

A run may stop earlier than before, never later; with no reading every output is today's.
No provider is contacted: readings are made up. Run
`python -m pytest tests/unit/test_key_movement.py` and the new case in
`tests/unit/test_knowledge_backtest.py` (`test_the_key_s_own_usage_counts_against_the_limit_and_only_ever_stops_earlier`).
The guides are [`benchmark.md`](../../docs/guide/benchmark.md) and
[`knowledge-backtest.md`](../../docs/guide/knowledge-backtest.md).

| Case | Expected result |
| --- | --- |
| KM-01 Never later (benchmark) | For many generated sequences (zero, lagging, failing, decreasing, other runs' spending, two keys, a replaced key, no reading) the run's total limit stops at the same task as the old rule or earlier; where both stop at the same task the line is the old one, byte for byte. |
| KM-02 Never later (backtest) | The same for the hold before a case and the projection after one, against the old rules copied into the test. |
| KM-03 No reading | No reading, an empty answer or a failed one: the movement is None and every output is today's; `larger` is unchanged. |
| KM-04 Counted once | Two models on one key count the key once; two keys add. |
| KM-05 Never below zero | A key whose reading went down counts 0. |
| KM-06 A failed reading | Noted once, never stops the run; a later good reading counts again. |
| KM-07 A changed key | No reading for that model from then on, noted; a start that failed leaves the model uncounted. |
| KM-08 A handed-in start | `--key-start` is the start; a key that does not match is not counted for the whole run, noted once. |
| KM-09 Repeated `taken_at` | Used as it is; nothing waits. |
| KM-10 The option | Good values are parsed; bad values and a key given twice are refused plainly (status 2); the `reading` command prints only the route's own fields. |
| KM-11 The unexplained line | Only when the movement is above the cost of record by more than max($0.01, 5%). |
| KM-12 A run | The benchmark stops on the key with a line of its own, the report and JSON gain the readings, the movement and the unexplained amount; a quiet key or a failing reading leaves the plain run. |
| KM-13 Older results | A report or results file without the readings loads and renders as before. |
| KM-14 Two halves | The merged report shows the whole key from the earliest start to the latest end, saying so. |
| KM-15 Holds stay | A half's holds and caps are today's; only the total can stop it earlier. |
| KM-16 The setup | The workflow's setup turns the reading on in a request of its own, after the connection and its models exist. |
| KM-17 No failure | If that request fails or raises, the setup goes on, prints one fixed line and nothing the server said. |
| KM-18 Workflows | The workflow files gain comment text only. |
