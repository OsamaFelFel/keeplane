# Chart: the app's TLS link to the gateway

`test_chart_app_link_unset.py`.

| Case | Given | Expected |
| --- | --- | --- |
| AL-01 | Each install shape the chart checks and the cluster jobs render, with no value of the link set | The render is byte for byte what it was before the link's values existed |

`test_chart_app_link.py`.

| Case | Given | Expected |
| --- | --- | --- |
| AL-02 | The certificate Secret and CA, on top of an install without them | The app, its new Service, the CA ConfigMap, the two gateway-to-app policies and the store check change; the gateway copies do not |
| AL-03 | `gatewayCalls` on top of that | Only the gateway copies change: they call the new Service on 3443 and read the CA |
| AL-04 | The link set | A `ClusterIP` Service of its own for 3443, with only the pods that serve it; no Ingress backend |
| AL-05 | Both network policy switches on | Port 3443 from the gateway copies to the app is added and nothing else |
| AL-06 | The link set | The key is mounted into the app container only; the store check gets `tls.crt` |
| AL-07 | The link set | The store check runs before and after the roll with the certificate and CA; unchanged without the link |
| AL-08 | A CA value holding a private key or other text, with and without schema validation | Refused; nothing of the value is printed |
| AL-09 | A value for the CA's key, with and without schema validation | Refused |
| AL-10 | Half the settings, a customer-run gateway, or no enroller | Refused with the reason |
| AL-11 | `gatewayCalls` rendered with a cluster | Refused until the app Deployment serves the port and has rolled out; copies already on TLS are not held back |
| AL-12 | `gatewayCalls` rendered without a cluster | Renders |
| AL-13 | The NOTES | Say what to confirm before each step and how to go back one step at a time, and give the check to run before closing; they and the guide say not to go back to 0.1.2 or earlier with `helm rollback` alone, and point to the steps for going back |
| AL-14 | `closePlainPort` not set, `null` and `false`, without the link and at each step of it | The same render |
| AL-15 | `closePlainPort: true` on top of `gatewayCalls` | The app gets `KEEPLANE_APP_TLS_CLOSE_PLAIN=1`; TCP 3000 leaves the gateway rule of the app's ingress and the app rule of the gateway's egress; the public entry and everything else do not change |
| AL-16 | `closePlainPort: true` without `gatewayCalls`, or a value that is not true or false, with and without schema validation | Refused |
| AL-17 | A first closing rendered with a cluster | Refused until every gateway copy calls over TLS, is updated and is ready |
| AL-18 | A closed release rendered with a cluster | `true` and `false` render, also during a broken rollout; a missing value, also with no `gatewayLink` at all, is refused |
| AL-19 | An install, with nothing running | Only the static refusal applies |
| AL-20 | The link at each of its steps, and unset | With the link on, the app's readiness check has `timeoutSeconds: 3` and its liveness check none; unset, the app has no `timeoutSeconds` |
