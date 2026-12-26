# The enroller puts back a guard file that differs from the one it wrote

| Case | Given | Expected result |
| --- | --- | --- |
| GPB-01 Differs | The guard file with one extra line break | The kept bytes are put back and one line says so; the declaration and the served record stay as they were. |
| GPB-02 Store unreadable | The same while the stored models cannot be read | The same. |
| GPB-03 Restart | The same, found by a newly started enroller | The same. |
| GPB-04 Waiting change | The same while a change waits | The served record stays; the change waits its full time from when the guard is shown again, also across a restart of the enroller, and the new guard is written only then. |
| GPB-05 Missing | No guard file | It is put back. |
| GPB-06 Fresh start | A kept copy of an earlier start | Both set-up scripts delete it (`test_runtime_preparation.py`, `test_model_enroller_files.py`). |
| GPB-07 Writes | Nothing differs; or the gateway does not show the guard, or shows other start-up settings; or nothing was confirmed for it | No write; or five quick writes, one line naming the restart, then one every 30 s until it is shown; or three writes. |
| GPB-08 Kept copy | A kept copy with a wrong digest, or holding other bytes than the declaration names | It never replaces a good guard, and the good file is kept again. The base is not written while a change waits. |
| GPB-09 Guard writes | Every write of a new guard or of the base | The kept bytes are the file's; the declaration names their digest. |
| GPB-10 Wait | A put-back during a wait | The writes stop once the guard is shown. |
| GPB-11 Real gateway | The preview's gateway | After a put-back the applied state shows the guard and a call is served (GRS-LIVE-06). |
| GPB-12 Nothing kept | A differing file, and a copy without the protected port or showing something else than the confirmed guard | The trusted base is written and the saved models are enrolled. |
