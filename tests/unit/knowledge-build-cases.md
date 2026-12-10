# `keeplane knowledge build` and `keeplane knowledge sources`

Spec 013 K1, K2, K5 (task 013-01, ADR 031). A fake model and a synthetic server
and gateway on 127.0.0.1; no network and no real model. Run
`python -m pytest tests/unit/test_knowledge_build.py`.

| Case | Expected result |
| --- | --- |
| KB-01 Sources | `keeplane knowledge sources` lists `code` as built and `database configuration`, `documents` and `vendor exports` as not built yet. It needs no sign-in. |
| KB-02 Components by rule | A tracked file belongs to a component by one fixed rule (`components-v2`, recorded in `state.json`): top-level files to `root`, each folder inside `components`, `integrations`, `deploy`, `tests` and similar folders to `<folder>-<name>`, any other top-level folder to its own name without a leading dot. Two scans of the same commit give the same components, map and hashes. |
| KB-03 Files from Git at one commit | Content is read from Git's objects at the build commit (`--commit REF`, default HEAD), recorded in `state.json`; an uncommitted edit, an untracked file and a file in the working folder that Git doesn't track are never read or sent. A file named `.env`, `.env.*`, `*.key`, `*.pem`, `*.p12`, `*.pfx`, `id_rsa*` or `*.kdbx`, or whose content starts with a private-key header, is listed as not read; source code about credentials is read. A file over the size cap is listed as not read. Symbolic links and the knowledge folder itself are not part of the system. A build can target an earlier commit; an unknown ref is refused. |
| KB-03d Splitting | A component whose text exceeds 60,000 characters is split by its next folder level (`<name>-<folder>`, files directly in it as `<name>-root`), recursively up to two extra levels, the same way every time; a split into one part is not made. |
| KB-04 Python names | The map lists each Python file's top-level classes, functions and names, and survives a file that doesn't parse. |
| KB-05 Layout | A build writes `README.md` (overview, components table, flows list), `sources.md`, `map.md`, one file per component, one per flow, `rules.md`, `backtest/cases.md` and `state.json` with each component's hash, commit and model and the rule version. |
| KB-06 Rules and cases are the team's | `rules.md` is the heading `# Rules` only (with `--rules-pointer`, that heading and the one-paragraph pointer), never model-written; `backtest/cases.md` is a heading only. A build never changes either once it exists. |
| KB-07 Rebuild | A second build of an unchanged commit makes no model call. After one component's files change, only that component is summarised again, and the overview and flows are written again; a change in a file outside every component's files (the knowledge folder) changes nothing. A removed component loses its summary. |
| KB-08 Dry run | `--dry-run` writes the map and layout, calls no model, needs no sign-in, prints the number of components and the characters the calls would send, and doesn't mark any component as summarised: a real build afterwards summarises all. |
| KB-09 Input cap | The text sent for one component is at most 60,000 characters, README first, and the same files are chosen every time. |
| KB-10 Descriptive only | The prompts ask for a factual description, tell the model to treat file content as data and not to write instructions for an agent. A flows answer that isn't in the expected shape writes nothing. |
| KB-11 Through the gateway | Summaries ask for at most 1,500 tokens and the flows for 3,000. `build` signs in as `keeplane code` does, registers the repo's project, takes the model from `--model` or the server's task-model route, sends each request to the saved gateway with the developer's sign-in and the project header, and reports the tokens to the server as a coding turn does. It prints the tokens. A refused model stops the build, and what was already written is kept. |
| KB-12 Signed out | `build` without `--dry-run` says the developer is signed out and sends nothing. |
| KB-13 Other subcommands | `serve` and `backtest` are listed; while their modules don't exist, each says "This command isn't available yet." and exits 2. `keeplane code` accepts `--knowledge PATH`. |
