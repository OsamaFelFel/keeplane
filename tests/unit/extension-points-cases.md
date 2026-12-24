# Server apps, settings layers and access layers

Installed packages add server apps (`keeplane.server_apps`) and settings layers
(`keeplane.settings_layers`) to the control plane, and access layers
(`keeplane.access_layers`) that narrow what is offered. No network; run
`python -m pytest tests/unit/test_server_apps.py tests/unit/test_settings_layers.py tests/unit/test_access_layers.py`.
The test-only packages are `tests/support/sample_server_app/` and
`tests/support/sample_layer_ext/` (the access layers are in `sample_access.py`).

| Case | Expected result |
| --- | --- |
| EXT-01 Nothing installed | No app, no URL, an empty list. |
| EXT-02 An app | A registration with a valid label and URL module is accepted and mounted under `/api/ext/<label>/`. |
| EXT-03 Broken registrations | A bad label, a taken label, an app or URL module that cannot be imported, a bad module name and an object that does not load are each skipped with a warning naming the entry point. |
| EXT-04 URLs | The URL list gains the mount; with nothing installed it is gone. |
| EXT-05 One app for each package | A second app from one package is skipped with a warning; a fourth app in all is skipped. |
| EXT-06 The listing | The admin route lists the apps and refuses everyone else. |
| EXT-07 A broken app | An app whose models or URLs fail, or that hangs, is dropped at start-up; the server starts and `/health` answers; several hanging apps share one deadline and are killed; every process that sets Django up tries the apps, so `manage.py migrate` succeeds with a broken app installed; a URL module that fails later is skipped. |
| EXT-08 Sign-in | An anonymous request, or a bad bearer token, is 401 and never reaches the view; a browser session reaches it with `request.keeplane_user` and `request.keeplane_can_use_project`; unsafe methods with only a cookie need the CSRF token. |
| EXT-09 The CLI credential | A bearer token reaches the view with no cookie and no CSRF token; a bad one is not rescued by a cookie; other paths are unchanged. |
| SLY-01 Nothing installed | The settings come back as given. |
| SLY-02 Narrowing | A layer's ceilings and choices apply, and it is told the project and use case. |
| SLY-03 Never widening | A layer cannot allow what is not allowed, and a switch that is not allowed is never on. |
| SLY-04 Failure | An exception, a timeout, a wrong type and a layer that does not load each fail closed for that call (every ceiling off, or the layer's last good answer for the project and use case), with one warning, and the layer is asked again later. |
| SLY-05 Junk | Unknown switches and values that are not true or false are ignored. |
| SLY-06 Isolation | A layer cannot change the caller's settings or context. |
| SLY-07 Forms | A function and an object with `layer` both work; an unknown use case is left alone. |
| SLY-08 At most three | A fourth layer is skipped with a warning. |
| SLY-09 Timeouts | A layer still running is not started twice; all layers share one 2-second deadline and a layer left without time fails closed. |
| SLY-10 Start-up | The layers are loaded at start-up, not on the first request. |
| ALY-01 Nothing installed | The offered list comes back as given and no thread is started. |
| ALY-02 Narrowing | A layer's list applies, and it is told the project, the user, the kind and what is offered. |
| ALY-03 Never widening | Items that were not offered are ignored, and the offered order is kept. |
| ALY-04 Reasons | A reason for a left-out item is kept, cut to 200 characters and stripped of control characters. |
| ALY-05 Failure | An exception, a wrong return type, a layer that does not load each give nothing, with one warning that has no error text. |
| ALY-06 Timeout | A layer that runs past the shared limit gives nothing. |
| ALY-07 Order and cap | Each layer sees what the one before left, in entry-point name order; a fourth is skipped with a warning. |
| ALY-08 Kinds | A kind that is not known is refused. |
| ALY-09 Forms | An unset project or user, an object with `restrict`, and offered tuples or lists all work. |
| ALY-10 Start-up | The layers are loaded at start-up, once. |
| ALY-11 Unreadable | Entry points that cannot be read give nothing, and are read again next time. |
| ALY-12 Shared deadline | Layers share one time limit; a second layer left too little time fails closed. |
| ALY-13 Stuck call | A call still running past its time is not started again, with a warning. |
