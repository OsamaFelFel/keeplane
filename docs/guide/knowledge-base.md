# Build a knowledge base for your repo

A knowledge base lets a person and a coding model start from the same short,
correct picture of a system, and lets the model find where to work without reading
files one by one. It has two parts:

- **Reviewed knowledge**: a short folder in your repo that people review like code.
- **The index**: facts about the code, built from one commit without a model and kept
  outside what Git commits. The model asks it five kinds of question through
  `keeplane code` ([Using a knowledge base](cli-coding.md#using-a-knowledge-base)).

## Build it

```text
keeplane knowledge build [--commit REF] [--knowledge PATH] [--index PATH]
                         [--model MODEL] [--rules-pointer] [--dry-run]
```

Run it inside the repo. It builds the index first, then writes the folder
`docs/knowledge/` (or `--knowledge PATH`). `--commit REF` builds from the files at
that commit, read from Git, not your working folder, so uncommitted edits and
untracked files are never read. `--dry-run` builds the index and every file that
needs no model, calls no model and needs no sign-in.

## The folder

| File | What it holds | Who writes it |
| --- | --- | --- |
| `README.md` | One paragraph of overview, then one line per component | A model, in one call (see below) |
| `components.md` | Each component: path, language, entry points, tests, and the documents that cover it (marked "possibly out of date" when older than its code) | Rules, from the index |
| `conventions.md` | How to build, run one test, check style, and release | Rules, from your build and CI files |
| `rules.md` | Only what your team wrote, or a pointer to where it keeps its rules | You. The build creates it only when missing (a `# Rules` heading, or with `--rules-pointer` the pointer text) and never changes it |
| `sources.md` | Where the knowledge comes from | Rules |
| `backtest/cases.md` | The backtest cases | The [backtest](knowledge-backtest.md) |
| `index.json` | The commit the reviewed knowledge was built from, and the index format | The build |

Only the overview paragraph and the one line per component are written by a model.
There are no model-written component pages and no model-written flows.

### Components

A file belongs to a component by one fixed rule: top-level files to `root`, each
folder inside `components`, `integrations`, `deploy`, `tests`, `packages`,
`services`, `apps`, `libs`, `modules`, `plugins`, `crates` and `cmd` to
`<folder>-<name>`, and any other top-level folder to its own name. The same commit
always gives the same components. The knowledge folder itself is not part of the
system it describes.

### Conventions

`conventions.md` is read from the repo's own files at the commit: Maven (`pom.xml`,
`mvnw`), Gradle, a `Makefile`, `package.json` scripts, `pyproject.toml`,
`setup.cfg`, `tox.ini` and `.github/workflows`. It gives the command for each of
build, run one test, check style and release, in a few lines, and says "Not found
in the repo's build and CI files." when there is nothing. A line of CI that names a
secret, a token or a password is not copied. Maven's and Gradle's commands are the
usual ones for those tools, shown with what in your files led to them.

### The overview

The build makes one request, of at most 800 tokens, to the Keeplane gateway with
your sign-in and the repo's project, the way `keeplane code` does, so the project's
model policy applies (`--model` must be allowed for the project; see `keeplane
models`). It sends the component list (names, folders, languages, a few entry
points) and the start of your repo's own README, and reports the tokens like a
coding turn. The answer is checked: one paragraph, one short line per component
that really exists, and a line made by rule for any component the model left out.
Any model's answer is read the same way: a code fence or some words before the
answer are ignored, a reasoning field is never taken as the answer, and the two
sections may come as the exact markers, as headings (`## Overview`), in bold or as
`Overview:` lines, or as one JSON object (the first complete one is used; the
components may be an object or a list of names with a line). The limits stay.

A model that thinks before it answers can use its whole 800 tokens on the thinking
and send no text. The request is repeated, at most twice when the limit ran out and
once otherwise, and every request counts in the reported tokens:

- No text because the token limit ran out: four times the limit (at most 32000
  tokens, at most the developer's own limit for the model, never lower than the first
  limit), a short reminder of the format and a lower reasoning effort; if there is
  still no text, once more at four times that limit (800, then 3,200, then 12,800 for
  the overview), inside the build's allowance of 16,800 output tokens.
- No text for any other reason: the same limit and the reminder.
- A 200 answer that carries an error: asked again after two seconds; an error again
  says the model is unavailable, and what was written is kept.
- An answer that is there but cannot be read as the two sections: asked once more
  with the format restated.

An answer still not usable is not written; the build says so, with a fixed reason and
shape facts only, never any of the answer's text: for example `(reason: no_text_limit,
finish=length, reasoning=yes, less_reasoning=sent)`, `no_text`, `no_message`, or, for an
answer that was read, `no_sections` or `empty_overview` with `text_chars=<n>`.
`less_reasoning` says whether the lower effort was `sent`, `dropped` (the server refuses
it) or left as the developer's `own`. The next build tries again.

A model that gives no text for the overview does not stop the build. The overview is
then put together from the index, without the model: a plain listing of the
top-level areas and the documents already written (the list of components below it is
as always). The build says "The model gave no overview text (<code>), so the overview
was put together from the index." with the code `no_text`, `no_text_limit` or
`allowance` (or "no usable overview text" when the model's earlier answer had text that
could not be read), prints the answer's fixed facts on a second line, exits 0, and marks
`index.json` (`"overview_source": "index"`) so it can be seen later. When the model has
already written an overview, that one is kept as it is and the line says so ("... so the
earlier overview was kept."); the listing is written only when there is none yet or the
one there is itself a listing. The next build asks the model for the overview again. A gateway that is
down, a refused model or a request that is too big still stop the build.

The overview is written again only when the list of components, a component's
folder or its languages changed. New files, entry points and tests change
`components.md` but not the overview.

## The index

The index is a folder of JSON Lines files, one per kind of fact, plus
`manifest.json` with the commit it was built from. It is kept in your clone's Git
folder (`keeplane/index`), so it is never among the files to commit and no ignore
rule is needed; `--index PATH` puts it elsewhere. It is rebuilt from the code at any
time, and two builds of one commit give identical files. It holds which file and
named part uses which, entry points, which tests cover a file, tables and settings
with the code that touches them, which files change together, the last change to
each file and which documents cover which component. Java and Python are built; the
CLI lists the other languages as not built yet.

## Review it like any Git change

The folder is ordinary files. Review what a build changed, correct it by hand and
commit it like code. Rebuild after the code changes; a rebuild changes `index.json`
(the commit) and whatever facts moved.

## Sources

`keeplane knowledge sources` lists where knowledge can come from. The code, its
Git history and the repo's documents are built. Database configuration and vendor
exports are not built yet.

## Safety of the folder

The build never follows a link where it writes or reads: a knowledge folder that is
a link, or a file in it that is one, stops the build. Git is run with no network and
with your Git configuration switched off, so a repo's own settings cannot run
commands or fetch objects. Secrets files and files with private-key headers are not
read. Text from your repo that reaches the coding runtime is changed so the runtime
cannot expand `{env:NAME}` or `{file:PATH}` in it.
