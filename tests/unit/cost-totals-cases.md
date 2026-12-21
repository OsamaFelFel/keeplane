# The estimate against what confirms it

Spec 020 stories A1, A2 and A4, task 020-05 (the totals half). No provider is contacted. Run
`python -m pytest tests/integration/test_cost_totals.py`.
The guide is [`cost-sources.md`](../../docs/guide/cost-sources.md#the-estimate-against-what-confirms-it).

| Case | Expected result |
| --- | --- |
| CT-01 A day the report covers | Confirmed is the report's figure for all the day's requests, confirmed by the provider's report. |
| CT-02 A day the report does not cover | The day stays an estimate; the estimate covers every day, Confirmed only the covered ones. |
| CT-03 A day not final | A report day marked not final confirms nothing. |
| CT-04 The two differ | More than one cent and more than 5% of the estimate of the same days; exactly a cent or exactly 5% does not differ; with an estimate of zero a cent is the limit. |
| CT-05 Totals, not people | A developer's usage answer is byte for byte the same before and after an upload. |
| CT-06 One figure is never made from the two | The estimate covers every request and Confirmed only the confirmed ones, report days and answers kept apart. |
| CT-07 Some requests have no charge | Confirmed is the sum of the charges and "k of n requests"; a partly charged hourly row stays out of the difference. |
| CT-08 Report over answers | For a day with both, the report is what confirms. |
| CT-09 Rows | Models on one provider model of one connection are one row; the same provider model on two connections is two. |
| CT-10 Unmatched report row | A report row that matches no model is a row with an estimate of 0, never dropped. |
| CT-11 No price | A model with no price has no estimate and no difference; its answers still confirm. |
| CT-12 Partial estimate | Hours before the origin was recorded are left out, flagged, and not compared. |
| CT-13 Periods | Today, this month and last month in UTC, at month and year edges. |
| CT-14 Empty installation | No rows and no connections. |
| CT-15 Who | Signed out 401, developer 403, a bad period 400. |
| CT-16 Equality | One developer's estimate equals the figure of `add_estimates`; many developers add up. |
| CT-17 Queries | The number of queries does not grow with the number of developers. |
| CT-18 No developer | No user ID, name, email or key naming one is in the answer. |
| CT-19 No connection | A model with no connection is not in the answer. |
| CT-20 Money | Money is a string with 8 decimal places. |
| CT-21 Connections | Each connection says answers, uploaded reports or none, with the days covered. |
| CT-22 Price list | The answer carries the price list's date. |
| CT-23 Read only | Reading runs only SELECT statements. |
| CT-24 Outside the period | Report days outside the period are not in it. |
| CT-25 Known model, report, no usage | The row lists the model; only a report line no model matches has no models. |
| CT-26 No provider model | A model with no recorded provider model is a row of its own and is never matched to a report line, even one named like its ID. |
| CT-27 Priced, unpriced hours, beside an unpriced model | `no_price` is false; the estimate is the priced sum (0) and partial, equal to the developer's own. |
| CT-28 First priced hour | Usage in the first priced hour is priced; the hour before is not. |
| CT-29 Not final, no usage | Such report days do not change the status. |
| CT-30 All days | A day confirmed by answers beside an unconfirmed day is partly confirmed. |
| CT-31 No price, days with and without requests | Only days with unpriced usage are left out of the comparison; a final report day with no requests is compared with an estimate of 0 (a cent is not a difference, more is). |
| CT-32 Connections | How a connection is confirmed is the same for today, this month and last month: reports first, then charged answers anywhere in the retained usage, else none. |
