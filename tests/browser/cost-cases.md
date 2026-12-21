# Cost React browser cases

These cases use a real Chromium browser and the locally built React UI. The Cost answers are controlled with route fakes, so the screen is tested without any provider or stored figures. Run `cd tests/browser && npm test -- cost.spec.ts`. The cases take no screenshots, so they pass on any machine.

| ID | Plain-English case | Expected result |
| --- | --- | --- |
| COST-BR-01 | Open Cost with one row in each state: confirmed by answers, partly confirmed, differs, confirmed by a report, estimate only. | Each row shows its figures and its status words as `Cost.dc.html` does. No "Why" is offered. The footer names the price list date. A per-developer field in the answer is not shown. The second table shows each connection's way of being confirmed. |
| COST-BR-02 | Choose Last month, then Today, in Show. | The screen asks for `last_month`, then `today`, and shows each answer. |
| COST-BR-04 | Upload a file the server refuses with a reason. | The dialog stays open with "The report wasn't read", the reason, "Nothing was saved. Check the details and try again." The tables are not read again. |
| COST-BR-05 | Choose a file of 60 KiB and one byte. | The same alert shows the server's reason for a file that is too large, and nothing is sent. |
| COST-BR-06 | Narrow the window to 320px, then open the dialog with its alert showing. | The page and the dialog are no wider than 320px. |
| COST-BR-07 | Choose Upload report on a connection, choose a file and upload it. | The request carries the admin action header, the connection and the file's text. The dialog closes and both tables are read again. |
| COST-BR-08 | Open Cost with the browser in a time zone west of UTC. | A day the server names (the report's date, the days covered, the price list) is shown as that day, not the day before. |
