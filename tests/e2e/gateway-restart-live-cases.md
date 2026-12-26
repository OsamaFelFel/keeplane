# A plain gateway restart, live

Run `python -m pytest tests/e2e/test_gateway_restart_live.py -m live` against a
preview started with `python3 deploy/local/up.py`. The cases set up one model,
restart only the gateway container and leave the enrolment as it is.

| Case | Expected result |
| --- | --- |
| GRS-LIVE-01, restart with the model enroller left running | No digest differs from the enrolment; a request through port 5000 is served. |
| GRS-LIVE-02, a second restart | The same. |
| GRS-LIVE-03, a second model is set up, nothing done to the enroller | Docker has started the enroller again, it reports up to date, it enrols the second model and both models are served. |
| GRS-LIVE-04, restart with the model enroller stopped | No digest differs; served, with nothing to enrol again. |
| GRS-LIVE-05, a second restart without it | The same. |
| GRS-LIVE-06, the enroller is started again, and the guard file gets one extra line break, then is removed | Each time the enroller puts back the bytes it wrote; no digest differs from the enrolment and a request through port 5000 is served. |

In the Docker preview the enroller shares the gateway container's network and
keeps the one it started in. After about half a minute without the gateway's
admin service it exits and Docker starts it again in the new network. A gateway
kept stopped for longer leaves the enroller stopped, which these cases do not
cover.
