# The cost ledger

No network; run `python -m pytest tests/unit/test_cost_ledger.py`. The module is
`components/cli/cost_ledger.py`, carried a second time in the server. Nothing in the product uses it yet;
the guide is [`cost-sources.md`](../../docs/guide/cost-sources.md).

| Case | Expected result |
| --- | --- |
| LED-01 Charged | Every request has a charge: the record is the sum of the charges. |
| LED-02 Dearest per task | A request without a charge counts at the dearest charge of its own task, never of another task. |
| LED-03 Unanswered | A request sent and never answered counts at the dearest charge of its task. |
| LED-04 No charge in a task | Each such request counts at its own estimate; with none, it is counted as unpriced and never as zero. |
| LED-05 Estimated | No charge at all: the record is the sum of the estimates; requests with no estimate are unpriced. |
| LED-06 No requests | Record 0, basis estimated, all counts 0. |
| LED-07 Readings | The unexplained amount is the signed difference of the readings less the record; missing readings or record give none; a reading that goes down is refused. |
| LED-08 From sums | Charged, estimated and partly charged (the larger of charges and estimate) from sums only; more charged than requests is refused. |
| LED-09 The label | One of three fixed phrases. |
| LED-10 Bad values | NaN, infinite, negative, bool and float money are refused; so are a bad flag, an unhashable task and a wrong type of request. |
| LED-11 Properties | The record is never below the charges and the order of requests changes nothing. |
| LED-12 One file | The two copies are equal, no product module imports the ledger, and it imports only the standard library and its sibling. |
