# An executor model with an advisor model

ADR 035 section 5, task 017-05, Spec 017 B5. A stand-in gateway answers for both models,
and the tests play the runtime, sending the executor's requests to the turn's relay. Run
`python -m pytest tests/unit/test_cli_model_pair.py`. The server side is in the
[integration cases](../integration/model-pairs-cases.md).

| Case | Expected result |
| --- | --- |
| PR-01 A plan | The advisor is asked once before the executor's first step, with the task and the working folder's files (hidden and dependency folders left out), with the turn's grant and the project header. The plan is cut to 300 words, has `{env:` and `{file:` made safe, and is added to the executor's first message under "Advice from the advisor (guidance only):". |
| PR-02 The advisor never edits | An advisor request has only a model, messages and `stream: false`: no tools, no `tool_choice`. A tool call in its answer is dropped; only the text is used. |
| PR-03 The grant | A request from the runtime that names the advisor has its tools and `tool_choice` taken out. A request for any other model, or with another token, is refused with 403 and not sent on. |
| PR-04 Stuck | The same shell command failing twice in a row: the advisor is asked before the executor's request goes on, with the task, the plan and the last steps; its answer is the last message of that request, marked as advice. |
| PR-05 Only identical repeated failures | Different arguments, a failure then a success, a single failure, successes, exit status 0, and the same successful read twice do not ask the advisor. |
| PR-06 What failed means | An error flag, an `Error:` start, or for a shell tool a non-zero exit status (several spellings) is a failure; the same words elsewhere, an exit status in a non-shell tool, a status of 0 and a bare `exit 1` are not. |
| PR-07 Each stuck point once | More failures of the same call, or a repeated request, do not ask again; the same call failing twice again after a success asks again. |
| PR-08 A test command | The same test command failing twice counts with an edit between the runs. |
| PR-09 Advice stays | Later requests get the same advice again at the same place; the start of the conversation is unchanged and the advisor is not asked again. |
| PR-10 Placement | Advice never goes between an assistant message's tool calls and their results; a request shorter than the place gets it last. |
| PR-11 The limit | With a limit of 2, the plan and one stuck point use it; a second stuck point is not asked and gets no advice; the report says the limit was reached. |
| PR-12 The advisor fails midway | The executor's request goes on as it was, the failed ask counts, and the same point is not asked again; the report says so. |
| PR-13 No plan, no task | A refusal, a server error, an empty answer or no connection refuses the task with a message naming the advisor and that nothing was sent to the executor; an expired sign-in raises the usual sign-in error. The executor is never called. |
| PR-14 The plan request is cut | A very long task and a very big folder are cut to their budgets, marked. |
| PR-15 The stuck question is cut | The question is at most 12,000 characters; the oldest steps are cut first and the cut is marked. |
| PR-16 Conversations | A second conversation of the runtime has its own stuck points and advice. |
| PR-17 Usage | The relay counts each model's tokens; the report to the server has one line for each model with its own provider kind; the turn report shows both lines with their roles and the advice count. |
| PR-18 No trim mode on the advisor | The advisor's usage row has no trimming mode. |
| PR-19 Advice and trimming | Advice is added before trimming, and the same request is trimmed. |
| PR-20 No pair | The relay is as it was: any model, nothing added. |
| PR-21 Starting a pair task | The server's answer is checked field by field; a refusal's reason is shown; an older server (404) is told plainly; an expired sign-in is passed on. |
| PR-22 `keeplane code --pair` | The runtime has one model, the executor; its prompt carries the plan; the notice about another pair is printed; both models are on the turn report and in the usage reports. `--pair` with `--model` is refused before anything is sent; an executor or advisor the catalog doesn't list is refused. |
| PR-23 The option | `--pair NAME` reaches `coding.run`; without it nothing is passed. |
| PR-24 Odd conversations | Orphan results, non-message items and malformed calls are ignored; a request that ends in unanswered calls waits for the results. |
| PR-25 Review fixes | The advisor loses its tools on every route; the limit is reported only when a stuck point went without advice; the steps text fits its budget with its marker. |
