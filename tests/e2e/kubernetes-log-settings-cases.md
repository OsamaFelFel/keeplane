# Kubernetes log setting cases

`tests/e2e/test_kind_log_settings.py`, on the kind cluster `keeplane`: a
managed install without the model enroller, on PostgreSQL, with two gateway
copies, from `deploy/local/values.yaml`, which sets none of the
[log and request database settings](../../docs/guide/gateway-configuration.md#what-the-gateway-logs-and-keeps).
The test makes the namespace `keeplane-logs`, its keys and fixtures, and
removes it at the end. It needs the cluster's port 30080 free.

The marked requests are those of KDEV-05
([developer cases](kubernetes-developer-cases.md)). Before the search is
believed, a mark in a request's query must be found in each gateway copy's log,
and the added model in the dump of the gateway's database.

| Case | Steps | Expected |
| --- | --- | --- |
| GLK-01 | Install the chart; read each gateway copy's loaded configuration; ask a model through Keeplane; send the marked requests; search every pod's log and the gateway's database. | Each copy shows the three settings; the call is answered; no mark is found and no request row is written; the log still has its request lines. |
| GLK-02 | Install the released chart, ask a model, upgrade to the chart with the same values file, then the steps of GLK-01. | The upgrade completes with nothing set by hand; every gateway copy is new; the model added before still answers; the rest as in GLK-01. |

To run it, set `KEEPLANE_RELEASED_CHART` to the released chart package and
`KEEPLANE_RELEASED_APP_IMAGE` to its app image
(`python3 deploy/release_tools.py chart-image <package>`).
