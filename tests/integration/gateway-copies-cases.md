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

