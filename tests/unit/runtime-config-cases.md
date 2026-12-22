# Managed runtime configuration

The builder creates a separate listener for the fixed managed gateway trial. It
does not install or enable anything. Raw model resources and the private operator
listener stay in place. Only exact stable model IDs can receive final checks.

Run `pytest tests/unit/test_runtime_config.py`. The cases check unchanged customer
configuration, stable native targets, and rejection of ambiguous, conditional,
virtual, indexed or missing targets and a conflicting listener.

The gateway reads its sensitive headers only at start, so the trusted base lists
them and enrolment does not write them: a base without `authorization`,
`x-api-key` and `x-keeplane-gateway-credential` is refused.

The protected route also carries the outage retry of Spec 004 ST16. Run
`pytest tests/unit/test_outage_retry.py`.

- RETRY-01 Two retries of the same model on 429 and every code from 500 to 599,
  with a 500 ms backoff, and a per-attempt timeout up to the response headers.
  No other status is retried. It adds no failover group or virtual model and
  keeps the entry check and the selected-model check on each model backend.
- RETRY-02 A context-length refusal is never retried.
- RETRY-03 The installer's readback accepts the served route only with exactly
  one entry check, one retry and one timeout, in any order, whose attempts,
  codes, backoff and per-attempt timeout equal the generated ones after
  normalising native spelling (codes as numbers or text, durations such as
  `500ms`, `0.5s`, `1m0s` or seconds and nanoseconds). A missing, changed,
  extra or duplicated policy, a missing or added code, another duration, an
  extra timeout or an unknown retry field is refused.

The compiled native proof also checked OpenAI/Anthropic shared credentials,
keyless/shared SSE, both overwritten markers, private operator validation and
zero provider contact after policy, credential, key or topology withdrawal.
Installer activation and the installed CLI journey are separate acceptance work.
