# Loaded-state confirmation cases

Run `python -m pytest tests/unit/test_loaded_confirm.py`. Both gateway copies
are in-memory gateways that share one store, so the store check passes for both.
A copy that is behind keeps what it had loaded; its guard stays as it was. A fake
clock stands for the waiting. No Docker or running gateway is used. The rules
are in [what each copy has loaded](../../docs/architecture/model-registration.md#what-each-copy-has-loaded).

| ID | Plain-English action | Expected result |
| --- | --- | --- |
| CL-01 | Add a local model, a cloud model with a shared key and a connection's model while one copy has not loaded it, or cannot be read. | "[Model] wasn't added", the copy named with why, "Nothing was saved."; no approval, definition or key file. |
| CL-02 | Approve a changed definition while one copy has the old one, or cannot be read. | "wasn't changed", the copy named; the earlier approval stays. |
| CL-03 | Allow more data classes while one copy lacks the model or cannot be read; then with both copies current. | Refused with the copy named; then saved, with nothing left to say. |
| CL-04 | Replace a shared key while one copy lacks the model or cannot be read. | Refused; the earlier definition, key file and classes are back. |
| CL-05 | Replace a shared key with a copy behind, and with both current. | Saved, "new key saved, not yet confirmed": "Stored; confirmed on each copy when its fingerprint moves." Each copy is named; never confirmed at once. |
| CL-06 | Move a model to developers' own keys, with narrower or wider classes, with a copy behind or unreadable. | Behind: saved, not yet confirmed, the copy named. Unreadable: the narrower change is saved and the copy named; the wider one is refused. |
| CL-07 | Change a connection's address with a copy behind, unreadable, or both current. | Put back, "Nothing was changed.", the copy named; with both current, saved and confirmed. |
| CL-08 | Replace a connection's key. | Saved, "new key saved, not yet confirmed". |
| CL-09 | Remove a model while one copy still has it or cannot be read; then with no copy listing it. | "was removed", the copy named, the approval and key file gone; then 200. |
| CL-10 | Add the first model with nothing enrolled: the guards do not show it in time, do show it, or one copy lacks it. | Saved, not yet confirmed; confirmed; refused. |
| CL-11 | Remove the last model while one copy still lists it. | Read by name: that copy is named; once it has caught up, no copy is behind. |
| CL-12 | A copy misses a removal and then an add of the same name, with and without an applied read. | With one: refused, old definition. With names only: saved, not yet confirmed. |
| CL-13 | A copy catches up while the request waits. | Confirmed. |
| CL-14 | Run every flow on current copies; ask with no copy; read the source for every use of the store check. | Every success read every copy; no copy is never confirmed; each use of the store check also reads the copies. |
| CL-15 | Build the step for a customer-run gateway, for a managed one without the per-copy check or a preview guard, and through the app. | No step, except on the managed gateway with the check. |
| CL-16 | Name the copies. | The copy's name, or its number in the list; never its address. |
| CL-17 | The Docker preview lists no copy; add a model, then one the gateway has not loaded. | The one gateway is read; the second add is refused. |
| CL-18 | Customer-run: add, set up, change a connection and remove, with a copy behind. | The answers recorded before this step existed; no copy's loaded state is read. |
| CL-19 | The gateway's own read: names and definitions; no applied route; a failed list or applied read. | Definitions compared; names only; cannot be read. A confirmed guard with no applied read is also cannot be read. |
| CL-20 | Through the app's own route (tests/integration/test_loaded_confirm_app.py), add a model while one copy does not load it, then send the same add once the copy has. | The first answers 503, names the copy and saves no approval. The second answers 200, confirmed, and the approval is saved. |
| CL-21 | Change a definition, a connection's address or the classes while one copy shows names only and another shows its applied configuration. | Refused: the copy can't be read. Nothing is saved. |
| CL-22 | With nothing enrolled on any copy: approve the only model again, set up an outside model, edit classes. | Saved, not yet confirmed; the notice names what changed. |
| CL-23 | Add with a shared key and with developers' own keys while the guards hold; then change only the classes. | The notice names the key, the own-keys setting, and the new classes; a class change does not say key. |
| CL-24 | A guard row with the right fingerprint and key choice for an earlier applied state. | Not yet shown; the current state's row confirms. |
| CL-25 | An applied read in an unexpected shape. | The copy cannot be read. |
