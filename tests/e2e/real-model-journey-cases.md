# Real-model developer journey

**Edition:** Open Source. Milestone "A real coding task on a real model", step 2;
Spec 009, ADR 029 (usage and cost) and ADR 030 (the CLI's coding runtime). One
developer runs one real coding task on a real cloud model, end to end, against
the Docker preview started with real providers.

This costs money (a few cents per run). It is not part of pull request checks:
the `real-model.yml` workflow runs it on a push to `main` and on request, and
only when the repository has the Actions secret `LIVE_ANTHROPIC_API_KEY` or
`LIVE_OPENAI_API_KEY`. To run it by hand, put your key in a private file (never
on a command line), then:

```sh
KEEPLANE_REAL_PROVIDERS=1 python3 deploy/local/up.py
KEEPLANE_REAL_PROVIDER=anthropic KEEPLANE_REAL_PROVIDER_KEY_FILE=/path/to/keyfile \
KEEPLANE_OPENCODE_V2_BIN=/path/to/opencode \
  .venv/bin/python -m pytest tests/e2e/test_real_model_journey.py -m live
```

`KEEPLANE_REAL_PROVIDER` is `anthropic` or `openai`; `KEEPLANE_REAL_MODEL`
optionally names another upstream model ID (default `claude-sonnet-5-5` or
`gpt-5-mini`, both priced in the shipped list). Without a provider and a key
file the test skips with the reason. The workflow fails if it is skipped when a
key was set.

## Fixtures

- A temporary developer, created by the first admin, with a private home, the
  source-tree CLI and the pinned runtime (OpenCode 2.0.27) on `PATH`. Its
  environment holds no key and no path to the key file.
- The sample repo of the [developer journey](developer-journey-cases.md): a
  failing `test_calc.py` for `calc.py`.
- The key. The test reads it from the file once, keeps it in an object that
  prints as `<provider key hidden>`, deletes the file as soon as the model is
  added, and never writes it to a message, a report or a command line. The
  report (`real-model-journey.json`, under `test-results/`, not kept in Git)
  records outcomes, token counts and the estimated cost only.

| ID | Plain-English action | Expected result |
| --- | --- | --- |
| RM-01 | The admin adds the real model through the Add model API on a shared key, approved for Public data, and waits for the model enroller. | The add returns 200 and the enroller reports the model enrolled. |
| RM-02 | The developer signs in with `keeplane login`, then runs `keeplane models` in the sample repo. | `Signed in to Keeplane.`; `whoami` names them; the model is on the list. |
| RM-03 | In the sample repo they run `keeplane code --model <it> "Make the failing test pass"`. | The test failed before and passes after (checked by running it, not by reading the answer); exit 0; the CLI says `Answered by <model>.` |
| RM-04 | They run `keeplane usage`. | The model shows for today with more than 0 input tokens and more than 0 output tokens, its cost is marked as an estimate and is above zero, and the table shows a dollar cost. Exact counts are not checked, because a real model varies. |
| RM-05 | They sign out. The admin removes the model and the developer. | Sign-out exits 0 and the saved sign-in is gone. The key appears in no output of the CLI, in no report and in no assertion; the clean-up completes. |
