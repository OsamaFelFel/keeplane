# One price list on every gateway copy (Kubernetes)

These cases run on the protected developer release in kind (release `keeplane`,
namespace `keeplane-protected`), in `test_kind_price_row.py`: two managed
gateway copies on one shared PostgreSQL database, each with its model enroller.

Keeplane writes no price list to the gateway yet, and the gateway's admin limit
refuses one. For these cases only, the copies' init step and enroller load the
image's own limit with two more lines, one that allows writing a single custom
price list and one that allows deleting it, so the copies start from a base
that carries them. The copies are put back afterwards.

A copy **shows** the list when its `/api/costs/models`, read on that copy,
holds the written model name, and `/api/config/effective` holds it too. The
first proves that this copy loaded the model name, not its rates: changing a
rate leaves that answer the same. The second is read from the shared store, so
it says nothing about what the copy itself has loaded. Seconds are counted from
just before the write, which goes through the gateway Service; each copy is then
read directly, with a 20 ms pause between rounds of reads, so a figure is no
finer than that pause and the reads' own time.

| Case | Given | Expected result |
| --- | --- | --- |
| PRC-01 What the two lines allow | The copies started from the test base; a developer is served by each copy | A base block, a file name, a custom and a base block together, a route row, a frontend row and the delete of another id each answer 403, and no price row is stored. |
| PRC-02 One write reaches every copy | One custom block with one rate row, written once | Every copy shows it within 60 s; no app or gateway pod is replaced and no container restarts. The seconds are printed. |
| PRC-03 Model calls while a list is stored | The list from PRC-02 | Each copy and the public address answer 503: Keeplane's check compares the whole gateway configuration, the price list included. This records what the price list work has to change, with what each copy's model enroller last reported, failed passes included. On an install as shipped the gateway refuses this write (403), so this state exists only in this test. |
| PRC-04 An empty list | A custom block with no providers, written over the list | Every copy drops the model name; what each reads back and the answer to model calls are printed. |
| PRC-05 Delete | `DELETE /api/config/resources/modelCatalog/default` | Every copy shows no price list again, with no restart, and model calls are answered again. |
| PRC-06 A copy that restarts | One copy's pod deleted, and the list written while it is away or starting | The restarted copy shows the list on its first answer and the other pods are unchanged. After the delete, every copy answers model calls again with no further restart. What the restarted copy answers while the list is stored is printed. |
