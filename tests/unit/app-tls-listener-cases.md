# The app's TLS listener and the plain port's closing

Run: `python -m pytest tests/unit/test_app_tls_listener.py tests/integration/test_app_tls_listener.py`.
Both settings are off unless the installer sets them. The Docker preview sets the
listener; no install method sets the closing.

| Case | Given | Expected |
| --- | --- | --- |
| ATS-01 | Generate the gateway's config. | The paths served over TLS are the ones it calls. |
| ATS-02 | The plain port's application with nothing set, the listener only, or a customer-run gateway with the closing set (a start refuses the last, ATS-13). | The application itself, unwrapped. |
| ATS-03 | The plain port's application for a gateway that is not customer-run, with the closing set, with or without the listener (a start refuses it without, ATS-13). | 404 for everything under `/internal/runtime/`; every other path as before. |
| ATS-04 | Any path on the TLS server. | Only the four installed paths, spelled exactly; else 404. |
| ATS-05 | A setting that is not 1, 0 or unset; an ASGI server with either setting on. | The start stops. |
| ATS-06 | A certificate or key that is missing, unreadable, unmatched, encrypted or no PEM file. | Refused, naming the setting and printing nothing from a file. |
| ATS-07 | An expired certificate, one that expires within 30 days, one not yet valid. | Expired is refused; the others start with a warning; `check_credentials` reports the listener's certificate. |
| ATS-08 | Start Gunicorn with the listener off, and on. | Off: nothing changes. On: the supervisor starts the same command and a TLS server. |
| ATS-09 | Either server stops or is killed; a stop is asked for; a server will not stop. | The other is stopped and the status is not 0; a requested stop is passed on and ends with 0; nothing is left running. |
| ATS-10 | Ask the TLS port for an answer; start a worker of each server while a detector loads. | Ready only for the TLS server's own 404; only the TLS worker waits for the detector. |
| ATS-11 | Every runtime path of the real application, in both gateway modes: plain, closed and TLS. | TLS answers the installed paths as the plain port does, and no other; a closed managed port answers none; a customer-run one is unchanged. Each server's own module applies its limit. |
| ATS-12 | Readiness with the listener on and off. | On: ready only when the TLS server answers. Off: it is not asked, and the liveness path never asks. |
| ATS-13 | Start with a customer-run gateway and the listener or the closing set, or with the closing set and no listener. | The app does not start, and says which setting. |
