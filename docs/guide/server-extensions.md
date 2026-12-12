# Server extensions

A Python package installed into the server's environment can add to it in two
ways. Both are loaded from entry points when the server starts, and both are
trusted code that runs as the server: install only packages you trust. With
nothing installed, nothing changes.

## Server apps

A package registers entry points under the group `keeplane.server_apps`. Each
loads an object with:

- `label`: the name of a Django app that can be imported, matching
  `^[a-z][a-z0-9_]{1,30}$`. It is added to the server's installed apps, so its
  tables and migrations are used like any other app's.
- `urls`: the dotted name of the app's URL module.

The server mounts the URLs under `/api/ext/<label>/`. A label that is already
taken (by the server's own apps or another extension), an app or URL module that
cannot be imported, or any other broken registration is skipped with a warning on
standard error. At most 3 apps are used, in the order of their entry-point names.
An admin sees the installed apps on the Editions page, which reads
`GET /api/installed-extensions`.

## Settings layers

A package registers entry points under the group `keeplane.settings_layers`. Each
loads a function, or an object with a `layer` function, called as
`layer(context, use_case)`. `context` is a dict with the `project_id`, and
`use_case` is `coding`, `ci` or `chat`. It returns
`{"ceilings": {switch: bool}, "choices": {switch: bool}}`, either part optional,
for the switches `provider_caching`, `trimming`, `tool_result_cache`,
`stored_answers`, `similar_answers` and `knowledge_layers`.

The server applies the layers (`common.settings_layers.apply`) where it works out a
project's caching settings, between the built-in defaults and the project's own
levels. A layer can only narrow:

- A ceiling can turn what is allowed off, never turn it on.
- A choice is limited to what is allowed: a switch that is not allowed is off,
  whatever the layer chooses.
- Unknown switches and values that are not true or false are ignored.
- A layer that raises, takes more than 2 seconds or returns something else changes
  nothing, and the server logs one warning.
- At most 3 layers are used, in the order of their entry-point names.
