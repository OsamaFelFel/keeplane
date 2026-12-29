# Request records

Spec 020, task 020-03: the receiver of the gateway's request records, off by
default. Run
`.venv/bin/python -m pytest tests/unit/test_record_reader.py tests/unit/test_request_records_gate.py tests/integration/test_request_records.py tests/integration/test_request_records_server.py tests/integration/test_request_records_databases.py`.
The PostgreSQL cases run only where `KEEPLANE_TEST_POSTGRES_*` names a
disposable server. No case calls a gateway or a provider; the one gateway post
used was recorded from the pinned version with made-up values.

| ID | Plain-English action | Expected result |
| --- | --- | --- |
| RR-01 | Read a post recorded from the pinned gateway. | Only the listed numbers and the request's id are taken; the log text and trace are never taken. |
| RR-02 | Read values of the wrong type or size, prices that are not small plain numbers, and providers of any name. | Each is "not known", never zero; the provider is one of four kinds. |
| RR-03 | Compare the lists of names that are kept, ignored and refused. | No name is in two of them. |
| RR-04 | Send a record with a content name, a repeated name, too many attributes, too deep a value, no id or a badly formed one. | That record alone is refused, with its reason. |
| RR-05 | Send bodies that are not an export, more than 600 records, and the largest and most awkward posts under 1 MiB. | Refused without their text, or read while other threads keep running; in the app image the reader is the pure-Python one. |
| RR-06 | Change each condition for records in turn: settings, per-copy checks, the record credential, port 3000, the listener, the age of the last check. | Records are on only while every condition is known to hold; no request asks a port. |
| RR-07 | Make entry checks: allowed, refused, the final check, an operator check, a request held back for personal data, with records off, faulty, and on the plain server. | Only an allowed request on the TLS server gets an id, also one held back and still allowed; a fault in records never changes the decision. |
| RR-08 | Deliver records for known, unknown, expired and used ids, one naming another developer, repeats, one whose id expires before it is stored, and text in every free field. | One row under the developer, project and model the id was given to; refusals are counted by reason; no text of the record is stored, logged or answered; usage totals do not change. |
| RR-09 | Post without the credential, while records are off, malformed, too large, too often, too many at once, and with storage that does not answer. | 403, 400, 413, 429 or 503 as fixed; 429 and 503 say when to try again; a sender without the credential uses up no place and no rate. |
| RR-10 | Ask for the receiver's address on each server, with records on and off. | The plain server, and the TLS server with records off, answer it as any unknown path. |
| RR-11 | Hold the database, give up a write, one whose commit ends later, let ids and records grow old, delete a user. | The check is answered without an id and counted once, and waiting counts are never counted twice; old rows go a few at a time; a user's rows go with the user. |
| RR-12 | Turn records on where they cannot run. | The admin view has one sentence with the reason; with the setting off it has no field. |
| RR-13 | Post over TLS to a running server: several posts on a connection, refusals with an unread body, a body that stalls or trickles, many posts beside entry checks. | A connection is never left out of step; a slow body is given up after 5 seconds; entry checks are answered; the server log holds no credential and no body. |
| RR-14 | Deliver one record to two receivers at the same moment, on SQLite and PostgreSQL. | One row; the other counts it as sent again. |
| RR-15 | Look for the record credential after posts that are accepted and refused. | It is in no log, error, answer or environment variable. |
| RR-16 | Ask for ids while the table is locked, while the server does not answer, and while one 600-record post at a time, and two sent at once, are written. | An id waits at most its limit; ids are given again afterwards; no id is lost beside record writes. A post's 600 records are written in 12 transactions. On SQLite fewer than 12 record transactions go before a waiting id; on PostgreSQL an id is given while a 600-record write is held open, before it is released. Neither the ids nor the posts beside each other are held to the product's time limits. |
