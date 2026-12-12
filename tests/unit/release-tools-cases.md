# Release tools

These cases check `deploy/release_tools.py`, which the release workflow runs
(task 014-16). They are in `test_release_tools.py`.

| Case | Given | Expected result |
| --- | --- | --- |
| REL-04 The files agree | The repository as committed | `pyproject.toml`, the chart's `version` and `appVersion`, and the component manifest's chart and CLI versions all state the same version. |
| REL-05 A disagreement is named | A chart or app version that differs from the wheel's; a requested version that is not the wheel's | The check lists each place that differs, and refuses a requested version the files do not state. |
| REL-06 Stamping changes one line | A digest reference; then a tag, a short digest, nothing | Only the default `app.image` changes, in a copy; the committed chart is untouched and an existing output folder is refused. A tag or short digest is refused. |
| REL-07 A package's default image | A packaged chart | The default `app.image` is read back from the package. |
| REL-08 The previous release | Tags such as `v0.1.0`, `v0.2.0`, `v0.10.0`, `nightly` and a pre-release suffix | The highest `vX.Y.Z` below the requested version, compared as numbers; none when there is no lower one. |
