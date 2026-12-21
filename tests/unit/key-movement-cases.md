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
| KM-22 One allow-list | `key_movement.compare(senders)` gives a figure only if some sender sent requests and every sender that sent requests has a start and an end reading on the same keys (no end before its start) and a known cost; otherwise no figure and one plain reason. |
| KM-23 Nothing sent | A sender that sent nothing (no request counted, cost zero) is left out whole, readings included. |
| KM-24 Each check | Empty or unreadable start or end, a changed key, an end before its start, an unknown cost: each is "not compared"; a start handed in has no time and still counts. |
| KM-25 The keys | The movement is summed over exactly the keys the senders used, each once, from the earliest start to the latest end. |
| KM-26 Every kind in every state | Backtest half, build, benchmark executor and advisor, each with no readings block, empty start, start without end, a key change, another key, nothing sent and an unknown cost. |
| KM-27 The reviewer's benchmark numbers | A pair with one model unread is not compared, whichever the unread model's cost. |
| KM-28 The reviewer's halves | The halves that once leaked a figure are not compared. |
| KM-29 Kept baseline and two keys | A kept half adds neither readings nor cost; two fresh halves on two keys that moved what they cost show no line. |
| KM-30 Only `compare` | No other code works out the figure; `lines`, `unexplained_line` and the stored figure refuse anything that is not a `Comparison`. |
| KM-31 A pair run | A run on a pair with both models read stores a figure; with one unread it stores null and the reason. |
| KM-32 The window | For one key the start is the lowest amount and the end the highest, whatever the times (a start handed in has none); one reading on a key is no movement. |
| KM-33 Switched off | With the shipped setting `compare` gives no figure and the reason "not built yet"; no benchmark or backtest output carries a figure or a comparison line. KM-22 to KM-31 run with the switch on. |
