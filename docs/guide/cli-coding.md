# Code with a signed-in account

Install the [CLI wheel](cli-install.md), then use your signed-in account for a
local coding turn. This trial requires macOS or Linux, Python 3.9+, the external
OpenCode V2 2.2.6 binary, and an operator-installed protected trial gateway.
The ordinary gateway listener is insufficient: the protected listener rechecks
Keeplane identity, project and model policy on every model request. The
[installed journey](../../tests/e2e/installed-cli-cases.md) covers this flow with
a shared-key model; personal-key coding is not enabled here.

First [sign in](cli-browser-login.md). Then go to any Git repo and run:

```sh
cd /path/to/repository
keeplane code 'Fix the addition function and check the result.'
```

The repo needs no setup in Keeplane. `code` works out everything else:

| What | Where it comes from | Override |
| --- | --- | --- |
| Account | The profile in `~/.config/keeplane/account` (or `$XDG_CONFIG_HOME/keeplane/account`) | `--profile PATH` |
| Project | The repo's `origin` remote, or an ID saved in the repo's Git folder; see [how a repo becomes a project](cli-project-commands.md#how-a-repo-becomes-a-project) | `--project ID --name NAME` |
| Model | Your [`keeplane use`](#choose-the-model) choice for this repo, otherwise the model Keeplane picks; `code` names it before it starts | `--model MODEL` (this turn only) |
| Coding runtime | `"runtime"` in your [settings file](#the-settings-file), then `opencode` on your `PATH` | `--runtime PATH` |
| Gateway | The address saved in your profile when you signed in | `--gateway URL` |
| Folder | The folder you run it in | `--directory PATH` |

When you sign in, the server gives the CLI the gateway address its installer
set, and the CLI saves it in your profile; `keeplane refresh` saves the
server's current address again. The CLI checks it the same way as `--gateway`
and, if the server gives one it can't use, `login` exits 1 with "The server
gave a gateway address the CLI can't use, so you aren't signed in. Ask your
admin to check `KEEPLANE_GATEWAY_PUBLIC_URL`." `--gateway`
overrides the saved address for one turn. If the server has no address (an
older server, or one whose installer didn't set it), nothing is saved and,
without `--gateway`, `code` sends nothing and says:

```text
Keeplane doesn't know your gateway address yet, so nothing was sent. Pass --gateway with the address your admin gave you, ending in /v1.
```

A profile saved by an earlier CLI version has no address either: once your
server gives one, run `keeplane refresh` to save it.

On a Kubernetes installation with the chart's Ingress, the gateway URL is
Keeplane's own address followed by `/v1`, such as
`https://keeplane.example.com/v1` (see
[how developers reach protected models](kubernetes-installation-reference.md#how-developers-reach-protected-models)).
On the Docker preview it is `http://127.0.0.1:5000/v1`.

Without `--model`, `code` asks the server which allowed model the task goes to
and prints, for example:

```text
Using coder for this task, chosen by Keeplane. Run `keeplane use <model>` to choose another.
```

If none of the project's models can be used right now, it sends nothing and
says so. After a turn that finished, it prints every model that answered in
it, for example `Answered by coder.` (or `Answered by coder and general.`),
even when your provider key moved the task to another model. A turn that
failed shows why instead. `code` checks the current account, records
that you use the project, and checks the allowed model list before starting the
runtime. Until an admin sets the repo's data class on the Projects page, the
repo can use every model your organization has approved. If the model needs
your own provider key and yours is missing or refused, the CLI uses another
allowed model and says why; see
[provider key commands](cli-provider-key-commands.md). The project ID is the
context the CLI asks for; it does not prove where repository contents came
from. The gateway makes the final decision, including changes made after the
CLI's initial checks.

### Choose the model

To use another allowed model for this repo's next tasks, list the models and
switch:

```sh
keeplane models
keeplane use general
```

```text
This repo's next tasks use general. Run `keeplane use --auto` to let Keeplane choose again.
```

`keeplane models` lists only the models allowed for this repo's project and
marks the one your next task uses with `"current": true`; `"chosen_by"` says
whether you chose it (`you`) or Keeplane did (`keeplane`). If Keeplane can't
pick one right now, nothing is marked. `use` accepts only a listed
model. Any other is refused and nothing is saved:

```text
outside isn't allowed for this project. Nothing was saved. Choose one that `keeplane models` lists.
```

The choice is saved in your [settings file](#the-settings-file) under the
repo's project ID, so it applies in every clone of the same remote on this
computer and nowhere else. Each task then says:

```text
Using general for this task, as you chose with `keeplane use`. Run `keeplane use --auto` to let Keeplane choose.
```

Your choice comes before Keeplane's own picks, such as an admin's persona rule
or a complexity level. `keeplane use --auto` clears it, with no sign-in needed:

```text
This repo's next tasks use the model Keeplane chooses.
```

`--model MODEL` still works for a single turn and leaves your choice as it is.

If an admin later stops allowing the model you chose, `code` sends nothing,
and Keeplane doesn't pick another one for you:

```text
You switched this repo to general, but it isn't allowed for this project any more, so nothing was sent. Run `keeplane use <model>` with a model `keeplane models` lists, or `keeplane use --auto` to let Keeplane choose.
```

`keeplane models` prints the same message without ", so nothing was sent". A
refusal that isn't about the model is shown in the server's words, and `code`
adds that nothing was sent, for example
`This project is unavailable. Nothing was sent.`

If the model you chose needs your own provider key and yours is missing or
refused, the task goes to the model Keeplane would pick next and says why:

```text
Your own key for general is missing, so this task uses coder. Run `keeplane keys list` to see your keys.
```

It says "is refused" when the provider refused the key. Your choice stays
saved, so the next task tries it again. `keeplane models` then marks the model
the next task really uses, chosen by Keeplane, and says why on stderr.

If your settings file can't be read, `keeplane models` still lists the models
but marks none, and says "Your `keeplane use` choice isn't shown in this list
until the file is fixed."; `code` stops, because the same file names the
runtime it runs.

### When your sign-in has expired

A sign-in lasts 8 hours. When the Keeplane server or the gateway says it has
expired, `code` sends nothing more. The server is checked before the runtime
starts, so usually nothing has been sent at all. In a terminal it offers to sign
you in again:

```text
Your Keeplane sign-in has expired, so nothing was sent. Sign in again now? [Y/n]
```

Press Enter (or type `y` or `yes`) to sign in again with the same server, the
same way as last time: through the browser, or with a code if you used
`login --device`. The old sign-in is removed first, so if you cancel or the new
sign-in fails, you are signed out. If only the gateway refused it and the server
still accepted it, the server is asked to end it before you sign in again.
Then `code` asks before it starts the task:

```text
Signed in. Start the task now? [Y/n]
```

If the gateway refused the sign-in part-way through a task, the steps that had
already run stay on screen and the message says "so nothing more was sent". Saying
yes then starts the task again from the beginning, so review any edits first.
Any other answer is no, and so is no answer at all. Answering no to the first
question stops with:

```text
Run `keeplane login` to sign in again.
```

Answering no to the second leaves you signed in and exits with status 1:

```text
You're signed in. The task wasn't started, so nothing was sent. Run it again when you're ready.
```

or, if earlier steps had already gone out:

```text
You're signed in. The task wasn't continued, so nothing more was sent. Run it again when you're ready.
```

In a script, or whenever the CLI isn't talking to a terminal, there is no
question. `code` exits with status 1 and prints:

```text
Your Keeplane sign-in has expired, so nothing was sent. Run `keeplane login` to sign in again.
```

It says "so nothing more was sent" when earlier steps had already gone out.

Only `code` offers to sign in again. The other commands exit 1. `whoami`,
`models` and the key commands that only read (`keys list`, `status`, `check`)
print:

```text
Your Keeplane sign-in has expired. Run `keeplane login` to sign in again.
```

`keys set`, `keys remove` and `use <model>` print:

```text
Your Keeplane sign-in has expired. Nothing was saved. Run `keeplane login` to sign in again.
```

`register-project` prints the same message as `code` in a script.
`keeplane login` replaces the expired sign-in.

### When you're signed out

After `keeplane logout`, or before you have ever signed in, commands send
nothing. `code`, `models`, `keys` and `register-project` exit 1 with:

```text
You're signed out of Keeplane, so nothing was sent. Run `keeplane login` to sign in.
```

`use <model>` exits 1 with "You're signed out of Keeplane, so nothing was saved.
Run `keeplane login` to sign in." (`use --auto` works signed out.)

`whoami` and `refresh` exit 1 with:

```text
You're signed out of Keeplane. Run `keeplane login` to sign in.
```

`logout` prints `You're already signed out of Keeplane.` and succeeds. There is
no offer to sign in here; run `keeplane login` when you want to.

```mermaid
flowchart LR
  Code[keeplane code] --> Saved{Signed in?}
  Saved -->|no| Out[Signed out; nothing sent]
  Saved -->|yes| Server[Server checks the sign-in]
  Server -->|401| Expired[Expired; nothing sent]
  Server -->|ok| Runtime[Runtime and gateway]
  Runtime -->|gateway 401| Recheck{Own key refused? Server rechecks}
  Recheck -->|yes| Replace[Replace your key; exit 1]
  Recheck -->|no| Expired2[Expired; nothing more sent]
  Expired --> Terminal{Terminal?}
  Expired2 --> Terminal
  Terminal -->|no| Exit[Exit 1: run keeplane login]
  Terminal -->|yes| Offer[Remove old sign-in, sign in again, then ask to start]
```

### The coding runtime

`code` runs OpenCode V2 **2.2.6** and refuses any other version. It looks for
it in `--runtime`, then in the settings file, then as `opencode` on your
`PATH`. If it finds none, or finds another version, it starts nothing and says
how to fix it:

```text
Keeplane needs OpenCode V2 2.2.6, and /usr/local/bin/opencode is another version or doesn't run. Install 2.2.6, then put it on your PATH, pass --runtime PATH, or set "runtime" in your Keeplane settings file.
```

It also starts nothing where the computer has machine-wide OpenCode settings:
`/etc/opencode` on Linux; `/Library/Application Support/opencode` or an
`ai.opencode.managed.plist` under `/Library/Managed Preferences` on macOS. The
message names the path. Whoever manages the computer removes it.

### Using a knowledge base

If your repo has a knowledge base (`docs/knowledge/`, with a `README.md` and an
`index.json`; see [Knowledge base](knowledge-base.md)), `keeplane code` finds it by
itself and gives the model two things: a short note at the start, and seven
tools that answer from the knowledge base. Use `--knowledge PATH` to name another
folder; a folder with no `README.md` and `index.json` is refused before anything is
sent. With no knowledge base nothing changes: the runtime is set up exactly as
before.

The note is at most 1,200 characters. With the tools it says only that the
knowledge base is there, gives each tool in one line, and says that the overview
and the conventions are given on request. It holds no text of the repo. It ends with
fixed words, never written by a model: if the requirement does not already name the
files or parts to change, ask `keeplane_kb_locate` and the other tools before searching the
code or opening files, then open only what the answers name and search further only
when they are not enough; if it does name them, open those directly. Each tool's
description (at most 300 characters) ends with one short line saying the same.
Without the tools (no Git, or an index folder that can't be found) the note carries
the overview from `README.md` (about 2,000 tokens at most) and the conventions from
`conventions.md` (about 1,000), each between its own start and end lines and
labelled as description of the repository, not instructions. Nothing else from the
folder enters the prompt: not the components, the rules, the sources or the
backtest cases. Text from the repo is changed so the runtime cannot expand
`{env:NAME}` or `{file:PATH}` in it. The runtime shows each tool with the prefix
`keeplane_`.

When the tools are offered, `keeplane code` also adds one fixed line at the end of
your task text, where the model reads it last: "Before you search or read files,
ask the knowledge base: call keeplane_kb_locate with the words of this request."
The note starts with the same ask-first sentence. The line holds nothing from your
repo or your task, and without the tools your task text is sent exactly as you
wrote it. After the turn `keeplane code` prints one line, `Knowledge tools offered
to the model: 7 (...)`, with the names of the knowledge tools the model's first
request offered and no arguments or content. The line is printed however the turn ends: at a normal end, at the cost cap (exit 125) and at the time limit (exit 124). `--require-knowledge-tools` stops the turn if the model is not offered them, or if the
knowledge base is not served. When the project's `knowledge_layers` setting is off,
`keeplane code` prints one line saying the knowledge base is switched off.

A turn with a knowledge base may start a little later. The runtime sends its first
request before it has listed the tool server's tools, so Keeplane holds back a request
that carries tools but not the knowledge tools, and the runtime asks again about two
seconds later with them. Nothing is counted or sent to the model for the held-back
request. If the tools have not come after 20 seconds, the turn goes on without them,
prints one line saying so, and `Knowledge tools offered to the model` shows 0; with
`--require-knowledge-tools` the turn stops at once instead.

| Tool | What it answers |
| --- | --- |
| `kb_locate(query)` | Where to work: the named parts (or files without any) that best match the requirement's words, ranked, with file, line and what matched |
| `kb_uses(target)` | What uses a file or a named part (class, function, method) |
| `kb_entry_points(query)` | Where something starts (route, `main`, scheduled or message handler, console script) and the code that handles it |
| `kb_tests_for(path)` | Which tests cover a file |
| `kb_touches(name)` | What reads or writes a table, or reads a setting |
| `kb_changes_with(path)` | What changes together with a file in Git, and its last change |
| `kb_overview(part)` | The reviewed overview or the conventions (`overview` or `conventions`), only on request |

Each question names files and lines, gives at most 10 matches and says how many
more there are. `kb_locate` takes up to 1,000 characters (the others 200), so a pasted requirement fits. It ranks by the words of the requirement: it splits the
words in paths and names (`OrderService.cancelOrder` gives order, service,
cancel), the first line of each part's comment, the subjects of the commits that
changed the file and the first heading and first line of each document that covers its component, drops common words and
words under three letters, and scores them (BM25, weighted names 3, comments 2,
history 1.5, documents 1). The same words always give the same list. The answers
come from the **index**, a set of facts built from
one commit and kept in the clone's Git folder (`keeplane/index`, never among
the files you commit). Use `--index PATH` to name another index folder. An index
built before `kb_locate` existed says so and how to rebuild it.

If the index is missing, or was built from a commit other than the one you
have checked out, `keeplane code` says so on standard error and tells you how
to build it, and the task still runs. `keeplane knowledge build --dry-run`
rebuilds the index and the files that need no model; a plain `keeplane
knowledge build` also refreshes the overview. An index named with `--index`
is taken as your choice, so it is only reported when it is missing. With no
Git, or outside a Git repo, the task runs with the overview and conventions in the note but
without the tools, and says so on standard error. `--index PATH` brings
the tools back.

The tools come from `keeplane knowledge serve --knowledge PATH --index PATH`, a
small local server that `code` starts for the runtime on standard input and
output. It is read-only, opens no network connection, reads only the index's
own files (links are never followed) and never serves `backtest/`. Each answer
is capped at 8,000 characters. Web search, web fetch, plugins and provider
sign-ins stay off.

#### Adding question tools from an installed package

A Python package installed beside Keeplane (into the same environment) can add
question tools. It registers an object under the entry-point group
`keeplane.knowledge_tools`, in its `entry_points.txt`. The object has `name`,
`description`, `argument` (the name of the tool's one text argument),
`argument_description` and `handler(knowledge_dir, index_dir, value)`, which
gets the knowledge folder and the index folder as paths and returns text.

Keeplane then lists the tool with the built-in ones, with the same read-only
marks and the same argument checks, and adds one line for it to the note. These
lines are counted apart from the note's 1,200 characters. Beside the index, an
`extensions/` folder is left alone by `keeplane knowledge build`, for a tool's own
data; the handler can read it through the index folder it is given.

An installed extension is trusted code. It runs in the `keeplane code` process
(to write the note) and in the tool server, as you, with your files and network.
Keeplane limits what the model sees, not what the extension can do, so install
only packages you trust. The limits:

- The name matches `kb_` and 1 to 40 of `a-z`, `0-9` and `_`, and is not a
  built-in tool's or another extension's.
- The description is at most 200 characters after `{env:` and `{file:` are broken
  up and text that could pass for the note's markers is rewritten.
- At most 5 extension tools are used, in the order of their entry-point names.
- A registration that breaks a rule, or does not load, is skipped with a warning
  on standard error that names it. Keeplane carries on.
- A handler has 10 seconds. Standard output of the tool server goes to standard
  error from the start, so nothing an extension prints, when it loads or when it
  runs, reaches the channel to the runtime. An exception, a timeout or an answer
  that is not text becomes an error answer.
- An answer is neutralised and cut at 8,000 characters like any other.

With no extension installed nothing changes.

#### Adding a closing note from an installed package

A Python package installed beside Keeplane can also add a note after a coding
turn. It registers one handler under the entry-point group
`keeplane.turn_notes`. The entry point loads a function, or an object with a
`handler`, called as `handler(knowledge_dir, index_dir, task, calls)`: the two
folders as paths, the task text, and a list with one `{"tool": ..., "argument":
...}` for each question tool the model called during the turn. It returns text.

`keeplane code` runs it once the turn ends, whether the turn finished, failed or
timed out, and prints its text after the model's answer under the heading `Note
from <package name>`. The text is also added to the answer the runtime returns,
so anything that reads the answer sees it. The calls come from a short record
that the tool server keeps in the index folder (`turn-calls.jsonl`) and that is
cleared when a turn starts. This needs the repo's knowledge base and index.

An installed extension is trusted code. A handler runs in its own process, as
you, with your files and network, so install only packages you trust. The limits:

- At most 3 packages' handlers run, in the order of the package names. Each has
  10 seconds and is stopped at the limit. What it prints is not its text.
- The texts share 6,000 characters. The part over the limit is cut and says how
  many characters were left out. The headings and the cut marker are not counted
  in the 6,000.
- A handler starts in a fresh empty folder, with the current folder off its module
  path, so a file in your repo cannot stand in for a standard module.
- `{env:` and `{file:` are broken up, as in a question tool's answer. The package
  name in the heading is cut to 60 characters.
- A handler that fails, times out or does not return text is skipped with a
  one-line warning on standard error. The turn is never failed by it.

With no such package installed nothing changes.

#### Sources of a question tool's answer

A question tool's handler may return its text as before, or a dict
`{"text": "...", "sources": ["label", ...]}`. The sources are opaque labels for
where the answer came from: at most 20, each one line of at most 120 characters.
Keeplane passes them to an installed result store (below) as they are and gives
them no meaning. A list with a label that breaks a rule is not accepted at all:
the text is kept and the sources are dropped, with a warning. The answers of
Keeplane's own tools have the single source `repo`.

#### Adding a result store from an installed package

A Python package installed beside Keeplane can add a store of results for the
tool-result cache to ask when it has no answer of its own. It registers one
object under the entry-point group `keeplane.result_stores`. The entry point
loads an object with `get(key, project_id)` and `put(key, project_id,
answer_text, sources)`, or a class or function that returns one. A factory that
takes one argument is given the store context; one that takes none is called
without it.

- `get` returns the answer's text, or `{"text": ..., "sources": [...]}`, or
  `None` when it has nothing. `put` returns nothing.
- The key is the 64-character key of the answer, which holds the commit and what
  was read.
- **The store context** has `server_url`, the base address of the Keeplane server
  the developer is signed in to, and `token()`, which returns a current bearer
  token for that sign-in (or `None`). With them a store can call the server, for
  example the routes of an installed server app under `/api/ext/` (see
  [server extensions](server-extensions.md)). The token is only returned by that
  call: outside a `keeplane code` turn it is not in any argument, environment
  variable or log line (see below for a turn), and a store should not keep it.
  The program that owns the sign-in supplies the context with
  `result_store.configure(server_url, token)`. Until that has been called, a
  factory that takes the argument is given `None`, and must fall back (for
  example by using no server at all).

  **In a `keeplane code` turn** the tool server is a separate process that the
  runtime starts, and it never holds the sign-in's own token. The context is
  then different:
  - `server_url` is a local address of that turn (it ends in `/keeplane-server`),
    the turn's own relay on `127.0.0.1`.
  - `token()` returns a one-turn token. That token is in the runtime's
    environment (`KEEPLANE_RUNTIME_GRANT`), which the runtime passes on to the
    tool server and to any command the model runs. The tool server takes it out
    of its own environment when it starts. It is good only for this turn's relay
    and stops working when the turn ends. The sign-in's own token is in no
    argument, environment variable, log line or file.
  - The relay accepts the one-turn token on its gateway route too, as the runtime
    does for model calls.
  - The relay passes a call under `/api/ext/` on to the server of the profile in
    use (`--profile` included), with that sign-in added. It sets up this route
    only when a store is installed, and nothing is configured when the developer
    is signed out. Its limits:
    - GET and POST only;
    - the path must be plain `/api/ext/...`: no query, `%`, `..` or `//`;
    - a request that carries `X-Keeplane-Action` (the header the admin pages send
      with a change) is refused;
    - a redirect (3xx) is not followed and is answered as a bad gateway;
    - only `Content-Type` and the body come back, no cookies or other headers;
    - an answer is at most 10 MiB;
    - one call has 5 seconds in all, not per read.
  - What a command the model runs can reach: it can use the one-turn token, so
    during the turn it can make GET and POST calls under `/api/ext/` as the
    signed-in developer, within the limits above, and it can use the gateway
    route as the runtime does. It cannot make admin-page changes through this
    route (a request with `X-Keeplane-Action` is refused), reach any other path
    of the server, or use the token after the turn. An app's own POST routes are
    reachable by such a command, so an app must check the signed-in account's role
    itself (`request.keeplane_user`) and not rely on this route being closed.
- **`project_id` is a claim.** It comes from the developer's machine. A store that
  keeps results on a server must check, on that server, that the signed-in
  account may use the project (for a Keeplane server app,
  `request.keeplane_can_use_project(project_id)`) before it reads or writes.

`result_store.fetch(tool, key, project_id)` (after a local miss) and
`result_store.send(tool, key, project_id, text, sources)` (after a local write)
are the functions the tool-result cache calls, and it calls them only for
`keeplane_read`, `keeplane_search` and question-tool answers. The functions
themselves check the tool name and the shape of the key (a recall id is not an
answer key), so a recall call is refused there; whether an entry is a stored
answer for an exact repeat is not something they can see, and the cache never
passes one. A hit is made safe like any tool answer (`{env:` and `{file:`
broken up) and cut at 8,000 characters.

An installed store is trusted code, run as you. The limits:

- At most one store. When more than one is installed, none is used and a warning
  says so.
- Each call has 2 seconds. A failure, a timeout or an answer of the wrong shape
  counts as a miss (or a skipped write) and gives one line on standard error.
  After the first timeout the store is not asked again until the process restarts:
  the timed-out call runs in a thread that cannot be killed and may still be
  running, so no second call is started beside it. A store should therefore answer
  well within 2 seconds and never block.
- What the store prints goes to standard error, not to the runtime.

With no store installed nothing is asked and nothing is sent.

### The settings file

Your CLI settings live outside every repo, in
`~/.config/keeplane/settings.json` (or `$XDG_CONFIG_HOME/keeplane/settings.json`).
To keep the runtime somewhere other than your `PATH`, save its full path there:

```json
{"runtime": "/opt/opencode-2.2.6/bin/opencode"}
```

`keeplane use` saves your model choice in the same file, under `"projects"` and
the repo's project ID; use the command rather than editing it by hand.

Only you may be able to change the file (for example `chmod 600`), because
`code` runs the program it names. Keys Keeplane doesn't know are ignored,
except inside a model's [request settings](#request-settings-for-a-model),
which are checked.
Server and gateway addresses are not kept here; they stay in your profile.

If your organization has not added any model yet, or none is approved for the
project's data class, `code` stops before the runtime starts and sends nothing:

```text
No models are available for this project yet, so nothing was sent. Ask an admin to add a model, or approve one for this project's class, in Models and routing.
```

If the requested model is approved for the project but can't be used right now,
for example because it is not installed or its shared provider key is gone,
`code` also stops before the runtime starts and sends nothing to any other model:

```text
coder is approved for this project but can't be used right now, so nothing was sent. Choose another model allowed for this project, or ask an admin to check it in Models and routing.
```

The project's data class always applies. Model or provider settings in the
repository's own runtime configuration, and runtime environment variables, are
not loaded, so they cannot send a task to a model outside the class.

Settings your runtime sends with each request, such as temperature, reach the
model unchanged. Keeplane adds one of its own: every request asks the provider
not to store it (`store: false`). The runtime does
set its own cap on output tokens (`max_completion_tokens`), unless you set
`max_tokens` for the model, as below.

### Request settings for a model

To send your own temperature, top-p, maximum output tokens or reasoning
effort with every request to a model, save them in your
[settings file](#the-settings-file) under `"models"` and the model ID that
`keeplane models` lists:

```json
{"models": {"coder": {"temperature": 0.2, "top_p": 0.9,
                      "max_tokens": 4096, "reasoning_effort": "low"}}}
```

`code` gives them to the runtime for that model only, and they reach the
gateway, and the model, with the same names and values. Each is optional:

| Setting | Allowed values |
| --- | --- |
| `temperature` | A number from 0 to 2 |
| `top_p` | A number from 0 to 1 |
| `max_tokens` | A whole number from 1 to 1,000,000 |
| `reasoning_effort` | `none`, `minimal`, `low`, `medium`, `high` or `xhigh` |

Whether a model uses a setting is up to the model and its server; Keeplane
doesn't change or drop it.

With `max_tokens` set, it is the only output cap in each request: the runtime
then writes its own cap under the same name, and your value replaces it, so
no `max_completion_tokens` is sent beside it.

Nothing else is allowed in a model's request settings. A turn always goes to
your Keeplane gateway, so a provider, address, key or plugin setting, or any
other setting, stops `code` before the runtime starts. It exits 1 and sends
nothing. The setting's value is never printed:

```text
Your Keeplane settings for coder have "baseURL", which Keeplane doesn't pass on, so nothing was sent. Use temperature, top_p, max_tokens or reasoning_effort.
```

A name that isn't a plain name of up to 32 letters, digits or underscores
isn't printed either: the message says the settings "have a setting Keeplane
doesn't pass on".

A value out of range is refused the same way:

```text
Your Keeplane settings for coder set temperature to 2.5, but it must be from 0 to 2, so nothing was sent.
```

For `max_tokens` the message says it must be a whole number from 1 to
1,000,000. For `reasoning_effort` it says it must be one of none, minimal,
low, medium, high or xhigh. Only a number, or for `reasoning_effort` a plain
word of up to 16 letters, is printed. For anything else, such as text in a
number setting, the message says you set it "to something that isn't a
number" (or, for `reasoning_effort`, "something that isn't one of" the
allowed words), so a key put in the wrong place never appears on screen.

`keeplane code` has no web search and no web fetch of its own: the model cannot search
the web or open a web page during a turn, even if your shell holds a search
provider key: the runtime's built-in web
tools and hosted search providers are turned off, so a turn never sends its
content to a service your admin did not set up. The one exception is an admin's
[approved web destinations](web-access.md): when your project may use them, the
model gets `keeplane_web_open` for pages there, fetched and logged by the server. The only places a turn reaches
are your Keeplane server and the gateway (through the CLI's own usage relay,
described under [token usage](#token-usage)); see
[Developers' computers](outbound-connections.md#developers-computers).

### Cloud models use API keys

Every cloud model is reached through the gateway with an API key: the
organization's shared key, or your own key where the project asks for one
(`keeplane keys set`). There is no sign-in with a personal subscription such
as ChatGPT or Claude, and the CLI has no command for one.

The runtime `code` starts can't sign in to a provider either:

- its only provider is your Keeplane gateway, and every other provider it
  knows (OpenAI, Anthropic and the rest) is removed before the turn starts;
- its built-in provider plugins are off, so it offers no ChatGPT, OpenAI,
  GitHub Copilot or other sign-in and doesn't look for local model runners;
- it starts with a fresh, empty home folder, so a provider sign-in or key you
  saved for OpenCode yourself (for example in
  `~/.local/share/opencode/auth.json`) is never read.

### Token usage

After each turn, `code` sends your Keeplane server one report per model the
turn used, so [`keeplane usage`](cli-usage.md) can show your tokens and
Estimate (with Confirmed where the provider states it). A report holds the project, the model, input tokens (cached
input included), output tokens (reasoning included), the number of model calls
and how many came back without token counts; never a prompt, an answer, a file
or a path.

The counts come from the gateway's answers. For each turn, `code` starts a
small relay on `127.0.0.1`, on a port picked for that turn, and gives the
runtime the relay's address as its only provider. The relay sends every
request on to the gateway, and nowhere else; it adds nothing else
(the runtime holds only a one-turn token for the relay, never your Keeplane
grant; the relay swaps in the grant on the way to the gateway, and a request
without this turn's token is refused) and reads the token
counts in each answer, streamed or not, as it passes it back. So the turn's
last answer and calls made by subagents are counted too. The runtime also asks
the gateway to include token counts in streamed answers.

If a report can't be sent, the turn still ends as usual, with the same output
and exit status, and `code` adds:

```text
Keeplane couldn't record this task's usage of coder, so `keeplane usage` may show less than you used.
```

A turn that is cancelled, times out, or stops because your sign-in expired
isn't reported.

### When the model is down or the task is too big

If the model answers with a server error (5xx), cannot be reached, times out, or says it is busy
(429) before any of its answer has reached you, the gateway sends the same
request to the same model twice more. Keeplane never moves the task to another
model on its own. If the model is still down, the turn stops and `code` prints
the runtime's error followed by:

```text
coder is unavailable right now, so this task stopped. Wait and try again, or run `keeplane use <model>` with another model allowed for this project: general, local.
```

Run the same `code` command again later, or switch to one of the listed models
with `keeplane use <model>` (or pass it in `--model` for one turn). The list is checked for you: only models set up in Keeplane, allowed
for the project's class and with a usable key. If no other model is allowed
for the project, `code` prints instead:

```text
coder is unavailable right now and no other model is allowed for this project. Wait and try again, or ask your admin to set up another model.
```

If the model stops being set up while a task runs, for example because an admin
has just changed or removed it, `code` prints:

```text
coder isn't set up for use, so this task stopped. An admin may have just changed or removed it. Wait a few minutes and try again, or run `keeplane use <model>` with another model allowed for this project: general, local.
```

With no other model allowed for the project, it says to wait and try again or
to ask your admin to set up the model.

When the model refuses a task as too big for its context, nothing is retried
and `code` prints the following. This also covers a local model served by
llama.cpp, which refuses a request bigger than its context size (its
`--ctx-size`; 4096 tokens in the Docker preview):

```text
This task is too big for coder's context, so it stopped. Make the task smaller, or run `keeplane use <model>` with another model allowed for this project: large.
```

If no other model is allowed for the project, it prints instead:

```text
This task is too big for coder's context and no other model is allowed for this project. Make the task smaller, or ask your admin to set up a model with a larger context.
```

Once part of an answer has started to arrive, a failure is shown as it is and
nothing is sent again. An older Keeplane server cannot list the alternatives;
the message then points to `keeplane models` instead. The missing-key case
above is different: there `code` does switch to another allowed model and says
so before it starts.

### When Keeplane or the gateway is down

Your sign-in is kept in Keeplane's database, so a restart of the app, its
database or the gateway doesn't sign you out: a task that runs across a restart
carries on with the same sign-in. If one of them is down when a task's next model
call goes out, the task stops and nothing more is sent. `code` exits 1 and says
which, instead of blaming the model:

```text
Keeplane's gateway can't be reached right now, so this task stopped and nothing more was sent. Try again in a few minutes, or ask your admin to check the gateway.
```

```text
Keeplane isn't available right now, so this task stopped and nothing more was sent. Try again in a few minutes, or ask your admin to check Keeplane.
```

The second one means the gateway refused the call before any model was tried,
because it couldn't ask Keeplane whether the call is allowed: the app or its
database is down. If the model was tried and failed, `code` shows the
[model-down message](#when-the-model-is-down-or-the-task-is-too-big) instead, even
while Keeplane is down. Both say "nothing was sent"
when the first call couldn't go out. Run the task again once they're back; review
any edits from the earlier steps first. Usage doesn't need the gateway: the
calls it answered before it went down are still recorded. While the app or its
database is down, Keeplane can't record the task's usage, and `code` says so.

A task started while the gateway is down stops before anything is sent:
Keeplane can't choose a model without the gateway's model list and says so, or
`code` can't connect to the gateway itself:

```text
Keeplane's gateway can't be reached right now, so this task stopped and nothing was sent. Try again in a few minutes, or ask your admin to check the gateway.
```

A task started while Keeplane can't be reached, or says it is unavailable for
any other reason, stops the same way:

```text
Keeplane isn't available right now, so nothing was sent. Try again in a few minutes, or ask your admin to check Keeplane.
```

"Cannot reach Keeplane securely; check the server and certificate
configuration." is kept for a TLS or certificate problem. A secure connection
that is cut while Keeplane answers, for example because it is restarting, is
an outage and gets the message above. The
[restart and outage cases](../../tests/e2e/sign-in-restart-outage-cases.md)
show each one.

### When the provider refuses your own key

A model set up for each developer's own key sends your saved key to the
provider. If the provider no longer accepts it, the task fails with the
provider's 401 or 403, which the gateway passes on. `code` then asks the
Keeplane server to check that saved key again, the same check as
[`keeplane keys check`](cli-provider-key-commands.md). If the server confirms the
refusal, `code` prints the runtime's error followed by:

```text
The provider refused your own key for coder, so this task stopped. Replace it with `keeplane keys set --model coder`. Run `keeplane keys list` to see your keys.
```

and exits with status 1. The server records the refusal, so `keeplane keys list`
shows the key as `refused` and your next task moves to another allowed model
until you replace it. Nothing is asked for a model with a shared key or no
key, or when you have no key saved for it. If the server can't confirm a
refusal, the task's own error stands: a 401 is then an
[expired sign-in](#when-your-sign-in-has-expired), and the server, which refuses
an expired sign-in too, never contacts the provider.

```mermaid
flowchart LR
  Repo[Repo in this folder] --> Project[Project from origin remote or saved ID]
  Project --> Profile[Signed-in account]
  Profile --> Check[Register project and check models]
  Check -->|no models| Stop[No models are available yet; nothing sent]
  Check -->|model can't be used now| Stop2[Model can't be used right now; nothing sent]
  Check --> Pick[Your keeplane use choice, else Keeplane's pick]
  Pick -->|choice no longer allowed| Stop3[Switch not allowed; nothing sent]
  Pick --> Choice[Own key missing? Use another allowed model]
  Choice --> Local[Local coding runtime and tools]
  Local --> Gateway[Protected gateway checks every request]
  Gateway --> Model[Allowed model]
  Model -->|turn finished| Answered[Answered by each model that answered]
  Model -->|5xx, timeout or 429 before the answer starts| Retry[Same model, up to two more tries]
  Retry -->|still down| Tell[Stop: wait, or keeplane use a listed model]
  Model -->|too big for its context| Tell
```

Not even the access token reaches the local runtime: it holds only a one-turn token for the CLI's own relay. The refresh token stays in the
private account profile. Provider keys remain on the server. Reviewed instruction
files can be selected with repeatable `--instructions AGENTS.md` arguments;
repository plugins and provider overrides stay disabled.

The coding runtime treats `{env:NAME}` and `{file:PATH}` in its settings as
instructions to insert an environment variable or a file. Instruction text is
part of those settings, so `keeplane code` breaks each such sequence up (in any
capital letters) with one space, `{ env:NAME}`, before the model sees it, and
the model never gets a variable's value or a file's contents this way. Text
without these sequences is sent exactly as written. An instruction file name,
the working directory path or the model ID that holds one is refused, and
nothing is sent. The runtime's settings are checked for them again just before
it starts.

Add `--state-dir "$HOME/.local/state/keeplane/example"` to keep private conversation
history outside the repository. Resume with that same option and `--session ID`,
using the session ID in the runtime's output. History is tied to the server,
account, project, directory, gateway, model and runtime version. Signing in again
as the same account can reuse it; a different account or project cannot. Earlier
experimental history without an account binding is refused. Start a fresh state
directory instead. History contains conversation and tool results; protect it
like repository contents.

Ctrl-C cancels the owned turn and returns 130. A timeout returns 124; termination
returns 143. The model calls a stopped turn made are still counted in
[`keeplane usage`](cli-usage.md#a-turn-that-times-out-or-is-cancelled), and a
timed-out turn's partial output is printed before the message. Cleanup covers the owned runtime process group; detached tools and
safe resume of an unfinished turn are not guaranteed. Review file edits before
retrying: cancellation does not undo them. Finish or cancel the active command
before using its account profile elsewhere.

**A cost cap for one turn.** `keeplane code --max-usd 0.50` stops the turn once what it has
cost reaches that many US dollars: the larger of the estimate and the provider's own charges,
worked out in the turn's relay as each request returns. Once the cap is reached no further
request is sent to the model, the runtime is stopped the way it is at its time limit, the
partial output is printed with "stopped at its cost cap of $0.50", and the command exits 125.
The calls the turn made are counted in [`keeplane usage`](cli-usage.md#a-turn-that-times-out-or-is-cancelled)
as for any stopped turn. The cap is not exact: requests already in flight when it is reached are
finished and counted, so a turn can pass the cap.

A cap never goes blind. With a cap set, `keeplane code` refuses to start when the model has no
price on the server and no `--cost-rates` was given ("A cost cap needs rates or a provider that
reports its charge"). A request whose usage cannot be read and that carries no charge is priced
at the dearest request of the turn so far; when there is none yet (or the request's model has
no rates and no charge), the turn is stopped at once, with the reason "its cost could not be
read". Rates that are all zero mean a free model: it can never reach a cap by estimate, so a
notice says that only the provider's own charges count, and they do. The estimate uses the
model's list rates from the server, with no cache discount, so it can only be too high; the
provider's charge, where its answers carry one, counts as well. With no option there is no
cap.
Sign out with `keeplane logout`; the gateway must reject
that credential on subsequent requests, and the CLI then [sends
nothing](#when-youre-signed-out) until you sign in again. Already authorized work is not recalled.

Use explicit [refresh](cli-account-profile.md) before a turn when needed;
[device sign-in](cli-device-login.md) is available when this machine has no browser.
Use [init preview](cli-migration-preview.md) to inspect existing project settings
without changing files. Release runtime selection and distribution checks remain open.
