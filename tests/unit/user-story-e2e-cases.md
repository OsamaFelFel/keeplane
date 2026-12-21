# User-story end-to-end harness

Run `.venv/bin/python -m pytest tests/unit/test_user_story_e2e.py`. The tests
themselves are in [user-story-cases.md](../e2e/user-story-cases.md).

| ID | Plain-English action | Expected result |
| --- | --- | --- |
| USE-01 | Read every file under `tests/browser-e2e`. | None makes up an answer (`fulfill`, a recorded HAR, a built `Response`), and a file that starts a host server never names an `/api/` path. |
| USE-02 | Read every test title there and the `--grep-invert` list of the local-application job. | Each title starts with its case id, and none cites an id that list drops. |
| USE-03 | Look at the other browser runs. | `tests/browser` finds no `ee-*` spec, its config looks only in its own folder, and neither the regression runner, the existing-gateway check nor `checks.yml` names `browser-e2e`. |
| USE-04 | Compare the must-run list, the cases file and the test files. | Every listed case has a row and a test, and every test is listed. |
| USE-05 | Feed the must-run check reports where every listed case passed. | It exits 0. |
| USE-06 | Feed it a skipped, failed, flaky, missing or unlisted case. | It exits 1. |
| USE-07 | Feed it a missing report, or an empty list. | It exits 1. |
| USE-08 | Read the command-side test files. | Every test is named `test_ee_NN_...` and the file carries the `user_story` marker. |
| USE-09 | Collect the `docker` group's expression over `tests/e2e`. | No `test_user_story_` test is collected, and the `kind` group excludes them too. |
| USE-10 | Read the workflow's command-side steps. | Both select `-m "live and user_story"`. |
| USE-11 | Feed the check a Playwright test that is expected to fail and fails, a flaky one, or one whose last try failed. | It exits 1; a plain pass exits 0. |
| USE-12 | Feed the check a test with no `EE-NN:` title or `test_ee_NN_` name. | It exits 1. |
| USE-13 | Put a server or a stubbed answer in a `.mjs`, `.js`, `.cjs` or `.ts` file, a server in a file of the allowed name at the wrong path, or an `/api/` path in a stand-in. | The guard reports each. The two stand-in servers at their own paths pass (USE-14). |
