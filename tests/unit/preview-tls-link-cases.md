# The preview's TLS link from the gateway to the app

| ID | Action | Expected |
| --- | --- | --- |
| PTL-01 | Start twice with no certificates to begin with. | A CA and a pair for `app`, with key identifiers and private keys, made once and kept. |
| PTL-02 | Start with a certificate close to its end. | A new certificate and key under the same CA. |
| PTL-03 | Start with another name, another CA, an expired certificate, another key, no CA or an unreadable file. | Refused with the step to take, nothing changed. |
| PTL-04 | Check with an expired CA, without and with `--accept-expired-ca`. | Refused; accepted only when asked. |
| PTL-05 | Remove the certificate folder, then the whole folder. | A new certificate under the same CA; then a new CA. |
| PTL-06 | A guarded start with the link on, and off. | On: the store is checked again after the old gateway is gone and before the app listens, TLS is proven before the enroller writes callbacks. Off: as before. |
| PTL-07 | The second store check names a row. | The start stops before the listener is on, and names it. |
| PTL-08 | The app does not answer over TLS. | No callback is written. |
| PTL-09 | A certificate problem on a preview without the link, and on one that had it. | Off and said in plain words; the start stops. |
| PTL-10 | Write the setting, on and off with its reason; set it in the host's environment. | One value in `.env`, with the reason when off; the host's values are refused. |
| PTL-11 | Read the setting and wake a guard that has TLS callbacks. | Callbacks only with the setting; a name with `_` refused; the guard is rewritten unchanged. |
| PTL-12 | Read the Compose files and run the copy step. | The CA's key reaches no container; the app's key only the app and the copy step. |
| PTL-13 | Read the CA made on a first start. | It signs certificates for `app` only, has no path below it and names its keys. |
| PTL-14 | A CA file that also holds a key, a second certificate or other text. | Refused, nothing changed. |
| PTL-15 | Another CA's certificate in place. | The message names removing the whole folder, and that works. |
| PTL-16 | A certificate close to its end with the CA's key missing. | The start goes on and says it cannot be renewed. |
| PTL-17 | A guarded start: through, cut off at the enroller, with a failed probe, and with the link off. | The preview is marked linked after the probe and before the callbacks, and not otherwise. |
| PTL-18 | The installer and the enroller commands with the TLS settings. | Each hands them on. |
| PTL-19 | A start with a CA near its end, and past it. | A warning with the date and the step. |
| PTL-20 | A certificate problem on a preview whose port was closed. | The start stops. |
| PTL-21 | The closing check, with each thing it asks failing. | It names what holds; it only reads and runs one-off commands. |
| PTL-22 | Read the runtime Compose file. | The closing reaches the app and the step that makes the callback key. |
