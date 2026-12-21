# An admin uploads a cost report

Spec 020 story A3, task 020-04 (the file half), ADR 037 section 3.1 question 3. No
provider is contacted. Run
`python -m pytest tests/unit/test_cost_report_file.py tests/integration/test_cost_report_upload.py`.
The guide is [`cost-sources.md`](../../docs/guide/cost-sources.md#uploading-a-cost-report).

| Case | Expected result |
| --- | --- |
| CRU-01 A good file | Rows come back with the day, the model trimmed, the dollars as `Decimal`, and the optional counts or `None`; columns may be in any order. |
| CRU-02 Plain differences | A byte order mark and CRLF line ends are accepted. |
| CRU-03 A file not read | Not CSV, an unknown header, an unknown or repeated column, an empty file, a header only, a row with the wrong number of cells, an unclosed quote or text that is not a string is refused with a reason. |
| CRU-04 Row cap | 2 000 rows are read; 2 001 are refused. |
| CRU-05 Dollars | Plain decimals from 0 up to but not including 10 000 000, at most 8 decimal places; NaN, Infinity, exponents, signs, separators, blanks, spaces, other digits and a leading or trailing point are refused. No float. |
| CRU-06 Counts | Non-negative whole numbers below 10^15, or empty; anything else is refused. |
| CRU-07 Day | Strictly `YYYY-MM-DD`, a real date, from 2020-01-01 and not after today (UTC). |
| CRU-08 Model | 1 to 256 printable characters, trimmed; control characters are refused; quoted commas are kept. |
| CRU-09 Repeats | A second row for the same day and model is refused and names its line. |
| CRU-10 No echo | No reason repeats the content of a cell or a header. |
| CRU-11 The source | `report-file` is built in, answers question 3, is reserved on both sides and is reached through the registry; `ReportRow` keeps its old callers and the two interface copies are identical. |
| CRU-12 One reader per shape | A reader for another shape is one function added to `READERS`, chosen by the header line. |
| CRU-13 Upload | An admin's upload is kept and answered with the days, models, row count and unmatched models. |
| CRU-14 Unmatched | A report model that is no model's provider name on the connection is named and still saved. |
| CRU-15 Not read | The answer is 400 `The report wasn't read` with a reason; nothing is saved. |
| CRU-16 The same days again | The file's days are replaced for that connection; its other days and other connections are untouched. |
| CRU-17 A failed upload | A refused file, or a failure while saving, leaves the earlier upload as it was. |
| CRU-18 Who | Signed out gives 401 and a developer 403, for GET and POST; the file is not read. |
| CRU-19 Header | A change without Keeplane's action header is 403; a body that is not an object is 400. |
| CRU-20 Connection and body | An unknown connection is 404; a missing or non-text field is 400. |
| CRU-21 Size | A file over the view's 60 KiB is refused with "too large; upload fewer days"; a request over the server's body cap, also one made large by JSON escaping, gets the same answer on this path only; other paths keep the generic 413. |
| CRU-22 GET | Each connection with the days its report covers and when it arrived, or `null`; no figure per developer. |
| CRU-23 Stored | Only the listed columns, no file name or text; one row per connection, day and model; a removed connection takes its rows. |
| CRU-24 Audit | One entry per accepted upload (who, connection, days, row count); none for a refusal; no file content. |
| CRU-25 Registry | The upload view asks `cost_sources.get("report-file")` and does not import the reader's function. |
| CRU-26 Migration | 0009 applies and reverses. |
| CRU-27 One step | The models are matched inside the save; a failure there saves nothing. |
| CRU-28 Removing a connection | The audit entry says its cost report's days were removed too, when it had any. |
