# A plain gateway restart, live

Run `python -m pytest tests/e2e/test_gateway_restart_live.py -m live` against a
preview started with `python3 deploy/local/up.py`. The cases set up one model,
restart only the gateway container and leave the enrolment as it is.

| Case | Expected result |
| --- | --- |
| GRS-LIVE-01, restart with the model enroller left running | No digest differs from the enrolment; a request through port 5000 is served. |
| GRS-LIVE-02, a second restart | The same. |
| GRS-LIVE-03, the enroller is started again | It reports protected access up to date and enrols nothing; requests are served before and after. |
| GRS-LIVE-04, restart with the model enroller stopped | No digest differs; served, with nothing to enrol again. |
| GRS-LIVE-05, a second restart without it | The same. |

In the Docker preview the enroller shares the gateway container's network and
keeps the one it started in, so after a gateway restart it cannot reach the
gateway until it is started again too. GRS-LIVE-01 and 02 therefore rely on no
enroller pass.
