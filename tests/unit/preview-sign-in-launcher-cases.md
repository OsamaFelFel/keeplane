# Preview launcher: CLI sign-in and the guarded gateway by default

**Edition:** Open Source. Spec 009 ST29 and ST30, task 009-01, ADR 028.
[`test_preview_sign_in_launcher.py`](test_preview_sign_in_launcher.py) runs
`deploy/local/up.py`'s `main()` with Docker, Node.js and the containers
substituted, reads the Dockerfile, and renders the Compose files with
`docker compose config`, which starts nothing.

| ID | Plain-English action | Expected result |
| --- | --- | --- |
| PSL-01 | Run `python3 deploy/local/up.py` with no options. | It builds and starts the preview, checks the admin sign-in, then installs the protected runtime with no named models on port 5000 (the enroller enrols every saved approval) and checks the app again. It prints the earlier-database notice before the ready line, the enroller's report, `Keeplane is ready: http://127.0.0.1:3000`, `Guarded model gateway for the CLI: http://127.0.0.1:5000/v1` and `Sign in from the CLI: keeplane login --server http://127.0.0.1:3000 --profile PROFILE`, then the first-admin details as before. |
| PSL-02 | Pass `--runtime-model ID` or `--runtime-app-image IMAGE`. | Usage error (exit 2): the options no longer exist, and nothing starts. |
| PSL-03 | Start with `--port 3080 --runtime-port 5001`, then with both ports the same. | The gateway port is saved in the configuration file (`KEEPLANE_RUNTIME_PORT=5001`), used for the install and printed; the same port twice is refused. |
| PSL-04 | The protected runtime fails to start. | The launcher stops with the installer's error and never says Keeplane is ready. |
| PSL-05 | Read the Dockerfile. | The last stage, which `docker build` and Compose build by default, is `preview`. It and `detection` start from one `sign-in` stage that installs `requirements-cli-auth.txt` with `--only-binary=:all: --require-hashes --no-deps`, removes the build-only Python installers and ends as user 65532. The `cli-auth-trial` target is gone, and no image stage turns sign-in on. |
| PSL-06 | Render the preview's Compose files, as is and with `KEEPLANE_RUNTIME_OAUTH_ENABLED=0`. | The app and the runtime installer always get `KEEPLANE_CLI_OAUTH_ENABLED=1`; the guarded gateway publishes port 5000 on `127.0.0.1` only; the model enroller runs. |
| PSL-07 | Render the preview's Compose files, as is and with `KEEPLANE_RUNTIME_PORT=5001` (task 009-02, ADR 030). | The app gets `KEEPLANE_GATEWAY_PUBLIC_URL=http://127.0.0.1:5000/v1`, or `…:5001/v1` with the other port, the same port the guarded gateway publishes; the runtime installer and the model enroller don't get it. |
| PSL-11 | Start over a preview that has started before (its gateway volume exists), once with a store the check accepts and once with one it refuses. | Before anything recreates the gateway, the new app image runs `check_gateway_store` against the running gateway. A refusal stops the start: nothing is rebuilt, recreated or installed. |
| PSL-12 | A first start with the TLS link, and the app does not answer over TLS. | It says the connection is not encrypted and starts without the link; no mark. |
| PSL-13 | The same on a preview that had the link. | The start stops; the setting and the mark stay. |
| PSL-14 | A first linked start cut off after the TLS probe. | The preview is already marked as linked. |
| PSL-15 | Start without and then with `--close-plain-port`. | Only the option closes; the setting and the record are written. |
| PSL-16 | The running preview says a gateway copy has not moved. | The start stops with the reason; nothing changed. |
| PSL-17 | Close a preview that is not marked linked, whose certificates failed, or with no settings file. | Refused; the running preview is not even asked. |
| PSL-18 | Start again after the settings file was rewritten without the closing; give the option again. | Still closed; no second check. |
| PSL-19 | The closing cut off at each later step. | The next start finishes it. |
| PSL-20 | A closed preview whose app does not answer over TLS, without the linked mark. | The start stops and never turns the link off. |
| PSL-21 | Start a closed preview whose record is missing. | The record is written again and said so; the port stays closed. |
| PSL-22 | Start with the record as a link, remove it as told, start again. | Refused first; then still closed. |
| PSL-23 | Set the closing in your own environment and start. | Refused before anything happens. |
