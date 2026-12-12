# Caching settings and stored answers cases

**Edition:** Open Source. Tasks 015-05 and 015-06 (ADR 034 sections 6 and 7).
Run `python -m pytest tests/unit/test_cli_caching_settings.py tests/unit/test_cli_caching_wiring.py tests/unit/test_cli_stored_answers.py tests/integration/test_stored_answers_class.py`.

## Settings levels (`test_cli_caching_settings.py`)

| Case | Plain-English action | Expected result |
| --- | --- | --- |
| CS-01 | Read the built-in defaults for coding, ci and chat. | They follow the ADR table: stored answers not allowed except ci (allowed, off); answers for similar questions allowed (off) only in chat. |
| CS-02 | A project file turns a default off for one use case, or lowers a ceiling for all. | Only that use case, or all, change; the use case can turn the choice on again. |
| CS-03 | A project tries to turn on, or allow, what is not allowed (stored answers in coding or chat). | Nothing changes; a warning says it cannot be turned on. |
| CS-04 | The data class does not allow stored answers; the project, the use case, or an organisation stub allow or turn them on. | Not allowed and off. |
| CS-05 | CI turns stored answers on within what is allowed. | Allowed and on. A data class that allows them does not turn them on. |
| CS-06 | Answers for similar questions turned on for coding or ci, in a project file or on the command line. | Refused: "Answers for similar questions are for chat only." In chat they are allowed but stay off. |
| CS-07 | Break the project file (not JSON, unknown key, wrong type, a number outside its range, a link). | A clear error before anything is sent. |
| CS-09 | A project file turns stored answers on under `coding` or `chat`. | Refused: "Stored answers are for the CI use case only." On under `ci` is accepted. |
| CS-08 | Set the trimming numbers in range, then out of range. | Only values that trim less are accepted. |

## `keeplane code` and `keeplane caching show` (`test_cli_caching_wiring.py`)

| Case | Plain-English action | Expected result |
| --- | --- | --- |
| CW-01 | An older server (no settings route). | Provider caching as before; stored answers not allowed. |
| CW-02 | A project turns provider caching or knowledge layers off. | No cache markers asked for; no knowledge note or tools, even with `docs/knowledge`. |
| CW-03 | The server's answer cannot be read. | Nothing is widened, the turn goes on, and a warning says so. |
| CW-05 | Tool-result cache off, trimming left on. | Old output is still trimmed and recall still works, but the tool server is started with `--no-tool-cache` and keeps no read, search or question answers. |
| CW-06 | The server's organisation object is not one Keeplane can use. | Provider caching and stored answers are off, a warning says so, and the task still runs. |
| CW-04 | `keeplane caching show`, signed in and signed out, with `--directory` and with an expired sign-in. | The table and where each value came from; the right project; the expired message. |

## Stored answers (`test_cli_stored_answers.py`)

| Case | Plain-English action | Expected result |
| --- | --- | --- |
| SA-01 | Repeat an exact request, whole and streamed. | The same bytes and content type; the gateway is not called again; a stored answer is counted with the usage it first cost and no new tokens. |
| SA-02 | Change one character, the model, the route; use a new commit, an edited file or a new file. | Each calls the gateway. |
| SA-03 | The gateway refuses. | Nothing is stored. |
| SA-04 | Look at the folder; age the entries 30 days. | Folder 0700, files 0600; old entries are not used and are removed when the store opens. |
| SA-05 | Use coding or chat; leave `KEEPLANE_ANSWER_STORE` out; point it at a link. | Refused before the turn. |
| SA-07 | The folder is inside the repository and Git does not ignore it; ignored; outside. | Refused with a message naming the two fixes; accepted when ignored or outside. |
| SA-08 | An existing folder that is open to group or others; an entry another user owns or that has a repeated key. | The folder is refused (never chmod-ed); the entry is not used. |
| SA-09 | An answer with no usage, or ended by the connection closing. | Passed on, never stored. |
| SA-06 | A project in a class that does not allow them; a project with no class. | None stored; stored answers allowed for CI. |

## Data class ceiling (`test_stored_answers_class.py`)

| Case | Plain-English action | Expected result |
| --- | --- | --- |
| DC-01 | Read the ceiling on a new or starter class, then change it. | Not allowed by default; editable, audited, and a non-boolean is refused. |
| DC-02 | Ask the settings route for projects in classes, with no class, and with classes off. | The ceiling follows the project's class; no class or classes off allow stored answers. |
| DC-03 | An installed settings layer answers. | Asked once per use case; only narrows; a failing layer changes nothing. |
