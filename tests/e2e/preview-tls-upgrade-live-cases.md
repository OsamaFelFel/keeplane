# Upgrading a preview to the TLS link: live cases

From a preview the earlier release started, with one model enrolled.

| ID | Action | Expected |
| --- | --- | --- |
| TLS-UPGRADE-01 | A developer asks the model on the earlier release. | It answers. |
| TLS-UPGRADE-02 | Run this release's `up.py` while asking, and compare with a plain restart of the earlier one. | It starts, and the model goes unanswered at most about ten seconds longer. |
| TLS-UPGRADE-03 | Ask again, and read the approval and the gateway's configuration. | The same approval; every call to the app on port 3443; the model answers. |
