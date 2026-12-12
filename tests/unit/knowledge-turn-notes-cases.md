# Closing notes from an installed package

A package installed beside Keeplane may add a note after a coding turn, under the
entry-point group `keeplane.turn_notes`. No network, no model; run
`python -m pytest tests/unit/test_knowledge_turn_notes.py`. The test-only
extension is `tests/support/sample_note_ext/`: its `.dist-info` folder registers
`report`, and the tests put it on the module path.

| Case | Expected result |
| --- | --- |
| KTN-01 The record of calls | The tool server appends the name and text of each question that was answered to `turn-calls.jsonl` in the index folder; a refused question is not recorded. Clearing removes it; damaged lines, a missing file or a link in its place give an empty list, and nothing is written through a link or into an index folder that is not there. |
| KTN-02 Text and heading | The handler gets the knowledge folder, the index folder, the task text and the turn's calls; its text appears under `## Note from <distribution name>`. |
| KTN-03 Nothing installed | With no handler installed no text and no warning are produced. |
| KTN-04 A handler that raises | One warning line names the distribution and says it failed, without the exception's message; the other handlers still run. |
| KTN-05 A handler that sleeps | It is killed at the limit (10 seconds) and one warning line says so. |
| KTN-06 A handler that prints | What it prints is not part of its text. |
| KTN-07 Size and count | The texts share 6,000 characters; the one that passes the limit is cut with the number of characters left out, and a note that gets no room is named in a warning. At most three distributions are used, in order of name; the rest are named in a warning. |
| KTN-08 Safe text | `{env:` and `{file:` in a text or a name are broken up; the name in the heading is one line of at most 60 characters. |
| KTN-09 Not text, or blank | An answer that is not text is a warning; a blank one adds nothing. |
| KTN-10 Both Python forms | Entry points are read from the list form of Python 3.9 and from the selector form of later versions; a broken installation is one warning. |
| KTN-11 In the answer | The note is added to the last text of the model's answer in the runtime's events; with no text event one is added; plain output is extended. |
| KTN-12 `keeplane code` | The record is cleared when the turn starts; after a turn that finished, failed or timed out the note is added to the answer (for a timed-out turn it travels with the error and is printed); a broken handler never fails the turn and only a warning is shown; with nothing installed the output is unchanged. |
| KTN-13 Files of the repo | A file named like a standard module (`json.py`, `pathlib.py`) in the repo's folder, or in the folder the handler's process starts in, is not imported: the process starts in a fresh empty folder with the current folder off its module path. Without that last step the planted module would be imported. |
| KTN-14 No index folder | With an index folder that does not exist yet, the handler still runs, with no calls, and its note is kept. |
