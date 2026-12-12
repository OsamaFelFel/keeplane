# Release tools

These cases check `deploy/release_tools.py`, which the release workflow runs
(task 014-16). They are in `test_release_tools.py`. REL-10 to REL-13 check the release workflow file and are in `test_release_workflow.py`.

| Case | Given | Expected result |
| --- | --- | --- |
| REL-04 The files agree | The repository as committed | `pyproject.toml`, the chart's `version` and `appVersion`, and the component manifest's chart and CLI versions all state the same version. |
| REL-05 A disagreement is named | A chart or app version that differs from the wheel's; a requested version that is not the wheel's | The check lists each place that differs, and refuses a requested version the files do not state. |
| REL-06 Stamping changes one line | A digest reference; then a tag, a short digest, nothing | Only the default `app.image` changes, in a copy; the committed chart is untouched and an existing output folder is refused. A tag or short digest is refused. |
| REL-07 A package's default image | A packaged chart | The default `app.image` is read back from the package. |
| REL-08 The previous release | Tags such as `v0.1.0`, `v0.2.0`, `v0.10.0`, `nightly` and a pre-release suffix | The highest `vX.Y.Z` below the requested version, compared as numbers; none when there is no lower one. |
| REL-09 Published or not, fail closed | A registry that answers with a digest, with "manifest unknown", "name unknown" or 404, and with a permission, network or server error, or no answer | A digest is returned; only the not-found answers read as absent. Every other failure is an error that stops the release. |
| REL-10 Two jobs, write access only in the second | `.github/workflows/release.yml` | `build-test` has `contents: read` and `packages: read` and nothing else; `publish` needs it and has `contents: write` and `packages: write`; the workflow default is read-only; it starts only by hand and never on `pull_request_target`. |
| REL-11 Publish builds nothing | The `publish` job | It runs no docker build, npm, pip, kind or tests, and installs none of the project's dependencies; it takes the hand-over from `build-test`. `build-test` never runs a push, tag or release; its only registry login is the read-only one that fetches the previous release (token on stdin, logged out after). |
| REL-12 The check fails closed and may resume | The `publish` job | It asks the registry with `published-digest`, never with an error-swallowing `crane digest ... \|\| ...` or `>/dev/null 2>&1` test, refuses an existing version with other content, skips a push only for the tested digest or chart, and checks the hand-over's index digest before pushing, and the pushed digest before the chart, tag and release. |
| REL-13 Release stamping | A release manifest copy | `--release` states `release_status` `release` and the digest reference as the default image; the check accepts it and refuses a tag, or a copy not stamped for release. It is in `test_component_manifest_build.py`. |
| REL-14 Pull folders exist | Every `helm pull --destination` in the release workflow | The folder is created with `mkdir -p` earlier in the same job, because `helm pull` does not create it. |
