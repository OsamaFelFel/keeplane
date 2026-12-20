# Real-model workflow limits

**Edition:** Open Source. Milestone "A real coding task on a real model", step 2.
These checks read `.github/workflows/real-model.yml` with no Docker, so a change
that lets a fork or a schedule spend the owner's key, or lets the key leave its
one step, fails before it merges. Run with
`.venv/bin/python -m pytest tests/unit/test_real_model_workflow.py`.

| ID | Plain-English check | Expected result |
| --- | --- | --- |
| RMW-01 | Read the workflow's triggers and permissions. | Only a manual request; no push, pull request (of any kind), schedule or other trigger; read-only contents permission. |
| RMW-02 | Look for the secrets. | Exactly `LIVE_ANTHROPIC_API_KEY` and `LIVE_OPENAI_API_KEY`, each named once, in the step that chooses the provider, and not in any workflow or job environment. |
| RMW-03 | Read the choosing step. | It masks the key before writing it, writes it with a private mode, never prints it, and says `Real-model journey skipped: no LIVE_ANTHROPIC_API_KEY or LIVE_OPENAI_API_KEY secret` when neither is set. The last step always deletes the key file. |
| RMW-04 | Read every other step. | None names the key; only the path of the key file goes to the test. Each step is skipped when no key was set. |
| RMW-05 | Find every workflow that reads a `LIVE_` provider key and read its triggers. | At least one is found, and each has only a manual request: no push, pull request (of any kind), schedule, workflow run, issue comment or reusable-workflow trigger. |
