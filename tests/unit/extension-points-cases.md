# Server apps and settings layers

Installed packages add server apps (`keeplane.server_apps`) and settings layers
(`keeplane.settings_layers`) to the control plane. No network; run
`python -m pytest tests/unit/test_server_apps.py tests/unit/test_settings_layers.py`.
The test-only packages are `tests/support/sample_server_app/` and
`tests/support/sample_layer_ext/`.

| Case | Expected result |
| --- | --- |
| EXT-01 Nothing installed | No app, no URL, an empty list. |
| EXT-02 An app | A registration with a valid label and URL module is accepted and mounted under `/api/ext/<label>/`. |
| EXT-03 Broken registrations | A bad label, a taken label, an app or URL module that cannot be imported, a bad module name and an object that does not load are each skipped with a warning naming the entry point. |
| EXT-04 Settings and URLs | The URL list gains the mount and the app answers there; with nothing installed it is gone. |
| EXT-05 At most three | A fourth app is skipped with a warning. |
| EXT-06 The listing | The admin route lists the apps and refuses everyone else. |
| SLY-01 Nothing installed | The settings come back as given. |
| SLY-02 Narrowing | A layer's ceilings and choices apply, and it is told the project and use case. |
| SLY-03 Never widening | A layer cannot allow what is not allowed, and a switch that is not allowed is never on. |
| SLY-04 Failure | An exception, a timeout of 2 seconds, a wrong type and a registration that does not load each change nothing and give one warning. |
| SLY-05 Junk | Unknown switches and values that are not true or false are ignored. |
| SLY-06 Isolation | A layer cannot change the caller's settings or context. |
| SLY-07 Forms | A function and an object with `layer` both work; an unknown use case is left alone. |
| SLY-08 At most three | A fourth layer is skipped with a warning. |
