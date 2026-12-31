# Signed-in coding cases

- A current profile account registers project use and reads the allowed model
  list before starting the runtime. The native configuration carries only the
  requested project header; its credential is absent from arguments and config.
- After the catalog check the CLI asks the server for a model choice. When the
  requested model needs the developer's own key and it is missing, refused or
  outdated, the runtime starts with the other allowed model and stderr says why
  and how to add the key. No other model, a choice outside the catalog, a
  malformed choice, or a 403/503 stops before launch; an older server without
  the route (404) keeps the requested model. See the
  [model choice cases](../integration/model-choice-cases.md).
- Spec 005 ST19 project classes: CLI-CLASS-01 and CLI-CLASS-02 below. An
  `unavailable` reason that still names a model is treated as an invalid choice.
- Changed account, withdrawn session, server outage or an unavailable model
  prevents runtime launch. Invalid gateway destinations stop before any request.
- CODE-01 No models yet (Spec 004 ST12): when the project's allowed model list is empty,
  the CLI says “No models are available for this project yet, so nothing was
  sent” and asks the developer to have an admin add or approve one. It asks for
  no model choice and starts no runtime. A model missing from a non-empty list
  keeps “This model is not currently allowed for the project.”
- CODE-02 Request settings (ST26): Keeplane's generated runtime configuration holds only
  the provider package, gateway URL, project header, model name, the request for
  usage on streamed answers and the gateway-only provider policy, so it adds or
  replaces no request setting such as temperature. The gateway side is covered by
  the [native protocol cases](../integration/native-runtime-protocol-cases.md).
- CODE-03 Model down after the gateway's retries (Spec 004 ST16): when the runtime's
  error event carries a 429 or 5xx, `code` keeps its failing exit status, still
  prints the runtime's error, and adds “coder is unavailable right now, so this
  task stopped. Wait and try again, or run `keeplane use <model>` with another
  model allowed for this project: …” with the server's list. The runtime is started
  once, with the requested model only. Run
  `python -m pytest tests/unit/test_cli_model_outage.py`.
- CODE-04 No other allowed model (owner decision, governance issue #52): after a 429 or
  5xx, `code` prints “coder is unavailable right now and no other model is
  allowed for this project. Wait and try again, or ask your admin to set up
  another model.” with the requested model's name. The ST12 no-models message,
  which says “so nothing was sent”, is not shown, because the task was sent; that
  message itself is unchanged.
- CODE-05 Task too big for the model's context: “This task is too big for coder's
  context, so it stopped. Make the task smaller, or run `keeplane use <model>`
  with another model allowed for this project: …”.
- CODE-06 Too big with no other model allowed: “This task is too big for
  coder's context and no other model is allowed for this project. Make the task
  smaller, or ask your admin to set up a model with a larger context.” (governance
  issue #57).
- CODE-07 The local runner's context refusal: the llama.cpp server answers a task
  bigger than its context with a 400, “request (N tokens) exceeds the available
  context size (M tokens), try increasing it” and the type
  `exceed_context_size_error`. Whether the runtime's error event carries that
  message or only the raw body, `code` prints the CODE-05 message, or the CODE-06
  one when no other model is allowed. Before this case such a task got no ST16
  message at all.
- An older server (404), an unavailable server (503) or a malformed list: the
  reason still shows and points to `keeplane models`; no list is printed.
- A 400 or 403 error, an error without a status, or a successful turn asks
  for no alternatives. Only a turn that finished prints “Answered by [Model].”, naming every model that answered
  (Spec 004 ST17); see the [model switch cases](cli-model-switch-cases.md). A 401 means the sign-in has
  expired; see the [expired sign-in cases](cli-sign-in-again-cases.md).
- Private history records the issuer, account and project without credentials.
  Fresh credentials for the same account work; another account or project cannot
  reuse that history. Legacy unbound history is also refused.
- Timeout, termination and cancellation keep their exit statuses and cannot
  print credentials from exception output. Server and runtime errors are redacted.

These HTTP and process-boundary checks use a synthetic account server and a
controlled runtime process. Actual Django sign-in, native tool execution and
protected-gateway withdrawal require the separate integration cases.

The [native case](../e2e/test_cli_signed_in_coding_native.py), which the
`coding-runtime` job of CI runs, runs two actual V2 processes through the shared
`code` command. It checks read/edit tools,
the project header, retained tool history, fresh credentials for the same account,
another-account refusal and withdrawal before another launch. Its account server
is synthetic; it does not prove Django issuance or native gateway enforcement.

## Project classes (Spec 005 ST19)

Run `python -m pytest tests/unit/test_cli_project_profile.py`.

| Case | Plain-English action | Expected result |
| --- | --- | --- |
| CLI-CLASS-01 | “No approved model is up”: the server reports the requested model `unavailable` (approved for the project's class but not usable right now). | The CLI says “coder is approved for this project but can't be used right now, so nothing was sent. Choose another model allowed for this project, or ask an admin to check it in Models and routing.” and starts no runtime. |
| CLI-CLASS-02 | “The repo can't change it”: an `opencode.json` in the repository or its `.opencode/` folder, and `OPENCODE_CONFIG`, `OPENCODE_CONFIG_CONTENT` or `OPENCODE_MODEL` in the environment, all name another model, provider and key. | None of them is loaded: the runtime gets only the chosen Keeplane model and the gateway URL, and neither the other model nor the key reaches it. The gateway still refuses a model outside the class ([MC-20](../integration/model-choice-cases.md)). |
