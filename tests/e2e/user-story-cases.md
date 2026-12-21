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

EE-02, EE-03 and EE-17 turn data classes on (EE-02 also off) and put the
mode back; EE-03 and EE-04 use the stand-in runner on the allowed address, one
at a time. Each test creates what it needs with a unique name, removes it, and depends on
nothing another test left behind. A test that needs "no model is set up" asserts
it in its Given. A model removal holds the model enroller for about three
minutes, so a test that removes a model goes after the tests that need the
enroller idle.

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
`-m "live and user_story"`.

The job `live-e2e` in `.github/workflows/live-preview.yml` runs both sides on a
fresh preview, then `tests/e2e/check_user_story_run.py` fails if a listed case
did not run and pass, was skipped, or if a case ran that is not listed.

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
| EE-02 | E2E-02 | As an admin, I am able to add a cloud model with its key and approved data classes, checked before it is saved. (Spec 004, ST10) | Add a cloud model; Data classes are off | The screen: Models and routing, Add model | Test 1 turns data classes on through the admin API, then at the dialog picks OpenAI, types the model, leaves the shared key choice, types the preview's own disposable provider key, ticks Public and adds. Test 2 turns data classes off and adds a model the same way. The cloud-provider fixture of the preview answers. The mode is put back. | 1: the dialog closes, "Added NAME." shows, the row reads OpenAI, Cloud, Shared, Public; the model is set up with the shared key and Public, answers "mock cloud answer" through the gateway, and the key is in neither the page text nor the model list. 2: Add model has no "Approved for" and no checkbox, the table has no Approved for column, the model is set up with no class limit and answers. Not proven: that Keeplane checks the model before saving (the refusal is in EE-04). |
| EE-03 | E2E-03 | As an admin, I am able to add a model from a local runner by giving its address and picking from the models it serves. (Spec 004, ST10) | Add a model from a local runner | The screen: Models and routing, Add model | Data classes on. At the dialog the admin keeps Local runner, types the stand-in runner's address, chooses Find models, picks the model it serves, ticks Public and adds. The stand-in lists one model, reports a context window of 8192 tokens and answers the check. | Find models lists only that model (and the prompt); no key field is shown; "Active context: 8,192 tokens." shows; after adding, the row reads Local runner, Local, key None, Public; the model is saved with key choice none, and the runner was asked to answer. The Add dialog for a runner has no "No key needed" text: the screen shows no key control and the table shows "None". |
| EE-04 | E2E-04 | As an admin, I am able to see why a model wasn't added, with nothing saved. (Spec 004, ST10) | The model doesn't answer; Already added. NOT COVERED: The gateway doesn't register the model (it needs the gateway itself to fail in the middle of an add) | The screen: Models and routing, Add model | Four tests. Runner: the model is found, then the stand-in runner is stopped and the admin adds it. Provider: the preview's cloud-provider fixture is stopped (only that container; it is started again and checked) and the admin adds an OpenAI model. Key: OpenAI with a key the fixture refuses. Already added: a model is added through the API, then the admin adds the same name from OpenAI at the dialog. | Runner: the dialog stays open with its entries and shows "NAME wasn't added" with "The runner at ADDRESS didn't answer. Nothing was saved. Check the details and try again." Provider: the same title with "OpenAI didn't answer. Nothing was saved. Check the details and try again." Key: the same title with "OpenAI refused the key (status 401). Nothing was saved. Check the details and try again." The spec words the reason without the status ("[Provider] refused the key."); that is an owner question, recorded, and the test pins what the product says today. Already added: the Model field shows "NAME from OpenAI is already added." In each, no row is added and the model list is the same as before. |
| EE-06 | E2E-06 | As an admin, I am able to set a model so that each developer adds their own key. (Spec 004, ST10) | Each developer adds their own key (the admin's half: "it checks only that the provider answers") | The screen: Models and routing, Add model | The admin picks OpenAI, types the model and chooses "Each developer adds their own key"; no key is typed. The preview's cloud-provider fixture is stopped for the first add and started again for the second. | No shared key field remains. With the fixture stopped the dialog shows "NAME wasn't added" and "OpenAI didn't answer. Nothing was saved. Check the details and try again." and keeps the choice; with it back, the same add goes through with no key given, and the row reads each developer's own key. So the check reaches the provider and needs no key. Not covered: each developer's key being checked when it is added at the command (another test). |
| EE-09 | E2E-09 | As a developer, I am able to be told by the CLI that no models are registered yet, with nothing sent. (Spec 004, ST12) | No models yet | The command: `keeplane code` | On a fresh preview with no model set up, a temporary developer signs in from the CLI, and starts a task in a sample Git repo. A stand-in runner on the allowed address, the guarded gateway's request log and the cloud-provider fixture are counted before and after. | The command exits with an error and says no models are available for the project yet and that nothing was sent. The stand-in, gateway and cloud counts do not move and no file in the repo changed. The developer is removed. The project record the command registers before it asks for models stays: Keeplane has no way to remove a project (the report notes it). |
| EE-10 | E2E-10 | As an admin, I am able to see the model Keeplane picked for Simple, Standard and Complex. (Spec 004, ST13) | Keeplane's picks; How Keeplane picks; Context window not known | The screen: Models and routing | The admin API sets up four models from a stand-in runner that reports context windows of 32768 (a), 8192 (b), 8192 (c) and 4096 (d) tokens, then a fifth (z) with no reported window. The first admin signs in at the sign-in page and opens Models and routing after each step. | With the four: Simple shows d, Standard b, Complex a (smallest window first, ties by model ID), each marked Keeplane's pick. With z added: Simple shows z (an unknown window ranks below every known one), Standard b, Complex a. The picks are worked out in the test from the windows, not read from the API. The models are removed and no level has a model. |
| EE-17 | E2E-17 | As an admin, I am able to edit a model's key choice and approved classes. (Spec 004, ST23) | Edit a model; Keep the shared key | The screen: Models and routing, Edit | Data classes on. A cloud model with a shared key and Public is added through the API. At Edit model the admin leaves Replace shared key empty, unticks Public, ticks Internal and saves. | "Saved NAME." shows; the row reads Shared and Internal; the model is still shared with Internal only, and still answers through the provider, which takes only the kept key. The key choice itself is not changed: on Keeplane's own gateway Edit offers no other choice for a model that can be added here. |
| EE-24 | E2E-24 | As an admin, I am able to see how many developers added their own key for a model, never the keys. (Spec 004, ST27) | Key count | The screen: Models and routing | A model set to each developer's own key is added through the API. Two developers are made, each signs in with the real `keeplane login --device` (code approved in another browser) and adds a key with the real `keeplane keys set`; the fixture provider accepts each key (marked by its hash only). The admin opens the screen before, and after each key. | The key cell reads "Each developer's own" and then "0 developers have added a key", "1 developer has added a key", "2 developers have added a key". No key the developers made is in the page text or the model list. The developers are removed. |

## Tests not built yet

These are the first-release stories with no end-to-end test yet, to be added one
at a time by the steps above. EE-13, EE-16 wait until the command sends a persona
and a complexity level.

- Spec 004 models and routing: EE-05, EE-07, EE-08, EE-11, EE-12, EE-13, EE-14,
  EE-15, EE-16, EE-18, EE-19, EE-20, EE-21, EE-22, EE-23.
- Spec 005 data classes: EE-25, EE-26, EE-27, EE-28, EE-29, EE-30, EE-31, EE-32,
  EE-33 (EE-31 to EE-33 need an install with personal-data detection on).
- Spec 006 Audit: EE-34, EE-35, EE-36, EE-37, EE-38, EE-39 (EE-36 needs an
  install with personal-data detection on too).
