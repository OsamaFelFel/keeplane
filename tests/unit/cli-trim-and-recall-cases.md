# Trimming, recall and the tool-result cache: relay and tool server cases

**Edition:** Open Source. ADR 034 sections 4 and 5, task 015-04.
Run `python -m pytest tests/unit/test_cli_trim_and_recall.py`.

| Case | Plain-English action | Expected result |
| --- | --- | --- |
| TR-01 | Trim a task with more tool output than the trigger. | A trimmed result is exactly `[Keeplane trimmed this tool output (N characters). Call keeplane_recall with id "<16 hex>" to see it again.]`. |
| TR-02 | Trim nine results with K=2 and B=2. | Results 1 to 6 are trimmed, the last 2, the system message, the first user message and the tool list are not; no message moves. |
| TR-03 | Send a request under the trigger, with too few results, or with no cache. | Byte for byte as sent. |
| TR-04 | Send requests with eight, nine and ten results. | Eight and nine trim the same start byte for byte; ten moves the boundary by B. |
| TR-05 | Send the same output twice, and a body that is already trimmed. | The same line; a trimmed body is unchanged; two identical requests give identical bodies. |
| TR-06 | Trim, then send the trimmed body again. | A reference line counts as the length it stands for, so the result is stable. |
| TR-07 | Send a non-chat path, a body that is not JSON, or has no messages. | Byte for byte. |
| TR-08 | A result in text parts, and one with an image part. | The text parts are trimmed as one text; the image result is left. |
| TR-09 | A result shorter than its own line. | Left as it is. |
| TR-10 | Trim, then make the store fail. | The text was stored before it was replaced; on a failed store the result stays. |
| TR-11 | Trim with provider markers on. | Markers on the last system message, the last trimmed tool result and the last message. |
| TR-12 | No trimming, markers on. | The markers are as before. |
| TR-13 | Relay with trimming off. | The gateway gets the exact bytes; usage has only the old counts. |
| TR-14 | Relay with trimming on. | The gateway gets the trimmed body with the right length; the usage record has `trimmed_chars` and `trimmed_results`. |
| TR-15 | Relay with trimming and markers. | Three markers. |
| TR-16 | Write entries. | Folders 0700, files 0600, no temporary files left. |
| TR-17 | Find the folder. | `KEEPLANE_RESULT_CACHE`, else `$XDG_CACHE_HOME/keeplane/results/<id>`; an odd id gives `local`. |
| TR-18 | Evict. | Entries unused for 7 days go; a use refreshes; over the cap the least recently used go first. |
| TR-19 | Serve with no knowledge base. | Exactly recall, read and search. |
| TR-20 | Recall a stored output in a repo with no knowledge base. | The full text. |
| TR-21 | Recall the output of a file that has changed. | "That file has changed since; read it again." and no old text; the entry names the tool, path and HEAD. |
| TR-22 | Recall an unknown id, a bad id, a long output. | A not-found answer; an error; the text in parts with an offset. |
| TR-23 | Read a range, search a literal and a regular expression. | Numbered lines; matches with file and line. |
| TR-24 | Read or search `../x`, an absolute path, `.git`, a link to a file or folder outside. | Refused; no outside text. |
| TR-25 | Search with a link out, a binary file and `.git` content. | None of them is searched. |
| TR-26 | Read and recall text holding `{env:` and `{file:`. | Broken up, as for the other tools. |
| TR-27 | Repeat a read and a search; edit a file; commit. | The repeat hits; an edit or a new commit misses. |
| TR-28 | Repeat a knowledge question; rebuild the index. | A hit, then a miss. With a knowledge base all ten tools are listed. |
| TR-29 | A failed read; a knowledge tool with no knowledge base. | An error answer that is not kept; an unknown tool. |
| TR-30 | Build the tool server's settings entry. | Without a knowledge base it has no `--knowledge`; a changed folder is not the reviewed entry. |
| TR-31 | Start a turn with no trimming settings. | The runtime's settings are exactly as before (no tool server). |
| TR-32 | Start a turn with the tools and no knowledge base. | One reviewed server, with `--repo` and `--results` and no `--knowledge`. |
| TR-33 | A knowledge base with no index folder, with the tools. | The note stays; the server is tools only. |
| TR-34 | A knowledge base, an index and the tools. | One server with all of them; the note, within 1,200 characters, asks for `keeplane_read`, `keeplane_search` and `keeplane_recall`. |
| TR-35 | Check settings with a tool server nobody asked for, or another cache folder. | Refused. |
| TR-36 | Prepare the tool-result cache by default, with `--no-trim`, with `KEEPLANE_TRIM=0`, and in a folder whose path holds `{env:`. | On with 6, 24,000 and 8 and a 0700 folder; off; off; off with a message. |
| TR-37 | Search in a folder that is not a Git repo, edit, search again. | Fresh answers, nothing kept; a read is still kept by the file's content. |
| TR-38 | More changed files than the digest covers. | No digest, so the search is not kept. |
| TR-39 | Search with a regular expression that never ends. | Stopped after the limit with a message; the server answers the next call. |
| TR-40 | A tool result holding a lone surrogate. | The request is still valid JSON and goes on. |
| TR-41 | The trimmer fails. | The request goes on as it was. |
| TR-42 | Search and read with an ignored `.env` and build folder, and an untracked file. | Ignored files are never searched; the untracked one is; an ignored file's read is answered, never kept. |
| TR-43 | Edit an ignored file between two searches. | The same answer, nothing from the file. |
| TR-44 | A search that stops at its limits. | Answered, not kept. |
| TR-45 | A named pipe in the tree. | Read refused, search and trimming do not wait on it. |
| TR-46 | Read a file, let the relay see it, edit the file, trim, recall. | Recall is refused: the file's hash was taken when the result was first seen. |
| TR-47 | Open an existing wider cache folder, and one owned by someone else. | Made 0700; the other owner's is refused. |
| TR-48 | A reference line with a huge count. | Not a reference. |
| TR-49 | Relay with trimming and each provider kind. | Six results trimmed for all; three markers only for an anthropic model. |
| TR-50 | Tool-result cache off with trimming allowed: the tool server's list, and the note the runtime gets with a knowledge base. | Only `keeplane_recall` is listed and the note has no line asking for Keeplane's read and search; with the cache on both are as before. |
