# Testing a release in a codespace

These cases read the files under `.devcontainer/` and the workflows, and run
nothing. They are in `test_codespaces_test_install.py`. The install itself
needs a container engine and is not run by CI
([the guide](../../docs/guide/codespaces.md)).

| Case | Given | Expected result |
| --- | --- | --- |
| CSP-01 Pinned container | `devcontainer.json` | The base image and the Docker feature are named by digest; it asks for 4 CPUs and 16 GB; `/run` starts empty, so a stopped codespace starts cleanly; creating it only installs the tools. |
| CSP-02 One private port | `devcontainer.json`, `cluster.yaml`, `keeplane.py` | Only port 3000 is forwarded, labelled, with no visibility setting (so it stays private) and other ports ignored; the cluster publishes it on loopback only. |
| CSP-03 The same tools as CI | `install-tools.sh`, `keeplane.py`, the kind workflows | kind, kubectl, Helm and the node image have the versions and checksums the kind jobs pin; every download retries and is checked. |
| CSP-04 The forwarded address | A codespace's two variables; missing or unusual values | `https://<name>-3000.<domain>`; anything else is refused. |
| CSP-05 No secret in the repository | Everything under `.devcontainer/` | No password, key or token value is written there; Secrets are named only. |
| CSP-06 Nothing else is run or asked for | `devcontainer.json` | It holds only the settings listed in the test: no create or start command besides the one that installs the tools, no Codespaces secret and no prebuild setting. |
