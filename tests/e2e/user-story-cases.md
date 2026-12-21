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

Each test creates what it needs with a unique name, removes it, and depends on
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
| EE-09 | E2E-09 | As a developer, I am able to be told by the CLI that no models are registered yet, with nothing sent. (Spec 004, ST12) | No models yet | The command: `keeplane code` | On a fresh preview with no model set up, a temporary developer signs in from the CLI, and starts a task in a sample Git repo. A stand-in runner on the allowed address, the guarded gateway's request log and the cloud-provider fixture are counted before and after. | The command exits with an error and says no models are available for the project yet and that nothing was sent. The stand-in, gateway and cloud counts do not move and no file in the repo changed. The developer is removed. The project record the command registers before it asks for models stays: Keeplane has no way to remove a project (the report notes it). |
| EE-10 | E2E-10 | As an admin, I am able to see the model Keeplane picked for Simple, Standard and Complex. (Spec 004, ST13) | Keeplane's picks; How Keeplane picks; Context window not known | The screen: Models and routing | The admin API sets up four models from a stand-in runner that reports context windows of 32768 (a), 8192 (b), 8192 (c) and 4096 (d) tokens, then a fifth (z) with no reported window. The first admin signs in at the sign-in page and opens Models and routing after each step. | With the four: Simple shows d, Standard b, Complex a (smallest window first, ties by model ID), each marked Keeplane's pick. With z added: Simple shows z (an unknown window ranks below every known one), Standard b, Complex a. The picks are worked out in the test from the windows, not read from the API. The models are removed and no level has a model. |
| EE-01 | E2E-01 | As an admin, I am able to check whether a user was created when Keeplane gives no answer, without creating it twice. (Spec 003, ST8) | No answer; Check finds the user; Check doesn't find the user; Sent twice | The screen: Users, Create user | Case A: the browser goes through a forwarding proxy that holds Keeplane's own answer to the create request for 13 seconds, so the app serves the request and the dialog gets nothing. Case B: the request is held in the browser and dropped, so the server never gets it. | A: after about 10 seconds the dialog says "It isn't clear whether NAME was created" and offers Check and Cancel; the user already exists; Check closes the dialog, Users shows the user, and it exists once. B: the same words and buttons; the server has no such user; Check shows Create user again with the username and password typed; sending again creates exactly one user. What this proves of "Sent twice": the screen sends the second request with the first one's operation ID and one user results; the server's own de-duplication is not exercised here. The proxy and browser are stopped and the user is removed. |

## Tests not built yet

These are the first-release stories with no end-to-end test yet, to be added one
at a time by the steps above. EE-13, EE-16 wait until the command sends a persona
and a complexity level.

- Spec 004 models and routing: EE-02, EE-03, EE-04, EE-05, EE-06, EE-07, EE-08,
  EE-11, EE-12, EE-13, EE-14, EE-15, EE-16, EE-17, EE-18, EE-19, EE-20, EE-21,
  EE-22, EE-23, EE-24.
- Spec 005 data classes: EE-25, EE-26, EE-27, EE-28, EE-29, EE-30, EE-31, EE-32,
  EE-33 (EE-31 to EE-33 need an install with personal-data detection on).
- Spec 006 Audit: EE-34, EE-35, EE-36, EE-37, EE-38, EE-39 (EE-36 needs an
  install with personal-data detection on too).
