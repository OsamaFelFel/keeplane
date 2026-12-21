# Pair an executor model with an advisor model

A **pair** lets a cheaper model do the work while a stronger one advises it, so most
tokens cost little and judgement is still good. One model, the **executor**, reads the
files, edits them and runs the tests, exactly as `keeplane code` always works. The other,
the **advisor**, is asked for guidance at two moments and never touches a file.

Any two models Keeplane has set up can be a pair, whoever makes them, and a pair with the
same model twice is refused. Each model must be allowed on its own for the project and
its data class, because the advisor reads the task and parts of the conversation.

## Set a pair (admin)

There is no screen for pairs yet. An admin sets them through the admin API, signed in as
for the other admin screens (see [adding a model](model-add-local.md) for the models a
pair can use):

| Route | What it does |
| --- | --- |
| `GET api/pairs` | Lists the pairs: name, executor model, advisor model, advice limit, who set it and when. |
| `POST api/pairs` | Adds one: `{"name": "cheap-with-strong", "executor_model": "...", "advisor_model": "...", "advice_limit": 4}`. `advice_limit` is optional. |
| `GET api/pairs/<name>` | Shows one. |
| `PATCH api/pairs/<name>` | Changes `executor_model`, `advisor_model` or `advice_limit`. The name stays. |
| `DELETE api/pairs/<name>` | Removes it. |

- A name uses lower-case letters, digits and hyphens, up to 63 characters.
- Both models must be set up in Keeplane, and they must differ.
- **The advice limit** is how many times the advisor may be asked in one task, the plan
  included: 1 to 20, and 4 when you leave it out.
- Changes are written to the audit record, when settings changes are recorded.
- If an installed package narrows who may hold a role, it can refuse a model as the
  executor or the advisor when you set the pair, and the refusal says why.

A pair whose model is later removed stays in the list and cannot be used until the model is
set up again.

## Use a pair (developer)

```
keeplane code --pair cheap-with-strong "Fix the failing parser tests"
```

`--pair` chooses the executor, so it can't be used with `--model`, and Keeplane never
swaps the executor for another model: if it can't be used, nothing is sent and the
reason is printed. Ask your admin for the pair names. The server also lists the pairs a
developer may use for a project (`GET /api/runtime/projects/<project>/pairs`).

Before the task starts, the server checks both models for your project and your account:

- If the **advisor** (or the executor) is not allowed for the project's data class, or an
  installed policy does not allow it, the task is refused with the reason, for example
  "The advisor strong-model is not allowed for this project. Nothing was sent." Keeplane
  does not quietly run without the advisor.
- If an installed policy leaves the pair you asked for out of what you may use, Keeplane
  uses the first pair left in the list (the pairs in name order) and says so. When none
  is left, the task is refused with the reason.
- An older server that has no pairs says so and sends nothing.

### The plan

Before the executor's first step, the advisor is asked once for a short plan, at most 300
words. It is given the task and the list of files in the working folder (hidden and
dependency folders and links left out, cut to a size). The plan is added to the executor's
first message, marked **Advice from the advisor (guidance only)**. If the plan can't be
had, because the advisor refuses or can't be reached, the task does not start, and the
message names the advisor.

### When the executor is stuck

The relay reads each request the executor sends, which carries the whole conversation. A
tool call has **failed** when its tool result is marked as an error (an error flag, or a
result that starts with `Error:`) or, for a shell command, says it ended with a non-zero
exit status (`exit code 1`, `<exit_code>2</exit_code>`, `"exit": 1`). The executor is
**stuck** when the same tool call, with the same tool and the same arguments, has failed
twice in a row. A test run is a shell command, so the same test command failing twice
counts, even with an edit between the runs; a different command, or a failure that
follows a success, does not.

Before the executor's next request goes on, the advisor is asked, given the task, the plan
and the last steps (at most 12,000 characters in all, the oldest steps cut first), and its
answer is added to that request as a message marked as advice. A long run of the same
failure asks once; the same call failing twice again after it worked is a new stuck point
and asks again. Each piece of advice is kept and added again, in the same place, to every
later request of the task, so the start of the conversation stays the same for the
provider's cache. A helper conversation the runtime starts has its own stuck points.

If the advisor can't answer in the middle of a task, the executor's request goes on
as it was, and the failed ask counts towards the limit.

### The limit

Every request to the advisor in one task is counted, the plan first. When the limit is
reached and a stuck point had to go without advice, the executor carries on alone, and
the turn report says so:

```
Pair cheap-with-strong:
  executor cheap-model: 41,200 tokens in, 2,310 out in 17 requests
  advisor  strong-model: 5,310 tokens in, 640 out in 4 requests
Advice was asked 4 of 4 times, the plan included.
The advice limit was reached, so the executor carried on alone.
`keeplane usage` shows each model's tokens and cost apart.
```

### The advisor never edits

Every request to the advisor is sent with no tools and no `tool_choice`, and only the text
of its answer is used; a tool call in an answer is dropped. The advisor's text is only
ever added to the executor's conversation as a message. The relay accepts requests for the
two models of the pair only, and takes the tools out of any request that names the advisor.

## Use a pair in a benchmark

`keeplane benchmark run --pair NAME` runs a [benchmark](benchmark.md) suite on a pair and
reports the cost of each role. The price limit applies to both models together.

## Usage

The relay counts the tokens of each model's answers, so the advisor's usage is reported
like any model's. The turn report shows the executor and the advisor on their own lines,
each with its role, and [`keeplane usage`](cli-usage.md) lists them as two models, with
tokens and Estimate (with Confirmed where the provider states it) apart.
