# The preview's TLS link: live cases

Against the protected Docker preview, with a runner model and a model on
developers' own keys added for the run.

| ID | Action | Expected |
| --- | --- | --- |
| TLS-LIVE-01 | Read the gateway's configuration. | Every call to the app goes to port 3443 with a CA to check it. |
| TLS-LIVE-02 | A developer asks each model through port 5000. | Both answer; the provider receives the developer's own key once. |
| TLS-LIVE-03 | Read the enroller's reports after the models were added. | It woke the gateway at the change, kept the wake and refused no rewrite since. |
| TLS-LIVE-04 | Read every container's mounts. | The app's key reaches only the app and the step that copies it; the CA's key reaches none. |
| TLS-LIVE-05 | Run `up.py` again and ask again. | The same CA and approvals; the same calls; both answer; the new enroller woke the gateway once at its start and refused no rewrite. |
