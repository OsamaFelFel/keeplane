# Extension question tools

A package installed beside Keeplane adds question tools under the entry-point group
`keeplane.knowledge_tools`. No network, no model; run
`python -m pytest tests/unit/test_knowledge_tools.py`. The test-only extension is
`tests/support/sample_tool_ext/`: its `.dist-info` folder registers `kb_echo`, and
the tests put it on the module path.

| Case | Expected result |
| --- | --- |
| KNX-01 Listed and answered | With the extension installed `tools/list` shows `kb_echo` after the seven built-in tools, marked read-only with one text argument; asking it gives its answer; a blank or extra argument is an error answer, as for the built-in tools. |
| KNX-02 The note | The note gets one line for `keeplane_kb_echo(text)` with its description, before the ask-first text; the built-in part of the note stays within 1,200 characters; with no question tools the line is absent. |
| KNX-03 Broken registrations | A bad name, a name that clashes with a built-in tool, a description over 200 characters after neutralisation, and an object that does not load are each dropped with a warning on standard error that names the entry point; the others still work and nothing crashes. |
| KNX-04 At most five | A sixth extension tool is dropped with a warning; the note then has the seven built-in lines and five extension lines. A second tool with a name already taken is dropped. |
| KNX-05 A handler that raises | The answer is an error naming the tool and the kind of error, without the message; the server keeps answering. |
| KNX-06 A handler that prints | Nothing reaches standard output; the text goes to standard error; standard output is restored afterwards. |
| KNX-07 A handler that sleeps | After the time limit the answer is an error that says it timed out. |
| KNX-08 Output limit and safe text | An answer over 8,000 characters is cut with a note; `{env:` and `{file:` are broken up; an answer that is not text is an error; the listed description and the note line are safe too. |
| KNX-09 Nothing installed | With no extension installed the tool list, the note and the answers are exactly what they were; the tool names are unknown and a call to one is a protocol error. |
| KNX-10 Both Python forms | The entry points are read from the dict form that Python 3.9 gives as well as from the selector form of later versions. |
| KNX-11 The extensions folder | Files and folders under `extensions/` in the index folder are still there, unchanged, after the index is built again, and a handler reads them through the index folder it is given. |
| KNX-12 A real process | A started `keeplane knowledge serve` with the extension on its module path answers `kb_echo`, writes only JSON-RPC lines to standard output and nothing to standard error. |
| KNX-13 Standard output stays off the channel | An extension that prints, or writes straight to standard output, when it is loaded and again in its handler, sends none of it to the runtime: only JSON-RPC lines reach standard output and the text appears on standard error. |
