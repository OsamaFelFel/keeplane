# A gateway copy that fell behind catches up (Kubernetes)

These cases run on the protected developer release in kind (release `keeplane`,
namespace `keeplane-protected`), in `test_kind_copy_wake.py`: two managed
gateway copies on one shared PostgreSQL database, each with its model enroller.
The provider is the fixture.

In CW-01 to CW-05 and CW-08 one copy cannot reach the gateway database while a stored row
changes through the other, and is then let back. In CW-01 to CW-04 the test
writes the row through the other copy's admin interface, without an approval.
No container of a gateway copy may restart, and no enroller may report a guard
file it cannot rewrite. CW-08 runs after CW-05, and CW-09, which cuts the copy off with no
change to any row, after CW-08. CW-10 runs last, with both copies up to date.

| Case | Given | Expected result |
| --- | --- | --- |
| CW-01 A missed add | A model row is added while the copy is cut off for longer than a pass | Its enroller reports that it cannot read the store; after access returns the copy lists the model. |
| CW-02 A missed key change | Only the row's shared key changes meanwhile | Once access returns the copy sends the new key. Its guard file has the same content before and after. The row has no approval, so this does not tell a rewrite from a guard write of the same content. |
| CW-03 A missed removal | The row is removed meanwhile | The copy stops listing the model once access returns. |
| CW-04 Lost again | Access returns, the wake starts, access is lost again and a second row is added | After access returns the copy lists both rows. |
| CW-05 An approved add | A model is added in Keeplane, and the copy is let back as soon as the row is stored | Keeplane answers 200, after a refused attempt if the copy had not loaded the model yet, and both copies' enrollers enrol it. |
| CW-08 An add one copy cannot load | The copy is cut off and a model is added in Keeplane; then access returns and the same add is sent again | While cut off, Keeplane answers 503 and names the copy that has not shown the change, so the add is not confirmed. After access returns the same add answers 200 and both copies' enrollers enrol it. |
| CW-09 The view and Ask | Every copy is up to date; then one copy cannot reach the gateway database; then access returns. | The admin's gateway copies view names that copy as behind and Ask answers that the model is not ready on every copy; both clear after access returns. |
| CW-06 Lost connections | Keeplane's database ends the enrollers' approvals and guard status connections | The connections come back and passes succeed again. |
| CW-07 A database restart | Keeplane's database server stops and is started again on the same data | The same. |
| CW-10 A removal and an add-back | A request to a model is held by the provider; the model is removed and added back with another upstream model while it waits | The provider holds the request once and its retry is refused. The other model is answered again on both copies within 30 seconds of the add-back. The model added back stays refused on both copies, and the guard file stays the same, for 170 seconds. |
