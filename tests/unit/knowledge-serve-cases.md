# Question server and `keeplane code`

Spec 013 K3 (ADR 031 section 3). Stand-in runtime, no network; run
`python -m pytest tests/unit/test_knowledge_serve.py`. The index is the fixture index
`tests/fixtures/knowledge/index-sample/`, the reviewed knowledge the sample in
`tests/fixtures/knowledge/sample/`. The protocol was checked against the pinned
OpenCode V2 2.0.27 binary: it sends protocol version `2025-11-25`, one JSON message
per line, `initialize`, `notifications/initialized`, `tools/list`, `tools/call`, and
names each tool `<server>_<tool>` (`keeplane_kb_uses`).

| Case | Expected result |
| --- | --- |
| KNS-01 Handshake | `initialize` is answered with the version the runtime asked for (an unknown version gets `2025-11-25`) and the `tools` capability; the initialized notification gets no answer; `tools/list` names exactly `kb_uses`, `kb_entry_points`, `kb_tests_for`, `kb_touches` and `kb_changes_with`, all marked read-only, each with one text argument; `ping` is answered. |
| KNS-02 The five questions | Each question is answered from the index with files and lines: what uses a file or a named part, where something starts and the code that handles it, which tests cover a file, what reads or writes a table or reads a setting, and what changes together with a file with its last change. Each answer says which commit the index was built from. |
| KNS-03 Answers stay short | At most 10 matches, best first, then "N more matches not shown"; an answer is at most 8,000 characters; a question with no match says so and how to ask again. |
| KNS-04 Bad arguments | A missing, blank, non-text, over-long (200 characters), NUL-holding or extra argument is an error answer the model can read; the server keeps answering. |
| KNS-05 Protocol errors | An unknown tool or bad arguments, an unknown method, a missing params object, a batch, a wrong version and a line that is not JSON each get a JSON-RPC error; the server keeps answering. |
| KNS-06 No path from a question | `..`, an absolute path, a backslash, or the name of an index file typed as a question never reads a file outside the index. |
| KNS-07 No link followed | An index file that is a link is not read; a `README.md` or `index.json` that is a link means the folder is not served. |
| KNS-08 Bounded | One answer is at most 8,000 characters and a message over 1 MiB is refused with the next one still answered. |
| KNS-09 Read-only, local | Serving changes no file; the module's own imports are `json`, `os`, `stat`, `sys` and `pathlib` and it names no socket, network or process module; a real process (`keeplane.py knowledge serve --knowledge F --index I`) answers on standard input and output only, with nothing on standard error. A folder that does not exist stops with a one-line message. |
| KNS-10 No knowledge base, no change | With no knowledge base the runtime settings are, byte for byte, what `keeplane code` wrote before (the usage relay's port aside). A repo whose `docs/knowledge` lacks `README.md` or `index.json` (the first version's `state.json` is not enough) has none. |
| KNS-11 Settings with one | The settings add only `mcp.servers.keeplane`: a local server whose command is `<python> <absolute path of keeplane.py> knowledge serve --knowledge <absolute folder> --index <absolute folder>`. The provider, relay, web off, provider sign-ins off and policy are unchanged, and the only address is still the relay's. The settings check accepts only an entry exactly equal to the one built for these folders and refuses anything else. |
| KNS-12 The note | The note has its own label, "Knowledge base note", names the five tools, then gives the overview from `README.md` and the conventions from `conventions.md`, each between its own start and end lines and cut at about 2,000 and 1,000 tokens. It is added first, before any instruction file. Nothing else from the folder (components, rules, sources, cases) is in it. |
| KNS-13 No index yet | The server starts without an index; each question says to build one with `keeplane knowledge build --dry-run`; the first question after a build is answered. |
| KNS-14 Real runtime starts the server | With the pinned OpenCode V2 2.0.27 (coding-runtime job, no model call), the runtime reports the knowledge server as `connected` when started through the exact entry `keeplane code` writes. |
| KNS-15 Safe text | The runtime replaces `{env:NAME}` and `{file:PATH}` anywhere in its settings text, so the note and every answer have them broken up (`{ env:`, any case), text that could pass for the note's start or end line is rewritten until none remains, a NUL refuses the note, and a knowledge or index path holding one is refused with a message naming it. |
| KNS-16 Links and swaps | The knowledge folder is opened once; an index file is never read through a link. |
| KNS-17 Damaged index | A manifest that is not JSON or in an unknown format is an error answer saying how to build the index; the server does not stop. |
| KNS-18 Freshness | With a knowledge base but no index, or an index built from another commit than the checkout's, `keeplane code` tells the developer (standard error) how to build it and still runs; an index named with `--index` is a deliberate choice and is only reported when missing. |
| KNS-19 No Git here | With a knowledge base but no Git folder (not in a Git repo, or no `git`), `keeplane code` still runs the task: the note gives the overview and the conventions and says the question tools are not available, no tool server is added, and standard error tells the developer why and that `--index` brings the tools back. An `--index` path holding `{env:` or `{file:` is still refused. A `tools/call` whose name is not text is a protocol error and the server keeps answering. |
| KNS-20 Ask first | When the question tools are offered, the note starts its tool list with fixed text, written by rule and never by a model: ask the knowledge base before searching the code or opening files, then open only the files its answers name, and search further only when the answers are not enough. Each of the five tools' descriptions says the same in one line. The text holds no `{env:` or `{file:`, the note with both texts at their limits stays well under 13,000 characters, and the text is left out when the tools are not offered (no Git). With no knowledge base the settings stay byte for byte as before (KNS-10). |
