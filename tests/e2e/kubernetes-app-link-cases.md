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
| KTLS-13 | First closings that are refused, from KTLS-09: in the same upgrade as `gatewayCalls`, and with one gateway copy not ready | Refused with no new revision; the guide's check before closing fails while the copies call over plain HTTP and passes after |
| KTLS-12 | Network policies on, then `gatewayLink.closePlainPort: true`; then the policies off | A gateway pod reaches 3000 before and not after; a copy restarted while closed answers; no gateway connection to 3000 is open; the view says closed; with the policies off every runtime check on 3000 answers 404 to a gateway pod and to an app pod; what calls saw is recorded |
| KTLS-15 | The manual callback key step on the closed release, restarting the copies at once | Calls are answered again, and every app pod and gateway copy holds the new key; what calls saw is recorded |
| KTLS-14 | On the closed release: `closePlainPort` left out, a copy not ready, `false`, closed again, then one `helm rollback` to before `gatewayCalls` | Leaving it out is refused and the port stays closed; an upgrade that keeps it closed is not refused; `false` and the rollback open the port and the view says so; calls recover |
| KTLS-16 | The guide's four steps to replace the certificate authority, one gateway copy and one app pod restarted while both CAs are trusted; then a certificate under the old CA | Each step settles with calls answered and the upgrade check passes; no gateway copy restarts by itself; the old CA's certificate is refused by the gateway and by the next upgrade's check; what calls saw is recorded |
| KTLS-10 | One `helm rollback` over both steps | The release recovers by itself; how long calls were refused and what the view showed are recorded |
| KTLS-11 | The second switch rendered without the cluster and applied before any app pod serves 3443 | Calls are refused; no copy falls back to port 3000; they are answered once the listener serves |
