# Result stores and sources

An installed package adds one result store under the entry-point group
`keeplane.result_stores`. No network, no model; run
`python -m pytest tests/unit/test_result_store.py`. The test-only package is
`tests/support/sample_store_ext/`; the tests register it in their own `.dist-info`
folders.

| Case | Expected result |
| --- | --- |
| RST-01 Nothing installed | No store is loaded, nothing is asked or sent, and nothing is written to standard error. |
| RST-02 Get and put | A store given as a factory, a class or an object is asked with the key and project id and given the answer text and sources, which come back unchanged. |
| RST-03 Never for recall | Only `keeplane_read`, `keeplane_search` and question tools reach a store. A recall id, a recall tool name, a stored-answer name, a key that is not 64 hex characters or a bad project id is refused before the store is called. |
| RST-04 Failure is a miss | An exception, a store that takes more than 2 seconds and an answer of the wrong shape are each a miss (or a skipped write) with one warning line that does not carry the error's message. After a timeout the store is not asked again in the process. What the store prints stays off standard output. |
| RST-05 Broken registration | A factory that raises, an object that is not a store and an entry point that does not load give no store and a warning. |
| RST-06 One store | With two stores installed none is used, with a warning. |
| RST-07 Both Python forms | The entry points are read from the dict form and the selector form. |
| RST-08 Sources | Text, or text with at most 20 labels of at most 120 characters, is accepted; bad labels are dropped and the text kept; a label with a control character, a blank label or a long one makes the whole list refused, and labels are never rewritten; Keeplane's own answers have the source `repo`. |
| RST-09 Tool server | An extension question tool that returns text with sources is answered with its text; bad sources keep the text; a dict without text is an error answer. |
| RST-10 The store context | A factory that takes an argument gets the server's base URL and a `token()` callable; one that takes none is called without it; a failing token callable gives no token; the token is not in the context's text. |
| RST-11 A hit is made safe | A store's answer has `{env:` and `{file:` broken up and is cut at 8,000 characters, the tool server's limit. |
| RST-12 The tool-result cache | After a local miss of `keeplane_read`, `keeplane_search` or a question tool the store is asked; after a local write it is given the answer with `["repo"]` (Keeplane's answers) or the extension's own sources; a store hit is made safe and kept locally without being sent back; recall entries never reach the store; a cache folder that is not a project's standard one uses no store; a broken store changes nothing for the model. |
