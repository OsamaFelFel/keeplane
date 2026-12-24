# The admin's view of the gateway's link to Keeplane

Run `python -m pytest tests/integration/test_gateway_link.py`. Certificates are
made with openssl, the TLS listener is a server on loopback and the gateway
copies are in memory. More than one copy is not run on a cluster.

| Case | What is done | Expected |
| --- | --- | --- |
| GL-01 | The copy calls over TLS with the right CA and name. | Encrypted, port 3000 open, both expiry dates; no path, certificate or fingerprint in the answer. |
| GL-02 | The same, 334, 336 and 366 days later. | Fine, then a warning, then an error: the app's certificate expired. |
| GL-03 | A CA 20 days from its end, then past it. | A warning, then an error that names the CA. |
| GL-04 | The certificate does not carry the name the gateway asks for. | Error: wrong name. |
| GL-05 | The gateway trusts another CA. | Error: the certificate does not pass against it. |
| GL-06 | The TLS listener does not answer. | Error; the app certificate's date comes from its file. |
| GL-07 | One of two copies calls over plain HTTP, or partly. | Not encrypted: the gateway has not moved; each copy says how it calls. |
| GL-08 | A copy cannot be read, or nothing is enrolled on it. | Not known; never shown as encrypted. |
| GL-09 | The link is left off; the plain port closed; a gateway you run. | The reason in known words only; closed; does not apply. |
| GL-10 | A loaded config with a plain or a TLS call. | The name and CA each call uses, or none. |
| GL-11 | An admin, a developer and no session read `/api/gateway-link`. | 200, 403, 401. |
| GL-12 | The app's daily log with certificates near their end. | One warning for each, once a day. |
| GL-13 | Nothing is enrolled, and the listener is down or does not pass against the mounted CA. | Error all the same. |
| GL-14 | The view is read again within half a minute, then after it. | The listener is asked once, then again. |
| GL-15 | A listener takes the connection and says nothing. | Given up on within the bound; an error. |
| GL-16 | The plain and the TLS server process start. | Only the plain one logs the daily warning. |
| GL-17 | One copy calls over TLS, another cannot be read. | Not known. |
| GL-18 | The served certificate has expired. | Error: expired. |
| GL-19 | A copy asks for a name no certificate can carry. | Error: wrong name. |
| GL-20 | A gateway calls over TLS and the app has no listener. | Error that names it, with the repair. |
| GL-21 | A fresh read, and readers while one is running. | Only the button reads anew; nobody waits: the last answer, or "reading". |
| GL-22 | The port's answer and the closing setting disagree; no answer. | What the port answers is shown; no answer is "not known". |
| GL-23 | The plain port is asked of the real application, open and closed. | Open, closed. |
| GL-24 | The app's listener is off and no copy calls over TLS. | "Off" with the installer's reason; never "the app left TLS". |
| GL-25 | The closing check with several copies, and with a gateway you run. | Passes only when every copy calls over TLS only; else names each copy and why. |
