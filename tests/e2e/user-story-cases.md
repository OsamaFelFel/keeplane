# End-to-end tests for user stories

A test here starts where the person starts, at the real admin screen in a
browser or at the real `keeplane` command, runs against a running Keeplane with
no fixed answers, and goes through to the result.

- **Start state, steps and pass rule** are the Given, When and Then of the spec
  scenarios named on the test's row.
- **A stand-in model provider is allowed.** A made-up answer from Keeplane's own
  API is not: nothing under `tests/browser-e2e/` may use `route.fulfill` or build
  a response body for an API path (a unit test checks this).
- **Set-up through the admin API is allowed for the Given.** The When is done at
  the screen or the command. The Then is read at the screen or the command, and
  may be confirmed in addition through the API or a fixture's call counts.
- **A fault is allowed and is not a faked answer:** pausing or stopping a
  service, holding a request and then dropping it so the server never gets it,
  or holding Keeplane's own answer back (`support/holding-proxy.ts`). Pausing the
  app does not serve a request the browser has already given up on: the abandoned
  connection is reset, so use the held answer when the server must do the work.
- **No silent skip.** A missing service, a 503, or a missing runtime fails the
  test. A case that was skipped, or did not run, fails the job.

## Ids

The tests are numbered EE-01 to EE-39. EE-NN is the owner's E2E-NN; the prefix is
EE because the spec scenario maps in `tests/unit` use a case-id pattern that
cannot see an id with a digit in its prefix. The spec scenario maps do not name
these ids and need no change; a test is added without touching a map.

## Order rule

All tests run against one preview, so tests that need zero models, change the
data-class mode, or pause or stop a service run one at a time in a fixed order
and put back what they changed (and assert that they did):

1. The command side first (`tests/e2e/test_user_story_*.py`, files in name
   order), because EE-09 needs an install with no models.
2. Then the screen side (`tests/browser-e2e/*.spec.ts`, one worker, files in name
   order; a spec's file name starts with its id, so `ee-01-...` runs before
   `ee-10-...`).

The command-side file `test_user_story_with_models_developer_command.py` is named
to sort after EE-09's (`with_models` after `ee_09`). Its tests share one set of
models, made by a module fixture and removed at its end (with the data-class
mode, the developers and the stand-in runner put back and checked, and a wait
for the model enroller).

EE-02, EE-03 and EE-17 turn data classes on (EE-02 also off) and put the
mode back; EE-03 and EE-04 use the stand-in runner on the allowed address, one
at a time. Each test creates what it needs with a unique name, removes it, and depends on
nothing another test left behind. A test that needs "no model is set up" asserts
it in its Given. A model removal holds the model enroller for about three
minutes, so a test that removes a model goes after the tests that need the
enroller idle. The tests of levels and persona rules (EE-11, EE-12, EE-18 to
EE-21) need no model set up when they start and put every level and rule back;
EE-22 pauses the preview's gateway container for about a minute and unpauses it.

For a few minutes after any model change Ask can say that the model is not ready
on every gateway copy. Where a row below says a set-up model answers an Ask,
EE-02 with data classes off, EE-03, EE-18, EE-19, EE-21 with data classes on and
EE-22 accept either the
model's answer or exactly that refusal with nothing sent to the runner or
provider; adding or setting up the model already required its answer through the
gateway. EE-17 and EE-21 with data classes off wait for the answer, and EE-21
with data classes off then sees "The gateway: Up to date" under Gateway copies.

A test that turns data classes on, or any Audit kind of record on, asserts in its
Given that it is off, and puts it back and asserts that at its end. What stays:
Audit has no way to remove a record, so the settings, sign-in and model-answer
records the Audit tests make remain, and so do the starter data classes once data
classes were first turned on (turning them off keeps them). About ten project records of the command-side tests also stay (the module clears
every test project's class and asserts, through `GET /api/projects`, that none
keeps one). The project records
`ee28-project-<tag>` (EE-28) and `ee37-project-<tag>` (EE-37) also stay, because
Keeplane has no way to remove a project. The tests use unique tags in names so
that they find only their own records and projects, and none of them counts
projects across the install (EE-25 looks only at the Projects column headings and
EE-26 and EE-28 at their own class's project count), so projects left by other
tests, including the command side, do not disturb them.

## Tests that need personal-data detection

EE-31, EE-32 and EE-36 need an install with the detector, so they are not
in the list above. Their ids are in
[user-story-must-run-detection.txt](user-story-must-run-detection.txt). Two
kinds of file are involved:

- The screen side is under `tests/browser-e2e/detection/` (`playwright.config.ts`
  ignores that folder; `playwright.detection.config.ts` collects only it and
  inherits everything else, one worker, no retries, no recordings). All three
  cases are here.
- One command-side probe, `tests/e2e/test_detection_probe_command.py`, is no
  case and not on the list: its name is not `test_ee_NN_`, so the check ignores
  it. It has the marker `detection` (the plain job selects
  `live and user_story and not detection`, the detection job runs the probe's
  file with `live and user_story and detection`; the marker `user_story` only
  keeps the `docker` and `kind` groups of `tests/run_regression.py` from
  collecting it). It starts the same one-word `keeplane code` task by several
  routes, each in a project of its own, with recording of held-back requests on:
  with detection on, `--model` the Public-only model, `--model` the
  Confidential-only model, and no `--model` (Keeplane picks), the last in a
  project with no class and in a project of class Confidential; and, first, with
  detection off, the two no-model routes as the comparison. The Public-only
  model's ID sorts first from run 50957524832 on, so a no-model task
  with no class is picked for the Public-only model (a project of class
  Confidential can only use the other). For each route it
  reads Audit and writes only the exit code, whether the product's sentence
  appeared, the model call counts, whether the task completed (a stand-in
  answered and the command exited 0) and the Audit reasons with their counts, to
  `detection-probe.json` in the job's artifact. A route that cannot run is
  recorded as not run, with the error's type only.

What the probe showed, in run 50948697523 (one one-word task per route, one run; in runs 50948697523 and 50951274121 the Confidential-only model's ID sorted first, so it was Keeplane's pick when no model was named):

- Detection off, no `--model`, in a project with no class and in a project of
  class Confidential: each task completed (exit 0), the Confidential-only model
  received 4 calls, the Public-only model none, and Audit held no record.
- Detection on, `--model` the Public-only model: exit 1 with the product's
  sentence, no model received a request, and Audit held 2 records ("held back
  because detection couldn't check it" with "Detection took longer than 200 ms",
  and "held back by detection" with "Personal data detected").
- Detection on, `--model` the Confidential-only model: the task completed
  (exit 0), no sentence, the Confidential-only model received 4 calls, and Audit
  held 7 records (6 "Detection took longer than 200 ms", 1 "Personal data
  detected"). Records of held requests were made although the approved model
  answered.
- Detection on, no `--model`, in a project with no class and in a project of
  class Confidential: each completed (exit 0), no sentence, the Confidential-only
  model received 4 calls, the Public-only model none, and Audit held the same 7
  records (6 and 1).

The same probe ran again on the next head (run 50951274121) with the same routes, one one-word task per route and per run.
Its reasons differed from the first run: with the Public-only model named, 2
records, both "Detection took longer than 200 ms"; with the Confidential-only
model named, 8 records, all "took longer"; no model and no class, 7, all "took
longer"; no model and class Confidential, 6 "took longer" and 1 "Personal data
detected". The outcomes (exit, calls, completed) were the same as in run
50948697523.

What runs 50948697523 and 50951274121 show: with the Public-only model named, the
task was refused and no model received it. In the other routes the pick was already the Confidential-only
model with detection off (it received the calls), so those routes do not show
detection changing the pick; they show that a task the Confidential-only model
answered with detection off was still answered by it with detection on, with
records held. This is one one-word task per run. The probe does not show which
request got which reason, and the reasons vary between runs. With the Public-only
model named, the command start for EE-32 and all of EE-33 stay NOT COVERED.

Run 50954892952 (head b173db7) tried to make the pick the Public-only model by
sending all three complexity levels to it through the admin API. The command did
not follow the levels: with detection off and then on, the Confidential-only
model got the 4 calls and the Public-only model none (exit 0 both times; 0
records off, 7 on: 6 "took longer", 1 "Personal data detected"). So that does not
make the pick Public-only: the command did not take its model from the levels.
EE-13 and EE-16 wait until the command sends a persona and a complexity level
(see "Tests not built yet"); whether that is the same cause was not looked into.
The probe therefore makes the pick the Public-only model the other way, by giving
it the model ID that sorts first (no window is reported, so a tie goes by ID),
with no change to the product. In runs 50948697523 and 50951274121 the pick was
already the Confidential-only model; from run 50957524832 on it is the
Public-only model.

Run 50957524832, the route where the pick is the Public-only model (no
`--model`, a project with no class, one one-word task per run): with detection
off the pick was the Public-only model and the task completed (exit 0, 4 calls
to it, none to the Confidential-only model, no records). With detection on, the
same task was refused with the product's sentence (exit 1), no model received a
request, and Audit held 2 records (one "Detection took longer than 200 ms", one
"Personal data detected"). Detection did not move the pick to the Confidential-only model. The other routes
in that run: the Public-only model named, refused with 2 records (1 and 1); the
Confidential-only model named, completed with 7 records (6 and 1); no model in a
project of class Confidential, completed by the Confidential-only model (4
calls), with no records with detection off and 7 (6 and 1) with it on. The probe
does not show which request got which reason.

The job `live-e2e-detection` starts the preview with the detection image and
`KEEPLANE_PERSONAL_DATA_DETECTION=1`, runs only these tests (the plain tests are
not repeated on that install), the probe first and then the screen side, and
checks both reports against the detection list. `live-e2e-command` and
`live-e2e-screen` do not run or list them. The job can fail without failing the workflow (`continue-on-error`);
its timeout is 60 minutes.

- The probe sets up two models, a developer and a signed-in command, and removes
  them at its end, with detection, held-back recording and the data-class mode,
  and asserts that. Each screen test makes its own stand-in
  runner, models, developer and project with no class, and removes them; each
  removal holds the model enroller about three minutes, so a test that follows
  another waits that long for its models to be taken by the gateway.
- Where a test sends a request by raw HTTP to the guarded gateway with a
  developer's session token rather than by `keeplane code`, its row says so
  (EE-31, EE-32 and EE-36; none of the three starts at the command).
- Every test starts by asserting that data classes are off, that detection is
  installed and off and that recording held-back requests is off, and puts each
  back and asserts it. The Audit records and the projects they make stay:
  Keeplane has no way to remove either.
- The detector runs inside the app in this install, so a fault cannot stop only
  the detector. The screen side of EE-32 starts the app again with a model name
  that is not installed, which makes only the detector fail while detection
  stays on, and starts it again as the job started it; an `afterAll` starts it
  again if a test left it changed, and compares the app's detector model setting
  with what it was.
- The fixed English set cites `build_english_set.py` as its source; that file
  is not in this repository.

## How to add a test

1. Add the spec (`tests/browser-e2e/ee-NN-<name>.spec.ts`, every title starting
   `EE-NN: `) or the pytest file (`tests/e2e/test_user_story_ee_NN_<name>.py`,
   every test function named `test_ee_NN_...`, with `pytest.mark.user_story`
   beside `live`). A test with any other name fails the unit check and the job.
2. Add `EE-NN` to [user-story-must-run.txt](user-story-must-run.txt).
3. Add its row below and remove it from the list of tests not built.

The command-side tests carry their own marker, `user_story`, so the `docker`
and `kind` groups of `tests/run_regression.py` do not collect them (they need
an install with no models and the pinned runtime); the job selects them with
`-m "live and user_story and not detection"`.

Two jobs in `.github/workflows/live-preview.yml` run side by side, each on its own
fresh preview: `live-e2e-command` runs the command side and `live-e2e-screen` the
screen side. Each then runs `tests/e2e/check_user_story_run.py` with its
`--side`, which fails if a listed case of that side did not run and pass, was
skipped, or if a case ran that is not listed. A listed case belongs to the side
whose test file holds it (a `test_ee_NN_` function, or a spec titled `EE-NN:`);
one that no side holds, or both hold, fails both jobs, so the two halves together
are the whole list. EE-09 needs an install with no models and the command job's
preview has none of the screen tests' changes.

## What the guard is

A unit test (`tests/unit/test_user_story_e2e.py`) reads the sources as text. It
forbids `fulfill`, recorded HAR files, `route.fetch`, built `Response`s,
`route.continue` with overrides, `addInitScript`, bracket or string-built
spellings of those, `test.fail`, `test.fixme`, `test.skip`, `test.only`, a host
server anywhere but the stand-in runner and the holding proxy (which may not
name an `/api/` path), and stubbing in the command-side tests. It is a text
rule and can be got around; the reviewer is the real check.

## Tests built

| ID | Governance ID | User story | Spec scenarios | Starts at | What it does | Pass rule |
| --- | --- | --- | --- | --- | --- | --- |
| EE-01 | E2E-01 | As an admin, I am able to check whether a user was created when Keeplane gives no answer, without creating it twice. (Spec 003, ST8) | No answer; Check finds the user; Check doesn't find the user; Sent twice | The screen: Users, Create user | Case A: the browser goes through a forwarding proxy that holds Keeplane's own answer to the create request for 13 seconds, so the app serves the request and the dialog gets nothing. Case B: the request is held in the browser and dropped, so the server never gets it. | A: after about 10 seconds the dialog says "It isn't clear whether NAME was created" and offers Check and Cancel; the user already exists; Check closes the dialog, Users shows the user, and it exists once. B: the same words and buttons; the server has no such user; Check shows Create user again with the username and password typed; sending again creates exactly one user. What this proves of "Sent twice": the screen sends the second request with the first one's operation ID and one user results; the server's own de-duplication is not exercised here. The proxy and browser are stopped and the user is removed. |
| EE-02 | E2E-02 | As an admin, I am able to add a cloud model with its key and approved data classes, checked before it is saved. (Spec 004, ST10) | Add a cloud model; Data classes are off | The screen: Models and routing, Add model | Test 1 turns data classes on through the admin API, then at the dialog picks OpenAI, types the model, leaves the shared key choice, types the preview's own disposable provider key, ticks Public and adds. Test 2 turns data classes off and adds a model the same way. The cloud-provider fixture of the preview answers. The mode is put back. | 1: the dialog closes, "Added NAME." shows, the row reads OpenAI, Cloud, Shared, Public; the model is set up with the shared key and Public, answers "mock cloud answer" through the gateway, and the key is in neither the page text nor the model list. 2: Add model has no "Approved for" and no checkbox, the table has no Approved for column, the model is set up with no class limit and answers. Not proven: that Keeplane checks the model before saving (the refusal is in EE-04). The "Added NAME." or "Saved NAME." message may instead be the dialog "NAME was saved, not yet confirmed", which the test closes: the gateway's guard holds for some minutes after another model was changed or removed. |
| EE-03 | E2E-03 | As an admin, I am able to add a model from a local runner by giving its address and picking from the models it serves. (Spec 004, ST10) | Add a model from a local runner | The screen: Models and routing, Add model | Data classes on. At the dialog the admin keeps Local runner, types the stand-in runner's address, chooses Find models, picks the model it serves, ticks Public and adds. The stand-in lists one model, reports a context window of 8192 tokens and answers the check. | Find models lists only that model (and the prompt); no key field is shown; "Active context: 8,192 tokens." shows; after adding, the row reads Local runner, Local, key None, Public; the model is saved with key choice none, and the runner was asked to answer. The Add dialog for a runner has no "No key needed" text: the screen shows no key control and the table shows "None". |
| EE-04 | E2E-04 | As an admin, I am able to see why a model wasn't added, with nothing saved. (Spec 004, ST10) | The model doesn't answer; Already added. NOT COVERED: The gateway doesn't register the model (it needs the gateway itself to fail in the middle of an add) | The screen: Models and routing, Add model | Four tests. Runner: the model is found, then the stand-in runner is stopped and the admin adds it. Provider: the preview's cloud-provider fixture is stopped (only that container; it is started again and checked) and the admin adds an OpenAI model. Key: OpenAI with a key the fixture refuses. Already added: a model is added through the API, then the admin adds the same name from OpenAI at the dialog. | Runner: the dialog stays open with its entries and shows "NAME wasn't added" with "The runner at ADDRESS didn't answer. Nothing was saved. Check the details and try again." Provider: the same title with "OpenAI didn't answer. Nothing was saved. Check the details and try again." Key: the same title with "OpenAI refused the key (status 401). Nothing was saved. Check the details and try again." The spec words the reason without the status ("[Provider] refused the key."); that is an owner question, recorded, and the test pins what the product says today. Already added: the Model field shows "NAME from OpenAI is already added." In each, no row is added and the model list is the same as before. |
| EE-06 | E2E-06 | As an admin, I am able to set a model so that each developer adds their own key. (Spec 004, ST10) | Each developer adds their own key (the admin's half: "it checks only that the provider answers") | The screen: Models and routing, Add model | The admin picks OpenAI, types the model and chooses "Each developer adds their own key"; no key is typed. The preview's cloud-provider fixture is stopped for the first add and started again for the second. | No shared key field remains. With the fixture stopped the dialog shows "NAME wasn't added" and "OpenAI didn't answer. Nothing was saved. Check the details and try again." and keeps the choice; with it back, the same add goes through with no key given, and the row reads each developer's own key. So the check reaches the provider and needs no key. Not covered: each developer's key being checked when it is added at the command (another test). The "Added NAME." or "Saved NAME." message may instead be the dialog "NAME was saved, not yet confirmed", which the test closes: the gateway's guard holds for some minutes after another model was changed or removed. |
| EE-07 | E2E-07 | As a developer, I am able to have my next tasks go to another allowed model after I remove my key. (Spec 004, ST11) | Replace or remove my key | The command: `keeplane keys`, `keeplane code` | A developer adds a key for a model set to each developer's own key (the preview's cloud-provider fixture marks it accepted), chooses that model with `keeplane use`, and runs a task. They replace the key and run another task, then remove it with `keeplane keys remove` and run a task that edits the sample repo. | First task: answered by the own-key model, the provider saw the first key's hash and no stand-in model got a request. After the replacement the provider sees the new key and not the old. After the removal the CLI says the own key is missing and the task uses one other allowed model (named in the line and in "Answered by"), the repo's test passes, the provider gets no further request, and no key text appears in any output. |
| EE-08 | E2E-08 | As a developer, I am able to be sent to another allowed model, and told why, when I haven't added my key yet. (Spec 004, ST11) | No key yet | The command: `keeplane use`, `keeplane code` | A second developer who has added no key chooses the own-key model with `keeplane use` and runs a task that edits the sample repo. | `keeplane keys list` shows the key missing first. The task exits 0, the CLI says their own key is missing and the task uses another model, exactly one stand-in model answers and it is not the own-key model, the provider fixture got no request, and the repo's test passes. |
| EE-09 | E2E-09 | As a developer, I am able to be told by the CLI that no models are registered yet, with nothing sent. (Spec 004, ST12) | No models yet | The command: `keeplane code` | On a fresh preview with no model set up, a temporary developer signs in from the CLI, and starts a task in a sample Git repo. A stand-in runner on the allowed address, the guarded gateway's request log and the cloud-provider fixture are counted before and after. | The command exits with an error and says no models are available for the project yet and that nothing was sent. The stand-in, gateway and cloud counts do not move and no file in the repo changed. The developer is removed. The project record the command registers before it asks for models stays: Keeplane has no way to remove a project (the report notes it). |
| EE-10 | E2E-10 | As an admin, I am able to see the model Keeplane picked for Simple, Standard and Complex. (Spec 004, ST13) | Keeplane's picks; How Keeplane picks; Context window not known | The screen: Models and routing | The admin API sets up four models from a stand-in runner that reports context windows of 32768 (a), 8192 (b), 8192 (c) and 4096 (d) tokens, then a fifth (z) with no reported window. The first admin signs in at the sign-in page and opens Models and routing after each step. | With the four: Simple shows d, Standard b, Complex a (smallest window first, ties by model ID), each marked Keeplane's pick. With z added: Simple shows z (an unknown window ranks below every known one), Standard b, Complex a. The picks are worked out in the test from the windows, not read from the API. The models are removed and no level has a model. |
| EE-11 | E2E-11 | As an admin, I am able to change a level's model and go back to Keeplane's pick. (Spec 004, ST13) | Change a pick; Go back to Keeplane's pick | The screen: Models and routing, Complexity, Change | Needs no model set up and no level changed by an admin (asserted in the Given). The admin API sets up three models from a stand-in runner that reports context windows of 32768 (a), 8192 (b) and 4096 (d) tokens. At Change Standard the admin picks a, saves, reloads, then opens Change Standard again and chooses Use Keeplane's pick. The picks are worked out in the test from the windows. | Before: Simple d, Standard b, Complex a, each Keeplane's pick. The dialog opens on b, says "Keeplane's pick is b." and has Use Keeplane's pick disabled. After Save: "Standard now uses a." shows, Standard reads a, changed by an admin (also after a reload), Simple and Complex stay Keeplane's picks, and the API has exactly the Standard level changed (admin choice a, Keeplane's pick b). After Use Keeplane's pick: "Standard uses Keeplane's pick again." shows, Standard reads b, Keeplane's pick, and the API has no level changed by an admin (all three checked) and the picks are d, b, a again. The models are removed. |
| EE-12 | E2E-12 | As an admin, I am able to add a rule that sends a persona's work to a chosen model. (Spec 004, ST15) | Add a persona rule. NOT COVERED: The rule applies (the task going to the rule's model needs the command to send a persona, which is held back with EE-13) | The screen: Models and routing, Persona rules, Add rule | Needs no model set up before it (asserted). A cloud model is set up through the admin API with no persona rule in place (asserted). At Add persona rule the admin picks Frontend (not the first persona) and the model and adds the rule. | The dialog closes, "Frontend's work now goes to NAME." shows, "No persona rules yet" is gone, the table has one rule row "Persona is Frontend" with the model (also after a reload), and the API has exactly that one rule, with its model set up. The rule and the model are removed. |
| EE-14 | E2E-14 | As a developer, I am able to have a model that is down retried, then be told and shown the other allowed models. (Spec 004, ST16) | A model is down; The model answers on a retry; Down, and no other model allowed | The command: `keeplane code` | A stand-in model answers 503 to every request (down). Another answers 503 to its first request only. A project of the Confidential class has one approved model, which answers 503 (the same task serves EE-30). | Down: the command fails and says the model is unavailable and lists other allowed models; the repo is untouched and no other model got a request. The gateway log (`listener=keeplane-runtime`, per model) shows each client request ending on the last attempt (`retry.attempt=2`, 503), and the stand-in got exactly three requests per logged client request, so the gateway made its two retries. The coding runtime always sends a failed step again itself (12 client requests observed with the pinned runtime), so the count at the model is 3 x 12, not 3. On a retry: the gateway logged exactly as many client requests as there were answers while the stand-in got one more, and the task passes with no "unavailable" message. Down with no other allowed: the same gateway check and the spec's sentence, nothing elsewhere. |
| EE-15 | E2E-15 | As a developer, I am able to be told when a task is too big for its model and shown the other allowed models. (Spec 004, ST16) | A task too big for the model; Too big, and no other model allowed | The command: `keeplane code` | A stand-in model refuses a request whose user text is over a size with the llama.cpp context-size error. A task about 60,000 characters long is started on it, then a normal task on the same model. Then the same on the only model of an Internal-class project. | The big task stops, the command says it is too big for that model's context and lists other allowed models, no other model got any request, the repo is untouched. The normal task on the same model passes. With no other model allowed the command says so in the spec's words. Keeplane does not measure size; it reads the runner's refusal, here the stand-in's, so what is proven is what the developer is told and that nothing else is sent. |
| EE-17 | E2E-17 | As an admin, I am able to edit a model's key choice and approved classes. (Spec 004, ST23) | Edit a model; Keep the shared key | The screen: Models and routing, Edit | Data classes on. A cloud model with a shared key and Public is added through the API. At Edit model the admin leaves Replace shared key empty, unticks Public, ticks Internal and saves. | "Saved NAME." shows; the row reads Shared and Internal; the model is still shared with Internal only, and still answers through the provider, which takes only the kept key. The key choice itself is not changed: on Keeplane's own gateway Edit offers no other choice for a model that can be added here. The "Added NAME." or "Saved NAME." message may instead be the dialog "NAME was saved, not yet confirmed", which the test closes: the gateway's guard holds for some minutes after another model was changed or removed. |
| EE-18 | E2E-18 | As an admin, I am able to remove a model we no longer use. (Spec 004, ST23) | Remove a model; Keeplane's own pick; A model added outside Keeplane. NOT COVERED: that the model stays in the customer's gateway (the outside model here is on the preview's own managed gateway, not a customer-run one); that a developer's request through the guarded gateway port is refused (below the screen, MSL-LIVE-05) | The screen: Models and routing, Edit model, Remove | Three tests, each needing no model set up before it, no level changed by an admin and no persona rule (all asserted). Remove: a model from the stand-in runner is set up through the API and answers an Ask; at Edit the admin chooses Remove model and confirms. Own pick: two models (windows 32768 and 8192), so Complex is on Keeplane's pick and uses the larger; the admin removes that model. Outside: a model is put straight into the preview's own gateway through its management route (as the model-setup live test does), set up through the API, and at Edit the admin chooses Remove setup and confirms. Removals hold the model enroller for about three minutes, so these go late in the order. | Remove: the dialog says "Keeplane stops sending work to NAME and removes it from the gateway."; then "Removed NAME from Keeplane and the gateway." shows, the row is gone, the gateway's own list no longer has the model, and Keeplane's Ask refuses it (403, "This model has not been set up for Keeplane") with the runner behind it getting no question. Own pick: all three levels read the remaining model, Keeplane's pick, and none is changed by an admin. Outside: the dialog says "Keeplane stops sending work to NAME. The model stays in the gateway."; then "Removed Keeplane setup for NAME. The gateway model remains." shows, the row reads "Added outside Keeplane", Key "Not set" and offers Set up; the gateway still holds the model; Ask refuses it and the runner is not asked. The outside model is removed from the gateway at the end and that is asserted. "Keeplane stops sending work to it" is shown by Ask and the runner's count, not by the guarded port. |
| EE-19 | E2E-19 | As an admin, I am able to see where routing still uses a model when I try to remove it. (Spec 004, ST23) | A model in use | The screen: Models and routing, Edit model, Remove model | Needs no model set up before it (asserted). Test 1: a cloud model is set up through the API, the Simple level is changed to it and the Frontend persona rule uses it; the admin opens Edit and chooses Remove model. Test 2: nothing uses the model when the page loads and Edit is open; the Standard level is then changed to it through the API (as another admin would), and the admin chooses Remove model and confirms, so Keeplane's server is the one that refuses. | Test 1: the dialog "NAME is still in use" says "Routing still sends work to it here:", lists exactly "Complexity level: Simple" and "Persona rule: Frontend", and says "Move these to another model first, then remove it."; no remove confirmation opens; the model is still set up, still in the gateway and still answers an Ask. After the level and rule are cleared through the API the same Remove goes through ("Removed NAME from Keeplane and the gateway."). Test 2: the confirmation opens (the page did not know), then the same dialog lists exactly "Complexity level: Standard" and the model is still set up and in the gateway. |
| EE-20 | E2E-20 | As an admin, I am able to see models already in our own gateway listed as not set up and getting no work. (Spec 004, ST24) | Listed but unused. NOT COVERED: that no work reaches it from a developer's request, even from a project with no class (the guarded gateway port is below the screen, MSL-LIVE-01); that the gateway is a customer-run one (this is the preview's own managed gateway) | The screen: Models and routing | Data classes on; needs no model set up (asserted). A model is put straight into the preview's own gateway through its management route (the route the model-setup live test uses), served by the stand-in runner. The admin opens Models and routing. | The row reads "Added outside Keeplane", Local runner, Key "Not set", Approved for "Not set · gets no work", offers Set up and has no Edit; the page says "A model added outside Keeplane gets no work until you set it up."; all three levels read "No model set up yet" with Change disabled, and Add rule is disabled; the API lists it as not set up; Keeplane's Ask refuses it (403) and the runner behind it was never asked. The model is removed from the gateway at the end and that is asserted. |
| EE-21 | E2E-21 | As an admin, I am able to set up such a model so that work can go to it. (Spec 004, ST24) | Set it up; Set it up with data classes off. NOT COVERED: choosing another key choice (a runner model offers only No key needed; the other two are shown and disabled); a developer's request through the guarded gateway port (below the screen, MSL-LIVE-02, 04); a customer-run gateway | The screen: Models and routing, Set up | Two tests, one with data classes on and one with them off, each needing no model set up (asserted). A model is put straight into the preview's own gateway (as in EE-20), Ask refuses it, and the admin chooses Set up, keeps No key needed (and with classes on ticks Public) and saves. The stand-in runner answers Keeplane's check. | The dialog says "Local runner · Local. Keeplane checks that the model answers before saving."; with classes off it has no "Approved for" and no checkbox. After Save: "Set up NAME." shows, Key reads None, the row offers Edit and no longer says added outside Keeplane, Approved for reads Public (classes on) or the table has no such column (off), Complex reads the model as Keeplane's pick, the API has it set up with key choice none and the classes given, and Keeplane's Ask now gets the runner's answer, with the runner asked exactly one question. The model is removed from the gateway at the end and that is asserted. |
| EE-22 | E2E-22 | As an admin, I am able to see on Models and routing when models are loading or the gateway isn't answering. (Spec 004, ST25) | Loading; The gateway isn't answering. No gateway name: covered only as far as the test says. NOT COVERED: "Edit can't be used" on a row that was already listed. On a first load while the gateway is down no rows are listed, so there is no Edit (the test asserts only that the Models table offers none); a row already listed, after a save, remove, in-use refusal or connection change while the gateway is down, keeps Edit disabled, and that is not tested | The screen: Models and routing | Loading: a cloud model is set up through the API; the browser goes through the forwarding proxy that holds Keeplane's own answer to the model list for 10 seconds. Not answering: the preview's gateway container, and only it, is paused (not stopped: the model enroller shares its network), Keeplane's own model list is checked not to answer 200, the admin opens the page, clicks Try again while the gateway is still down, the gateway is unpaused and the list checked to answer again, and Try again is clicked again. These pause a service, so they run one at a time, late in the order. | Loading: while the answer is held the Models, Complexity and Persona rules tables each show "Loading models…" and the model's row is not there; when it arrives the row shows and no table says loading. Not answering: the notice reads "The model gateway isn't answering." (with its full stop; the spec quotes it without) and "Developers' tasks can't reach any model, and models can't be added or changed, until it answers again."; Add model is disabled (it would also be disabled while the classes are not loaded, so this does not prove the error guard on its own) and the Models table offers no Edit; Try again makes the page ask again (Keeplane answers 503) and the notice stays; after the gateway is back, Try again clears the notice, lists the model with Edit and Add model enabled, and the model answers an Ask. The page text names none of agentgateway, LiteLLM, Portkey, Envoy or Kong in either state (a fixed list, no version check). Owner question: while the gateway is down the screen keeps its tables on their loading state under the notice (the code sets no rows), which the test does not assert. |
| EE-23 | E2E-23 | As a developer, I am able to rely on Keeplane never changing or restarting our local runner. (Spec 004, ST26) | The runner is left alone | The command: `keeplane code` | After the tests above have added models served by the stand-in runner, enrolled them and routed tasks to them, one more task is sent to the runner. The runner's log of every request is read. | Every request the runner got is a read or a task (`POST /v1/chat/completions`); no other write, no settings or restart call. The module's clean-up (models removed) repeats the check. What is not proven: a real runner's own settings (the stand-in has none to change). |
| EE-24 | E2E-24 | As an admin, I am able to see how many developers added their own key for a model, never the keys. (Spec 004, ST27) | Key count | The screen: Models and routing | A model set to each developer's own key is added through the API. Two developers are made, each signs in with the real `keeplane login --device` (code approved in another browser) and adds a key with the real `keeplane keys set`; the fixture provider accepts each key (marked by its hash only). The admin opens the screen before, and after each key. | The key cell reads "Each developer's own" and then "0 developers have added a key", "1 developer has added a key", "2 developers have added a key". No key the developers made is in the page text or the model list. The developers are removed. |
| EE-25 | E2E-25 | As an admin, I am able to turn data classes on and start from Public, Internal and Confidential. (Spec 005, ST18) | Off by default; Starter classes | The screen: Data classes | Data classes are off at the start (asserted in the Given). The first admin signs in, opens Data classes, Models and routing and Projects, then turns "Use data classes" on and, to put it back, off again, all at the screen. | Off: no class table and no Add class, no "Approved for" column on Models and routing, no "Data class" column on Projects. On: the notice "Data classes turned on.", Public, Internal and Confidential listed first in that order, Add class shown, and the two columns now shown. Off again at the end, read at the screen and through the API. Turning data classes off keeps the starter classes (the product's own behaviour), so they stay after this test. |
| EE-26 | E2E-26 | As an admin, I am able to add a data class with its approved models. (Spec 005, ST18) | Add a class | The screen: Data classes, Add class | Data classes on, one model set up from a stand-in runner (admin API). At the screen: Add class, a name, tick the model, Add class. | The notice "Added NAME.", the class listed with that model and no project, still so after a reload; through the API the class has the model and the model is approved for the class. The class and model are removed and data classes are off again, each asserted. The model removal holds the model enroller (see the order rule). |
| EE-27 | E2E-27 | As an admin, I am able to rename a data class or change its approved models. (Spec 005, ST18) | Change a class | The screen: Data classes, Edit | Data classes on, two models set up, a class approved for the first (admin API). At the screen: Edit, rename the class, untick the first model, tick the second, Save. | The notice "Saved NEW.", the row shows the new name and only the second model, the old name is gone, still so after a reload; through the API the first model is no longer approved for the class and the second is, under the new name. Everything is removed and data classes are off again, each asserted. The model removals hold the model enroller (see the order rule). |
| EE-28 | E2E-28 | As an admin, I am able to rely on a data class that projects still use not being removed. (Spec 005, ST18) | A class in use | The screen: Data classes, Edit, Remove class | Test 1: data classes on, a class, and a project that uses it (a temporary developer registers the project as the command does; the admin API sets the class). At the screen: Edit, Remove class, confirm. Test 2: a class no project uses is removed the same way. | Test 1: the confirm dialog says "Projects still use this class"; the class is kept (its row shows 1 project, and the API still lists it and the project's class). Test 2: the notice "Removed NAME." shows and the class is gone from the screen and the API. The project's class is cleared, the class and the developer are removed and data classes are off again. Keeplane has no way to remove a project, so the project record `ee28-project-<tag>` stays, with no class. This test found that Remove class at the screen was refused (403); that was fixed in #390. |
| EE-29 | E2E-29 | As an admin, I am able to rely on a classed project's work going only to models approved for its class, whatever the repo's own settings say. (Spec 005, ST19) | Only approved models; The repo can't change it | The command: `keeplane models`, `keeplane code` | An admin sets a project to Confidential through the admin API; a model for Public and one for Confidential are up. The repo has its own runtime settings naming the Public model. | `keeplane models` lists only the Confidential model. A task passes and is answered only by it. Asking for the Public model is refused with "This model is not currently allowed for the project." and nothing is sent. The class is cleared after. The repo's own settings file cannot fail the test on its own: the runtime runs with project config off and an explicit model; the outcome checks are what count. |
| EE-30 | E2E-30 | As a developer, I am able to have a task stop with a clear message when none of the approved models is up. (Spec 005, ST19) | No approved model is up | The command: `keeplane code` | A project of the Confidential class whose only approved model is down while models for other classes are up (one task serves this and EE-14's last case). | The command fails with the unavailable and no other model is allowed message; the same gateway-log check as EE-14 holds for the down model (the same task as EE-14's last case); no other model and not the cloud-provider fixture got any; the repo is untouched. The class is cleared and the model is up again after. |
| EE-31 | E2E-31 | As an admin, I am able to turn on personal-data detection and choose the class detected requests are handled as. (Spec 005, ST20) | Off by default; Choose the class | The screen: Data classes | Runs only in `live-e2e-detection`. Data classes are on and the preview has the detector. Two models from the stand-in runner are approved, one for Internal only and one for Public only; a developer and a project with no class are made. At Data classes the admin finds the switch off, turns it on, picks Internal under Handle it as, then picks Confidential and turns the switch off. At each step the test sends a request with an email (fixed English set) to the models by raw HTTP to the guarded gateway with a developer's session token, not by `keeplane code`. | Off by default: the switch is off, Handle it as reads Confidential, nothing says detection isn't installed, and the request with the email is answered by the Public-only model. Turning it on: "Personal-data detection turned on." shows, the switch is on and the setting reads on, Confidential; the same request is refused for both models with the product's sentence "This request is handled as Confidential and NAME isn't approved for it, so nothing was sent. Run it with a model approved for Confidential, or ask your admin to approve one." and neither model receives it. Choosing Internal: "Detected requests are handled as Internal." shows; the Internal-only model answers and receives the request, the Public-only model is refused with the same sentence for Internal and receives nothing; a request with no personal data is still answered by the Public-only model. Put back at the screen and asserted: Confidential, off. Not covered: that the switch can't be turned on when detection isn't installed. |
| EE-32 | E2E-32 | As an admin, I am able to rely on a request carrying personal data being held to the stricter class, also when detection fails. (Spec 005, ST20) | What detection finds (an email, a phone number and a card number); Detection holds a request; Detection fails (the request is too long to check; the detector is down). NOT COVERED: a person's name and an address (two fixed-set cases, EN2-002 and EN2-086, were tried and were not detected; no specific case was checked live. The local check used the pinned versions in a local venv on Python 3.13, not the image); a detector that takes longer than 200 ms on a request it checks, and a check that raises an error while the detector is loaded (the detector is not a separate service here, so neither can be caused from outside); the start at `keeplane code`, because a task naming the Public-only model was held whatever it contains (see the probe above). The over-100 000-character request is the product's "too long" case, recorded as "Detection took longer than 200 ms" | The screen: Audit and Data classes, with requests by raw HTTP, not `keeplane code` | Runs only in `live-e2e-detection`. A Playwright spec; its requests go by raw HTTP to the guarded gateway with a developer's session token, not by `keeplane code`. Recording held-back requests and detection are on (through the API, each asserted off first) and detection handles requests as Confidential; one model is approved for Public only and one for Confidential only; the project has no class. A request with an email, a phone number and a card number (the fixed English set: EN2-027, 045, 061) goes to each model, and so does one with code and no personal data (EN2-146) to the Public-only model. Then a request over 100 000 characters goes to each model; then the app is started again so that the detector cannot load its model and a request with no personal data goes to each; then the app is started again as the job started it. | Each of the email, phone and card requests is refused for the Public-only model with the product's sentence "This request is handled as Confidential and NAME isn't approved for it, so nothing was sent. Run it with a model approved for Confidential, or ask your admin to approve one." and answered by the Confidential-only model, which alone receives it; the request with code is answered by the Public-only model in the same state. Audit (Held-back requests, searched for the project) shows three records "Request HR-… in PROJECT held back by detection, handled as Confidential (Personal data detected); model NAME isn't approved for it, nothing was sent" and three ending "approved model NAME". The request over 100 000 characters is refused for the Public-only model with the same sentence and answered by the Confidential-only model, and Audit shows one record "Request HR-… in PROJECT held back because detection couldn't check it, handled as Confidential (Detection took longer than 200 ms); model NAME isn't approved for it, nothing was sent" and one ending "approved model NAME". While the detector cannot load, Data classes shows the switch on with "Personal-data detection isn't installed. Install it, then turn this on.", the same refusal and answer follow for a request with no personal data, and Audit shows the same two kinds of record with "(Detection was down)" (at least one for the answered request, as the entry check and the model attempt each record). After the app is started again: the setting reads installed, the app's detector model setting is what it was, a request with no personal data is answered by the Public-only model and one with an email is refused again. The fault is the detector failing to load, made by starting the app with a model name that isn't installed. |
| EE-34 | E2E-34 | As an admin, I am able to switch on each kind of record separately. (Spec 006, ST21) | After install; One kind only | The screen: Audit | Settings changes, held-back requests and model answers are off at the start (asserted). At the screen the admin turns each of the three on by itself, reloads, and turns it off. | At the start the three switches are off, the break-glass switch is on and disabled, and the API offers no break-glass option. With one kind on, the other two are off at the screen and through the API, also after a reload; each is off again at the end, asserted at the screen and through the API. |
| EE-35 | E2E-35 | As an admin, I am able to see who changed which setting and when. (Spec 006, ST21) | Settings changes | The screen: Models and routing, Data classes, Audit | Settings changes recorded and data classes on (admin API). At the screens: Add model from the stand-in runner, change the Simple complexity pick to it, add a data class. Then Audit, Show Settings changes, search for the test's tag. | Three records: "Set up model M", "Changed complexity pick Simple: Keeplane's pick to model M" and "Added data class C", each by first-admin with a time shown; the stored times are UTC and fall inside the test's run. The pick is set back to Keeplane's, the class and model are removed, the switch and data classes are off again, each asserted. The records stay (Audit has no removal). The model removal holds the enroller. It covers adding a model, not editing one (an edit holds the enroller). |
| EE-36 | E2E-36 | As an admin, I am able to see a record of each held-back request, without its prompt. (Spec 006, ST21) | Held-back requests. NOT COVERED: no record while the switch is off. The other two reasons a record can give ("Detection took longer than 200 ms", "Detection was down") are read at Audit in EE-32 | The screen: Audit | Runs only in `live-e2e-detection`. Recording held-back requests and detection are on (through the API); one model is approved for Public only and one for Confidential only. A request with an email goes to each, by raw HTTP to the guarded gateway with a developer's session token, not by `keeplane code`. The admin opens Audit, shows Held-back requests and searches for the project. | Two records show, one for each model: "Request HR-… in PROJECT held back by detection, handled as Confidential (Personal data detected); model NAME isn't approved for it, nothing was sent" and the same ending "; approved model NAME". Each shows the developer's name and a time; the API's times are those of the requests (within two minutes), the two references differ, and neither the page nor a record holds the prompt, the email or two of its words. Put back and asserted: the switch, detection, data classes. The records stay. |
| EE-37 | E2E-37 | As an admin, I am able to see a record of each request sent to a model, with no prompt or answer text. (Spec 006, ST21) | Model answers | The screen: Audit (the requests are sent by a developer's session through the guarded gateway) | Model answers recorded (admin API), a model set up from the stand-in runner, a temporary developer with a project. The test waits until the model is enrolled, sends three requests that the stand-in answers, then stops the stand-in and sends a fourth that fails. No provider is called. | At Audit, Show Model answers, search the project: every row reads "Request in P sent to M" under the developer's username with a time; there are at least four (one for each request sent, the failed one included; a retry of the failed one may add more); the prompt's words are in no record and a search for them finds nothing. The requests are sent as raw HTTP with the developer's session through the guarded gateway, not through `keeplane code`. The model, developer and switch are put back, asserted. The records stay, and so does the project record `ee37-project-<tag>` (Keeplane has no way to remove a project). Its own model add restarts the enroller's hold (about 196 seconds), so the model answers only after that, and the test waits up to six minutes for the first answer. |
| EE-38 | E2E-38 | As an admin, I am able to rely on every break-glass sign-in being recorded, with no switch to turn that off. (Spec 006, ST21) | Break-glass sign-ins | The screen: the sign-in page, then Audit | The three optional kinds are off (asserted). The first admin, who is the break-glass admin, signs in at the screen. A second browser tries a wrong password and then the right one. | Show Break-glass sign-ins counts one record for the first sign-in, none more for the wrong password, one more for the right one; the newest row reads first-admin, "Break-glass admin signed in." and a time (UTC when read through the API). The break-glass switch is on and disabled, and the API refuses to turn it off (400). The sign-in records stay (Audit has no removal). |
| EE-39 | E2E-39 | As an admin, I am able to search, filter and page through the records. (Spec 006, ST22) | Find records | The screen: Audit | Settings changes recorded and data classes on; through the admin API a class is added, renamed 26 times and removed: 28 settings records with the test's tag. | Searching the tag shows "Showing 1–25 of 28", Previous disabled, Next to "26–28 of 28" and back; a narrower search lists only the two matching records; Show Settings changes keeps the 28, Model answers, Held-back requests and Break-glass sign-ins list none with the tag; Break-glass sign-ins alone lists only break-glass records; a search for nothing says "No records found." The switch and data classes are off again, asserted. The 28 records stay (Audit has no removal). |

## Removal at the screen (not user stories)

Two more screen specs run in the same job as the screen-side user stories, with
the same harness and guard (real Chromium, a real server, no fulfilled or built
answer, no recording, one worker, no retries, files in name order). They prove
that the Remove button of a provider connection and of a web access destination
works at the real screen. Both were broken until the Remove request was fixed
(it was refused with 403), and only unit and contract tests covered them.

They are not user stories, so they have no `EE-NN` id and are not in
[user-story-must-run.txt](user-story-must-run.txt). Their ids are `AR-NN`, every
title starts `AR-NN: `, and the ids are in [removal-must-run.txt](removal-must-run.txt).
The file names start `removal-` so they run after every `ee-` spec (the test that
puts a model on a connection removes it again, and a model removal holds the
model enroller for a while). The screen job passes that list to
`check_user_story_run.py` with `--also`: a listed `AR-NN` case that did not run,
was skipped or failed fails the job, and an `AR-NN` case that is not listed
fails it as a case that ran but is not listed. A list of `EE-NN` cases takes no
`AR-NN` and the other way round, a title with neither prefix still fails, and an
`EE-NN` test that is not in its own list still fails, so the check of the 32
user-story cases is as strict as before. To add one: add the spec
(`tests/browser-e2e/removal-ar-NN-<name>.spec.ts`, every title starting
`AR-NN: `), add `AR-NN` to the list and a row below.

| ID | Spec scenarios | Starts at | What it does | Pass rule |
| --- | --- | --- | --- | --- |
| AR-01 | Spec 017 B1 (one connection serves many models) and the guide's "Removing": a connection is not removed while a model uses it. Spec 017 has no scenario for the Remove button itself | The screen: Models and routing, Provider connections | Test 1: at Add connection the admin gives a name and the stand-in runner's address (no key, so no provider is called), finds the row, chooses Remove and confirms. Test 2: a connection with no model is made through the admin API and shown at the screen with Remove on; a model is then put on it through the API (the stand-in runner answers as the provider) while the screen still shows it free; the admin chooses Remove and confirms; the screen is reloaded and shows Remove off with the reason; the model is removed through the API, the screen is reloaded and Remove is on; the admin removes the connection at the screen. Needs no other state. Test 2 waits for the API's model removal (a limit of about two and a half minutes; the wait seen in CI was 3.5 seconds) and sets its own time limit. | Test 1: "Added NAME." shows, the row reads OpenAI-compatible server, the address, No key, None; the dialog reads "Remove NAME?" and "Keeplane forgets this connection's address."; after Remove connection "Removed NAME." shows, and after a reload the row is not there and the API does not list it. Test 2: the dialog shows Keeplane's sentence "Models still use this connection. Remove them first." and the connection is kept; after a reload the Models cell lists the model, Remove is off, and the row reads "1 model uses this connection (MODEL). Remove it first."; after the model is gone Remove is on and removing it at the screen shows "Removed NAME." and, after a reload, no row. A stand-in: the runner (as in EE-03). |
| AR-02 | Spec 018 W1 (approve a destination). Spec 018 has no scenario for removing one | The screen: Web access | Nothing is approved at the start (asserted). At Approve destination the admin gives a host under example.com with a unique name, chooses Remove on its row and confirms. Nothing opens a page on the destination. | "Approved HOST." shows and the row reads No under Internal and first-admin under Added by; the dialog reads "Remove HOST?" and "Coding turns stop opening pages on this destination. It is the last one, so web access turns off."; after Remove destination "Removed HOST." shows, the list says "No destinations approved. Web access is off." also after a reload, and the API lists nothing. Not covered: removing one of several (the dialog then omits the last sentence). No stand-in. |

Differences between the screen and the specs, recorded as findings: Spec 017 and
Spec 018 name no sentence for removing a connection or a destination, so the
sentences above are the screen's own and are asserted as the screen shows them.
The guide (`docs/guide/model-add-local.md`) says Remove is off, with the reason shown,
while models use a connection. The screen does that for a list that is current (a
disabled button and a sentence beside it), and for a list that went stale the server
refuses with 409 and the dialog shows the server's sentence, which differs from the
sentence beside the disabled button.

## The gateway connection at the screen (not a user story)

AR-03 is listed and run like AR-01 and AR-02. Its file is
`tests/browser-e2e/screen-ar-03-gateway-link.spec.ts`.

| ID | Spec scenarios | Starts at | What it does | Pass rule |
| --- | --- | --- | --- | --- |
| AR-03 | Task 020-12: the admin sees the gateway's connection. No spec scenario | The screen: Models and routing | A model is added through the admin API, and the test waits until the API shows the connection as fine. The admin signs in and opens the page. | The Gateway connection section says the calls are encrypted and port 3000 is still open, gives the app certificate's and the authority's expiry dates, and shows no alert. The model is removed afterwards. No stand-in. |

## Tests not built yet

These are the first-release stories with no end-to-end test yet, to be added one
at a time by the steps above. EE-13, EE-16 wait until the command sends a persona
and a complexity level.

- Spec 004 models and routing: EE-05, EE-13, EE-16.
- Spec 005 data classes: EE-33 (code and stack traces are not personal data).
  Its command tests were written and run once in the detection job, and not
  kept: with detection on, `keeplane code --model` the Public-only model (the only route tried then) with a
  task of code (EN2-146), a stack trace (EN2-151), a log line (EN2-155), a time
  zone (EN2-145) or a library with a package path (EN2-140) was each refused with
  the Confidential sentence and no model received it, so the story could not be
  shown. No EE-33 id is in the must-run list. What is known from the probe's earlier three CI runs, each naming the Public-only model: each time one
  `keeplane code` task of one word was refused with the product's sentence, no
  model received it, and Audit held two records for it. Run 50926021008: one
  "held back because detection couldn't check it" with the reason "Detection took
  longer than 200 ms" and one "held back by detection" with the reason "Personal
  data detected". Run 50928795180: two "held back because detection couldn't
  check it", both with "Detection took longer than 200 ms". Run 50931934743: one "took longer than 200 ms" and one "Personal data
  detected"; the reasons vary between runs. The probe does not
  show which request got which reason. A local reading by the reviewer (not a CI
  result) is that the pinned runtime sends two requests per task, its
  title-generating prompt is detected as personal data (a PERSON on the words
  "Greeting" and "Light" in the runtime's own example text), and the main turn is
  clean but took 208-216 ms, over the 0.2 s limit. The later probe run (see
  the probe above) shows that a task by the Confidential-only model or by
  Keeplane's pick completed with detection on; no EE-33 task has been run by
  those routes yet.
