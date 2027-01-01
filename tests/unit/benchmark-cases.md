# Benchmark cases

**Edition:** Open Source. The `junit` runner and the Java tier have their own cases in `benchmark-junit-cases.md`. ADR 035 section 4 and 7, task 017-04. Tests:
`test_benchmark.py` (the command, the suite, scoring, cost, stops and the two
extension points), `tests/integration/test_model_price_route.py` (the price route).
Nothing here needs Docker, a key or a model: the turn is the fake `keeplane`
(`tests/real_tasks/fake_keeplane.py`) and the extension is
`tests/support/sample_benchmark_ext/`.

| ID | Plain-English check | Expected result |
| --- | --- | --- |
| BM-01 | Load the ready-made suite. | Format 1, id `ready-made`, five `tests` tasks with prompt, scored files and expected tokens; the model's folder holds no tests. |
| BM-02 | Look for reference solutions in the suite. | None ship with it; they are under `tests/real_tasks/solutions/` (the Java tier's, in its own folder there, is covered by `benchmark-junit-cases.md`). |
| BM-03 | Score each task's start and each reference solution. | The start fails some hidden tests; the solution passes all of them. |
| BM-04 | Load a suite in format 2. | Refused, naming format 2 and format 1. |
| BM-05 | Load suites with `..`, absolute paths, an unknown kind or `{env:`/`{file:` in a prompt. | Each is refused. |
| BM-06 | Load a suite with a link inside it, or that is a link. | Refused. |
| BM-07 | A `tests` task with a hidden file path that leaves the folder. | Refused. |
| BM-08 | Score a folder that holds a `conftest.py`, `pytest.py` and `json.py` beside the solution. | Only the scored files and the hidden tests are in the scoring folder. |
| BM-09 | Plant shadows and score the unsolved start. | The score is what the untouched code earns. |
| BM-10 | Overwrite the hidden test in the working copy. | The pristine test is used. |
| BM-11 | Replace a scored file, or the working copy, with a link. | Counted as missing; nothing is read through the link. |
| BM-12 | Code that stops the tests. | Not finished; the total is never below the expected count. |
| BM-13 | List the folder during the turn. | No scoring, hidden or solution file is there. |
| BM-14, 15 | A `change` task where the model changed some files. | The score is the F1 of the files against the task's; finished from 0.5. |
| BM-16 | Run the suite on a priced model. | Finished, real cost, cost per finished task, time and tool calls per task and in total, with the model, provider name, suite id, version, hash and Keeplane version. |
| BM-17 | A run where nothing finishes. | "none finished", no division by zero. |
| BM-18 | Start a run. | The expected cost and the limit are printed before the first task. |
| BM-19 | Set a limit the run reaches. | The run stops, exit 2, and the report says it stopped at the limit. |
| BM-20 | A limit of 0, below 0 or above $20. | Refused. |
| BM-21 | A model with no price. | Refused unless `--unpriced`; nothing is run. |
| BM-22 | `--unpriced`. | No cost figures; the token limit (twice the expected tokens for all tasks) is printed first and ends the run. |
| BM-23 | `--unpriced` on a priced model. | No cost figures and a token limit. |
| BM-24, 25 | Usage that can't be read, or a task that recorded no tokens. | Tokens unknown / no cost, never $0; the task is still scored. |
| BM-26 | A task with 5 tool calls that all fail. | The run stops with "the model's tool calls fail". |
| BM-27 | The first two tasks with no successful tool call. | The run stops with "the model's tool calls fail". |
| BM-28 | A run whose tool calls work. | All tasks run, exit 0. |
| BM-28b | A turn past its time. | Killed, recorded as `timeout`; the run goes on. |
| BM-29 | Event streams with tool parts (done, error, repeated, not events). | Calls and errors are counted once per call. |
| BM-30 to 35 | `list`, `run`, a stopped run, an unknown suite, task or unpriced model, signed out. | The report, exit 0; a stop or refusal exits 2; signed out says so. |
| BM-36 to 39 | Suite sources: one adds a suite, a bad one, a failing, slow or wrong one, five installed. | Suites are checked; each failure is a one-line warning with no detail; at most 3 are used; `ready-made` can't be replaced. |
| BM-40, 41 | A results handler, a failing one and a slow one. | The handler gets the report; a failure is a one-line warning, never a failed run. |
| BM-42 | No extension installed. | Nothing is added. |
| BM-43 to 47 | Secret-like variables, the container flags, running as root, the turn's uid, a process left behind. | Never passed on; users are dropped and killed only when the container is declared; as root the turn runs as 65534 and leftovers are killed. |
| BM-48, 49 | The CLI reads a price answer. | Rates and provider name; an older server means no price; an unusable answer is refused. |
| BM-58 | `benchmark run` with and without `--profile`. | Children get a profile only when one was typed, so a child run as another user finds its own home's default. |
| BM-59 | A command fails with a file, value or type error. | One line with a reason word from the error's class; nothing from its text. |
| MP-06, 07 | The real price route read through the CLI's price command, for a listed model and a connection model. | The benchmark gets the rates and provider name. |
| MP-01 to 04 | The price route. | Rates and provider model name for a listed cloud model, null otherwise, one model id required, a sign-in required. |
| PCH-24 | The relay's answers by class. | Numbers only, the last status kept, nothing added to what the server receives. |
| BM-60 to 69 | A refusal as the last answer, a success after it, a 5xx, no record, a late 429 on a finished task, Keeplane's own refusals, a refusal with no tokens. | Only an unfinished task is `not run`; Keeplane's refusals are named apart; the shape of the result is unchanged. |
| BM-70 to 75 | `keeplane code` ends normally, refused, out of time, signed out, or with a model not allowed. | The numbers file exists on every exit, with no variable nothing is written, and nothing is printed. |
| BM-77 | A task the provider refused, with the refusal's event in the task log. | The saved log keeps the event's type, time, error type and status, and none of the provider's message, response or ids. |
| BM-78 to 92 | A priced run's tasks, with a limit, with `--max-task-usd`, unpriced, and with cache rates. | Each turn gets a cap of the smaller of what is left of the limit and the task cap, with the model's rates; a task stopped at its cap has its cost counted and is finished only if its work passed, marked "(cost cap)" with its own line; an unpriced run has no cap; the task cap and the limit are finite, above 0 and at most 20 (NaN is refused); a capped task counts toward no early stop; less than a millionth left means the next task does not start; the price read carries the cache rates when sent. |
| BM-93 | A kept report that names a model pair, a removed feature. | The line after the model says it is a past record of that pair and not the model's own result; a report that names none has no such line. |
| BM-94 | A one-task run whose `keeplane code` ended before any request. | The task is not run with the fixed words of its code as reason, cost 0; `ran` 0, `not_run` 1, `stopped` null; the report and the screen say nothing ran; exit 2. |
| BM-95 | One task of three ended before any request. | The run goes on and exits 0; the pass rate is over the 2 tasks that ran; finished, costs and tool figures equal those of a run without that task. |
| BM-96 | The first two tasks ended before any request. | The run stops with "the first two tasks did not reach the model" and the code's fixed words; exit 2. |
| BM-97 | `keeplane code` crashed before any request. | The reason is a fixed note; nothing of the exception is in the report. |
| BM-98 | A task ended early and the numbers file was not written. | It stays not finished, and counts as run. |
| BM-99 | Tasks not run for different reasons. | The report names each reason with its count. |
| BM-104 | The provider's charge over tasks of which one sent no request. | That task has no charge to wait for; a run of only such tasks has no charge figure. |
| BM-105 | The numbers file holds a code that is not in the list, such as a key-like string or a path. | It reads as `other`; no part of it is in the report. |
| BM-106 | A readable numbers file with a null cause, zero counts and exit 1. | The task stays not finished and counts as run. |
| BM-107 | `no_request` beside one sign against it: a tool call, a sent request, exit 0, a finished task, tokens, an answer number or another cause. | The task is not called "not run". |
| BM-108 | One task did not run and one ran without a tool call, in either order. | No stop for tool calls; the first two tasks that ran decide it. |
| BM-109 | The real `code` command refuses a repository's settings file that holds a key-like string. | The code is `project_settings`; neither the string nor a local path is in the numbers file or the report's words. |
| BM-110 | Refusals of each kind. | The code comes from where the refusal was raised or its type, never its words. |
| BM-111 | A turn the gateway answered 403 because the model is not set up for use, with the words as the message or the body. | The numbers file's cause is `not_installed`; the task's reason is Keeplane's, with no status and no model. |
| BM-112 | A turn that ended in a provider's 403. | No cause; "provider refused the request (HTTP 403)". |
| BM-113 | A 403 whose message only quotes those words; the words in model output, a tool's result from a repository file, or plain runtime text. | No cause from the words. |
| BM-114 | A task with the cause `not_installed`. | Not run with that reason; the unit's remaining tasks are not started; no provider refusal, so other models go on; exit 2 when no task ran. |
| BM-115 | The cause `not_installed` with a last answer of 200, 500, 429 or 403. | 200 and 500: no refusal, judged as usual; 429: the provider's; 403: Keeplane's. |
| BM-100 to 103 | The real `code` command: a refusal before the relay, a crash before it, an end after it started, and a numbers file that can't be written. | The cause is `no_request`, `no_request_crash`, none, and unknown; no exception text is written. |
