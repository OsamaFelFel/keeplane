# A turn stops at its own cost cap

ADR 029 and ADR 035 section 9. Stand-in gateway on loopback, no model; run
`python -m pytest tests/unit/test_case_cost_cap.py`. The backtest side is KBT-50 to
KBT-52 in [the backtest cases](knowledge-backtest-cases.md).

| ID | Plain-English action | Expected result |
| --- | --- | --- |
| CC-01 | A turn that would send ten requests of $0.10 each runs with a cap of $0.25. | The first three are answered and counted; the third takes the cost past the cap. Each later request is refused (403) and never reaches the gateway; the relay marks the turn as capped. |
| CC-02 | The cap is $0.15 and the second request takes the cost to $0.20. | That request is finished and counted (the cap can be passed by one request); the next is refused. |
| CC-03 | The provider's charge is above the estimate, below it, or the model has no rates. | The cost so far is the larger of the estimate and the charges; with no rates only the charges count. |
| CC-04 | A request has new, cache write, cache read and output tokens at four different rates. | Each kind is priced at its own rate. |
| CC-05 | A turn runs with no cap. | Nothing is refused or marked; every request is counted. |
| CC-06 | A cap of 0, below zero, text, not a finite number, a boolean or a float; rates with fewer than four prices. | The relay is refused with a plain error. |
| CC-07 | The cap is reached while the runtime is still running. | The runtime is stopped like one at its time limit (a `TimeoutExpired` of its own kind), within seconds, and what it had printed is kept. |
| CC-08 | A runtime reaches its time limit, or finishes, while a stop event is given. | The time limit is still a plain time-out; a finished turn returns its output. |
| CC-09 | `keeplane code --max-usd 0.75 --cost-rates ...` stops at its cap; options that are not costs; no option. | The cap and rates are passed on; the command prints the partial output and "stopped at its cost cap of $0.75", and exits 125 (a time limit stays 124). A bad cost is refused with status 2. With no option nothing about a cap is passed. |
