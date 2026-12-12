# Caching switches, use cases and stored answers

`keeplane code` has switches for the ways it can lower the cost of a task. Each
switch has two parts: whether it is *allowed* (a ceiling) and whether it is *on*
(the choice within that ceiling).

## The switches

| Switch | `coding` (default) | `ci` |
| --- | --- | --- |
| Provider caching | allowed, on | allowed, on |
| Trimming old tool output (by provider) | allowed, on | allowed, on |
| Tool-result cache | allowed, on | allowed, on |
| Stored answers | not allowed | allowed, **off** |
| Answers for similar questions | not allowed | not allowed |
| Knowledge layers | allowed, on | allowed, on |

Choose the use case with `keeplane code --use-case coding|ci`. `chat` is known to
the settings only (answers for similar questions are allowed but off there, and
are not built). Turning answers for similar questions on for any other use case is
refused with "Answers for similar questions are for chat only."

Knowledge layers off means the task gets no knowledge note and no knowledge
tools, even when `docs/knowledge` exists. Provider caching off means Keeplane
adds no cache markers.

## Levels

The levels, in order, are: the built-in defaults above, the organisation (whatever
the server returns for the project; an installed settings layer can supply it, and
a server with none returns nothing), the project (its file and its data class),
and the use case. Each level can narrow what is allowed but never widen it. A
switch is on only if every level allows it and the last level that sets it turns
it on; otherwise it takes the built-in default within what is allowed.

The **data class** sets two ceilings: provider caching (its existing setting), and
stored answers, which is not allowed unless an admin turns on *Stored answers in
CI* for the class on the Data classes page. A project with no data class (or with
data classes turned off) is not held back by either.

A choice that a level above does not allow is ignored, and the CLI says so on
standard error.

## Trimming for one run

`keeplane code --trim` turns trimming on for one run, within what every level
allows. It overrides the project file's `use_cases` choice (for example the
`"trimming": false` above), but not `"allow": {"trimming": false}` in the project
file or the organisation: a level that does not allow trimming still
wins, and the CLI says so on standard error. An explicit `--trim` also wins over
`KEEPLANE_TRIM=0`. It also overrides the organisation's own off choice, as it does the
project file's; only a level's `allow` ceiling stops it. `--no-trim` is the opposite: it turns trimming and the
tool-result cache off for the run, and cannot be used with `--trim`.

## Provider kinds

For each turn the server says what kind of provider the model uses, and the relay
adapts to it. An older server that does not say, or a kind the CLI does not know,
means `other`.

| Kind | What it is | What the relay adds | How its usage is read | Trimming mode |
| --- | --- | --- | --- | --- |
| `anthropic` | an Anthropic model | cache markers, when provider caching is on for the turn | cache read and cache write | cache mode with caching on, trim mode with it off |
| `openai` | an OpenAI model | nothing; the provider caches long prompts on its own | the cached input in the answer | cache mode |
| `openai_compatible` | a custom or self-hosted model on an OpenAI-compatible route | the `x-keeplane-session` header: 32 hex characters of a hash of a random id for the turn, with no user data | the cached input, when the answer has it | trim mode |
| `other` | any other provider | nothing | the same cache fields are read as for the other kinds; an answer with none counts all its input as new | trim mode |

The trimming mode is chosen at the start of the turn and does not change within it.
In **cache mode** old tool output is left as it is, so the provider's cache stays
valid, until a request is larger than 0.75 of the model's context window (its
characters divided by three, as tokens). Then the relay trims most of the old output
at once, and after that moves the boundary in steps of 8 results, or 32 once 32 can
be trimmed. The window comes from the model catalog through the server, and is
128,000 tokens when the server does not say (an older server, or no window in the
catalog). In **trim mode** the numbers of [the project file](#the-project-file) apply:
trimming starts above 24,000 characters of older output and moves in steps of 8. An
older server that does not say the kind gives the kind `other`, so trim mode.

Provider caching "on" means: every level and the data class allow it, the server
says the model takes cache markers, and so the relay adds them. It only does for
`anthropic`. For the other kinds the switch changes nothing in the request.

Usage is read from the fields the answer carries, whatever the kind: every cache
spelling is tried for every kind, so a provider that changes its spelling still
counts. The kind decides only what the relay adds to a request and the trimming mode.
A request
whose answer has token counts but no cache field is counted as *cache not
reported*, and all its input is counted as new input (see
[`keeplane usage`](cli-usage.md#as-json)). A provider that does no caching at all
is therefore counted and priced correctly, and costs nothing extra.

## Folders and how long they last

| What | Where | Lasts | Cap |
| --- | --- | --- | --- |
| Tool-result cache (kept answers and recalled output) | `$XDG_CACHE_HOME/keeplane/results/<project id>/` (an absolute `$XDG_CACHE_HOME`, else `~/.cache`), or the folder in `KEEPLANE_RESULT_CACHE` | 7 days from last use | 256 MiB, least recently used removed first |
| Stored answers (CI) | the folder in `KEEPLANE_ANSWER_STORE`, which your CI job keeps | 30 days from when stored | none for the folder; 16 MiB for one answer |

Folders are mode 0700 and files 0600, written whole and then renamed. Both are
yours alone. Keeplane sends neither anywhere; the only exception is a [result
store](cli-coding.md#adding-a-result-store-from-an-installed-package) that you
installed, which is given kept answers (never recalled output or stored answers).

## The project file

`.keeplane/caching.json` in the repo root:

```json
{
  "version": 1,
  "allow": {"stored_answers": false},
  "use_cases": {"coding": {"trimming": false}, "ci": {"stored_answers": true}},
  "trimming": {"keep": 10, "characters": 48000, "batch": 16}
}
```

- `allow` can only turn a switch's ceiling off, for every use case.
- `use_cases` chooses on or off inside the ceiling, for one use case.
- `trimming` can only make trimming change the prompt less: `keep`, how many of
  the last tool results are never trimmed (6 to 50, default 6); `characters`,
  how much older tool output there must be before trimming starts (24000 to
  400000, default 24000); `batch`, how many results the trimmed start grows by at
  a time (8 to 64, default 8).
- Trimming "on" means the relay trims as the provider decides: with a cache in use,
  only when the request nears the model's limit; otherwise by the numbers above.
  With a cache in use, `characters` does not apply; `keep` does, and `batch` is the step
  until 32 results can be trimmed (then the step is 32).
- `keeplane code --no-result-cache` turns the `tool_result_cache` switch off for one
  task, on top of the levels above, without a project file: trimming and recall stay,
  and the answers of read, search and question tools are not kept.
- Trimming is on by default, so `"use_cases": {"coding": {"trimming": false}}`
  above turns it off for `coding` only.
- Switch names: `provider_caching`, `trimming`, `tool_result_cache`, `stored_answers`,
  `similar_answers`, `knowledge_layers`.

The file is checked strictly. An unknown key, a wrong type, a number outside its
range, a link instead of a file, or a bad use case stops `keeplane code` before
anything is sent, with a message that names the problem.

## See the result

`keeplane caching show [--use-case coding|ci|chat]` prints each switch as allowed
or not, on or off, and which level set the value. Signed in, it includes the
server's levels for the repo's project; signed out, it says it does not.

## Stored answers for CI

In the CI use case only, and only when turned on within what every level allows,
the relay keeps each successful answer and replays it for an exact repeat, calling
no model.

- Turn it on with `keeplane code --use-case ci --stored-answers`, or with
  `"use_cases": {"ci": {"stored_answers": true}}` in the project file (a project
  file that turns them on under `coding` or `chat` is refused).
- `KEEPLANE_ANSWER_STORE` must name a folder your CI job keeps between runs (for
  example with its CI cache). If it is missing, `keeplane code` stops before the
  task with a message that says so. The folder is created with mode 0700 and its
  files with mode 0600. Keeplane never sends it anywhere.
- The key is the SHA-256 of the project, the HEAD commit, a digest of the working
  tree's changes (`git status` and the content hash of each changed file), the
  model, the route and the whole request body. Any difference, one changed
  character of the prompt, a new commit or an edited file, calls the model. With no
  Git commit to name, nothing is stored.
- Only successful answers are kept, streamed or whole, byte for byte with their
  content type, up to 16 MiB each. An entry lasts 30 days from when it was stored
  (a replay does not extend it), and the folder is cleaned of older entries each
  time a CI turn opens it. There is no limit on the folder's total size, so keep
  the CI cache's own limit in mind.
- A replayed answer counts as a stored answer, with no new tokens. What it first
  cost is shown as the saving on the turn's usage rows (`stored_answer_hits`,
  `saved_input_tokens` and `saved_output_tokens`), and the CLI prints how many
  answers were replayed.
- The folder must not be inside the repository's working tree, unless Git
  ignores it: a folder Git shows as changed would change the digest above on every
  run, so no run could ever match. Keeplane refuses it before the task with a
  message. Put it outside the repository (for example `$RUNNER_TEMP/answers`), or
  add it to `.gitignore` or `.git/info/exclude`.
- An existing folder must belong to the user running the job and have no group or
  other permissions (mode 0700); Keeplane refuses one that does not, and never
  changes its mode. An entry that is not the user's own, or is readable by others,
  is not used.
- Only an answer that arrived complete and whose token usage was read is kept.
- Stored answers never apply to `coding` or `chat`: `--stored-answers` with them
  is refused ("Stored answers are for the CI use case only.").

## The server's answer

`GET /api/runtime/projects/{id}/caching-settings` returns the data class ceilings
(`provider_caching`, `stored_answers`) and `organisation` (null unless a settings
layer is installed). An older server has no such route: provider caching is then
decided as before, by the server's prompt-caching answer for the model (none on
an older server, so no cache markers), and stored answers are not allowed. A
server answer the CLI cannot use also turns provider caching and stored answers
off, with a warning, and the task still runs.
