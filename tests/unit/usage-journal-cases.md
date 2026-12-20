# Every request is recorded as it returns

Task 017-15, ADR 029 and ADR 035 section 9. Stand-in gateway and server on
loopback; run `python -m pytest tests/unit/test_usage_journal.py`. The server's
side (a report ID counts once) is DU-25 in
[developer usage](../integration/developer-usage-cases.md).

| ID | Plain-English action | Expected result |
| --- | --- | --- |
| UJ-01 | A knowledge-base build asks the model twice and then stops with an error. Another build finishes normally. | Both requests are on the server before the stop, as two reports with an ID each. The stopped build's journal stays and the next command clears it without sending anything new that was accepted; the finished build leaves no file and sends each request once. |
| UJ-02 | A turn's process is killed after two answered requests (its journal stays); the next signed-in command runs, then runs again. A finished turn reports what its relay counted. | The first run reports the two requests once, with their cache counts and provider charge, and removes the journal; the second sends nothing. The file is mode 0600 in a 0700 folder. A finished turn's report has an ID and its journal is removed. |
| UJ-03 | A request was sent and never answered, with and without an earlier answered request; a request that was refused (4xx). | The unanswered one is reported as one request with no usage, priced at the earlier request (counted as estimated), or with no tokens when there is none. The refused one is not reported. |
| UJ-04 | A report reaches the server but the answer is lost (503), then the next command recovers the journal. | The report is sent again with the same ID, and the server counts it once. |
| UJ-05 | A journal for another account, and one for another server; either more than 30 days old; a journal of this account more than 30 days old that can't be reported; a journal of a turn that is still running. | Another account's or server's journal is left alone, unless it is over 30 days old, when it is removed unreported. This account's old journal is removed even when the server refuses it. A running turn's journal is locked, so it is not reported or removed. |
| UJ-06 | The journal folder is a link, or is readable by others; a journal file is mode 0644; a write to the journal fails. | The link and the open folder are refused (nothing is written through the link or read from it); the loose file is not read until it is private; a failed write never fails the turn. |
| UJ-07 | A turn through the relay whose requests carry the prompt, whose answers have text and whose provider errors have text. | The journal has only a header (format, ID, server, project, account, time) and per-request number, time, model, counts, charge and status class. None of the token, key, prompt, answer or error text is in it. |
| UJ-08 | A request is in flight when the turn is cut off (the relay stops waiting for answers). | The turn's counts include it as one request with no usage, and the journal has it as sent without an answer, so the next command reports it as estimated. |
| UJ-09 | An older CLI sends a report with no `report_id`. | It is sent and added exactly as before. |
| UJ-10 | `keeplane usage` is run with a journal left behind. | The journal is reported before usage is read. |
