# The fact index: format, questions and build

Spec 013 K2, K3, K6 (task 013-06, ADR 031 sections 2 and 3). No network and no
model; Git runs on small synthetic repos. Run
`python -m pytest tests/unit/test_knowledge_index.py tests/unit/test_knowledge_index_build.py`.

| Case | Expected result |
| --- | --- |
| KI-01 Format | The fixture index in `tests/fixtures/knowledge/index-sample/` fits the format: `manifest.json` (format, commit, tree, parser version, counts per kind, no timestamp) and one sorted JSON Lines file per kind. The validator names each departure: wrong fields, wrong words, unsorted lines, counts that don't match, an expansion sequence. The fixture has a file with more than ten users, a table that is read, written and mapped, a setting that is read and defined, a stale and a fresh document, and a neutralised commit subject. |
| KI-02 Ranked, short answers | `uses` ranks the named part before its members, code before tests, gives at most `limit` matches (default 10, never more than 50, never fewer than 1) and says how many there are in total. |
| KI-03 The five questions | `entry_points`, `tests_for`, `touches` (tables and settings, with prefixes) and `changes_with` (with the file's last change) answer from the index folder alone, naming file, line and a short note. |
| KI-04 Text from the repo is neutralised | `{env:` and `{file:` in any case, with spaces, never reach the index files or an answer; long text is cut. |
| KI-05 The folder | A missing, damaged or foreign-format index is refused with a sentence; a linked file in the folder is not followed; the default folder is inside the Git folder of the checkout (from `git rev-parse --git-common-dir`, so a linked worktree shares its clone's index) and never shows in `git status`. |
