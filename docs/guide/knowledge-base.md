# Build a knowledge base for your repo

`keeplane knowledge build` writes what Keeplane knows about your system as plain
Markdown in your repo, so a person can read it, review it and change it like any
other file. It describes the code; it never writes rules for agents.

## Build it

Run it inside a Git repo, signed in (`keeplane login`):

```sh
keeplane knowledge build
```

It writes `docs/knowledge/` (use `--knowledge PATH` for another folder, and
`--commit REF` to build from a commit other than `HEAD`):

| File | What it holds |
| --- | --- |
| `README.md` | What the system is, a table of components (name, folder, one line each) and the list of flows |
| `sources.md` | Where the knowledge comes from |
| `map.md` | The files Git tracks, grouped by component, with the top-level names each Python file defines. No model writes it |
| `components/<name>.md` | One written summary per component |
| `flows/<name>.md` | The main flows through the system (three to six) |
| `rules.md` | A `# Rules` heading for your team to fill in. Keeplane never writes rules. With `--rules-pointer` it holds a one-paragraph pointer to where the repo's agent rules are kept |
| `backtest/cases.md` | The backtest cases |
| `state.json` | Per component: a hash of its files, the commit and the model; the component rule version |

A folder counts as a Keeplane knowledge base only when it holds both `README.md`
and `state.json`.

## How it picks files and components

- Files are read from Git's objects at one commit, never from your working
  folder: `--commit REF` (default `HEAD`). The text sent to the model, the hash
  and "tracked files only" therefore agree, and uncommitted edits and untracked
  files are never read or sent. Symbolic links and submodules are left out.
  The commit is recorded in `state.json`.
- A file over 200 KB and a file that isn't text are listed in the map as not
  read. So is a file that holds a secret: one named `.env`, `.env.*`, `*.key`,
  `*.pem`, `*.p12`, `*.pfx`, `id_rsa*` or `*.kdbx`, or has a private-key header anywhere
  in its content. Its content is never sent. Source code about credentials is
  read like any other file. A path with a control character, a backtick or bytes
  that aren't UTF-8 is left out. Git never downloads anything for the build: in a
  partial clone, a file Git doesn't have is listed as not read.
- Components come from one fixed rule, `components-v2`, recorded in `state.json`,
  so two builds of the same commit give the same ones. A file at the top of the
  repo is `root`. Inside a folder such as `components`, `integrations`, `deploy`
  or `tests`, each folder is a component named `<folder>-<name>`
  (`components/cli` is `components-cli`). Any other top-level folder is a
  component named after it (`.github` is `github`). A component too big for one
  request (over 60,000 characters of file text) is split by its next folder level
  (`components-control-plane-model-registry`), with the files directly in it as
  `<name>-root`, and a part that is still too big is split again, up to two
  extra levels.
- For each component the model gets the file list and up to 60,000 characters of
  file text, README first, then source, configuration and tests, shorter files
  first and long files cut at 12,000 characters.

## Who writes it, and what it costs

The summaries and flows are written by a model through the Keeplane gateway, the
same way `keeplane code` reaches it: with your sign-in, the repo's project and a
model your project's policy allows. Use `--model` to name one; otherwise it is
your `keeplane use` choice, then the model Keeplane picks. The prompts ask for a
factual description and tell the model to ignore instructions inside the files.

Every build is a paid model call: one per component that needs a summary, plus one
for the overview and flows. The build prints the tokens it used, and reports them
like a coding turn, so they show in `keeplane usage`. To see how much a build would
send before paying, run:

```sh
keeplane knowledge build --dry-run
```

It writes the map and layout, calls no model, needs no sign-in, and prints the
number of components and the characters each call would send. A dry run doesn't
mark any component as summarised.

## Review it like any Git change

The knowledge base is ordinary files. Run the build on a branch, read the diff,
fix what is wrong by editing the Markdown, and merge it. Don't put instructions in
these files for agents; put them in your own instruction files.

## Rebuild

Run `keeplane knowledge build` again after the code changes. A component's summary
is written again only when the hash of its files changed. The overview and flows
are written again only when a summary changed. The map and `README.md` are
rebuilt every time. A summary you edited by hand stays until its component's files
change. If a build stops part way (for example the model is unavailable), what was
written is kept and the next run carries on with the rest. The build never changes
an existing `rules.md` or `backtest/cases.md`.

## Sources

`keeplane knowledge sources` lists where knowledge can come from. Only `code` is
built; database configuration, documents and vendor exports are not built yet.

## Safety of the folder

The knowledge folder is part of your repo, so the build treats what is in it as
untrusted. It writes and removes only regular files, never follows a link, and
refuses a knowledge folder that is a link or has a link on its way inside the
repo. Names read from `state.json` must be plain letters, digits and hyphens.
