# The TLS link from the gateway to Keeplane on kind: cases

Automated in `test_kind_app_link.py`. It runs on the protected developer
release: two app pods and two gateway copies, with a developer's protected
calls, on the shared key and on their own key, running all through. It starts
from the last released chart.

| ID | Case | Expected |
| --- | --- | --- |
| KTLS-01 | The released chart | Calls answered |
| KTLS-02 | Both upgrades asked for in one | Refused by Helm; no new revision |
| KTLS-03 | Upgrade to this chart with the certificate and the CA | Copies still call port 3000; the admin's view says the gateway has not moved |
| KTLS-04 | Upgrade with `gatewayLink.gatewayCalls` | Every copy calls the new Service on 3443 and none connects to 3000; the view shows each copy on TLS |
| KTLS-05 | A new certificate from the same CA in the Secret | Every app pod serves it; no call refused; no pod restarts |
| KTLS-06 | The TLS listener of one app pod stops answering | The pod is not ready and in no Service; calls are answered again once it answers, and what they saw meanwhile is recorded |
| KTLS-07 | Network policies on | A pod outside the release cannot reach 3443; the gateway reaches 3443 and nothing new; the store check passes with the rules on |
| KTLS-08 | Network policies off; back one step at a time, then to the chart from before the link | Each step settles with calls answered; no store-check rule is left |
| KTLS-09 | From the chart before the link, forward again | Each step settles; copies end on 3443 |
| KTLS-10 | One `helm rollback` over both steps | The release recovers by itself; how long calls were refused and what the view showed are recorded |
| KTLS-11 | The second switch rendered without the cluster and applied before any app pod serves 3443 | Calls are refused; no copy falls back to port 3000; they are answered once the listener serves |
