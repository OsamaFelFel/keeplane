# The model enroller keeps its gateway copy in step

| Case | Given | Expected result |
| --- | --- | --- |
| EW-01 Same bytes | A rewrite of the guard file | The new file holds exactly the old bytes before it takes the old name; no other file is left. |
| EW-02 Unfit file | A guard file that is missing, empty, cut off, not JSON, or does not keep what the trusted base sets (a key, a value, a list item or the length of a list) | The wake writes nothing and the pass goes on; one line says so, and none says the file is being rewritten. Once a good file is written, the wake runs in full. |
| EW-03 Start | The enroller starts | Two rewrites, then the rows are kept in a later pass; nothing more. |
| EW-04 Change | A model is added, removed or changed in the store | Two rewrites, then the new rows are kept. |
| EW-05 Timing | Passes closer than a second | No second rewrite, and no completion, until a second has passed. |
| EW-06 Guard write | A guard write after a rewrite, and a rewrite after a guard write | Each waits a second. |
| EW-07 Behind | The copy does not load the stored rows | Five rewrites, one "behind" line, then one rewrite every 30 s until it loads them. |
| EW-08 Failed reload or mismatch | No change of the rows, but a failed reload or a model not loaded; or a removed model still loaded | The copy is woken again, and the rows are not kept until it matches. |
| EW-09 Unreadable | The rows cannot be read through the copy, then can, unchanged | No rewrite meanwhile; then a full wake. |
| EW-10 Lost again | Access is lost during a wake | The wake starts again with a new count. |
| EW-11 Further change | The rows change during a wake | The wake starts again for the new rows. |
| EW-12 Restart | A new enroller, with a model removed while none ran | It wakes, and is not complete while the copy still has the model. |
| EW-13 Other models | A file-owned model, or a stored definition Keeplane does not enrol | They do not keep the wake open. |
| EW-14 Log | Rows with an address in them | No row, name or address is logged. |
| EW-15 Reconnect | A pass failed | Both database connections are closed, so the next pass opens new ones. |
| EW-16 Guard and base | A guard built from a trusted base | It keeps everything the base sets, so the wake may rewrite it. |
| EW-17 Source | A wake given the bytes to write, over a file that differs; then none | It writes those bytes; with none it writes nothing. |
