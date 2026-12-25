# Gateway copies, Ask and key check cleanup cases

Run `python -m pytest tests/integration/test_gateway_copies.py`. The gateway
copies are in-memory gateways that share one store; the records are the app's
own. A later time stands for the waiting. No running gateway is used.

| ID | Plain-English action | Expected result |
| --- | --- | --- |
| GC-01 | Every copy shows an added model. | Ask sends one request; both copies are up to date and the change is listed as shown. |
| GC-02 | Ask while one copy is behind, cannot read the store, cannot be read, gives names only, has no confirmed guard or a guard for another state. | "not ready on every gateway copy"; no request is sent. |
| GC-03 | No copy is listed, or the list is unusable. | Ask refuses; nothing is shown as shown everywhere. |
| GC-04 | Customer-run, and a managed gateway with no guard to compare with. | No install: Ask and every answer are as before. |
| GC-05 | The Docker preview lists no copy. | The one gateway is read. |
| GC-06 | A copy's guard does not carry an added model. | Not yet shown, with the time left; behind after 300 seconds. |
| GC-07 | A copy's guard still carries a removed model. | The removal is named. |
| GC-08 | A copy has not loaded an added model. | Behind at once, the model named. |
| GC-09 | A copy fails every store read. | Behind, cannot read the store, after 3 reads 1 second apart. |
| GC-10 | A copy fails two store reads and then answers. | Up to date. |
| GC-11 | A copy gives no answer, then reports a failed reload. | Cannot be read; then behind. The gateway's text goes to the log only. |
| GC-12 | A file model with nothing enrolled; a set-up model in a form that is never enrolled. | Up to date; the model is marked never enrolled. |
| GC-13 | Ask the view as nobody and as an admin, twice. | 401; names and states only, no address, upstream name, fingerprint or gateway text; the second answer is cached. |
| GC-14 | Clean up with check models with and without approval, and similar names. | Only unapproved check models go, with a key file nothing else uses. |
| GC-15 | A check model cannot be removed. | Named in the log and in the view. |
| GC-16 | Retry a gateway write on a protected install and elsewhere. | Tried again on a protected install; once elsewhere. |
| GC-17 | Replace a key while one removal and one write back are lost. | On a protected install the check model is removed and the earlier definition is back. |
| GC-18 | A replacement is refused and undone; the next one's write back is lost once. | On a protected install the earlier definition is still the approved one. With one attempt it is not: replacing answers 409, and removing the model in the gateway and adding it again works. |
| GC-19 | Customer-run, and the check off, with one copy behind: Ask, Models and the view through their routes. | Ask answers as before and reads no copy; Models has no view; the view does not apply. |
| GC-20 | A developer asks the view. | 403. |
| GC-21 | A second model's key is replaced while the first one's check is at the provider. | Both answer 200 and both new key files exist. |
| GC-22 | A model's key is replaced while a connection's new key is being checked, with and without models on the connection. | Both answer 200; the connection's new key file exists. |
| GC-23 | Something else removes the check model during the check. | Nothing is changed and the answer says so; the new key file is dropped. |
| GC-24 | Remove a request's own check with each kind of read and delete answer. | Removed only by its own delete, or after one with no clear answer. |
| GC-25 | The new key file of a connection is gone before the key is saved. | Refused; the connection keeps its earlier key. |
| GC-26 | A leftover check names a file that a developer's own key uses. | The check goes, the file stays. |
| GC-27 | Clean up with a young, an old and a future-dated check, and the caller's own. | The young one stays; the caller's own goes. |
| GC-28 | Two changes 171 seconds apart on a copy that has both loaded. | Not yet shown, counted from the later one, each with its own "since". |
| GC-29 | A change made outside Keeplane; an empty table after an upgrade. | Not yet shown, since unknown; behind after it has been seen for 300 seconds. |
| GC-30 | A copy lists a name that is not text, too long, or too many names. | Cannot be read; Ask sends nothing. |
| GC-31 | A set-up model with a name the enroller leaves out. | Never enrolled; the copies are up to date. |
| GC-32 | A model was removed over a day ago and every copy shows it. | Its saved time is removed. |
| GC-33 | A copy's store rows carry an id that is not text. | Its store counts as not read: behind, cannot read the store; Ask sends nothing. |
| GC-34 | A second change made outside Keeplane, long after the view saw the first and was not read in between. | Not yet shown; behind once the new state has been seen for 300 seconds. |
| GC-35 | A copy has no confirmed guard, as while its enroller writes one, and the recorded changes are old. | Not yet shown; behind after 300 seconds. |
| GC-36 | Key checks named 60 and 61 seconds ahead of this clock. | The first counts as running and stays; the second is removed. |
| GC-37 | Ask gets a 200 from the model with an empty or null `choices` list. | 502: the model returned no answer. |
| GC-38 | Ask on the protected install gets a 500 with a text body for the store read. | 503: not ready on every gateway copy; none of the gateway's text. |
| GC-39 | Ask on the protected install gets another failed answer with a text body, from the store read or the model call. | The same status with a general message; the log names the status and the kind and length of the text, not the text. |
| GC-40 | The same 500 without the protected install. | Passed on as before. |
