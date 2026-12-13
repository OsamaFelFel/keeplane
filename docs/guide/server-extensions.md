# Server extensions

A Python package installed into the server's environment can add to it in three
ways. All are loaded from entry points when the server starts, and all are
trusted code that runs as the server: install only packages you trust. With
nothing installed, nothing changes.

## Server apps

A package registers an entry point under the group `keeplane.server_apps`. It
loads an object with:

- `label`: the name of a Django app that can be imported, matching
  `^[a-z][a-z0-9_]{1,30}$`. It is added to the server's installed apps, so its
  tables and migrations are used like any other app's.
- `urls`: the dotted name of the app's URL module.

The server mounts the URLs under `/api/ext/<label>/`.

**Rules.** A registration that breaks one is skipped, with a warning on standard
error. The server carries on.

- One app for each installed package: the first entry point by name is used.
  At most 3 apps in all.
- The label is not one of the server's own packages or Django's.
- Every process that sets Django up (the web server, `migrate`, `bootstrap` and
  other management commands) first tries each app in a child process (Django set
  up with the app, its URL module imported). The children run side by side under
  one 15-second deadline in all, and a child still running then is killed with its
  whole process group. An app that fails or hangs there is not used, so a broken
  package can stop neither the server nor a migration. The app's own tables are
  migrated only when it starts. A URL module that fails to import later is skipped.

An admin sees the installed apps on the Editions page, which reads
`GET /api/installed-extensions`.

### Sign-in

The server checks the sign-in before an app's view runs; the app does not have
to. An anonymous request gets 401 and never reaches a view. Two credentials are
accepted, and are never mixed:

- **A bearer token** (`Authorization: Bearer ...`), the credential the CLI uses for
  its runtime routes. When the header is present the cookie is ignored, and a bad
  token is 401. No CSRF token is needed.
- **The browser session**, as for the admin pages. POST, PUT, PATCH and DELETE then
  need the same CSRF token the admin pages send.

A view receives, on the request:

- `request.keeplane_user`: `{"id": <account id>, "role": "admin" or "developer"}`.
- `request.keeplane_can_use_project(project_id)`: True when that account may use
  the project (the same check as the CLI's runtime routes), otherwise False.

Nothing else about the sign-in is passed on.

**Project ids are claims.** A `project_id` that reaches an app, in a URL, a body
or from a result store, comes from the developer's machine and is not checked
by the server. An app that reads or writes anything for a project must call
`request.keeplane_can_use_project(project_id)` first and refuse when it is False.

A result store (the CLI's `keeplane.result_stores` extension point) calls an app's
routes from the developer's machine. In a `keeplane code` turn it does so through
the turn's local relay with a one-turn token, under limits (GET and POST only, no
admin-change header, plain paths, no redirects, 5 seconds, 10 MiB); see
[adding a result store](cli-coding.md#adding-a-result-store-from-an-installed-package).
A route that is meant for admin changes must not rely on that path being closed:
it should check the role and the admin header itself.

## Settings layers

A package registers entry points under the group `keeplane.settings_layers`. Each
loads a function, or an object with a `layer` function, called as
`layer(context, use_case)`. `context` is a dict with the `project_id`, and
`use_case` is `coding`, `ci` or `chat`. It returns
`{"ceilings": {switch: bool}, "choices": {switch: bool}}`, either part optional,
for the switches `provider_caching`, `trimming`, `tool_result_cache`,
`stored_answers`, `similar_answers` and `knowledge_layers`.

`common.settings_layers.apply(settings, context, use_case)` runs the installed
layers; it is the function for the route that works out a project's caching
settings to call, between the built-in defaults and the project's own levels. The
layers are loaded when the server starts. The server's caching-settings route asks
them once for each use case. A layer can only narrow:

- A ceiling can turn what is allowed off, never turn it on.
- A choice is limited to what is allowed: a switch that is not allowed is off,
  whatever the layer chooses.
- Unknown switches and values that are not true or false are ignored.
- A layer that raises, returns something else, does not load or runs out of time
  fails closed for that call: its last good answer for the same project and use
  case is applied again, or, if it has none, every ceiling is turned off. The
  server logs one warning, and asks the layer again on the next call. If the
  installed layers cannot be read at all, every ceiling is turned off.
- All layers together have 2 seconds for one answer of the route, which asks for all
  three use cases; a layer that fails is not asked again for the other use cases of
  that answer, so it costs one time limit and one warning. Because that one 2-second
  limit covers all three use cases, a layer call should take well under 0.7
  seconds. A layer whose earlier
  call has run past its time and is still running is not started again; another
  request's call that is still within its time does not stop it.
- At most 3 layers are used, in the order of their entry-point names.

## Access layers

A package registers entry points under the group `keeplane.access_layers`. Each
loads a function, or an object with a `restrict` function, called as
`restrict(context, kind, offered)`. `context` is a dict with `project_id` and
`user_id`; either may be None. `kind` says what is offered: `models`,
`model_pairs`, `role:executor`, `role:advisor` or `web_destinations`. `offered` is
a list. The layer returns the items it leaves in, as a list, or a pair of that
list and a dict that gives a short reason for items left out.

`common.access_layers.restrict(context, kind, offered)` runs the installed layers
and returns the allowed list and the reasons. The layers are loaded when the server
starts. A layer can only narrow:

- Anything it returns that was not offered is ignored, and what is left keeps the
  order it was offered in.
- Each layer is given what the one before left, in the order of the entry-point
  names. At most 3 layers are used.
- A reason is cut to 200 characters and has control characters removed.
- A layer that raises, returns something else, does not load or runs out of time
  fails closed for that call: nothing is allowed. The server logs one warning,
  without the error's text, and asks the layer again on the next call. All layers
  together have 2 seconds for one call.
- With no layer installed, the offered list comes back unchanged.

The server uses it for `models`: the models a developer may use for a project are
those the model policy allows that no layer has left out, so a model a layer
removes is not eligible. The layer is told the signed-in developer's id wherever
the server knows it (the models list, model choice and routing, and the check of a
developer's request). The check runs after the policy has read its stored
settings, never while it holds them (a layer asked inside a database transaction is a
programming error and raises). Choosing a fallback model asks the layers a few
times, once for the list and once for each candidate checked. A request for a model a layer removed is refused
with "Not allowed by an installed policy", followed by the layer's reason if it gave
one. Recording usage is never narrowed: a model's spend is recorded whatever a layer
says.

The server also uses it for model pairs (see [pairing models](pairs.md)):

- `model_pairs`: `offered` is the names of the pairs whose two models the policy allows
  for the project and the developer, in name order. The layer returns the names it leaves
  in. A task that asks for a pair the layer left out uses the first pair left in, and
  says so; with none left it is refused with the layer's reason for the asked pair.
- `role:executor` and `role:advisor`: `offered` is model ids. When an admin sets or
  changes a pair, the context has `project_id` None and the admin as `user_id`, and
  the layer is asked about each model that is new in the pair. When a task starts, it
  is asked about the executors and advisors of the pairs left by the layer above, with
  the developer's `project_id` and `user_id`. A model it leaves out cannot hold that
  role, and the task is refused with its reason (the pair is not swapped).

The reasons given for pairs and roles are shown to admins and developers, so keep
them short and plain.

## Known limits of timeouts

An installed extension is trusted code, and Keeplane cannot stop it. A call that
runs past its time limit is given up on, but its thread keeps running until the
call returns, if it ever does. Keeplane tries to avoid starting a second call beside
a stuck one, but cannot always do so (see the settings layer below). This is how often
it can happen:

- **A result store** (in the CLI, see [the coding guide](cli-coding.md#adding-a-result-store-from-an-installed-package))
  has 2 seconds for each call. After one call times out, the store is not asked
  again, for reads or writes, for the rest of that process (one `keeplane code`
  turn or one tool server). The next process asks it again. A call that fails
  without a timeout is a miss for that call only. If loading the store (its entry
  point, or its factory) raises, the store is off for the rest of the process, with
  one warning.
- **A settings layer** has 2 seconds for one call, shared by all layers. A layer
  that timed out has its call still running, and a later call past its time is not
  started while that thread is alive, so a call that never returns usually means the
  layer is not called again in that server process. This is not a guarantee: the
  server remembers only the latest call of a layer, so under concurrent requests it
  can forget a stuck thread and call the layer again. Stuck threads can then pile up
  under load. Meanwhile its last good answer for the project and use
  case is applied, or, with none, every ceiling is turned off. Restarting the
  server clears it. A layer whose call finished late is called again on the next
  request.
- **An access layer** has 2 seconds for one call, shared by all layers. One that
  runs past its time fails closed for that call, and a later call is not started
  while that earlier call is still running past its time.
- **A server app** is tried in a child process under one 15-second deadline, and
  a child still running then is killed with its whole process group, so it
  leaves nothing behind.
